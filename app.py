# MERQAN ERP - v18 (single file, Python standard library only)
# Fixed-point accounting: quantities are INTEGER grams (kg items) or pieces; money is INTEGER 1/10000 EGP. No floats in stock/cost math.
import urllib.parse, time as _time, base64, sqlite3, json, re, os, sys, threading, webbrowser, http.server, socketserver, datetime, hashlib, hmac, secrets, shutil, uuid, platform
from decimal import Decimal, ROUND_HALF_UP
from http.cookies import SimpleCookie
from pathlib import Path
ROOT = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parent; PORT = int(os.environ.get('PORT', 8780)); LOCK = threading.RLock(); ACTOR = threading.local()
class AppError(Exception):
    def __init__(s, m, code=400): super().__init__(m); s.code = code
def nohtml(*vals):
    if any(c in str(v or '') for v in vals for c in '<>'): raise AppError('لا يُسمح بالرمزين < >')
today = lambda: datetime.date.today().isoformat()
SC = {'kg': 1000, 'piece': 1}; M4 = 10000
LEVELS = {'light': 'فاتح', 'medium': 'وسط', 'dark': 'غامق'}; LV_KEY = {v: k for k, v in LEVELS.items()}
SELLABLE = ('roasted', 'blend', 'ground', 'packaged', 'other')
COST = {'avg_cost','value','unit_cost','cost','green_cost','direct_cost','total_cost','cost_per_kg','cost_per_unit','cogs','unit_price','stock_value','target_margin','suggested_price','green_avg','cost_total'}
def strip(x):
    if isinstance(x, list): return [strip(i) for i in x]
    if isinstance(x, dict): return {k: strip(v) for k, v in x.items() if k not in COST}
    return x
def hpw(pw, salt): return hashlib.pbkdf2_hmac('sha256', pw.encode(), bytes.fromhex(salt), 120000).hex()
def D(x):
    if x is None or x == '': return Decimal(0)
    try: v = Decimal(str(x))
    except Exception: raise AppError('قيمة رقمية غير صحيحة')
    if not v.is_finite(): raise AppError('قيمة رقمية غير صحيحة')
    return v
rint = lambda v: int(v.quantize(Decimal(1), ROUND_HALF_UP))
def q_in(x, unit='kg'):      # kg -> grams (pieces unchanged; a fraction of a piece is rejected, never rounded)
    v = D(x) * SC[unit]
    if unit == 'piece' and v != v.to_integral_value(): raise AppError('الكمية يجب أن تكون عددًا صحيحًا للأصناف بالقطعة')
    return rint(v)
m_in = lambda x: rint(D(x) * M4)                       # EGP -> 1/10000 EGP
m_out = lambda v: round((v or 0) / M4, 4)
rdiv = lambda a, b: (2 * a + b) // (2 * b)             # round-half-up integer division (non-negative)
def posq(x, unit, label):
    v = q_in(x, unit)
    if v <= 0: raise AppError(f'{label} يجب أن تكون أكبر من صفر')
    return v
def item_name(type, coffee, level='', origin='', variant=''):
    if type == 'roasted': return f"{coffee} - محمص {LEVELS[level]}"
    if type == 'ground': return f"{coffee} - محمص {LEVELS[level]} - مطحون" if level else f"{coffee} - مطحون"
    return coffee
def line_name(r):
    """Display name of a sale line. v28: coffee sold ground is the whole-bean item plus a flag (no ground item/stock exists), and reads exactly as the old ground item did."""
    if not r.get('ground') or r.get('type') == 'ground': return r['name']
    if r.get('type') == 'roasted' and r.get('roast_level') in LEVELS: return item_name('ground', r.get('coffee') or r['name'], r['roast_level'])
    return f"{r['name']} - مطحون"
def party_key(x): return ' '.join(str(x or '').split()).casefold()      # customers / suppliers are matched ignoring case and extra spaces
SCHEMA = """PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, name TEXT, role TEXT NOT NULL CHECK(role IN('admin','accountant','employee')), salt TEXT, pw TEXT);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, user TEXT, action TEXT, detail TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS suppliers(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, phone TEXT);
CREATE TABLE IF NOT EXISTS items(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL,
 type TEXT NOT NULL CHECK(type IN('green','roasted','blend','ground','packaged','packaging','other')), unit TEXT NOT NULL DEFAULT 'kg',
 qty INTEGER NOT NULL DEFAULT 0 CHECK(qty>=0), value INTEGER NOT NULL DEFAULT 0 CHECK(value>=0), avg_cost INTEGER NOT NULL DEFAULT 0,
 min_qty INTEGER NOT NULL DEFAULT 0, price_retail INTEGER NOT NULL DEFAULT 0, price_wholesale INTEGER NOT NULL DEFAULT 0,
 coffee TEXT NOT NULL DEFAULT '', roast_level TEXT NOT NULL DEFAULT '', origin TEXT NOT NULL DEFAULT '', variant TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS purchases(id INTEGER PRIMARY KEY, idem TEXT UNIQUE, supplier TEXT, supplier_id INTEGER REFERENCES suppliers(id), date TEXT NOT NULL, notes TEXT, paid INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS purchase_lines(id INTEGER PRIMARY KEY, purchase_id INTEGER NOT NULL REFERENCES purchases(id), item_id INTEGER NOT NULL REFERENCES items(id),
 qty INTEGER NOT NULL CHECK(qty>0), unit_price INTEGER NOT NULL CHECK(unit_price>=0), received_qty INTEGER NOT NULL DEFAULT 0 CHECK(received_qty<=qty));
CREATE TABLE IF NOT EXISTS stock_moves(id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES items(id), qty INTEGER NOT NULL, unit_cost INTEGER NOT NULL, value INTEGER NOT NULL,
 ref_type TEXT NOT NULL, ref_id INTEGER NOT NULL, date TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP, qty_before INTEGER, qty_after INTEGER, user TEXT, reason TEXT);
CREATE TABLE IF NOT EXISTS roasting_batches(id INTEGER PRIMARY KEY, idem TEXT UNIQUE, green_id INTEGER NOT NULL REFERENCES items(id), roasted_id INTEGER NOT NULL REFERENCES items(id),
 roast_level TEXT, date TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP, employee TEXT, notes TEXT, input_qty INTEGER NOT NULL, output_qty INTEGER NOT NULL, loss_qty INTEGER NOT NULL,
 loss_pct REAL NOT NULL, green_avg INTEGER NOT NULL DEFAULT 0, green_cost INTEGER NOT NULL, direct_cost INTEGER NOT NULL, total_cost INTEGER NOT NULL, cost_per_kg INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS recipes(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, blend_item_id INTEGER NOT NULL REFERENCES items(id), target_margin REAL, kind TEXT NOT NULL DEFAULT 'blend');
CREATE TABLE IF NOT EXISTS recipe_lines(id INTEGER PRIMARY KEY, recipe_id INTEGER NOT NULL REFERENCES recipes(id), item_id INTEGER NOT NULL REFERENCES items(id), grams REAL NOT NULL CHECK(grams>0));
CREATE TABLE IF NOT EXISTS productions(id INTEGER PRIMARY KEY, idem TEXT UNIQUE, kind TEXT NOT NULL, date TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP, ref_name TEXT,
 in_qty INTEGER, out_qty INTEGER, loss_qty INTEGER, total_cost INTEGER, cost_per_unit INTEGER, detail TEXT);
CREATE TABLE IF NOT EXISTS customers(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, phone TEXT, balance INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS cash_moves(id INTEGER PRIMARY KEY, amount INTEGER NOT NULL, ref_type TEXT NOT NULL, ref_id INTEGER, date TEXT NOT NULL, note TEXT);
CREATE TABLE IF NOT EXISTS sales(id INTEGER PRIMARY KEY, idem TEXT UNIQUE, customer_id INTEGER REFERENCES customers(id), kind TEXT NOT NULL, date TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
 subtotal INTEGER, discount INTEGER, total INTEGER, paid INTEGER, cogs INTEGER, status TEXT NOT NULL DEFAULT 'confirmed');
CREATE TABLE IF NOT EXISTS sale_lines(id INTEGER PRIMARY KEY, sale_id INTEGER NOT NULL REFERENCES sales(id), item_id INTEGER NOT NULL REFERENCES items(id), qty INTEGER NOT NULL, price INTEGER NOT NULL, cost_total INTEGER NOT NULL, ground INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS adjustments(id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES items(id), qty INTEGER NOT NULL, reason TEXT NOT NULL, user TEXT, date TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sale_returns(id INTEGER PRIMARY KEY, sale_id INTEGER NOT NULL REFERENCES sales(id), date TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP, amount INTEGER NOT NULL DEFAULT 0, cogs INTEGER NOT NULL DEFAULT 0, method TEXT NOT NULL, customer_id INTEGER, note TEXT);
CREATE TABLE IF NOT EXISTS sale_return_lines(id INTEGER PRIMARY KEY, return_id INTEGER NOT NULL REFERENCES sale_returns(id), sale_line_id INTEGER NOT NULL REFERENCES sale_lines(id), qty INTEGER NOT NULL, cost INTEGER NOT NULL, amount INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS expenses(id INTEGER PRIMARY KEY, date TEXT NOT NULL, category TEXT NOT NULL, amount INTEGER NOT NULL CHECK(amount>0), note TEXT);
CREATE TABLE IF NOT EXISTS license_state(k TEXT PRIMARY KEY, v TEXT NOT NULL);"""

class ERP:
    def __init__(s, file=':memory:'):
        s.db = sqlite3.connect(file, check_same_thread=False, isolation_level=None); s.db.row_factory = sqlite3.Row; s.db.executescript(SCHEMA)
        if 'kind' not in [r[1] for r in s.db.execute('PRAGMA table_info(recipes)')]: s.db.execute("ALTER TABLE recipes ADD COLUMN kind TEXT NOT NULL DEFAULT 'blend'")  # migration from v8: mixes
        s._migrate(); s.db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('schema_version','15')")
    def q(s, sql, *a):
        with LOCK: return [dict(r) for r in s.db.execute(sql, a).fetchall()]   # one shared connection: serialize reads so a concurrent ROLLBACK can't wipe a half-read result
    def one(s, sql, *a):
        with LOCK: r = s.db.execute(sql, a).fetchone(); return dict(r) if r else None
    def val(s, sql, *a):
        with LOCK: r = s.db.execute(sql, a).fetchone(); return (r[0] or 0) if r else 0
    def tx(s, fn):
        with LOCK:
            s.db.execute('BEGIN IMMEDIATE')
            try: r = fn(); s.db.execute('COMMIT'); return r
            except BaseException: s.db.execute('ROLLBACK'); raise
    def item(s, id):
        it = s.one('SELECT * FROM items WHERE id=?', id)
        if not it: raise AppError('الصنف غير موجود', 404)
        return it
    def _date(s, d):
        if not d: return today()
        try: dd = datetime.date.fromisoformat(str(d))
        except ValueError: raise AppError('تاريخ غير صحيح')
        if dd > datetime.date.today(): raise AppError('التاريخ لا يمكن أن يكون في المستقبل')
        return dd.isoformat()
    def move(s, iid, q, ref, ref_id, date, value=0, reason='', exact_value=None):
        """The only place stock changes. q: signed integer units. Outgoing stock leaves at its exact proportional value (weighted average); incoming brings `value`."""
        it = s.item(iid); sc = SC[it['unit']]
        if q < 0:
            out = -q
            if out > it['qty']: raise AppError(f"الرصيد غير كافٍ للصنف «{it['name']}» (المتاح {it['qty'] / sc:g})")
            if exact_value is not None and out != it['qty']: v = min(exact_value, it['value'])   # reversal at the original value (never more than the item holds)
            else: v = it['value'] if out == it['qty'] else rdiv(it['value'] * out, it['qty'])
            nq, nv = it['qty'] - out, it['value'] - v
        else: v = value; nq, nv = it['qty'] + q, it['value'] + value
        avg = rdiv(nv * sc, nq) if nq > 0 else it['avg_cost']
        s.db.execute('UPDATE items SET qty=?, value=?, avg_cost=? WHERE id=?', (nq, nv, avg, iid))
        s.db.execute('INSERT INTO stock_moves(item_id,qty,unit_cost,value,ref_type,ref_id,date,qty_before,qty_after,user,reason) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                     (iid, q, rdiv(v * sc, abs(q)) if q else 0, -v if q < 0 else v, ref, ref_id, date or today(), it['qty'], nq, getattr(ACTOR, 'name', ''), reason or None))
        return v
    def cash(s, amount, ref, ref_id, date=None, note=None):
        if amount: s.db.execute('INSERT INTO cash_moves(amount,ref_type,ref_id,date,note) VALUES(?,?,?,?,?)', (amount, ref, ref_id, date or today(), note))
    def audit(s, user, action, detail=''):
        with LOCK: s.db.execute('INSERT INTO audit(user,action,detail) VALUES(?,?,?)', (user, action, str(detail)[:300]))
    def opening_stock(s, iid, qty, unit_cost):
        """Opening balance / test helper: qty in kg (or pieces), unit_cost EGP per unit."""
        def run():
            it = s.item(iid); q = q_in(qty, it['unit']); s.move(iid, q, 'opening', 0, today(), value=rdiv(q * m_in(unit_cost), SC[it['unit']]))
        return s.tx(run)
    # ---- users
    def add_user(s, username='', password='', role='employee', name='', **_):
        nohtml(username, name)
        if not username.strip() or len(password) < 8: raise AppError('اسم المستخدم مطلوب وكلمة المرور 8 أحرف على الأقل')
        salt = secrets.token_hex(8)
        try: return s.db.execute('INSERT INTO users(username,name,role,salt,pw) VALUES(?,?,?,?,?)', (username.strip(), name, role, salt, hpw(password, salt))).lastrowid
        except sqlite3.IntegrityError: raise AppError('اسم المستخدم أو الدور غير صحيح')
    def login(s, username='', password='', **_):
        u = s.one('SELECT * FROM users WHERE username=? AND active=1', username)
        if not u or not secrets.compare_digest(u['pw'], hpw(password, u['salt'])): raise AppError('بيانات الدخول غير صحيحة', 401)
        return {'id': u['id'], 'username': u['username'], 'name': u['name'], 'role': u['role']}
    def users(s): return s.q('SELECT id,username,name,role,active FROM users')
    # ---- items
    def coffee_item(s, type, coffee, level='', origin='', variant='', name=None, unit=None):
        r = s.one('SELECT id FROM items WHERE type=? AND coffee=? AND roast_level=? AND origin=? AND variant=?', type, coffee, level, origin, variant)
        if r: return r['id']
        nm = name or item_name(type, coffee, level, origin, variant)
        try: return s.db.execute('INSERT INTO items(name,type,unit,coffee,roast_level,origin,variant) VALUES(?,?,?,?,?,?,?)', (nm, type, unit or ('piece' if type == 'packaged' else 'kg'), coffee, level, origin, variant)).lastrowid
        except sqlite3.IntegrityError: raise AppError(f'اسم الصنف «{nm}» مستخدم بالفعل')
    def add_item(s, name='', type='green', min_qty=0, price_retail=0, price_wholesale=0, unit=None, **_):
        nm = str(name).strip()
        if not nm: raise AppError('اسم الصنف مطلوب')
        nohtml(nm)
        if type == 'green': return s.coffee_item('green', nm, name=nm)
        u = ('piece' if unit == 'piece' else 'kg') if type == 'other' else ('piece' if type in ('packaging', 'packaged') else 'kg')
        try: return s.db.execute('INSERT INTO items(name,type,unit,min_qty,price_retail,price_wholesale) VALUES(?,?,?,?,?,?)', (nm, type, u, q_in(min_qty, u), m_in(price_retail), m_in(price_wholesale))).lastrowid
        except sqlite3.IntegrityError as e: raise AppError('الاسم مستخدم من قبل' if 'UNIQUE' in str(e) else 'نوع الصنف غير صحيح')
    def _ci(s, r):
        u = r['unit']; sc = SC[u]
        for k in ('qty', 'min_qty'): r[k] = r[k] / sc
        for k in ('avg_cost', 'value', 'price_retail', 'price_wholesale'): r[k] = m_out(r[k])
        return r
    def item_choices(s, ctx=None, **_):
        """Pick-lists. Archived items never appear. Ingredients and sales only offer items that have stock; purchases also offer active items that ran out (to re-stock), after the available ones."""
        rules = {'purchase': (('green', 'packaging', 'other', 'roasted'), False, None), 'blend': (('roasted', 'blend'), True, 'kg'), 'mix': (('roasted', 'ground', 'blend', 'other'), True, 'kg'), 'sale': (SELLABLE, True, None)}
        if ctx not in rules: raise AppError('قائمة غير معروفة')
        types, need_stock, unit = rules[ctx]
        rows = [i for i in s.items() if i['active'] and i['type'] in types and (not unit or i['unit'] == unit) and (not need_stock or i['qty'] > 0)]
        return sorted(rows, key=lambda i: i['qty'] <= 0) if ctx == 'purchase' else rows
    def items(s): return [s._ci(r) for r in s.q("""SELECT i.*, (SELECT MAX(m.date) FROM stock_moves m WHERE m.item_id=i.id AND m.qty>0 AND m.ref_type!='ground_merge') AS last_in FROM items i WHERE NOT (i.type='ground' AND i.qty<=0) ORDER BY i.type, i.name""")]   # v28: ground coffee is not tracked; old (empty) ground items stay in the database for history but are not listed
    def moves(s, item_id=None, kind=None, date_from=None, date_to=None, limit=300, **_):
        for dv in (date_from, date_to):
            if dv and not re.fullmatch(r'\d{4}-\d{2}-\d{2}', str(dv)): raise AppError('تاريخ غير صحيح')
        w, a = [], []
        if item_id: w.append('m.item_id=?'); a.append(int(item_id))
        if kind == 'in': w.append('m.qty>0')
        elif kind: w.append('m.ref_type=?'); a.append(kind)
        if date_from: w.append('m.date>=?'); a.append(date_from)
        if date_to: w.append('m.date<=?'); a.append(date_to)
        rows = s.q('SELECT m.*, i.name, i.unit FROM stock_moves m JOIN items i ON i.id=m.item_id' + (' WHERE ' + ' AND '.join(w) if w else '') + ' ORDER BY m.id DESC LIMIT ?', *a, min(int(limit or 300), 1000))
        for r in rows:
            sc = SC[r['unit']]; r['qty'] /= sc
            for k in ('qty_before', 'qty_after'): r[k] = None if r[k] is None else r[k] / sc
            r['unit_cost'] = m_out(r['unit_cost']); r['value'] = m_out(r['value'])
        return rows
    def set_item_settings(s, item_id=None, min_qty=0, price_retail=0, price_wholesale=0, **_):
        it = s.item(item_id); vals = (q_in(min_qty, it['unit']), m_in(price_retail), m_in(price_wholesale))
        if any(x < 0 for x in vals): raise AppError('قيمة غير صحيحة')
        s.db.execute('UPDATE items SET min_qty=?,price_retail=?,price_wholesale=? WHERE id=?', (*vals, item_id)); return {'ok': True}
    def adjust(s, item_id=None, qty=None, reason='', user='', **_):
        if not str(reason).strip(): raise AppError('سبب التسوية مطلوب')
        def run():
            it = s.item(item_id); q = q_in(qty, it['unit'])
            if q == 0: raise AppError('أدخل كمية التسوية')
            aid = s.db.execute('INSERT INTO adjustments(item_id,qty,reason,user,date) VALUES(?,?,?,?,?)', (item_id, q, reason.strip(), user, today())).lastrowid
            s.move(item_id, q, 'adjust', aid, today(), value=rdiv(q * it['avg_cost'], SC[it['unit']]) if q > 0 else 0, reason=reason.strip()); return {'ok': True, 'id': aid}
        return s.tx(run)
    def adjustments(s):
        rows = s.q('SELECT a.*, i.name, i.unit FROM adjustments a JOIN items i ON i.id=a.item_id ORDER BY a.id DESC LIMIT 100')
        for r in rows: r['qty'] /= SC[r['unit']]
        return rows
    # ---- suppliers / purchases
    def _party(s, table, name, skip_id=None):
        """An existing customer / supplier with the same name (ignoring case and extra spaces), so a name is never saved twice."""
        k = party_key(name)
        return next((r for r in s.q(f'SELECT * FROM {table}') if party_key(r['name']) == k and r['id'] != skip_id), None)
    def _supplier(s, supplier_id, supplier_new, text):
        """v28: a purchase is always linked to a real supplier record: the chosen one, the existing one with the same name, or a new one created on the spot."""
        if supplier_id:
            r = s.one('SELECT * FROM suppliers WHERE id=?', supplier_id)
            if not r: raise AppError('المورد غير موجود', 404)
            return r['id'], r['name']
        nm = ' '.join(str(supplier_new or text or '').split()); nohtml(nm)
        if not nm: return None, ''
        r = s._party('suppliers', nm)
        if r:
            if not r.get('active', 1): s.db.execute('UPDATE suppliers SET active=1 WHERE id=?', (r['id'],))      # buying from an archived supplier brings it back
            return r['id'], r['name']
        return s.db.execute('INSERT INTO suppliers(name) VALUES(?)', (nm,)).lastrowid, nm
    def _line_item(s, l):
        if l.get('item_id'): return int(l['item_id'])
        nt = l.get('new_type') or 'green'; nm = str(l.get('new_name') or '').strip(); nohtml(nm)
        if not nm: raise AppError('اسم الصنف الجديد مطلوب')
        if nt == 'green': return s.coffee_item('green', nm, name=nm)
        if nt == 'roasted':
            lv = l.get('new_level') or 'medium'
            if lv not in LEVELS: raise AppError('اختر درجة التحميص')
            return s.coffee_item('roasted', nm, lv, 'internal')
        if nt not in ('packaging', 'other'): raise AppError('نوع الصنف الجديد غير صحيح')
        ex = s.one('SELECT id FROM items WHERE name=?', nm)
        return ex['id'] if ex else s.add_item(name=nm, type=nt, unit=l.get('new_unit'))
    def create_purchase(s, supplier='', supplier_id=None, supplier_new=None, lines=None, date=None, notes=None, paid=0, receive_now=False, idem=None, **_):
        """Green coffee, ready-roasted coffee (kept apart from home-roasted), packaging, other. Stock + weighted average updated only when received."""
        if not lines: raise AppError('أضف بندًا واحدًا على الأقل')
        d = s._date(date); nohtml(notes); pd = m_in(paid)
        if pd < 0: raise AppError('المبلغ المدفوع غير صحيح')
        def run():
            if idem:
                ex = s.one('SELECT id FROM purchases WHERE idem=?', idem)
                if ex: return ex['id']
            sid, sname = s._supplier(supplier_id, supplier_new, supplier)
            pid = s.db.execute('INSERT INTO purchases(idem,supplier,supplier_id,date,notes,paid) VALUES(?,?,?,?,?,?)', (idem, sname, sid, d, notes, pd)).lastrowid; tot = 0
            for l in lines:
                it = s.item(s._line_item(l)); s._usable(it)
                if not (it['type'] in ('green', 'packaging', 'other') or it['type'] == 'roasted'): raise AppError('يُشترى فقط: البن الأخضر، البن المحمص الجاهز، مواد التعبئة، المواد الأخرى')
                q = posq(l.get('qty'), it['unit'], 'الكمية'); price = m_in(l.get('unit_price'))
                if price < 0: raise AppError('سعر غير صحيح')
                val = rdiv(q * price, SC[it['unit']]); tot += val
                lid = s.db.execute('INSERT INTO purchase_lines(purchase_id,item_id,qty,unit_price) VALUES(?,?,?,?)', (pid, it['id'], q, price)).lastrowid
                if receive_now:
                    s.db.execute('UPDATE purchase_lines SET received_qty=? WHERE id=?', (q, lid)); s.move(it['id'], q, 'purchase', pid, d, value=val)
            if pd > tot + 50: raise AppError('المدفوع أكبر من إجمالي الفاتورة')
            s.cash(-pd, 'purchase', pid, d); return pid
        return s.tx(run)
    def _lines_total(s, pid): return sum(rdiv(l['qty'] * l['unit_price'], SC[l['unit']]) for l in s.q('SELECT l.qty,l.unit_price,i.unit FROM purchase_lines l JOIN items i ON i.id=l.item_id WHERE l.purchase_id=?', pid))
    def purchases(s):
        rows = s.q("""SELECT p.id, p.supplier, p.supplier_id, p.date, p.notes, p.paid, p.status, l.id AS line_id, l.item_id, i.name AS item, i.unit, l.qty, l.unit_price, l.received_qty
          FROM purchases p JOIN purchase_lines l ON l.purchase_id=p.id JOIN items i ON i.id=l.item_id ORDER BY p.id DESC, l.id""")
        for r in rows:
            sc = SC[r['unit']]; r['qty'] /= sc; r['received_qty'] /= sc; r['unit_price'] = m_out(r['unit_price']); r['paid'] = m_out(r['paid'])
        return rows
    def purchases_due(s):
        out = []
        for p in s.q("SELECT * FROM purchases WHERE status='active' ORDER BY id"):
            t = s._lines_total(p['id'])
            if t - p['paid'] > 40: out.append({'id': p['id'], 'supplier': p['supplier'], 'date': p['date'], 'total': m_out(t), 'paid': m_out(p['paid']), 'due': m_out(t - p['paid'])})
        return out
    def pay_purchase(s, purchase_id=None, amount=None, **_):
        def run():
            p = s.one('SELECT * FROM purchases WHERE id=?', purchase_id)
            if not p or p['status'] != 'active': raise AppError('الفاتورة غير موجودة أو ملغاة', 404)
            a = m_in(amount)
            if a <= 0: raise AppError('مبلغ السداد يجب أن يكون أكبر من صفر')
            due = s._lines_total(purchase_id) - p['paid']
            if a > due + 40: raise AppError(f'المبلغ أكبر من المتبقي على الفاتورة ({m_out(due)})')
            s.db.execute('UPDATE purchases SET paid=? WHERE id=?', (p['paid'] + a, purchase_id)); s.cash(-a, 'purchase_pay', purchase_id)
            return {'ok': True, 'due': m_out(due - a)}
        return s.tx(run)
    def receive(s, line_id, qty):
        def run():
            l = s.one('SELECT l.*, i.unit FROM purchase_lines l JOIN items i ON i.id=l.item_id WHERE l.id=?', line_id)
            if not l: raise AppError('بند الشراء غير موجود', 404)
            q = posq(qty, l['unit'], 'الكمية المستلمة'); p = s.one('SELECT date, status FROM purchases WHERE id=?', l['purchase_id'])
            if p['status'] != 'active': raise AppError('الفاتورة ملغاة')
            if l['received_qty'] + q > l['qty']: raise AppError(f"المتبقي للاستلام {(l['qty'] - l['received_qty']) / SC[l['unit']]:g} فقط")
            s.db.execute('UPDATE purchase_lines SET received_qty=? WHERE id=?', (l['received_qty'] + q, line_id))
            s.move(l['item_id'], q, 'purchase', l['purchase_id'], p['date'], value=rdiv(q * l['unit_price'], SC[l['unit']])); return {'ok': True}
        return s.tx(run)
    # ---- production
    def _pr(s, r):
        if r is None: return r
        for k in ('in_qty', 'out_qty', 'loss_qty', 'input_qty', 'output_qty'):
            if k in r and r[k] is not None and not (k == 'out_qty' and r.get('kind') == 'pack'): r[k] = r[k] / 1000   # packaging output is a count of pieces
        for k in ('total_cost', 'cost_per_unit', 'green_cost', 'direct_cost', 'cost_per_kg', 'green_avg'):
            if k in r and r[k] is not None: r[k] = m_out(r[k])
        return r
    def roast(s, green_id=None, input_qty=None, output_qty=None, direct_cost=0, direct_rate=None, roast_level=None, date=None, employee=None, notes=None, idem=None, **_):
        def run():
            if idem:
                ex = s.one('SELECT * FROM roasting_batches WHERE idem=?', idem)
                if ex: ex = s._pr(ex); ex['duplicate'] = True; return ex
            g = s.item(green_id); s._usable(g)
            if g['type'] != 'green': raise AppError('اختر صنف بن أخضر')
            if roast_level not in LEVELS: raise AppError('اختر درجة التحميص (فاتح / وسط / غامق)')
            inp = posq(input_qty, 'kg', 'الكمية المستخدمة'); out = posq(output_qty, 'kg', 'وزن البن المحمص')
            if direct_rate not in (None, ''):      # roasting expense per kg of GREEN coffee used -> multiplied by the total quantity used
                rate = m_in(direct_rate)
                if rate < 0: raise AppError('مصروفات التحميص غير صحيحة')
                dc = rdiv(inp * rate, 1000)
            else: dc = m_in(direct_cost)
            if dc < 0: raise AppError('تكلفة التحميص غير صحيحة')
            if out > inp: raise AppError('وزن المحمص لا يمكن أن يزيد عن الأخضر')
            d = s._date(date); rid = s.coffee_item('roasted', g['coffee'] or g['name'], roast_level, 'internal')
            bid = s.db.execute("""INSERT INTO roasting_batches(idem,green_id,roasted_id,roast_level,date,employee,notes,input_qty,output_qty,loss_qty,loss_pct,green_avg,green_cost,direct_cost,total_cost,cost_per_kg)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,0,?,0,0)""", (idem, green_id, rid, roast_level, d, employee, notes, inp, out, inp - out, round((inp - out) * 100 / inp, 2), g['avg_cost'], dc)).lastrowid
            gc = s.move(green_id, -inp, 'roasting', bid, d); total = gc + dc
            s.move(rid, out, 'roasting', bid, d, value=total)
            s.db.execute('UPDATE roasting_batches SET green_cost=?, total_cost=?, cost_per_kg=? WHERE id=?', (gc, total, rdiv(total * 1000, out), bid))
            return s._pr(s.one('SELECT * FROM roasting_batches WHERE id=?', bid))
        return s.tx(run)
    def batches(s): return [s._pr(r) for r in s.q('SELECT b.*, g.name AS green FROM roasting_batches b JOIN items g ON g.id=b.green_id ORDER BY b.id DESC LIMIT 100')]
    def _dup(s, idem):
        if idem:
            ex = s.one('SELECT * FROM productions WHERE idem=?', idem)
            if ex: ex = s._pr(ex); ex['duplicate'] = True; return ex
    def _make(s, kind, inputs, out_id, out_qty, extra, name, idem, detail=''):
        """Atomic transformation (caller holds the transaction): inputs leave at exact value, output receives their total + extra cost."""
        d = today(); pid = s.db.execute('INSERT INTO productions(idem,kind,date,ref_name,detail) VALUES(?,?,?,?,?)', (idem, kind, d, name, detail)).lastrowid
        total, inq = extra, 0
        for iid, q in inputs: total += s.move(iid, -q, kind, pid, d); inq += q
        out = s.item(out_id); s.move(out_id, out_qty, kind, pid, d, value=total)
        sc = SC[out['unit']]; loss = max(0, inq - out_qty) if out['unit'] == 'kg' else 0
        s.db.execute('UPDATE productions SET in_qty=?,out_qty=?,loss_qty=?,total_cost=?,cost_per_unit=? WHERE id=?', (inq, out_qty, loss, total, rdiv(total * sc, out_qty), pid))
        return s._pr(s.one('SELECT * FROM productions WHERE id=?', pid))
    def pack(s, item_id=None, size_g=None, count=None, material_id=None, idem=None, **_):
        """Packaging: coffee cost only. Bags/labels are tracked by quantity; their consumed value is booked as a separate operating expense, never added to product cost."""
        def run():
            ex = s._dup(idem)
            if ex: return ex
            src = s.item(item_id); s._usable(src)
            if src['type'] not in ('roasted', 'blend', 'ground'): raise AppError('اختر بنًا محمصًا أو توليفة أو مطحونًا للتعبئة')
            sz, c = D(size_g), D(count)
            if sz != sz.to_integral_value() or c != c.to_integral_value(): raise AppError('حجم العبوة وعددها يجب أن يكونا عددين صحيحين')
            sz = rint(sz); c = rint(c)
            if sz <= 0 or c <= 0: raise AppError('حجم العبوة وعددها يجب أن يكونا أكبر من صفر')
            mat = s.item(material_id) if material_id else None
            if mat: s._usable(mat)
            if mat and mat['type'] != 'packaging': raise AppError('اختر مادة تعبئة')
            out = s.coffee_item('packaged', src['coffee'] or src['name'], src['roast_level'], src['origin'], f"src{src['id']}:{sz}", name=f"{src['name']} - {sz}جم")
            r = s._make('pack', [(item_id, sz * c)], out, c, 0, src['name'], idem)
            if mat:
                v = s.move(mat['id'], -c, 'pack', r['id'], today())
                if v > 0: s.db.execute('INSERT INTO expenses(date,category,amount,note) VALUES(?,?,?,?)', (today(), 'مواد تعبئة مستهلكة', v, f"تعبئة #{r['id']} — {mat['name']}"))
            return r
        return s.tx(run)
    def productions(s): return [s._pr(r) for r in s.q('SELECT * FROM productions ORDER BY id DESC LIMIT 100')]
    # ---- blends (kept from earlier versions)
    def _margin_prices(s, margin_pct, pr, pw):
        m = None
        if margin_pct not in (None, ''):
            m = float(margin_pct) / 100
            if not 0 <= m < 1: raise AppError('هامش الربح يجب أن يكون بين 0 و 99.99%')
        prices = {k: m_in(v) for k, v in (('price_retail', pr), ('price_wholesale', pw)) if v not in (None, '')}
        if any(v < 0 for v in prices.values()): raise AppError('السعر غير صحيح')
        return m, prices
    def _save_recipe(s, name, lines, recipe_id, m, prices, kind='blend'):
        """kind 'blend': roasted coffee or a blend already in stock. kind 'mix' (خلطة): coffee + other materials such as creamer or milk powder (kg items)."""
        if kind not in ('blend', 'mix'): raise AppError('نوع الوصفة غير صحيح')
        seen = set()
        for l in lines:
            it = s.item(l.get('item_id')); s._usable(it)
            if kind == 'blend' and it['type'] not in ('roasted', 'blend'): raise AppError('التوليفة تستخدم البن المحمص أو توليفة موجودة بالمخزون فقط')
            if kind == 'mix' and not (it['unit'] == 'kg' and it['type'] in ('roasted', 'ground', 'blend', 'other')): raise AppError('الخلطة تستخدم البن المحمص أو المطحون أو التوليفات أو المواد الأخرى (بالكجم) فقط')
            if it['id'] in seen: raise AppError(f"المكوّن «{it['name']}» مكرر — اجمع كمياته في سطر واحد")
            seen.add(it['id'])
            if not D(l.get('grams')) > 0: raise AppError(f"كمية «{it['name']}» بالجرام يجب أن تكون أكبر من صفر")
        nm = name.strip(); nohtml(nm)
        if not recipe_id:
            ex = s.one('SELECT id FROM recipes WHERE name=?', nm); recipe_id = ex['id'] if ex else None
        try:
            if recipe_id:
                rc = s.one('SELECT * FROM recipes WHERE id=?', recipe_id)
                if not rc: raise AppError('التوليفة غير موجودة', 404)
                if rc['kind'] != kind: raise AppError('هذا الاسم مستخدم لوصفة من نوع آخر (توليفة / خلطة)')
                rid, bid = recipe_id, rc['blend_item_id']
                if bid in seen: raise AppError('لا يمكن استخدام التوليفة كمكوّن لنفسها')
                s.db.execute('UPDATE recipes SET name=? WHERE id=?', (nm, rid)); s.db.execute('UPDATE items SET name=? WHERE id=?', (nm, bid)); s.db.execute('DELETE FROM recipe_lines WHERE recipe_id=?', (rid,))
            else:
                bid = s.add_item(name=nm, type='blend'); rid = s.db.execute('INSERT INTO recipes(name,blend_item_id,kind) VALUES(?,?,?)', (nm, bid, kind)).lastrowid
                if kind == 'mix': s.db.execute("UPDATE items SET origin='mix' WHERE id=?", (bid,))
        except sqlite3.IntegrityError: raise AppError('اسم التوليفة مستخدم')
        for l in lines: s.db.execute('INSERT INTO recipe_lines(recipe_id,item_id,grams) VALUES(?,?,?)', (rid, l['item_id'], float(D(l['grams']))))
        if m is not None: s.db.execute('UPDATE recipes SET target_margin=? WHERE id=?', (m, rid))
        for k, v in prices.items(): s.db.execute(f'UPDATE items SET {k}=? WHERE id=?', (v, bid))
        return rid, bid
    def create_recipe(s, name='', lines=None, recipe_id=None, margin_pct=None, price_retail=None, price_wholesale=None, kind='blend', **_):
        if not str(name).strip() or not lines: raise AppError('اسم التوليفة ومكوّن واحد على الأقل مطلوبان')
        m, prices = s._margin_prices(margin_pct, price_retail, price_wholesale)
        return s.tx(lambda: s._save_recipe(name, lines, recipe_id, m, prices, kind)[0])
    def recipes(s):
        out = []
        for r in s.q('SELECT * FROM recipes ORDER BY id DESC'):
            ls = s.q('SELECT l.item_id, l.grams, i.name, i.type, i.avg_cost FROM recipe_lines l JOIN items i ON i.id=l.item_id WHERE recipe_id=?', r['id']); tg = sum(l['grams'] for l in ls); tc = 0
            for l in ls:
                c = l['grams'] / 1000 * l['avg_cost'] / M4; tc += c; l['cost'] = round(c, 2); l['no_cost'] = l['avg_cost'] <= 0; l['avg_cost'] = m_out(l['avg_cost'])
            cpk = tc / (tg / 1000); m = r['target_margin']; bi = s.item(r['blend_item_id'])
            r.update(lines=ls, total_g=tg, total_cost=round(tc, 2), cost_per_kg=round(cpk, 2), suggested_price=round(cpk / (1 - m), 2) if m is not None else None,
                     price_retail=m_out(bi['price_retail']), price_wholesale=m_out(bi['price_wholesale']), warnings=[f"«{l['name']}» ليس له تكلفة متاحة" for l in ls if l['no_cost']]); out.append(r)
        return out
    def produce_blend(s, recipe_id=None, qty=None, actual=None, extra=0, idem=None, **_):
        def run():
            ex = s._dup(idem)
            if ex: return ex
            rc = s.one('SELECT * FROM recipes WHERE id=?', recipe_id)
            if not rc: raise AppError('التوليفة غير موجودة', 404)
            planned = D(posq(qty, 'kg', 'كمية الإنتاج')); ls = s.q('SELECT * FROM recipe_lines WHERE recipe_id=?', recipe_id); tg = sum(D(l['grams']) for l in ls)
            ins = [(l['item_id'], rint(planned * D(l['grams']) / tg)) for l in ls]; snap = '، '.join(f"{s.item(i)['name']} {q}جم" for i, q in ins)
            return s._make(rc['kind'], ins, rc['blend_item_id'], posq(actual, 'kg', 'الناتج') if actual not in (None, '') else sum(q for _, q in ins), m_in(extra), rc['name'], idem, snap)
        return s.tx(run)
    def produce_custom_blend(s, name='', lines=None, extra=0, actual=None, margin_pct=None, price_retail=None, price_wholesale=None, idem=None, kind='blend', **_):
        if not str(name).strip() or not lines: raise AppError('اسم التوليفة ومكوّن واحد على الأقل مطلوبان')
        m, prices = s._margin_prices(margin_pct, price_retail, price_wholesale)
        def run():
            ex = s._dup(idem)
            if ex: return ex
            rid, bid = s._save_recipe(name, lines, None, m, prices, kind)
            ins = [(int(l['item_id']), rint(D(l['grams']))) for l in lines]
            if any(q <= 0 for _, q in ins): raise AppError('الوزن لا يقل عن جرام واحد')
            snap = '، '.join(f"{s.item(i)['name']} {q}جم" for i, q in ins)
            return s._make(kind, ins, bid, posq(actual, 'kg', 'الناتج') if actual not in (None, '') else sum(q for _, q in ins), m_in(extra), name.strip(), idem, snap)
        return s.tx(run)
    # ---- customers / sales
    def add_customer(s, name='', phone='', **_):
        nm = ' '.join(str(name or '').split())
        if not nm: raise AppError('اسم العميل مطلوب')
        nohtml(nm, phone)
        if s._party('customers', nm): raise AppError('العميل موجود بالفعل')
        try: return s.db.execute('INSERT INTO customers(name,phone) VALUES(?,?)', (nm, str(phone or '').strip())).lastrowid
        except sqlite3.IntegrityError: raise AppError('العميل موجود بالفعل')
    def customers(s): return [dict(r, balance=m_out(r['balance'])) for r in s.q('SELECT * FROM customers ORDER BY name')]
    def customer_payment(s, customer_id=None, amount=None, **_):
        def run():
            a = m_in(amount); c = s.one('SELECT * FROM customers WHERE id=?', customer_id)
            if a <= 0: raise AppError('المبلغ يجب أن يكون أكبر من صفر')
            if not c: raise AppError('العميل غير موجود', 404)
            if a > c['balance']: raise AppError('المبلغ أكبر من رصيد العميل المستحق')
            s.db.execute('UPDATE customers SET balance=? WHERE id=?', (c['balance'] - a, customer_id)); s.cash(a, 'receipt', customer_id); return {'ok': True}
        return s.tx(run)
    def _sr(s, r):
        if r:
            for k in ('subtotal', 'discount', 'total', 'paid', 'cogs'): r[k] = m_out(r[k])
        return r
    def sell(s, customer_id=None, kind='retail', lines=None, discount=0, paid=None, idem=None, **_):
        def run():
            if idem:
                ex = s.one('SELECT * FROM sales WHERE idem=?', idem)
                if ex: ex = s._sr(ex); ex['duplicate'] = True; return ex
            if not lines: raise AppError('أضف صنفًا واحدًا على الأقل')
            if kind not in ('retail', 'wholesale'): raise AppError('نوع البيع غير صحيح')
            sub = cogs = 0; d = today()
            sid = s.db.execute('INSERT INTO sales(idem,customer_id,kind,date) VALUES(?,?,?,?)', (idem, customer_id or None, kind, d)).lastrowid
            for l in lines:
                it = s.item(l.get('item_id')); s._usable(it); gr = l.get('ground') in (True, 1, '1', 'true')
                if gr:      # v28: sold ground = the SAME whole-bean item, deducted once at its own cost (grinding is instant: no ground item, no stock movement for it)
                    if it['type'] not in ('roasted', 'blend'): raise AppError('الطحن للبن المحمص أو التوليفات فقط')
                    if it['origin'] == 'mix': raise AppError('الخلطة لا تُطحن')
                if it['type'] not in SELLABLE: raise AppError('هذا الصنف غير قابل للبيع')
                q = posq(l.get('qty'), it['unit'], 'الكمية'); price = m_in(l.get('price'))
                if price < 0: raise AppError('السعر غير صحيح')
                lt = rdiv(q * price, SC[it['unit']] * 100) * 100      # line total rounded to the piaster
                c = s.move(it['id'], -q, 'sale', sid, d); cogs += c; sub += lt
                s.db.execute('INSERT INTO sale_lines(sale_id,item_id,qty,price,cost_total,ground) VALUES(?,?,?,?,?,?)', (sid, it['id'], q, price, c, 1 if gr else 0))
            disc = m_in(discount)
            if disc < 0 or disc > sub: raise AppError('الخصم غير صحيح')
            total = sub - disc; pd = total if paid in (None, '') else m_in(paid)
            if pd < 0 or pd > total: raise AppError('المبلغ المدفوع غير صحيح')
            if pd < total:
                if not customer_id: raise AppError('البيع الآجل أو الجزئي يتطلب اختيار عميل')
                if not s.one('SELECT 1 FROM customers WHERE id=?', customer_id): raise AppError('العميل غير موجود', 404)
                s.db.execute('UPDATE customers SET balance=balance+? WHERE id=?', (total - pd, customer_id))
            s.db.execute('UPDATE sales SET subtotal=?,discount=?,total=?,paid=?,cogs=? WHERE id=?', (sub, disc, total, pd, cogs, sid)); s.cash(pd, 'sale', sid, d)
            return s._sr(s.one('SELECT * FROM sales WHERE id=?', sid))
        return s.tx(run)
    def cancel_sale(s, sale_id=None, **_):
        def run():  # controlled reversal at the exact original cost
            sa = s.one('SELECT * FROM sales WHERE id=?', sale_id)
            if not sa: raise AppError('الفاتورة غير موجودة', 404)
            if sa['status'] != 'confirmed': raise AppError('الفاتورة ملغاة بالفعل')
            if s.val('SELECT COUNT(*) FROM sale_returns WHERE sale_id=?', sale_id): raise AppError('على الفاتورة مرتجعات — لا يمكن إلغاؤها بالكامل')
            for l in s.q('SELECT * FROM sale_lines WHERE sale_id=?', sale_id): s.move(s._stock_target(l['item_id']), l['qty'], 'sale_cancel', sale_id, today(), value=l['cost_total'])
            s.cash(-sa['paid'], 'sale_cancel', sale_id)
            if sa['customer_id']: s.db.execute('UPDATE customers SET balance=balance-? WHERE id=?', (sa['total'] - sa['paid'], sa['customer_id']))
            s.db.execute("UPDATE sales SET status='cancelled' WHERE id=?", (sale_id,)); return {'ok': True}
        return s.tx(run)
    def sales(s): return [s._sr(r) for r in s.q("SELECT s.*, c.name AS customer FROM sales s LEFT JOIN customers c ON c.id=s.customer_id ORDER BY s.id DESC LIMIT 100")]
    # ---- expenses / dashboard
    def add_expense(s, category='', amount=None, date=None, note='', **_):
        if not str(category).strip(): raise AppError('بند المصروف مطلوب')
        nohtml(category, note); a = m_in(amount)
        if a <= 0: raise AppError('المبلغ يجب أن يكون أكبر من صفر')
        d = s._date(date)
        def run():
            eid = s.db.execute('INSERT INTO expenses(date,category,amount,note) VALUES(?,?,?,?)', (d, category.strip(), a, note)).lastrowid; s.cash(-a, 'expense', eid, d); return eid
        return s.tx(run)
    def expenses(s): return [dict(r, amount=m_out(r['amount'])) for r in s.q('SELECT * FROM expenses ORDER BY id DESC LIMIT 100')]
    def dashboard(s, role):
        d = today(); m = d[:7]
        out = {'stock': [{'type': r['type'], 'unit': r['unit'], 'qty': r['qty'] / SC[r['unit']], 'value': m_out(r['value'])} for r in s.q('SELECT type, unit, SUM(qty) qty, SUM(value) value FROM items GROUP BY type, unit')],
               'low': [{'name': r['name'], 'qty': r['qty'] / SC[r['unit']], 'min_qty': r['min_qty'] / SC[r['unit']]} for r in s.q('SELECT name, unit, qty, min_qty FROM items WHERE min_qty>0 AND qty<=min_qty')],
               'recent_prod': [dict(r, out_qty=r['out_qty'] if r['kind'] == 'pack' else r['out_qty'] / 1000, loss_qty=r['loss_qty'] / 1000) for r in s.q('SELECT kind,date,ref_name,out_qty,loss_qty FROM productions ORDER BY id DESC LIMIT 5')],
               'sales_today': m_out(s.val("SELECT SUM(total) FROM sales WHERE status='confirmed' AND date=?", d))}
        if role in ('admin', 'accountant'):
            ra, rc = s._ret(m + '-01', m + '-31'); ms = s.val("SELECT SUM(total) FROM sales WHERE status='confirmed' AND substr(date,1,7)=?", m) - ra; cg = s.val("SELECT SUM(cogs) FROM sales WHERE status='confirmed' AND substr(date,1,7)=?", m) - rc
            ox = s.val("SELECT SUM(amount) FROM expenses WHERE status='active' AND substr(date,1,7)=?", m); lines = s.q("SELECT l.qty,l.unit_price,i.unit,p.date FROM purchase_lines l JOIN purchases p ON p.id=l.purchase_id JOIN items i ON i.id=l.item_id WHERE p.status='active'")
            allp = sum(rdiv(l['qty'] * l['unit_price'], SC[l['unit']]) for l in lines)
            out['fin'] = {'sales_month': m_out(ms), 'cogs': m_out(cg), 'gross': m_out(ms - cg), 'expenses': m_out(ox), 'net': m_out(ms - cg - ox), 'cash': m_out(s.val('SELECT SUM(amount) FROM cash_moves')),
                          'receivables': m_out(s.val('SELECT SUM(balance) FROM customers')), 'payables': m_out(allp - s.val("SELECT SUM(paid) FROM purchases WHERE status='active'")),
                          'purchases_month': m_out(sum(rdiv(l['qty'] * l['unit_price'], SC[l['unit']]) for l in lines if l['date'][:7] == m)), 'inventory_value': m_out(s.val('SELECT SUM(value) FROM items'))}
        return out
    def sales_dashboard(s, role):
        """Sales dashboard: today/month with % change vs the comparable previous period, 30-day trend, and % shares (by product, retail/wholesale, collected/credit)."""
        td = datetime.date.today(); d = td.isoformat(); yd = (td - datetime.timedelta(days=1)).isoformat(); m0 = td.replace(day=1); pl = m0 - datetime.timedelta(days=1); p0 = pl.replace(day=1); pe = p0.replace(day=min(td.day, pl.day))
        def tot(a, b):
            r = s.one("SELECT COUNT(*) n, COALESCE(SUM(total),0) t, COALESCE(SUM(cogs),0) c, COALESCE(SUM(paid),0) p FROM sales WHERE status='confirmed' AND date BETWEEN ? AND ?", a, b); ra, rc = s._ret(a, b); r['t'] -= ra; r['c'] -= rc; return r
        pct = lambda cur, prev: round((cur - prev) * 100 / prev, 1) if prev > 0 else None
        share = lambda rows: [dict(r, pct=round(r['raw'] * 100 / sum(x['raw'] for x in rows), 1)) for r in rows] if sum(x['raw'] for x in rows) > 0 else []
        T, Y, M, P = tot(d, d), tot(yd, yd), tot(m0.isoformat(), d), tot(p0.isoformat(), pe.isoformat())
        out = {'today': {'sales': m_out(T['t']), 'invoices': T['n'], 'prev': m_out(Y['t']), 'pct': pct(T['t'], Y['t'])},
               'month': {'sales': m_out(M['t']), 'invoices': M['n'], 'avg_invoice': m_out(rdiv(M['t'], M['n'])) if M['n'] else 0, 'prev': m_out(P['t']), 'pct': pct(M['t'], P['t'])}}
        if role in ('admin', 'accountant'): out['month'].update(cogs=m_out(M['c']), gross=m_out(M['t'] - M['c']), margin_pct=round((M['t'] - M['c']) * 100 / M['t'], 1) if M['t'] > 0 else 0)
        by = {r['date']: r['t'] for r in s.q("SELECT date, SUM(total) t FROM sales WHERE status='confirmed' AND date BETWEEN ? AND ? GROUP BY date", (td - datetime.timedelta(days=29)).isoformat(), d)}
        for r in s.q('SELECT date, SUM(amount) a FROM sale_returns WHERE date BETWEEN ? AND ? GROUP BY date', (td - datetime.timedelta(days=29)).isoformat(), d): by[r['date']] = by.get(r['date'], 0) - r['a']
        out['days'] = [{'date': (td - datetime.timedelta(days=k)).isoformat(), 'sales': m_out(by.get((td - datetime.timedelta(days=k)).isoformat(), 0))} for k in range(29, -1, -1)]
        out['kinds'] = [{'key': r['kind'], 'label': 'تجزئة' if r['kind'] == 'retail' else 'جملة', 'raw': r['t'], 'sales': m_out(r['t'])} for r in s.q("SELECT kind, SUM(total) t FROM sales WHERE status='confirmed' AND date BETWEEN ? AND ? GROUP BY kind ORDER BY t DESC", m0.isoformat(), d)]
        out['kinds'] = [{k: v for k, v in r.items() if k != 'raw'} for r in share(out['kinds'])]
        lines = s.q("""SELECT i.name, i.type, i.origin, i.coffee, i.roast_level, l.ground, i.unit, l.qty, l.price FROM sale_lines l JOIN sales sa ON sa.id=l.sale_id JOIN items i ON i.id=l.item_id WHERE sa.status='confirmed' AND sa.date BETWEEN ? AND ?""", m0.isoformat(), d)
        cat, prod = {}, {}
        for l in lines:
            rev = rdiv(l['qty'] * l['price'], SC[l['unit']] * 100) * 100; key = 'mix' if l['origin'] == 'mix' else ('ground' if l['ground'] else l['type'])
            cat[key] = cat.get(key, 0) + rev; q = prod.setdefault(line_name(l), {'raw': 0, 'qty': 0, 'unit': l['unit']}); q['raw'] += rev; q['qty'] += l['qty'] / SC[l['unit']]
        names = {'roasted': 'بن محمص (كامل)', 'ground': 'بن مطحون', 'blend': 'توليفات', 'mix': 'خلطات', 'packaged': 'عبوات جاهزة'}
        out['categories'] = [{k: v for k, v in r.items() if k != 'raw'} for r in share(sorted([{'key': k, 'label': names.get(k, k), 'raw': v, 'sales': m_out(v)} for k, v in cat.items()], key=lambda r: -r['raw']))]
        out['top'] = [{'label': r['label'], 'sales': r['sales'], 'pct': r['pct'], 'qty': r['qty'], 'unit': r['unit']} for r in share(sorted([{'label': k, 'raw': v['raw'], 'sales': m_out(v['raw']), 'qty': v['qty'], 'unit': v['unit']} for k, v in prod.items()], key=lambda r: -r['raw']))][:5]
        out['payment'] = {'collected': m_out(M['p']), 'credit': m_out(M['t'] - M['p']), 'collected_pct': round(M['p'] * 100 / M['t'], 1) if M['t'] > 0 else 0, 'credit_pct': round((M['t'] - M['p']) * 100 / M['t'], 1) if M['t'] > 0 else 0}
        return out
    def _daily(s, a, b):
        """Per-day figures for the dates a..b (newest first) plus raw integer totals. Cancelled sales are excluded."""
        start, end = a.isoformat(), b.isoformat(); n = (b - a).days + 1
        sal = {r['date']: r for r in s.q("SELECT date, COUNT(*) n, SUM(total) total, SUM(cogs) cogs FROM sales WHERE status='confirmed' AND date BETWEEN ? AND ? GROUP BY date", start, end)}
        exp = {r['date']: r['a'] for r in s.q("SELECT date, SUM(amount) a FROM expenses WHERE status='active' AND date BETWEEN ? AND ? GROUP BY date", start, end)}; pur = {}
        ret = {r['date']: (r['a'], r['c']) for r in s.q('SELECT date, SUM(amount) a, SUM(cogs) c FROM sale_returns WHERE date BETWEEN ? AND ? GROUP BY date', start, end)}
        for r in s.q('SELECT p.date, l.qty, l.unit_price, i.unit FROM purchase_lines l JOIN purchases p ON p.id=l.purchase_id JOIN items i ON i.id=l.item_id WHERE p.status=\'active\' AND p.date BETWEEN ? AND ?', start, end):
            pur[r['date']] = pur.get(r['date'], 0) + rdiv(r['qty'] * r['unit_price'], SC[r['unit']])
        rows, tot = [], {'invoices': 0, 'sales': 0, 'cogs': 0, 'expenses': 0, 'purchases': 0}
        for k in range(n):
            dt = (b - datetime.timedelta(days=k)).isoformat(); sv = sal.get(dt) or {'n': 0, 'total': 0, 'cogs': 0}; rt = ret.get(dt, (0, 0)); sv = dict(sv, total=sv['total'] - rt[0], cogs=sv['cogs'] - rt[1]); e = exp.get(dt, 0); p = pur.get(dt, 0)
            rows.append({'date': dt, 'invoices': sv['n'], 'sales': m_out(sv['total']), 'cogs': m_out(sv['cogs']), 'gross': m_out(sv['total'] - sv['cogs']), 'expenses': m_out(e), 'net': m_out(sv['total'] - sv['cogs'] - e), 'purchases': m_out(p)})
            for key, v in (('invoices', sv['n']), ('sales', sv['total']), ('cogs', sv['cogs']), ('expenses', e), ('purchases', p)): tot[key] += v
        return rows, {'invoices': tot['invoices'], 'sales': m_out(tot['sales']), 'cogs': m_out(tot['cogs']), 'gross': m_out(tot['sales'] - tot['cogs']), 'expenses': m_out(tot['expenses']),
                      'net': m_out(tot['sales'] - tot['cogs'] - tot['expenses']), 'purchases': m_out(tot['purchases']), 'avg_invoice': m_out(rdiv(tot['sales'], tot['invoices'])) if tot['invoices'] else 0}
    def _extras(s, start, end):
        c = s.one('SELECT SUM(CASE WHEN amount>0 THEN amount END) i, SUM(CASE WHEN amount<0 THEN -amount END) o FROM cash_moves WHERE date BETWEEN ? AND ?', start, end)
        rb = s.one("SELECT COUNT(*) n, SUM(input_qty) i, SUM(output_qty) o, SUM(loss_qty) l FROM roasting_batches WHERE status='confirmed' AND date BETWEEN ? AND ?", start, end)
        pk = lambda kinds: s.val(f"SELECT SUM(out_qty) FROM productions WHERE status<>'cancelled' AND date BETWEEN ? AND ? AND kind IN ({','.join('?' * len(kinds))})", start, end, *kinds)
        return {'cash_in': m_out(c['i']), 'cash_out': m_out(c['o']), 'roast_batches': rb['n'], 'roast_in': (rb['i'] or 0) / 1000, 'roast_out': (rb['o'] or 0) / 1000, 'roast_loss': (rb['l'] or 0) / 1000,
                'blended': pk(['blend', 'mix']) / 1000}
    def report_day(s, date=None, days=31, **_):
        d = s._date(date) if date else today(); n = max(1, min(int(days or 31), 92)); end = datetime.date.fromisoformat(d)
        rows, tot = s._daily(end - datetime.timedelta(days=n - 1), end)
        return {'date': d, 'day': dict(rows[0], **s._extras(d, d)), 'rows': rows, 'totals': tot}
    def report_range(s, date_from=None, date_to=None, preset=None, **_):
        """Report for a date range (from - to) or a preset. Presets are resolved against today, so the report rolls over to the new day by itself."""
        td = datetime.date.today(); one = datetime.timedelta(days=1)
        if preset:
            if preset == 'today': a = b = td
            elif preset == 'yesterday': a = b = td - one
            elif preset == 'last7': a, b = td - 6 * one, td
            elif preset == 'month': a, b = td.replace(day=1), td
            elif preset == 'prevmonth': b = td.replace(day=1) - one; a = b.replace(day=1)
            else: raise AppError('اختيار الفترة غير صحيح')
        else:
            for dv in (date_from, date_to):
                if dv and not re.fullmatch(r'\d{4}-\d{2}-\d{2}', str(dv)): raise AppError('تاريخ غير صحيح')
            try: a = datetime.date.fromisoformat(date_from) if date_from else td; b = datetime.date.fromisoformat(date_to) if date_to else a
            except ValueError: raise AppError('تاريخ غير صحيح')
            if a > b: raise AppError('تاريخ البداية بعد تاريخ النهاية')
            if b > td: raise AppError('لا يمكن اختيار تاريخ في المستقبل')
            if (b - a).days > 365: raise AppError('أقصى مدة للتقرير سنة واحدة')
        rows, tot = s._daily(a, b); ex = s._extras(a.isoformat(), b.isoformat())
        cats = [{'category': r['category'], 'amount': m_out(r['t'])} for r in s.q('SELECT category, SUM(amount) t FROM expenses WHERE status=\'active\' AND date BETWEEN ? AND ? GROUP BY category ORDER BY t DESC', a.isoformat(), b.isoformat())]
        return {'from': a.isoformat(), 'to': b.isoformat(), 'preset': preset or '', 'days': (b - a).days + 1, 'today': td.isoformat(), 'totals': dict(tot, **ex), 'rows': rows, 'expenses_by_category': cats}
    # ================= v15: master data, reversals, returns, two-step roasting =================
    def _migrate(s):
        cols = lambda t: [r[1] for r in s.db.execute(f'PRAGMA table_info({t})')]
        s.db.execute("UPDATE settings SET value='MERQAN' WHERE key='business_name' AND lower(value) LIKE '%coddy%'")   # old brand name saved as the business name -> new brand
        for t, c, d in (('items', 'active', 'INTEGER NOT NULL DEFAULT 1'), ('customers', 'active', 'INTEGER NOT NULL DEFAULT 1'), ('suppliers', 'active', 'INTEGER NOT NULL DEFAULT 1'),
                        ('users', 'active', 'INTEGER NOT NULL DEFAULT 1'), ('expenses', 'status', "TEXT NOT NULL DEFAULT 'active'"), ('purchases', 'status', "TEXT NOT NULL DEFAULT 'active'"),
                        ('productions', 'status', "TEXT NOT NULL DEFAULT 'done'"), ('roasting_batches', 'status', "TEXT NOT NULL DEFAULT 'confirmed'"), ('roasting_batches', 'confirmed_at', 'TEXT'), ('sale_lines', 'ground', 'INTEGER NOT NULL DEFAULT 0')):
            if c not in cols(t): s.db.execute(f'ALTER TABLE {t} ADD COLUMN {c} {d}')
        s._merge_ready_roasted(); s._fold_ground()
    def _merge_items(s, src_id, dst_id):
        """Fold one item into another: quantity and value add up, every record that pointed at the first now points at the second."""
        a, b = s.item(src_id), s.item(dst_id); sc = SC[b['unit']]; nq, nv = a['qty'] + b['qty'], a['value'] + b['value']
        s.db.execute('UPDATE items SET qty=?, value=?, avg_cost=?, min_qty=?, price_retail=?, price_wholesale=?, active=? WHERE id=?',
                     (nq, nv, rdiv(nv * sc, nq) if nq > 0 else b['avg_cost'], max(a['min_qty'], b['min_qty']), b['price_retail'] or a['price_retail'], b['price_wholesale'] or a['price_wholesale'], 1 if (a.get('active', 1) or b.get('active', 1)) else 0, dst_id))
        for t, c in (('purchase_lines', 'item_id'), ('stock_moves', 'item_id'), ('sale_lines', 'item_id'), ('adjustments', 'item_id'), ('recipe_lines', 'item_id'), ('recipes', 'blend_item_id'), ('roasting_batches', 'green_id'), ('roasting_batches', 'roasted_id')):
            s.db.execute(f'UPDATE {t} SET {c}=? WHERE {c}=?', (dst_id, src_id))
        s.db.execute('DELETE FROM items WHERE id=?', (src_id,))
        rows = s.q('SELECT id, qty FROM stock_moves WHERE item_id=? ORDER BY id', dst_id)   # the two histories now share one running balance
        if sum(r['qty'] for r in rows) == nq:
            run = 0
            for r in rows: s.db.execute('UPDATE stock_moves SET qty_before=?, qty_after=? WHERE id=?', (run, run + r['qty'], r['id'])); run += r['qty']
    def _retag(s, it, name, variant=None):
        s.db.execute("UPDATE items SET origin='internal' WHERE id=?", (it['id'],))
        if variant is not None: s.db.execute('UPDATE items SET variant=? WHERE id=?', (variant, it['id']))
        if name and not s.one('SELECT 1 FROM items WHERE name=? AND id!=?', name, it['id']): s.db.execute('UPDATE items SET name=? WHERE id=?', (name, it['id']))
    def _merge_ready_roasted(s):
        """Old databases kept 'bought ready' roasted coffee (origin 'purchased') apart from the same bean + roast level roasted in-house: they are ONE stock item now (average cost)."""
        todo = s.q("SELECT * FROM items WHERE origin='purchased' ORDER BY id")
        if not todo: return
        if s.db.execute('PRAGMA database_list').fetchone()[2]: s.backup('pre_merge')   # safety copy of the database file before touching it
        def run():
            idmap = {}
            for it in todo:
                if it['type'] not in ('roasted', 'ground'): continue
                twin = it['coffee'] and s.one("SELECT id FROM items WHERE type=? AND coffee=? AND roast_level=? AND origin='internal' AND variant='' AND id!=?", it['type'], it['coffee'], it['roast_level'], it['id'])
                if twin: s._merge_items(it['id'], twin['id']); idmap[it['id']] = twin['id']
                else: s._retag(it, item_name(it['type'], it['coffee'], it['roast_level']) if it['coffee'] else None)
            for k in s.q("SELECT * FROM items WHERE type='packaged' ORDER BY id"):
                m = re.match(r'src(\d+):(\d+)$', k['variant'] or '')
                if not m: continue
                new = idmap.get(int(m[1]), int(m[1]))
                if k['origin'] != 'purchased' and new == int(m[1]): continue
                var = f'src{new}:{m[2]}'; twin = s.one("SELECT id FROM items WHERE type='packaged' AND coffee=? AND roast_level=? AND origin='internal' AND variant=? AND id!=?", k['coffee'], k['roast_level'], var, k['id'])
                if twin: s._merge_items(k['id'], twin['id'])
                else: src = s.one('SELECT name FROM items WHERE id=?', new); s._retag(k, f"{src['name']} - {m[2]}جم" if src else None, var)
            s.audit('system', 'merge_ready_roasted', f'{len(todo)} items')
        try: s.tx(run)
        except Exception as e: print('merge of bought-ready roasted items skipped:', e)   # never block start-up; the data stays as it was
    def _ground_source(s, g):
        """The whole-bean item an old ground item was made from (same coffee / roast level, or the blend of that name); None when it cannot be told apart."""
        c = g['coffee'] or g['name']
        r = s.q("SELECT id FROM items WHERE type='roasted' AND coffee=? AND roast_level=? AND origin=? AND variant='' AND id!=?", c, g['roast_level'], g['origin'], g['id'])
        if not r: r = s.q("SELECT id FROM items WHERE type='roasted' AND coffee=? AND roast_level=? AND variant='' AND id!=?", c, g['roast_level'], g['id'])
        if not r and not g['roast_level']: r = s.q("SELECT id FROM items WHERE type='blend' AND name=?", c)
        return r[0] if len(r) == 1 else None
    def _stock_target(s, item_id):
        """Cancelling / returning an OLD ground sale puts the coffee back on the whole-bean item, never on a ground item."""
        it = s.item(item_id)
        if it['type'] != 'ground': return item_id
        src = s._ground_source(it); return src['id'] if src else item_id
    def _fold_ground(s):
        """v28: ground coffee is not tracked. A balance left on an old ground item is moved onto its whole-bean item at exactly the same quantity and value (nothing created or lost); a safety copy of the database is taken first."""
        plan = [(g, s._ground_source(g)) for g in s.q("SELECT * FROM items WHERE type='ground' AND qty>0 ORDER BY id")]
        todo = [(g, r) for g, r in plan if r]
        for g, r in plan:
            if not r: print('ground balance not merged (source item is ambiguous):', g['name'])
        if not todo: return
        if s.db.execute('PRAGMA database_list').fetchone()[2]: s.backup('pre_ground_fold')
        def run():
            for g, r in todo:
                v = s.move(g['id'], -g['qty'], 'ground_merge', g['id'], today()); s.move(r['id'], g['qty'], 'ground_merge', g['id'], today(), value=v)
                s.audit('system', 'ground_merge', f"{g['name']} {g['qty']}")
        try: s.tx(run)
        except Exception as e: print('merge of ground balances skipped:', e)       # never block start-up; the data stays as it was
    def _usable(s, it):
        if not it.get('active', 1): raise AppError(f"الصنف «{it['name']}» مؤرشف ولا يمكن استخدامه")
    def item_update(s, item_id=None, name=None, active=None, **_):
        it = s.item(item_id)
        def run():
            if name is not None:
                nm = str(name).strip(); nohtml(nm)
                if not nm: raise AppError('الاسم مطلوب')
                try:
                    s.db.execute('UPDATE items SET name=? WHERE id=?', (nm, item_id))
                    if it['type'] == 'green': s.db.execute('UPDATE items SET coffee=? WHERE id=?', (nm, item_id))
                    if it['type'] == 'blend': s.db.execute('UPDATE recipes SET name=? WHERE blend_item_id=?', (nm, item_id))
                except sqlite3.IntegrityError: raise AppError('الاسم مستخدم من قبل')
            if active is not None:
                if not active and it['qty'] > 0: raise AppError('لا يمكن أرشفة صنف له رصيد — صفّر رصيده أولًا بتسوية')
                if not active and s.val("SELECT COUNT(*) FROM roasting_batches WHERE status='pending' AND (green_id=? OR roasted_id=?)", item_id, item_id): raise AppError('لا يمكن أرشفة الصنف: مرتبط بعملية تحميص معلّقة — أنهِها أو ألغِها أولًا')
                if not active and s.val("SELECT COUNT(*) FROM purchase_lines l JOIN purchases p ON p.id=l.purchase_id WHERE l.item_id=? AND p.status='active' AND l.received_qty<l.qty", item_id): raise AppError('لا يمكن أرشفة الصنف: عليه فاتورة شراء لم تُستلم بالكامل — استلمها أو ألغِها أولًا')
                s.db.execute('UPDATE items SET active=? WHERE id=?', (1 if active else 0, item_id))
            return {'ok': True}
        return s.tx(run)
    def customer_update(s, customer_id=None, name=None, phone=None, active=None, **_):
        c = s.one('SELECT * FROM customers WHERE id=?', customer_id)
        if not c: raise AppError('العميل غير موجود', 404)
        nohtml(name, phone)
        def run():
            try:
                if name is not None:
                    nm = ' '.join(str(name).split())
                    if not nm: raise AppError('الاسم مطلوب')
                    if s._party('customers', nm, customer_id): raise AppError('الاسم مستخدم لعميل آخر')
                    s.db.execute('UPDATE customers SET name=? WHERE id=?', (nm, customer_id))
                if phone is not None: s.db.execute('UPDATE customers SET phone=? WHERE id=?', (str(phone).strip(), customer_id))
            except sqlite3.IntegrityError: raise AppError('الاسم مستخدم لعميل آخر')
            if active is not None:
                if not active and c['balance'] != 0: raise AppError('لا يمكن أرشفة عميل عليه رصيد — سدّد حسابه أولًا')
                s.db.execute('UPDATE customers SET active=? WHERE id=?', (1 if active else 0, customer_id))
            return {'ok': True}
        return s.tx(run)
    def _sup_balance(s, sid):
        return sum(s._lines_total(p['id']) - p['paid'] for p in s.q("SELECT id, paid FROM purchases WHERE supplier_id=? AND status='active'", sid))
    def suppliers(s):
        out = []
        for r in s.q('SELECT * FROM suppliers ORDER BY name'):
            ps = s.q("SELECT id, paid FROM purchases WHERE supplier_id=? AND status='active'", r['id']); tot = sum(s._lines_total(p['id']) for p in ps); pd = sum(p['paid'] for p in ps)
            out.append(dict(r, invoices=len(ps), total=m_out(tot), paid=m_out(pd), balance=m_out(tot - pd)))
        return out
    def supplier_save(s, supplier_id=None, name=None, phone=None, active=None, **_):
        nohtml(name, phone)
        def run():
            if not supplier_id:
                nm = ' '.join(str(name or '').split())
                if not nm: raise AppError('اسم المورد مطلوب')
                if s._party('suppliers', nm): raise AppError('المورد موجود بالفعل')
                try: return {'id': s.db.execute('INSERT INTO suppliers(name,phone) VALUES(?,?)', (nm, str(phone or '').strip())).lastrowid}
                except sqlite3.IntegrityError: raise AppError('المورد موجود بالفعل')
            r = s.one('SELECT * FROM suppliers WHERE id=?', supplier_id)
            if not r: raise AppError('المورد غير موجود', 404)
            try:
                if name is not None:
                    nm = ' '.join(str(name).split())
                    if not nm: raise AppError('الاسم مطلوب')
                    if s._party('suppliers', nm, supplier_id): raise AppError('الاسم مستخدم لمورد آخر')
                    s.db.execute('UPDATE suppliers SET name=? WHERE id=?', (nm, supplier_id)); s.db.execute('UPDATE purchases SET supplier=? WHERE supplier_id=?', (nm, supplier_id))
                if phone is not None: s.db.execute('UPDATE suppliers SET phone=? WHERE id=?', (str(phone).strip(), supplier_id))
            except sqlite3.IntegrityError: raise AppError('الاسم مستخدم لمورد آخر')
            if active is not None:
                if not active and s._sup_balance(supplier_id) > 40: raise AppError('لا يمكن أرشفة مورد له مستحقات — سدّدها أولًا')
                s.db.execute('UPDATE suppliers SET active=? WHERE id=?', (1 if active else 0, supplier_id))
            return {'id': supplier_id}
        return s.tx(run)
    def supplier_statement(s, supplier_id=None, **_):
        sp = s.one('SELECT * FROM suppliers WHERE id=?', supplier_id)
        if not sp: raise AppError('المورد غير موجود', 404)
        ev = []
        for p in s.q("SELECT * FROM purchases WHERE supplier_id=? AND status='active'", supplier_id):
            ev.append((p['date'], p['id'], 0, f"فاتورة شراء #{p['id']}", s._lines_total(p['id']), 0))
            for c in s.q("SELECT amount, date, ref_type FROM cash_moves WHERE ref_id=? AND ref_type IN ('purchase','purchase_pay') ORDER BY id", p['id']):
                if c['amount'] < 0: ev.append((c['date'], p['id'], 1, 'دفعة عند الشراء' if c['ref_type'] == 'purchase' else 'سداد', 0, -c['amount']))
        bal, rows = 0, []
        for d, pid, k, desc, db, cr in sorted(ev, key=lambda x: (x[0], x[1], x[2])):
            bal += db - cr; rows.append({'date': d, 'desc': desc, 'debit': m_out(db), 'credit': m_out(cr), 'balance': m_out(bal)})
        return {'supplier': sp['name'], 'rows': rows, 'balance': m_out(bal)}
    def customer_statement(s, customer_id=None, **_):
        c = s.one('SELECT * FROM customers WHERE id=?', customer_id)
        if not c: raise AppError('العميل غير موجود', 404)
        ev = []
        for sa in s.q("SELECT * FROM sales WHERE customer_id=? AND status='confirmed'", customer_id):
            ev.append((sa['date'], sa['id'], 0, f"فاتورة بيع #{sa['id']}", sa['total'], 0))
            if sa['paid']: ev.append((sa['date'], sa['id'], 1, f"دفعة على الفاتورة #{sa['id']}", 0, sa['paid']))
        for r in s.q("SELECT amount, date FROM cash_moves WHERE ref_type='receipt' AND ref_id=?", customer_id): ev.append((r['date'], 0, 2, 'تحصيل', 0, r['amount']))
        for r in s.q("SELECT * FROM sale_returns WHERE customer_id=? AND method='balance'", customer_id): ev.append((r['date'], r['sale_id'], 3, f"مرتجع على حساب العميل (فاتورة #{r['sale_id']})", 0, r['amount']))
        bal, rows = 0, []
        for d, i, k, desc, db, cr in sorted(ev, key=lambda x: (x[0], x[1], x[2])):
            bal += db - cr; rows.append({'date': d, 'desc': desc, 'debit': m_out(db), 'credit': m_out(cr), 'balance': m_out(bal)})
        return {'customer': c['name'], 'rows': rows, 'balance': m_out(c['balance'])}
    def user_update(s, user_id=None, name=None, role=None, active=None, new_password=None, actor=None, **_):
        u = s.one('SELECT * FROM users WHERE id=?', user_id)
        if not u: raise AppError('المستخدم غير موجود', 404)
        nohtml(name)
        def run():
            if role is not None and role not in ('admin', 'accountant', 'employee'): raise AppError('دور غير صحيح')
            nr = role or u['role']; na = u['active'] if active is None else (1 if active else 0)
            if u['role'] == 'admin' and u['active'] and (nr != 'admin' or not na) and s.val("SELECT COUNT(*) FROM users WHERE role='admin' AND active=1 AND id<>?", user_id) == 0: raise AppError('لا يمكن تعطيل أو تغيير دور آخر أدمن')
            if actor == user_id and not na: raise AppError('لا يمكنك تعطيل حسابك بنفسك')
            s.db.execute('UPDATE users SET name=?, role=?, active=? WHERE id=?', (u['name'] if name is None else name, nr, na, user_id))
            if new_password:
                if len(new_password) < 8: raise AppError('كلمة المرور 8 أحرف على الأقل')
                salt = secrets.token_hex(8); s.db.execute('UPDATE users SET salt=?, pw=? WHERE id=?', (salt, hpw(new_password, salt), user_id))
            if new_password or not na or nr != u['role']: s.db.execute('DELETE FROM sessions WHERE user_id=?', (user_id,))
            return {'ok': True}
        return s.tx(run)
    def session_new(s, u):
        t = secrets.token_urlsafe(24)
        with LOCK: s.db.execute('INSERT INTO sessions(token,user_id,expires) VALUES(?,?,?)', (t, u['id'], _time.time() + 86400)); s.db.execute('DELETE FROM sessions WHERE expires<?', (_time.time(),))
        return t
    def session_user(s, token):
        return s.one('SELECT u.id, u.username, u.name, u.role FROM sessions x JOIN users u ON u.id=x.user_id WHERE x.token=? AND x.expires>? AND u.active=1', token, _time.time()) if token else None
    def session_end(s, token):
        with LOCK: s.db.execute('DELETE FROM sessions WHERE token=?', (token,))
    def audit_log(s, limit=200, **_): return s.q('SELECT * FROM audit ORDER BY id DESC LIMIT ?', min(int(limit or 200), 1000))
    # ---- two-step roasting
    def start_roast(s, green_id=None, input_qty=None, direct_rate=None, direct_cost=0, roast_level=None, date=None, employee=None, notes=None, idem=None, **_):
        """Step 1: the green coffee leaves stock now (at its exact average value); the batch waits for the actual roasted weight."""
        def run():
            if idem:
                ex = s.one('SELECT * FROM roasting_batches WHERE idem=?', idem)
                if ex: ex = s._pr(ex); ex['duplicate'] = True; return ex
            g = s.item(green_id); s._usable(g)
            if g['type'] != 'green': raise AppError('اختر صنف بن أخضر')
            if roast_level not in LEVELS: raise AppError('اختر درجة التحميص (فاتح / وسط / غامق)')
            inp = posq(input_qty, 'kg', 'الكمية المستخدمة')
            dc = rdiv(inp * m_in(direct_rate), 1000) if direct_rate not in (None, '') else m_in(direct_cost)
            if dc < 0: raise AppError('مصروفات التحميص غير صحيحة')
            d = s._date(date); rid = s.coffee_item('roasted', g['coffee'] or g['name'], roast_level, 'internal')
            bid = s.db.execute("""INSERT INTO roasting_batches(idem,green_id,roasted_id,roast_level,date,employee,notes,input_qty,output_qty,loss_qty,loss_pct,green_avg,green_cost,direct_cost,total_cost,cost_per_kg,status)
              VALUES(?,?,?,?,?,?,?,?,0,0,0,?,0,?,0,0,'pending')""", (idem, green_id, rid, roast_level, d, employee, notes, inp, g['avg_cost'], dc)).lastrowid
            s.db.execute('UPDATE roasting_batches SET green_cost=? WHERE id=?', (s.move(green_id, -inp, 'roasting', bid, d), bid))
            return s._pr(s.one('SELECT * FROM roasting_batches WHERE id=?', bid))
        return s.tx(run)
    def confirm_roast(s, batch_id=None, output_qty=None, **_):
        """Step 2: the actual roasted weight is entered; roasted stock receives green cost + roasting expenses."""
        def run():
            b = s.one('SELECT * FROM roasting_batches WHERE id=?', batch_id)
            if not b: raise AppError('الدفعة غير موجودة', 404)
            if b['status'] != 'pending': raise AppError('هذه الدفعة ليست قيد التحميص')
            out = posq(output_qty, 'kg', 'وزن البن المحمص الفعلي')
            if out > b['input_qty']: raise AppError('وزن المحمص لا يمكن أن يزيد عن الأخضر')
            total = b['green_cost'] + b['direct_cost']; s.move(b['roasted_id'], out, 'roasting', batch_id, today(), value=total)
            s.db.execute("UPDATE roasting_batches SET status='confirmed', output_qty=?, loss_qty=?, loss_pct=?, total_cost=?, cost_per_kg=?, confirmed_at=datetime('now') WHERE id=?",
                         (out, b['input_qty'] - out, round((b['input_qty'] - out) * 100 / b['input_qty'], 2), total, rdiv(total * 1000, out), batch_id))
            return s._pr(s.one('SELECT * FROM roasting_batches WHERE id=?', batch_id))
        return s.tx(run)
    def cancel_roast(s, batch_id=None, **_):
        def run():
            b = s.one('SELECT * FROM roasting_batches WHERE id=?', batch_id)
            if not b: raise AppError('الدفعة غير موجودة', 404)
            if b['status'] == 'cancelled': raise AppError('الدفعة ملغاة بالفعل')
            if b['status'] == 'confirmed':
                if s.item(b['roasted_id'])['qty'] < b['output_qty']: raise AppError('استُهلك جزء من هذا المحمص (طحن/بيع/توليفة) — لا يمكن إلغاء الدفعة')
                put = s.one("SELECT SUM(value) AS v, COUNT(*) AS n FROM stock_moves WHERE ref_type='roasting' AND ref_id=? AND item_id=? AND qty>0", batch_id, b['roasted_id'])   # what confirm/roast booked in
                s.move(b['roasted_id'], -b['output_qty'], 'roasting_cancel', batch_id, today(), exact_value=put['v'] if put and put['n'] else None)
            s.move(b['green_id'], b['input_qty'], 'roasting_cancel', batch_id, today(), value=b['green_cost'])
            s.db.execute("UPDATE roasting_batches SET status='cancelled' WHERE id=?", (batch_id,)); return {'ok': True}
        return s.tx(run)
    # ---- reversals
    def cancel_purchase(s, purchase_id=None, **_):
        def run():
            p = s.one('SELECT * FROM purchases WHERE id=?', purchase_id)
            if not p: raise AppError('الفاتورة غير موجودة', 404)
            if p['status'] != 'active': raise AppError('الفاتورة ملغاة بالفعل')
            ls = s.q('SELECT l.*, i.name, i.qty AS stock FROM purchase_lines l JOIN items i ON i.id=l.item_id WHERE l.purchase_id=? AND l.received_qty>0', purchase_id)
            for l in ls:
                if l['stock'] < l['received_qty']: raise AppError(f"تم استهلاك جزء من «{l['name']}» — لا يمكن إلغاء الفاتورة")
            orig = {r['item_id']: r['v'] for r in s.q("SELECT item_id, SUM(value) AS v FROM stock_moves WHERE ref_type='purchase' AND ref_id=? AND qty>0 GROUP BY item_id", purchase_id)}   # exactly what receive() booked in
            back = {}
            for l in ls: back[l['item_id']] = back.get(l['item_id'], 0) + l['received_qty']
            for iid, q in back.items(): s.move(iid, -q, 'purchase_cancel', purchase_id, today(), exact_value=orig.get(iid))
            if p['paid']: s.cash(p['paid'], 'purchase_cancel', purchase_id)
            s.db.execute("UPDATE purchases SET status='cancelled' WHERE id=?", (purchase_id,)); return {'ok': True}
        return s.tx(run)
    def cancel_production(s, prod_id=None, **_):
        def run():
            p = s.one('SELECT * FROM productions WHERE id=?', prod_id)
            if not p: raise AppError('العملية غير موجودة', 404)
            if p['status'] == 'cancelled': raise AppError('العملية ملغاة بالفعل')
            if p['kind'] not in ('grind', 'pack', 'blend', 'mix'): raise AppError('نوع العملية غير مدعوم')
            mv = s.q('SELECT m.*, i.qty AS stock, i.name FROM stock_moves m JOIN items i ON i.id=m.item_id WHERE m.ref_type=? AND m.ref_id=?', p['kind'], prod_id)
            for m in mv:
                if m['qty'] > 0 and m['stock'] < m['qty']: raise AppError(f"تم استهلاك جزء من «{m['name']}» — لا يمكن إلغاء العملية")
            for m in mv:
                if m['qty'] < 0: s.move(m['item_id'], -m['qty'], p['kind'] + '_cancel', prod_id, today(), value=-m['value'])
                else: s.move(m['item_id'], -m['qty'], p['kind'] + '_cancel', prod_id, today(), exact_value=m['value'])
            s.db.execute("UPDATE expenses SET status='cancelled' WHERE category='مواد تعبئة مستهلكة' AND note LIKE ?", (f'تعبئة #{prod_id} %',))
            s.db.execute("UPDATE productions SET status='cancelled' WHERE id=?", (prod_id,)); return {'ok': True}
        return s.tx(run)
    def return_sale(s, sale_id=None, lines=None, method='cash', note='', **_):
        """Partial/total sales return: goods go back at their original cost; money goes back as cash or as credit on the customer account."""
        nohtml(note)
        def run():
            sa = s.one('SELECT * FROM sales WHERE id=?', sale_id)
            if not sa: raise AppError('الفاتورة غير موجودة', 404)
            if sa['status'] != 'confirmed': raise AppError('الفاتورة ملغاة')
            if method not in ('cash', 'balance'): raise AppError('طريقة الاسترداد غير صحيحة')
            if method == 'balance' and not sa['customer_id']: raise AppError('الاسترداد على الحساب يتطلب عميلًا')
            if not lines: raise AppError('اختر صنفًا واحدًا على الأقل للإرجاع')
            rid = s.db.execute('INSERT INTO sale_returns(sale_id,date,amount,cogs,method,customer_id,note) VALUES(?,?,0,0,?,?,?)', (sale_id, today(), method, sa['customer_id'], note)).lastrowid; amount = cogs = 0
            for l in lines:
                sl = s.one('SELECT l.*, i.unit FROM sale_lines l JOIN items i ON i.id=l.item_id WHERE l.id=? AND l.sale_id=?', l.get('line_id'), sale_id)
                if not sl: raise AppError('بند الفاتورة غير موجود', 404)
                q = posq(l.get('qty'), sl['unit'], 'كمية المرتجع'); done = s.val('SELECT SUM(qty) FROM sale_return_lines WHERE sale_line_id=?', sl['id'])
                if q > sl['qty'] - done: raise AppError('كمية المرتجع أكبر من المتبقي في الفاتورة')
                prior = s.val('SELECT SUM(cost) FROM sale_return_lines WHERE sale_line_id=?', sl['id'])
                cost = sl['cost_total'] - prior if q == sl['qty'] - done else rdiv(sl['cost_total'] * q, sl['qty'])
                la = rdiv(q * sl['price'], SC[sl['unit']] * 100) * 100; amt = rdiv(la * sa['total'], sa['subtotal'] * 100) * 100 if sa['subtotal'] else la     # invoice discount shared proportionally
                s.move(s._stock_target(sl['item_id']), q, 'sale_return', rid, today(), value=cost); amount += amt; cogs += cost
                s.db.execute('INSERT INTO sale_return_lines(return_id,sale_line_id,qty,cost,amount) VALUES(?,?,?,?,?)', (rid, sl['id'], q, cost, amt))
            s.db.execute('UPDATE sale_returns SET amount=?, cogs=? WHERE id=?', (amount, cogs, rid))
            if method == 'cash':
                if amount + s.val("SELECT SUM(amount) FROM sale_returns WHERE sale_id=? AND method='cash' AND id<>?", sale_id, rid) > sa['paid']: raise AppError('الاسترداد النقدي أكبر من المبلغ المدفوع على الفاتورة — استخدم الاسترداد على حساب العميل')
                s.cash(-amount, 'sale_return', rid)
            else:
                c = s.one('SELECT balance FROM customers WHERE id=?', sa['customer_id'])
                if amount > c['balance']: raise AppError('مبلغ المرتجع أكبر من رصيد العميل المستحق — استخدم الاسترداد النقدي')
                s.db.execute('UPDATE customers SET balance=balance-? WHERE id=?', (amount, sa['customer_id']))
            return {'id': rid, 'amount': m_out(amount), 'cogs': m_out(cogs)}
        return s.tx(run)
    def _ret(s, a, b):
        r = s.one('SELECT COALESCE(SUM(amount),0) a, COALESCE(SUM(cogs),0) c FROM sale_returns WHERE date BETWEEN ? AND ?', a, b); return r['a'], r['c']
    def sale_detail(s, id=None, **_):
        sa = s.one('SELECT s.*, c.name AS customer FROM sales s LEFT JOIN customers c ON c.id=s.customer_id WHERE s.id=?', int(id or 0))
        if not sa: raise AppError('الفاتورة غير موجودة', 404)
        ls = s.q('SELECT l.id, l.item_id, i.name, i.type, i.coffee, i.roast_level, l.ground, i.unit, l.qty, l.price, l.cost_total, COALESCE((SELECT SUM(qty) FROM sale_return_lines r WHERE r.sale_line_id=l.id),0) AS returned FROM sale_lines l JOIN items i ON i.id=l.item_id WHERE l.sale_id=? ORDER BY l.id', sa['id'])
        for l in ls: sc = SC[l['unit']]; l['name'] = line_name(l); [l.pop(k) for k in ('type', 'coffee', 'roast_level')]; l['total'] = m_out(rdiv(l['qty'] * l['price'], sc * 100) * 100); l['qty'] /= sc; l['returned'] /= sc; l['price'] = m_out(l['price']); l['cost_total'] = m_out(l['cost_total'])
        rets = [dict(r, amount=m_out(r['amount']), cogs=m_out(r['cogs'])) for r in s.q('SELECT * FROM sale_returns WHERE sale_id=? ORDER BY id', sa['id'])]
        return dict(s._sr(sa), lines=ls, returns=rets, returned_total=m_out(sum(r['amount'] for r in s.q('SELECT amount FROM sale_returns WHERE sale_id=?', sa['id']))))
    def sales_search(s, q=None, date_from=None, date_to=None, limit=50, **_):
        w, a = ['1=1'], []
        if q:
            like = f'%{str(q).strip()}%'; w.append('(sa.id=? OR c.name LIKE ? OR EXISTS(SELECT 1 FROM sale_lines l JOIN items i ON i.id=l.item_id WHERE l.sale_id=sa.id AND (i.name LIKE ? OR (l.ground=1 AND \'- مطحون\' LIKE ?))))'); a += [int(q) if str(q).strip().isdigit() else -1, like, like, like]
        for col, v, op in (('date', date_from, '>='), ('date', date_to, '<=')):
            if v:
                if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', str(v)): raise AppError('تاريخ غير صحيح')
                w.append(f'sa.{col}{op}?'); a.append(v)
        base = ' FROM sales sa LEFT JOIN customers c ON c.id=sa.customer_id WHERE ' + ' AND '.join(w)
        rows = [s._sr(r) for r in s.q('SELECT sa.*, c.name AS customer, COALESCE((SELECT SUM(amount) FROM sale_returns r WHERE r.sale_id=sa.id),0) AS returned' + base + ' ORDER BY sa.id DESC LIMIT ?', *a, min(int(limit or 50), 500))]
        for r in rows: r['returned'] = m_out(r['returned'])
        return {'rows': rows, 'count': s.val('SELECT COUNT(*)' + base, *a)}
    def expense_update(s, expense_id=None, category=None, amount=None, date=None, note=None, **_):
        e = s.one('SELECT * FROM expenses WHERE id=?', expense_id)
        if not e: raise AppError('المصروف غير موجود', 404)
        if e['status'] != 'active': raise AppError('المصروف ملغى')
        if e['category'] == 'مواد تعبئة مستهلكة': raise AppError('هذا مصروف تلقائي من التعبئة — يُلغى بإلغاء عملية التعبئة')
        cat = e['category'] if category is None else str(category).strip(); nohtml(cat, note)
        if not cat: raise AppError('بند المصروف مطلوب')
        a = e['amount'] if amount in (None, '') else m_in(amount)
        if a <= 0: raise AppError('المبلغ يجب أن يكون أكبر من صفر')
        d = e['date'] if not date else s._date(date)
        def run():
            s.db.execute('UPDATE expenses SET category=?, amount=?, date=?, note=? WHERE id=?', (cat, a, d, e['note'] if note is None else note, expense_id))
            s.db.execute("UPDATE cash_moves SET amount=?, date=? WHERE ref_type='expense' AND ref_id=?", (-a, d, expense_id)); return {'ok': True}
        return s.tx(run)
    def cancel_expense(s, expense_id=None, **_):
        def run():
            e = s.one('SELECT * FROM expenses WHERE id=?', expense_id)
            if not e: raise AppError('المصروف غير موجود', 404)
            if e['status'] != 'active': raise AppError('المصروف ملغى بالفعل')
            if e['category'] == 'مواد تعبئة مستهلكة': raise AppError('هذا مصروف تلقائي من التعبئة — يُلغى بإلغاء عملية التعبئة')
            s.db.execute("UPDATE expenses SET status='cancelled' WHERE id=?", (expense_id,)); s.cash(e['amount'], 'expense_cancel', expense_id); return {'ok': True}
        return s.tx(run)
    # ---- backups
    def backups(s):
        d = ROOT / 'backups'; d.mkdir(exist_ok=True)
        return [{'file': p.name, 'size_kb': round(p.stat().st_size / 1024), 'at': datetime.datetime.fromtimestamp(p.stat().st_mtime).strftime('%Y-%m-%d %H:%M')} for p in sorted(d.glob('*.db'), key=lambda p: p.stat().st_mtime, reverse=True)[:60]]
    def restore(s, file=None, **_):
        if not re.fullmatch(r'[\w.-]+\.db', str(file or '')) or not (ROOT / 'backups' / file).is_file(): raise AppError('ملف النسخة غير موجود')
        src = sqlite3.connect(str(ROOT / 'backups' / file))
        try:
            if 'coffee' not in [r[1] for r in src.execute('PRAGMA table_info(items)')]: raise AppError('هذه نسخة قديمة (قبل الإصدار 8) ولا يمكن استرجاعها من هنا')
            s.backup('pre_restore')                     # safety copy of the current data first
            with LOCK: src.backup(s.db); s.db.executescript(SCHEMA); s._migrate()
        finally: src.close()
        return {'ok': True, 'relogin': True}
    # ================= v15: detailed reports =================
    def _tbl(s, title, ranged, cols, rows, sums=(), exclude=None):
        tot = [''] * len(cols)
        for i in sums: tot[i] = round(sum(r[i] for r in rows if not (exclude and r[exclude[0]] == exclude[1]) and isinstance(r[i], (int, float))), 4)
        if rows: tot[0] = 'الإجمالي'
        return {'title': title, 'ranged': ranged, 'cols': cols, 'rows': rows, 'totals': tot if rows else []}
    def _its(s, type):
        rows = s.q('SELECT * FROM items WHERE type=? ORDER BY name', type)
        for r in rows: sc = SC[r['unit']]; r['q'] = r['qty'] / sc; r['avg'] = m_out(r['avg_cost']); r['val'] = m_out(r['value'])
        return rows
    def report(s, kind=None, date_from=None, date_to=None, **_):
        fn = getattr(s, f'_rp_{kind}', None) if re.fullmatch(r'[a-z_]+', str(kind or '')) else None
        if not fn: raise AppError('نوع التقرير غير معروف')
        td = datetime.date.today()
        try: a = datetime.date.fromisoformat(date_from) if date_from else td; b = datetime.date.fromisoformat(date_to) if date_to else a
        except ValueError: raise AppError('تاريخ غير صحيح')
        if a > b: raise AppError('تاريخ البداية بعد تاريخ النهاية')
        if b > td: raise AppError('لا يمكن اختيار تاريخ في المستقبل')
        if (b - a).days > 365: raise AppError('أقصى مدة للتقرير سنة واحدة')
        return dict(fn(a.isoformat(), b.isoformat()), kind=kind, **{'from': a.isoformat(), 'to': b.isoformat()})
    def _rp_green(s, a, b): return s._tbl('مخزون البن الأخضر', False, [['الصنف', 't'], ['الكمية (كجم)', 'k'], ['متوسط التكلفة / كجم', 'm'], ['القيمة', 'm']], [[r['name'], r['q'], r['avg'], r['val']] for r in s._its('green')], (1, 3))
    def _src_label(s, iid):
        t = {r['ref_type']: r['q'] for r in s.q('SELECT ref_type, SUM(qty) AS q FROM stock_moves WHERE item_id=? GROUP BY ref_type', iid)}
        return ' + '.join(n for k, n in (('roasting', 'تحميص'), ('purchase', 'شراء')) if t.get(k, 0) + t.get(k + '_cancel', 0) > 0) or '—'
    def _rp_roasted(s, a, b): return s._tbl('مخزون البن المحمص (كامل)', False, [['البن', 't'], ['الدرجة', 't'], ['المصدر', 't'], ['الكمية (كجم)', 'k'], ['متوسط التكلفة / كجم', 'm'], ['القيمة', 'm']], [[r['coffee'] or r['name'], LEVELS.get(r['roast_level'], '—'), s._src_label(r['id']), r['q'], r['avg'], r['val']] for r in s._its('roasted')], (3, 5))
    def _rp_purchases(s, a, b):
        rows = [[r['date'], f"#{r['id']}", r['supplier'] or '—', r['name'], r['qty'] / SC[r['unit']], m_out(r['unit_price']), m_out(rdiv(r['qty'] * r['unit_price'], SC[r['unit']]))] for r in s.q("SELECT p.date, p.id, p.supplier, i.name, i.unit, l.qty, l.unit_price FROM purchase_lines l JOIN purchases p ON p.id=l.purchase_id JOIN items i ON i.id=l.item_id WHERE p.status='active' AND p.date BETWEEN ? AND ? ORDER BY p.date, p.id, l.id", a, b)]
        return s._tbl('المشتريات', True, [['التاريخ', 'd'], ['الفاتورة', 't'], ['المورد', 't'], ['الصنف', 't'], ['الكمية', 'g'], ['السعر', 'm'], ['الإجمالي', 'm']], rows, (6,))
    def _rp_suppliers(s, a, b):
        g = {}
        for p in s.q("SELECT * FROM purchases WHERE status='active' AND date BETWEEN ? AND ?", a, b):
            x = g.setdefault(p['supplier'] or 'بدون مورد', [0, 0, 0]); t = s._lines_total(p['id']); x[0] += 1; x[1] += t; x[2] += p['paid']
        return s._tbl('حركة الموردين', True, [['المورد', 't'], ['الفواتير', 'i'], ['إجمالي المشتريات', 'm'], ['المدفوع', 'm'], ['المتبقي', 'm']], [[k, v[0], m_out(v[1]), m_out(v[2]), m_out(v[1] - v[2])] for k, v in sorted(g.items())], (1, 2, 3, 4))
    def _confirmed(s, a, b): return s.q("SELECT b.*, g.name AS gname FROM roasting_batches b JOIN items g ON g.id=b.green_id WHERE b.status='confirmed' AND b.date BETWEEN ? AND ? ORDER BY b.id", a, b)
    def _rp_roasting(s, a, b):
        rows = [[f"#{r['id']}", r['date'], r['gname'], LEVELS.get(r['roast_level'], '—'), r['input_qty'] / 1000, r['output_qty'] / 1000, r['loss_qty'] / 1000, r['loss_pct'], m_out(r['direct_cost']), m_out(r['total_cost']), m_out(r['cost_per_kg'])] for r in s._confirmed(a, b)]
        return s._tbl('دفعات التحميص (المؤكدة)', True, [['الدفعة', 't'], ['التاريخ', 'd'], ['البن', 't'], ['الدرجة', 't'], ['المدخل (كجم)', 'k'], ['الناتج (كجم)', 'k'], ['الفاقد (كجم)', 'k'], ['الفاقد %', 'p'], ['مصروفات التحميص', 'm'], ['إجمالي التكلفة', 'm'], ['تكلفة الكجم', 'm']], rows, (4, 5, 6, 8, 9))
    def _grp(s, a, b):
        g = {}
        for r in s._confirmed(a, b):
            x = g.setdefault((r['gname'], LEVELS.get(r['roast_level'], '—')), dict(n=0, i=0, o=0, l=0, gc=0, dc=0, tc=0)); x['n'] += 1; x['i'] += r['input_qty']; x['o'] += r['output_qty']; x['l'] += r['loss_qty']; x['gc'] += r['green_cost']; x['dc'] += r['direct_cost']; x['tc'] += r['total_cost']
        return sorted(g.items())
    def _rp_losses(s, a, b): return s._tbl('الفاقد الفعلي في التحميص', True, [['البن', 't'], ['الدرجة', 't'], ['الدفعات', 'i'], ['المدخل (كجم)', 'k'], ['الناتج (كجم)', 'k'], ['الفاقد (كجم)', 'k'], ['متوسط الفاقد %', 'p']], [[k[0], k[1], v['n'], v['i'] / 1000, v['o'] / 1000, v['l'] / 1000, round(v['l'] * 100 / v['i'], 2)] for k, v in s._grp(a, b)], (2, 3, 4, 5))
    def _rp_roastcosts(s, a, b): return s._tbl('تكلفة إنتاج التحميص', True, [['البن', 't'], ['الدرجة', 't'], ['الناتج (كجم)', 'k'], ['تكلفة الأخضر', 'm'], ['مصروفات التحميص', 'm'], ['إجمالي التكلفة', 'm'], ['متوسط تكلفة الكجم', 'm']], [[k[0], k[1], v['o'] / 1000, m_out(v['gc']), m_out(v['dc']), m_out(v['tc']), m_out(rdiv(v['tc'] * 1000, v['o']))] for k, v in s._grp(a, b)], (2, 3, 4, 5))
    def _rp_sales(s, a, b):
        rows = [[f"#{r['id']}", r['date'], r['customer'] or 'نقدي', 'تجزئة' if r['kind'] == 'retail' else 'جملة', m_out(r['total']), m_out(r['ret']), m_out(r['total'] - r['ret']), m_out(r['paid']), 'معتمدة' if r['status'] == 'confirmed' else 'ملغاة'] for r in s.q("SELECT sa.*, c.name AS customer, COALESCE((SELECT SUM(amount) FROM sale_returns x WHERE x.sale_id=sa.id),0) AS ret FROM sales sa LEFT JOIN customers c ON c.id=sa.customer_id WHERE sa.date BETWEEN ? AND ? ORDER BY sa.id", a, b)]
        return s._tbl('المبيعات (الملغاة لا تدخل في الإجمالي)', True, [['الفاتورة', 't'], ['التاريخ', 'd'], ['العميل', 't'], ['النوع', 't'], ['الإجمالي', 'm'], ['المرتجع', 'm'], ['الصافي', 'm'], ['المدفوع', 'm'], ['الحالة', 't']], rows, (4, 5, 6, 7), exclude=(8, 'ملغاة'))
    def _by_product(s, a, b):
        g = {}
        for r in s.q("SELECT i.name, i.type, i.coffee, i.roast_level, l.ground, i.unit, l.qty, l.price, l.cost_total FROM sale_lines l JOIN sales sa ON sa.id=l.sale_id JOIN items i ON i.id=l.item_id WHERE sa.status='confirmed' AND sa.date BETWEEN ? AND ?", a, b):
            x = g.setdefault((line_name(r), r['unit']), [0, 0, 0]); x[0] += r['qty']; x[1] += rdiv(r['qty'] * r['price'], SC[r['unit']] * 100) * 100; x[2] += r['cost_total']
        for r in s.q("SELECT i.name, i.type, i.coffee, i.roast_level, l.ground, i.unit, rl.qty, l.price, rl.cost FROM sale_return_lines rl JOIN sale_returns rt ON rt.id=rl.return_id JOIN sale_lines l ON l.id=rl.sale_line_id JOIN items i ON i.id=l.item_id WHERE rt.date BETWEEN ? AND ?", a, b):
            x = g.setdefault((line_name(r), r['unit']), [0, 0, 0]); x[0] -= r['qty']; x[1] -= rdiv(r['qty'] * r['price'], SC[r['unit']] * 100) * 100; x[2] -= r['cost']
        return sorted(g.items())
    def _rp_cogs(s, a, b): return s._tbl('تكلفة البضاعة المباعة (بعد المرتجعات)', True, [['المنتج', 't'], ['الكمية المباعة', 'g'], ['التكلفة', 'm']], [[k[0], v[0] / SC[k[1]], m_out(v[2])] for k, v in s._by_product(a, b)], (2,))
    def _rp_profit(s, a, b): return s._tbl('مجمل الربح حسب المنتج (قبل خصومات الفواتير)', True, [['المنتج', 't'], ['الكمية', 'g'], ['الإيراد', 'm'], ['التكلفة', 'm'], ['مجمل الربح', 'm'], ['الهامش %', 'p']], [[k[0], v[0] / SC[k[1]], m_out(v[1]), m_out(v[2]), m_out(v[1] - v[2]), round((v[1] - v[2]) * 100 / v[1], 1) if v[1] > 0 else 0] for k, v in s._by_product(a, b)], (2, 3, 4))
    def _rp_expenses(s, a, b): return s._tbl('المصروفات', True, [['التاريخ', 'd'], ['البند', 't'], ['المبلغ', 'm'], ['ملاحظة', 't']], [[r['date'], r['category'], m_out(r['amount']), r['note'] or ''] for r in s.q("SELECT * FROM expenses WHERE status='active' AND date BETWEEN ? AND ? ORDER BY date, id", a, b)], (2,))
    def _rp_valuation(s, a, b):
        names = {'green': 'بن أخضر', 'roasted': 'بن محمص', 'ground': 'بن مطحون', 'blend': 'توليفات وخلطات', 'packaged': 'عبوات جاهزة', 'packaging': 'مواد تعبئة', 'other': 'مواد أخرى'}
        live = "WHERE NOT (type='ground' AND qty<=0)"      # v28: no ground stock row unless an old balance is still waiting to be merged
        rows = [[names[r['type']], r['n'], r['q'], m_out(r['v'])] for r in s.q(f'SELECT type, COUNT(*) n, SUM(value) v, SUM(qty) q FROM items {live} GROUP BY type ORDER BY type') if r['type'] in names]
        for r, t in zip(rows, [x['type'] for x in s.q(f'SELECT type FROM items {live} GROUP BY type ORDER BY type') if x['type'] in names]):
            r[2] = sum(x['qty'] / SC[x['unit']] for x in s.q('SELECT qty, unit FROM items WHERE type=?', t))
        return s._tbl('تقييم المخزون', False, [['الفئة', 't'], ['عدد الأصناف', 'i'], ['الكمية', 'g'], ['القيمة', 'm']], rows, (1, 3))
    def backup(s, prefix='backup'):
        (ROOT / 'backups').mkdir(exist_ok=True); n = datetime.datetime.now(); p = ROOT / 'backups' / f"{prefix}_{n:%Y%m%d_%H%M%S}_{n.microsecond:06d}.db"   # unique name: a safety copy must never overwrite another backup
        b = sqlite3.connect(str(p)); s.db.backup(b); b.close(); return {'file': p.name}
    def get_branding(s):
        d = {r['key']: r['value'] for r in s.q('SELECT * FROM settings')}
        return {'name': d.get('business_name') or 'MERQAN', 'logo': d.get('logo') or None}
    def save_branding(s, business_name=None, logo=None, remove_logo=False, **_):
        def put(k, v): s.db.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (k, v))
        if business_name is not None:
            nm = str(business_name).strip(); nohtml(nm)
            if not nm or len(nm) > 60: raise AppError('اسم النشاط مطلوب (حتى 60 حرفًا)')
            put('business_name', nm)
        if logo:
            m = re.fullmatch(r'data:image/(png|jpeg|webp);base64,([A-Za-z0-9+/=]+)', str(logo))
            if not m or len(logo) > 700000: raise AppError('الشعار يجب أن يكون صورة PNG أو JPG أو WEBP أقل من 500KB')
            try: base64.b64decode(m.group(2), validate=True)
            except Exception: raise AppError('ملف الشعار تالف')
            put('logo', logo)
        if remove_logo: s.db.execute("DELETE FROM settings WHERE key='logo'")
        return {'ok': True}
    def change_password(s, username, old='', new=''):
        try: u = s.login(username=username, password=old)
        except AppError: raise AppError('كلمة المرور الحالية غير صحيحة')   # 400 وليس 401: الـ401 معناها انتهاء الجلسة وكانت تُخرج المستخدم لشاشة الدخول
        if len(new or '') < 8: raise AppError('كلمة المرور الجديدة 8 أحرف على الأقل')
        salt = secrets.token_hex(8); s.db.execute('UPDATE users SET salt=?, pw=? WHERE id=?', (salt, hpw(new, salt), u['id'])); return {'ok': True}
    def demo(s):
        if s.one('SELECT 1 v FROM items'): raise AppError('توجد بيانات بالفعل — البيانات التجريبية للنظام الفارغ فقط')
        names = {'برازيلي': 250, 'هندي': 300, 'أوغندي': 280}; bag = s.add_item(name='كيس 250 جم', type='packaging', min_qty=20); ro = {}
        for n, p in names.items():
            g = s.add_item(name=n, type='green', min_qty=2); s.create_purchase(supplier='مورد تجريبي', lines=[{'item_id': g, 'qty': 10, 'unit_price': p}], paid=10 * p, receive_now=True)
            s.roast(green_id=g, input_qty=2, output_qty=1.7, roast_level='medium'); ro[n] = s.one('SELECT id FROM items WHERE type="roasted" AND coffee=?', n)['id']
        s.create_purchase(supplier='مورد تعبئة', lines=[{'item_id': bag, 'qty': 100, 'unit_price': 3}], paid=300, receive_now=True)
        r = s.create_recipe('توليفة البيت', [{'item_id': ro['برازيلي'], 'grams': 200}, {'item_id': ro['هندي'], 'grams': 300}, {'item_id': ro['أوغندي'], 'grams': 500}])
        s.produce_blend(r, 1); blend = s.one('SELECT blend_item_id b FROM recipes WHERE id=?', r)['b']; s.pack(blend, 250, 2, bag)
        c = s.add_customer('عميل جملة'); pk = s.one("SELECT id FROM items WHERE type='packaged'")['id']
        s.sell(None, 'retail', [{'item_id': pk, 'qty': 1, 'price': 150}]); s.sell(c, 'wholesale', [{'item_id': blend, 'qty': 0.5, 'price': 300}], paid=100)
        s.add_expense('إيجار', 1000); return {'ok': True}


import html as _html
def make_xlsx(rep):
    """Minimal real .xlsx (zip of XML, right-to-left sheet) built with the standard library only."""
    import zipfile, io
    esc = lambda v: _html.escape(str(v), quote=False)
    col = lambda i: chr(65 + i)
    rows = [[c[0] for c in rep['cols']]] + rep['rows'] + ([rep['totals']] if rep['totals'] else [])
    body = ''
    for r, row in enumerate(rows, 1):
        cells = ''
        for i, v in enumerate(row):
            ref = f'{col(i)}{r}'
            cells += f'<c r="{ref}"><v>{v}</v></c>' if isinstance(v, (int, float)) and not isinstance(v, bool) else f'<c r="{ref}" t="inlineStr"><is><t>{esc(v)}</t></is></c>'
        body += f'<row r="{r}">{cells}</row>'
    parts = {
        '[Content_Types].xml': '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>',
        '_rels/.rels': '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        'xl/workbook.xml': '<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Report" sheetId="1" r:id="rId1"/></sheets></workbook>',
        'xl/_rels/workbook.xml.rels': '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
        'xl/worksheets/sheet1.xml': f'<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetViews><sheetView rightToLeft="1" workbookViewId="0"/></sheetViews><sheetData>{body}</sheetData></worksheet>'}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for k, v in parts.items(): z.writestr(k, v)
    return buf.getvalue()
def _doc(e, title, body, fmt='a4'):
    br = e.get_branding(); h = _html.escape
    logo = f'<img src="{br["logo"]}" style="max-height:60px;max-width:160px">' if br.get('logo') else ''
    css = ("body{font-family:'Segoe UI',Tahoma,sans-serif;margin:0;padding:14mm;color:#000;background:#fff;direction:rtl}h1{color:#0F6A62;margin:6px 0 2px;font-size:22px}.hd{display:flex;justify-content:space-between;align-items:center;border-bottom:3px solid #0F6A62;padding-bottom:8px}table{width:100%;border-collapse:collapse;margin-top:12px;font-size:13px}th,td{border-bottom:1px solid #999;padding:5px 6px;text-align:right}th{background:#f2f2f2}.n{direction:ltr;text-align:right}.tot td{font-weight:700}.ft{margin-top:18px;text-align:center;font-size:11px;color:#444;border-top:1px solid #999;padding-top:6px}@media print{.noprint{display:none}}"
           if fmt == 'a4' else "@page{size:80mm auto;margin:0}body{font-family:Tahoma,monospace;width:72mm;margin:0 auto;padding:3mm;color:#000;background:#fff;direction:rtl;font-size:12px}h1{font-size:15px;text-align:center;margin:4px 0;color:#000}.hd{text-align:center;border-bottom:1px dashed #000;padding-bottom:4px}table{width:100%;border-collapse:collapse;margin-top:6px}th,td{border-bottom:1px dashed #000;padding:2px;text-align:right;font-size:11px}.n{direction:ltr;text-align:right}.tot td{font-weight:700}.ft{margin-top:8px;text-align:center;font-size:10px}@media print{.noprint{display:none}}")
    return f'<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><title>{h(title)}</title><style>{css}</style></head><body><div class="hd"><div><b>{h(br["name"])}</b></div>{logo}</div><h1>{h(title)}</h1>{body}<div class="ft">Powered by MERQAN</div><p class="noprint" style="text-align:center"><button onclick="window.print()">طباعة / حفظ PDF</button></p><script>setTimeout(function(){{window.print()}},400)</script></body></html>'
def invoice_html(e, sale_id, fmt='a4'):
    d = e.sale_detail(id=sale_id); h = _html.escape; f2 = lambda v: f'{v:,.2f}'; fmt = 'a4' if fmt != '80' else '80'
    rows = ''.join(f'<tr><td>{h(l["name"])}</td><td class="n">{l["qty"]:g}</td><td class="n">{f2(l["price"])}</td><td class="n">{f2(l["total"])}</td></tr>' for l in d['lines'])
    tot = f'<tr><td colspan="3">الإجمالي قبل الخصم</td><td class="n">{f2(d["subtotal"])}</td></tr>' + (f'<tr><td colspan="3">الخصم</td><td class="n">{f2(d["discount"])}</td></tr>' if d['discount'] else '') + f'<tr class="tot"><td colspan="3">الصافي</td><td class="n">{f2(d["total"])}</td></tr><tr><td colspan="3">المدفوع</td><td class="n">{f2(d["paid"])}</td></tr>' + (f'<tr><td colspan="3">المتبقي على العميل</td><td class="n">{f2(d["total"] - d["paid"])}</td></tr>' if d['total'] > d['paid'] else '') + (f'<tr><td colspan="3">مرتجعات</td><td class="n">-{f2(d["returned_total"])}</td></tr>' if d['returned_total'] else '')
    meta = f'<p>رقم الفاتورة: <b>#{d["id"]}</b> — التاريخ: <span>{d["date"][8:]}/{d["date"][5:7]}/{d["date"][:4]}</span><br>العميل: {h(d["customer"] or "نقدي")} — النوع: {"تجزئة" if d["kind"] == "retail" else "جملة"}{" — <b>ملغاة</b>" if d["status"] != "confirmed" else ""}</p>'
    return _doc(e, f'فاتورة بيع #{d["id"]}', meta + f'<table><tr><th>الصنف</th><th>الكمية</th><th>السعر</th><th>الإجمالي</th></tr>{rows}{tot}</table>', fmt)
def report_html(e, rep):
    h = _html.escape
    def cell(v, t):
        if v == '' or v is None: return ''
        if t == 'd': return f'<span>{v[8:]}/{v[5:7]}/{v[:4]}</span>'
        if t in ('m',): return f'{v:,.2f}'
        if t == 'k': return f'{v:,.3f}'
        if t == 'p': return f'{v:,.1f}%'
        if t == 'g': return f'{v:,.3f}'.rstrip('0').rstrip('.')
        return h(str(v))
    head = ''.join(f'<th>{h(c[0])}</th>' for c in rep['cols'])
    body = ''.join('<tr>' + ''.join(f'<td class="{"n" if c[1] in "mkpgi" else ""}">{cell(v, c[1])}</td>' for v, c in zip(r, rep['cols'])) + '</tr>' for r in rep['rows'])
    tot = '<tr class="tot">' + ''.join(f'<td class="{"n" if c[1] in "mkpgi" else ""}">{cell(v, c[1])}</td>' for v, c in zip(rep['totals'], rep['cols'])) + '</tr>' if rep['totals'] else ''
    per = f'<p>الفترة: {rep["from"][8:]}/{rep["from"][5:7]}/{rep["from"][:4]} إلى {rep["to"][8:]}/{rep["to"][5:7]}/{rep["to"][:4]}</p>' if rep['ranged'] else ''
    return _doc(e, rep['title'], per + f'<table><tr>{head}</tr>{body}{tot}</table>')

def needs_migration(path):
    if not path.exists(): return False
    c = sqlite3.connect(str(path))
    try: cols = [r[1] for r in c.execute('PRAGMA table_info(items)')]; return bool(cols) and 'coffee' not in cols
    finally: c.close()
def migrate_v7(old_path, new_path):
    """Copies a v5-v7 database into the v8 fixed-point schema in a NEW file (the old file is never modified), then verifies totals."""
    old = sqlite3.connect(str(old_path)); old.row_factory = sqlite3.Row
    def rows(t):
        try: return [dict(r) for r in old.execute(f'SELECT * FROM {t}')]
        except sqlite3.OperationalError: return []
    n = ERP(str(new_path)); db = n.db; db.execute('BEGIN')
    def ins(t, d): db.execute(f"INSERT INTO {t}({','.join(d)}) VALUES({','.join('?' * len(d))})", list(d.values()))
    for r in rows('users'): ins('users', {k: r.get(k) for k in ('id', 'username', 'name', 'role', 'salt', 'pw')})
    for r in rows('audit'): ins('audit', {k: r.get(k) for k in ('id', 'user', 'action', 'detail', 'at')})
    for r in rows('settings'):
        if r['key'] != 'schema_version': db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)', (r['key'], r['value']))
    sup = {nm: db.execute('INSERT INTO suppliers(name) VALUES(?)', (nm,)).lastrowid for nm in sorted({(r.get('supplier') or '').strip() for r in rows('purchases')} - {''})}
    unit = {}
    for r in rows('items'):
        u = unit[r['id']] = r['unit']; sc = SC[u]; nm = r['name']; t = r['type']; coffee = level = origin = variant = ''
        if t == 'green': coffee = nm
        elif t == 'roasted':
            m = re.fullmatch(r'(.*) - محمص (فاتح|وسط|غامق)', nm)
            if m: coffee, level, origin = m[1], LV_KEY[m[2]], 'internal'
        elif t == 'ground':
            m = re.fullmatch(r'(.*) - محمص (فاتح|وسط|غامق) - مطحون (.*)', nm)
            if m: coffee, level, origin, variant = m[1], LV_KEY[m[2]], 'internal', m[3]
            else:
                m = re.fullmatch(r'(.*) - مطحون (.*)', nm)
                if m: coffee, variant = m[1], m[2]
        ins('items', dict(id=r['id'], name=nm, type=t, unit=u, qty=rint(D(r['qty']) * sc), value=rint(D(r['qty']) * D(r['avg_cost']) * M4), avg_cost=m_in(r['avg_cost']), min_qty=q_in(r.get('min_qty') or 0, u),
                          price_retail=m_in(r.get('price_retail') or 0), price_wholesale=m_in(r.get('price_wholesale') or 0), coffee=coffee, roast_level=level, origin=origin, variant=variant))
    for r in rows('purchases'): ins('purchases', dict(id=r['id'], supplier=r.get('supplier') or '', supplier_id=sup.get((r.get('supplier') or '').strip()), date=r['date'], notes=r.get('notes'), paid=m_in(r.get('paid') or 0)))
    for r in rows('purchase_lines'):
        u = unit[r['item_id']]; ins('purchase_lines', dict(id=r['id'], purchase_id=r['purchase_id'], item_id=r['item_id'], qty=q_in(r['qty'], u), unit_price=m_in(r['unit_price']), received_qty=q_in(r['received_qty'], u)))
    for r in rows('stock_moves'):
        u = unit[r['item_id']]; qb = r.get('qty_before'); qa = r.get('qty_after')
        ins('stock_moves', dict(id=r['id'], item_id=r['item_id'], qty=q_in(r['qty'], u), unit_cost=m_in(r['unit_cost']), value=m_in(r['value']), ref_type=r['ref_type'], ref_id=r['ref_id'], date=r['date'],
                                created_at=r.get('created_at'), qty_before=None if qb is None else q_in(qb, u), qty_after=None if qa is None else q_in(qa, u), user=r.get('user'), reason=r.get('reason')))
    for r in rows('roasting_batches'):
        inp = q_in(r['input_qty'], 'kg'); gc = m_in(r['green_cost'])
        ins('roasting_batches', dict(id=r['id'], idem=r.get('idem'), green_id=r['green_id'], roasted_id=r['roasted_id'], roast_level=r.get('roast_level'), date=r['date'], employee=r.get('employee'), notes=r.get('notes'),
                                      input_qty=inp, output_qty=q_in(r['output_qty'], 'kg'), loss_qty=q_in(r['loss_qty'], 'kg'), loss_pct=r['loss_pct'], green_avg=rdiv(gc * 1000, inp) if inp else 0,
                                      green_cost=gc, direct_cost=m_in(r['direct_cost']), total_cost=m_in(r['total_cost']), cost_per_kg=m_in(r['cost_per_kg'])))
    for r in rows('recipes'): ins('recipes', dict(id=r['id'], name=r['name'], blend_item_id=r['blend_item_id'], target_margin=r.get('target_margin')))
    for r in rows('recipe_lines'): ins('recipe_lines', dict(id=r['id'], recipe_id=r['recipe_id'], item_id=r['item_id'], grams=r['grams']))
    for r in rows('productions'):
        pk = r['kind'] == 'pack'; ins('productions', dict(id=r['id'], idem=r.get('idem'), kind=r['kind'], date=r['date'], ref_name=r.get('ref_name'), in_qty=q_in(r.get('in_qty') or 0, 'kg'),
                                                           out_qty=rint(D(r.get('out_qty') or 0)) if pk else q_in(r.get('out_qty') or 0, 'kg'), loss_qty=q_in(r.get('loss_qty') or 0, 'kg'),
                                                           total_cost=m_in(r.get('total_cost') or 0), cost_per_unit=m_in(r.get('cost_per_unit') or 0), detail=r.get('detail')))
    for r in rows('customers'): ins('customers', dict(id=r['id'], name=r['name'], phone=r.get('phone'), balance=m_in(r['balance'])))
    for r in rows('cash_moves'): ins('cash_moves', dict(id=r['id'], amount=m_in(r['amount']), ref_type=r['ref_type'], ref_id=r.get('ref_id'), date=r['date'], note=r.get('note')))
    for r in rows('sales'): ins('sales', dict(id=r['id'], idem=r.get('idem'), customer_id=r.get('customer_id'), kind=r['kind'], date=r['date'], subtotal=m_in(r.get('subtotal') or 0), discount=m_in(r.get('discount') or 0),
                                              total=m_in(r.get('total') or 0), paid=m_in(r.get('paid') or 0), cogs=m_in(r.get('cogs') or 0), status=r.get('status') or 'confirmed'))
    for r in rows('sale_lines'):
        u = unit[r['item_id']]; ins('sale_lines', dict(id=r['id'], sale_id=r['sale_id'], item_id=r['item_id'], qty=q_in(r['qty'], u), price=m_in(r['price']), cost_total=rint(D(r['qty']) * D(r['cost']) * M4)))
    for r in rows('expenses'): ins('expenses', dict(id=r['id'], date=r['date'], category=r['category'], amount=m_in(r['amount']), note=r.get('note')))
    for r in rows('adjustments'): ins('adjustments', dict(id=r['id'], item_id=r['item_id'], qty=q_in(r['qty'], unit[r['item_id']]), reason=r['reason'], user=r.get('user'), date=r['date']))
    db.execute('COMMIT')
    # verification: row counts, per-item quantities, and money totals must match the source
    for t in ('users', 'items', 'purchases', 'purchase_lines', 'stock_moves', 'roasting_batches', 'productions', 'customers', 'cash_moves', 'sales', 'sale_lines', 'expenses', 'adjustments'):
        if len(rows(t)) != n.val(f'SELECT COUNT(*) FROM {t}'): raise AppError(f'فشل التحقق من الترحيل: عدد سجلات {t}')
    for r in rows('items'):
        if n.item(r['id'])['qty'] != rint(D(r['qty']) * SC[r['unit']]): raise AppError('فشل التحقق من الترحيل: كمية صنف')
    for t, col, tol in (('cash_moves', 'amount', 0.02), ('customers', 'balance', 0.02), ('expenses', 'amount', 0.02)):
        if abs(sum(r[col] or 0 for r in rows(t)) - n.val(f'SELECT SUM({col}) FROM {t}') / M4) > tol: raise AppError(f'فشل التحقق من الترحيل: مجموع {t}')
    if abs(sum(r['qty'] * r['avg_cost'] for r in rows('items')) - n.val('SELECT SUM(value) FROM items') / M4) > 0.01 * max(1, len(rows('items'))): raise AppError('فشل التحقق من الترحيل: قيمة المخزون')
    n.db.close(); old.close()
def prepare_db(path):
    """Before opening the database: back it up; migrate older formats safely; keep a daily automatic backup."""
    (ROOT / 'backups').mkdir(exist_ok=True); ts = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    if needs_migration(path):
        pre = ROOT / 'backups' / f'pre_v8_{ts}.db'; shutil.copy2(path, pre); tmp = path.with_name(path.name + '.v8tmp')
        if tmp.exists(): tmp.unlink()
        try: migrate_v7(path, tmp)
        except Exception as ex:
            if tmp.exists(): tmp.unlink()
            raise SystemExit(f'تعذر ترحيل قاعدة البيانات ({ex}). بياناتك الأصلية لم تتغير، ونسخة منها في {pre}')
        os.replace(tmp, path)
    elif path.exists():
        ab = ROOT / 'backups' / f'auto_{today()}.db'
        if not ab.exists():
            src = sqlite3.connect(str(path)); dst = sqlite3.connect(str(ab)); src.backup(dst); dst.close(); src.close()
        for old in sorted((ROOT / 'backups').glob('auto_*.db'))[:-14]: old.unlink()

A = ('admin', 'accountant'); ALL = ('admin', 'accountant', 'employee')
ROUTES = {
 ('GET', '/api/items'): (ALL, lambda e, u, b: e.items()), ('GET', '/api/item-choices'): (ALL, lambda e, u, b: e.item_choices(**b)), ('POST', '/api/item-settings'): (A, lambda e, u, b: e.set_item_settings(**b)), ('GET', '/api/adjustments'): (A, lambda e, u, b: e.adjustments()),
 ('POST', '/api/adjust'): (A, lambda e, u, b: e.adjust(user=u['username'], **b)), ('GET', '/api/moves'): (ALL, lambda e, u, b: e.moves(**b)),
 ('GET', '/api/purchases'): (A, lambda e, u, b: e.purchases()), ('POST', '/api/purchases'): (A, lambda e, u, b: {'id': e.create_purchase(**b)}),
 ('POST', '/api/receive'): (A, lambda e, u, b: e.receive(b.get('line_id'), b.get('qty'))),
 ('GET', '/api/roasting'): (ALL, lambda e, u, b: e.batches()), ('POST', '/api/roasting'): (ALL, lambda e, u, b: e.roast(employee=u['name'] or u['username'], **b)),
 ('GET', '/api/recipes'): (ALL, lambda e, u, b: e.recipes()), ('POST', '/api/recipes'): (A, lambda e, u, b: {'id': e.create_recipe(**b)}),
 ('POST', '/api/produce'): (ALL, lambda e, u, b: e.produce_blend(**b)),
 ('POST', '/api/pack'): (ALL, lambda e, u, b: e.pack(**b)), ('GET', '/api/productions'): (ALL, lambda e, u, b: e.productions()),
 ('GET', '/api/customers'): (ALL, lambda e, u, b: e.customers()), ('POST', '/api/customers'): (ALL, lambda e, u, b: {'id': e.add_customer(**b)}),
 ('POST', '/api/customer-payment'): (A, lambda e, u, b: e.customer_payment(**b)),
 ('GET', '/api/sales'): (ALL, lambda e, u, b: e.sales()), ('POST', '/api/sales'): (ALL, lambda e, u, b: e.sell(**b)),
 ('POST', '/api/sales-cancel'): (A, lambda e, u, b: e.cancel_sale(**b)),
 ('GET', '/api/expenses'): (A, lambda e, u, b: e.expenses()), ('POST', '/api/expenses'): (A, lambda e, u, b: {'id': e.add_expense(**b)}),
 ('GET', '/api/dashboard'): (ALL, lambda e, u, b: e.dashboard(u['role'])),
 ('GET', '/api/users'): (('admin',), lambda e, u, b: e.users()), ('POST', '/api/users'): (('admin',), lambda e, u, b: {'id': e.add_user(**b)}),
 ('POST', '/api/produce-blend'): (ALL, lambda e, u, b: e.produce_custom_blend(**({k: v for k, v in b.items() if k not in ('margin_pct', 'price_retail', 'price_wholesale')} if u['role'] == 'employee' else b))),
 ('GET', '/api/purchases-due'): (A, lambda e, u, b: e.purchases_due()), ('POST', '/api/purchase-pay'): (A, lambda e, u, b: e.pay_purchase(**b)),
 ('GET', '/api/dashboard-sales'): (ALL, lambda e, u, b: e.sales_dashboard(u['role'])),
 ('GET', '/api/report-range'): (A, lambda e, u, b: e.report_range(**b)),
 ('GET', '/api/report-daily'): (A, lambda e, u, b: e.report_day(**b)),
 ('POST', '/api/item-update'): (A, lambda e, u, b: e.item_update(**b)), ('POST', '/api/customer-update'): (A, lambda e, u, b: e.customer_update(**b)),
 ('POST', '/api/supplier-save'): (A, lambda e, u, b: e.supplier_save(**b)), ('GET', '/api/supplier-statement'): (A, lambda e, u, b: e.supplier_statement(**b)), ('GET', '/api/customer-statement'): (A, lambda e, u, b: e.customer_statement(**b)),
 ('POST', '/api/user-update'): (('admin',), lambda e, u, b: e.user_update(actor=u['id'], **b)), ('GET', '/api/audit'): (('admin',), lambda e, u, b: e.audit_log(**b)),
 ('POST', '/api/roast-start'): (ALL, lambda e, u, b: e.start_roast(employee=u['name'] or u['username'], **b)), ('POST', '/api/roast-confirm'): (ALL, lambda e, u, b: e.confirm_roast(**b)), ('POST', '/api/roast-cancel'): (A, lambda e, u, b: e.cancel_roast(**b)),
 ('POST', '/api/purchase-cancel'): (A, lambda e, u, b: e.cancel_purchase(**b)), ('POST', '/api/production-cancel'): (A, lambda e, u, b: e.cancel_production(**b)), ('POST', '/api/sales-return'): (A, lambda e, u, b: e.return_sale(**b)),
 ('GET', '/api/sale'): (ALL, lambda e, u, b: e.sale_detail(**b)), ('GET', '/api/sales-search'): (ALL, lambda e, u, b: e.sales_search(**b)),
 ('POST', '/api/expense-update'): (A, lambda e, u, b: e.expense_update(**b)), ('POST', '/api/expense-cancel'): (A, lambda e, u, b: e.cancel_expense(**b)),
 ('GET', '/api/report'): (A, lambda e, u, b: e.report(**b)), ('GET', '/api/backups'): (('admin',), lambda e, u, b: e.backups()), ('POST', '/api/restore'): (('admin',), lambda e, u, b: e.restore(**b)),
 ('GET', '/api/suppliers'): (A, lambda e, u, b: e.suppliers()),
 ('POST', '/api/branding'): (A, lambda e, u, b: e.save_branding(**b)), ('POST', '/api/password'): (ALL, lambda e, u, b: e.change_password(u['username'], b.get('old'), b.get('new'))),
 ('POST', '/api/backup'): (('admin',), lambda e, u, b: e.backup()), ('POST', '/api/demo'): (('admin',), lambda e, u, b: e.demo()),
}
FAILS = {}
STATIC = {'/aura.css': ('aura.css', 'text/css; charset=utf-8'), '/app.css': ('app.css', 'text/css; charset=utf-8'), '/merqan-mark.svg': ('merqan-mark.svg', 'image/svg+xml'), '/merqan-mark-light.svg': ('merqan-mark-light.svg', 'image/svg+xml'), '/js/core.js': ('js/core.js', 'application/javascript; charset=utf-8'), '/js/ui.js': ('js/ui.js', 'application/javascript; charset=utf-8'), '/js/theme.js': ('js/theme.js', 'application/javascript; charset=utf-8'), '/js/brand.js': ('js/brand.js', 'application/javascript; charset=utf-8'), '/js/auth.js': ('js/auth.js', 'application/javascript; charset=utf-8'), '/js/license.js': ('js/license.js', 'application/javascript; charset=utf-8'), '/js/shell.js': ('js/shell.js', 'application/javascript; charset=utf-8'), '/js/shared.js': ('js/shared.js', 'application/javascript; charset=utf-8'), '/js/pages.js': ('js/pages.js', 'application/javascript; charset=utf-8'), '/js/app.js': ('js/app.js', 'application/javascript; charset=utf-8')}
# ---------------------------------------------------------------------------
# Licensing (offline, one activation per machine). See seller_tools/generate_license.py
# (kept OUTSIDE the program the customer receives) for how a license key is produced.
# ---------------------------------------------------------------------------
LICENSE_SECRET = bytes.fromhex('a49cd0ccf81a768fe6bb17b7bc22b2a6f211a97f40bc9dc596eddf38454e4631')
TRIAL_DAYS = 14
LIC = {}  # cached trial anchor for this run, set on first check
def device_code():
    """A short code identifying THIS Windows installation. Shown to the customer to send to the seller; a license key is only valid for the device_code it was made for."""
    bits = []
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\Cryptography') as k: bits.append(str(winreg.QueryValueEx(k, 'MachineGuid')[0]))
    except Exception: pass
    if not bits: bits = [str(uuid.getnode()), platform.node()]      # non-Windows / sandboxed fallback, e.g. for testing
    raw = hashlib.sha256('|'.join(bits).encode()).digest(); code = base64.b32encode(raw).decode().rstrip('=')[:16]
    return '-'.join(code[i:i + 4] for i in range(0, 16, 4))
def make_license_key(code):
    mac = hmac.new(LICENSE_SECRET, code.strip().upper().encode(), hashlib.sha256).digest(); key = base64.b32encode(mac).decode().rstrip('=')[:16]
    return '-'.join(key[i:i + 4] for i in range(0, 16, 4))
def license_valid(code, key): return hmac.compare_digest(make_license_key(code), str(key or '').strip().upper())
def is_licensed():
    try: return license_valid(device_code(), (ROOT / 'license.key').read_text(encoding='utf-8'))
    except Exception: return False
def _trial_sig(d): return hmac.new(LICENSE_SECRET, d.encode(), hashlib.sha256).hexdigest()
def _trial_read_file():
    try:
        d, sig = (ROOT / '.trial').read_text(encoding='utf-8').strip().split('|'); return d if hmac.compare_digest(_trial_sig(d), sig) else None
    except Exception: return None
def _trial_write_file(d):
    try: (ROOT / '.trial').write_text(f'{d}|{_trial_sig(d)}', encoding='utf-8')
    except Exception: pass
def _trial_read_reg():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\MerqanERP') as k: return str(winreg.QueryValueEx(k, 'first_run')[0])
    except Exception: return None
def _trial_write_reg(d):
    try:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r'Software\MerqanERP') as k: winreg.SetValueEx(k, 'first_run', 0, winreg.REG_SZ, d)
    except Exception: pass
def _trial_read_db(e):
    try: r = e.one("SELECT v FROM license_state WHERE k=\'first_run\'"); return r['v'] if r else None
    except Exception: return None
def _trial_write_db(e, d):
    try: e.db.execute("INSERT INTO license_state(k,v) VALUES(\'first_run\',?) ON CONFLICT(k) DO UPDATE SET v=?", (d, d)); e.db.commit()
    except Exception: pass
def trial_anchor(e):
    """The trial's first-seen date, taken from three independent places (a local file, the Windows registry, and the business database) so clearing any one of them does not restart the trial: the EARLIEST date found always wins, and a fresh install sets all three to today."""
    if 'anchor' in LIC: return LIC['anchor']
    found = [d for d in (_trial_read_file(), _trial_read_reg(), _trial_read_db(e)) if d]
    anchor = min(found) if found else datetime.date.today().isoformat()
    for w in (_trial_write_file, _trial_write_reg): w(anchor)
    _trial_write_db(e, anchor)
    LIC['anchor'] = anchor; return anchor
def trial_days_left(e):
    try: a = datetime.date.fromisoformat(trial_anchor(e))
    except Exception: return -1
    today = datetime.date.today()
    if today < a: return -1      # system clock was turned back: treat the trial as expired rather than extend it
    return TRIAL_DAYS - (today - a).days
LIC_ASSETS = re.compile(r'/fonts/[\w.-]+\.(woff2|ttf)|/merqan-mark(-light)?\.svg')
class H(http.server.BaseHTTPRequestHandler):
    erp = None
    def log_message(s, *a): pass
    def send(s, code, data, ctype='application/json; charset=utf-8', cookie=None, extra=None):
        b = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
        s.send_response(code); s.send_header('Content-Type', ctype); s.send_header('Content-Length', str(len(b))); s.send_header('Cache-Control', 'no-cache')
        if cookie: s.send_header('Set-Cookie', cookie)
        for k, v in (extra or []): s.send_header(k, v)
        s.end_headers(); s.wfile.write(b)
    def user(s):
        c = SimpleCookie(s.headers.get('Cookie') or ''); return s.erp.session_user(c['sid'].value) if 'sid' in c else None
    def handle_req(s, method):
        p, _, qs = s.path.partition('?'); e = s.erp
        try:
            b = {}
            if method == 'POST':
                try: b = json.loads(s.rfile.read(int(s.headers.get('Content-Length') or 0)) or b'{}')
                except ValueError: b = {}
            else: b = {k: v[0] for k, v in urllib.parse.parse_qs(qs).items()}
            if p == '/api/license/status': return s.send(200, {'licensed': is_licensed(), 'trial_days_left': None if is_licensed() else trial_days_left(e), 'device_code': device_code()})
            if (method, p) == ('POST', '/api/license/activate'):
                if not license_valid(device_code(), b.get('key')): raise AppError('مفتاح الترخيص غير صحيح لهذا الجهاز')
                (ROOT / 'license.key').write_text(str(b.get('key') or '').strip().upper(), encoding='utf-8'); e.audit('system', 'license_activate', '')
                return s.send(200, {'ok': 1})
            if not (is_licensed() or trial_days_left(e) > 0):
                asset = method == 'GET' and (p in ('/', '/index.html') or p in STATIC or LIC_ASSETS.fullmatch(p))
                if not asset: return s.send(402, {'error': 'يتطلب هذا النظام تفعيلًا', 'license_required': True})
            if method == 'GET':
                if p in ('/', '/index.html'): return s.send(200, (ROOT / 'public' / 'index.html').read_bytes(), 'text/html; charset=utf-8')
                if p in STATIC: return s.send(200, (ROOT / 'public' / STATIC[p][0]).read_bytes(), STATIC[p][1])
                m = re.fullmatch(r'/fonts/([\w.-]+\.(woff2|ttf))', p)
                if m:
                    fp = ROOT / 'fonts' / m[1]
                    return s.send(200, fp.read_bytes(), 'font/' + m[2]) if fp.is_file() else s.send(404, {'error': 'غير موجود'})
                if p == '/api/branding': return s.send(200, e.get_branding())
                if p == '/api/login-users': return s.send(200, e.q("SELECT username,role,name FROM users ORDER BY CASE role WHEN 'admin' THEN 0 WHEN 'accountant' THEN 1 ELSE 2 END, username"))
            if (method, p) == ('POST', '/api/login'):
                key = (s.client_address[0], str(b.get('username', ''))); now = _time.time(); L = [t for t in FAILS.get(key, []) if now - t < 300]; FAILS[key] = L
                if len(L) >= 5: return s.send(429, {'error': 'تم قفل الدخول 5 دقائق بعد 5 محاولات خاطئة'})
                try: u = e.login(**b)
                except AppError: FAILS[key].append(now); raise
                FAILS.pop(key, None); t = e.session_new(u); ACTOR.name = u['username']; e.audit(u['username'], 'login')
                return s.send(200, u, cookie=f'sid={t}; Path=/; HttpOnly; SameSite=Strict')
            if (method, p) == ('POST', '/api/logout'):
                ck = SimpleCookie(s.headers.get('Cookie') or '')
                if 'sid' in ck: e.session_end(ck['sid'].value)
                return s.send(200, {'ok': 1}, cookie='sid=; Path=/; Max-Age=0')
            u = s.user()
            if p == '/api/me': return s.send(200, u) if u else s.send(401, {'error': 'غير مسجل'})
            if method == 'GET' and (p.startswith('/invoice/') or p in ('/report-print', '/report.xlsx')):
                if not u: return s.send(401, '<meta charset="utf-8">سجّل الدخول أولًا'.encode(), 'text/html; charset=utf-8')
                m = re.fullmatch(r'/invoice/(\d+)', p)
                if m: return s.send(200, invoice_html(e, int(m[1]), b.get('fmt', 'a4')).encode(), 'text/html; charset=utf-8')
                if p.startswith('/invoice/'): return s.send(404, {'error': 'غير موجود'})
                if u['role'] not in A: return s.send(403, '<meta charset="utf-8">ليست لديك صلاحية'.encode(), 'text/html; charset=utf-8')
                rp = e.report(**{k: b.get(k) for k in ('kind', 'date_from', 'date_to')})
                if p == '/report.xlsx': return s.send(200, make_xlsx(rp), 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', extra=[('Content-Disposition', 'attachment; filename="report.xlsx"')])
                return s.send(200, report_html(e, rp).encode(), 'text/html; charset=utf-8')
            route = ROUTES.get((method, p))
            if not route: return s.send(404, {'error': 'غير موجود'})
            if not u: return s.send(401, {'error': 'سجّل الدخول أولًا'})
            if u['role'] not in route[0]: return s.send(403, {'error': 'ليست لديك صلاحية لهذه العملية'})
            ACTOR.name = u['username']
            with LOCK:   # whole handler is serialized on the single DB connection (prevents random 401/500 under parallel requests)
                r = route[1](e, u, b)
                if method == 'POST': e.audit(u['username'], p, {k: v for k, v in b.items() if k not in ('password', 'old', 'new', 'logo')})
            return s.send(200, strip(r) if u['role'] == 'employee' else r)
        except AppError as x: s.send(x.code, {'error': str(x)})
        except Exception as x: print('ERROR', repr(x)); s.send(500, {'error': 'حدث خطأ غير متوقع'})
    def do_GET(s): s.handle_req('GET')
    def do_POST(s): s.handle_req('POST')
class Srv(socketserver.ThreadingMixIn, http.server.HTTPServer): daemon_threads = True; allow_reuse_address = True
def main():
    dbp = ROOT / 'coffee_erp.db'; prepare_db(dbp)
    e = H.erp = ERP(str(dbp))
    if not e.users():
        for name, role, label, fn in (('admin', 'admin', 'المدير', 'FIRST_LOGIN.txt'), ('employee', 'employee', 'الموظف', 'EMPLOYEE_LOGIN.txt')):
            pw = secrets.token_urlsafe(9); e.add_user(name, pw, role, label); (ROOT / fn).write_text(f'username: {name}\npassword: {pw}\n', encoding='utf-8')
    url = f'http://localhost:{PORT}'; print('MERQAN ERP v18\nOpen:', url, '\nLogin details: FIRST_LOGIN.txt (admin) and EMPLOYEE_LOGIN.txt\nKeep this window open. Close it to stop the system.')
    try: webbrowser.open(url)
    except Exception: pass
    lan = (ROOT / 'LAN_ON.txt').exists()
    if lan:
        import socket
        try: sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); sk.connect(('10.255.255.255', 1)); print('LAN access ON  ->  http://%s:%d' % (sk.getsockname()[0], PORT)); sk.close()
        except Exception: print('LAN access ON')
    with Srv(('0.0.0.0' if lan else '127.0.0.1', PORT), H) as srv:
        try: srv.serve_forever()
        except KeyboardInterrupt: pass
if __name__ == '__main__': main()
