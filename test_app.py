import unittest, sqlite3, os, tempfile
import app
from app import ERP, AppError, ROUTES, strip, m_out, M4

def raw(e, name): return e.one('SELECT * FROM items WHERE name=?', name)
def legacy_grind(e, item_id, in_qty):
    """What the removed standalone grind used to write (pre-v28 databases): a grind production + 1:1 transfer onto a separate ground item."""
    def run():
        src = e.item(item_id); q = app.posq(in_qty, 'kg', 'q'); dst = e.coffee_item('ground', src['coffee'] or src['name'], src['roast_level'], src['origin'])
        pid = e.db.execute("INSERT INTO productions(idem,kind,date,ref_name) VALUES(?,?,?,?)", (None, 'grind', app.today(), src['name'])).lastrowid
        v = e.move(src['id'], -q, 'grind', pid, app.today()); e.move(dst, q, 'grind', pid, app.today(), value=v)
        e.db.execute('UPDATE productions SET in_qty=?,out_qty=?,loss_qty=0,total_cost=?,cost_per_unit=? WHERE id=?', (q, q, v, app.rdiv(v * 1000, q), pid))
        return e._pr(e.one('SELECT * FROM productions WHERE id=?', pid))
    return e.tx(run)
class Base(unittest.TestCase):
    def setUp(self): self.e = ERP()
    def buy(self, name, kg, price, **kw):
        return self.e.create_purchase(lines=[{'new_name': name, 'new_type': kw.pop('type', 'green'), 'qty': kg, 'unit_price': price, **kw}], receive_now=True)
    def it(self, **kw):
        return self.e.one('SELECT * FROM items WHERE ' + ' AND '.join(f'{k}=?' for k in kw), *kw.values())
    def inv_value(self): return self.e.val('SELECT SUM(value) FROM items')

class TestRequiredScenario(Base):
    def test_full_cycle_exact(self):
        e = self.e; self.buy('برازيلي', 100, 300)
        g = self.it(type='green'); self.assertEqual((g['qty'], g['value']), (100000, 300000000))
        b = e.roast(green_id=g['id'], input_qty=100, output_qty=85, direct_cost=1000, roast_level='medium')
        self.assertEqual((b['loss_qty'], b['green_cost'], b['total_cost']), (15, 30000, 31000)); self.assertEqual(b['cost_per_kg'], 364.7059); self.assertEqual(b['green_avg'], 300)
        r = self.it(type='roasted'); self.assertEqual((self.it(type='green')['qty'], r['qty'], r['value'], r['avg_cost'], r['origin']), (0, 85000, 310000000, 3647059, 'internal'))
        s = e.sell(lines=[{'item_id': r['id'], 'qty': 0.5, 'price': 450, 'ground': True}])        # v28: sold ground = deducted from the whole-bean item, once, at its own cost
        self.assertEqual((s['total'], s['cogs']), (225, 182.3529)); self.assertEqual(round(s['total'] - s['cogs'], 4), 42.6471)
        q = {i['type']: i['qty'] for i in e.items()}; self.assertEqual((q['green'], q['roasted']), (0, 84.5)); self.assertNotIn('ground', q)
        self.assertEqual(e.val("SELECT COUNT(*) FROM items WHERE type='ground'"), 0); self.assertEqual(e.val("SELECT COUNT(*) FROM productions WHERE kind='grind'"), 0)
        self.assertEqual(self.inv_value() + int(round(s['cogs'] * M4)), 310000000)       # inventory + COGS == production cost, to the last 1/10000
        f = e.dashboard('admin')['fin']; self.assertEqual((f['sales_month'], f['gross'], f['inventory_value']), (225, 42.6471, m_out(self.inv_value())))

class TestPurchasing(Base):
    def test_weighted_average_and_precision(self):
        self.buy('برازيلي', 100, 300); self.buy('برازيلي', 100, 320); g = self.it(type='green'); self.assertEqual((g['qty'], g['value'], g['avg_cost']), (200000, 620000000, 3100000))
        self.buy('كولومبي', 0.125, 333.33); c = self.it(name='كولومبي'); self.assertEqual((c['qty'], c['value']), (125, 416663))   # 0.125kg * 333.33 = 41.6663
    def test_ready_roasted_merges_with_home_roasted_of_same_level(self):     # was: kept apart from home roasted (rule changed on request in v26)
        self.buy('برازيلي', 50, 300); g = self.it(type='green'); self.e.roast(green_id=g['id'], input_qty=10, output_qty=8.5, roast_level='medium')
        self.buy('برازيلي', 20, 400, type='roasted', new_level='medium'); self.buy('برازيلي', 10, 430, type='roasted', new_level='medium'); self.buy('برازيلي', 5, 380, type='roasted', new_level='dark')
        rs = {(r['roast_level'], r['origin']): r for r in self.e.q("SELECT * FROM items WHERE type='roasted'")}
        self.assertEqual(set(rs), {('medium', 'internal'), ('dark', 'internal')})                                  # same level -> one item; a different level stays separate
        m = rs[('medium', 'internal')]; self.assertEqual((m['qty'], m['value']), (38500, 15300 * M4)); self.assertEqual(m['avg_cost'], app.rdiv(m['value'] * 1000, m['qty']))   # 8.5kg home-roasted + 20kg + 10kg bought
        self.assertEqual(rs[('dark', 'internal')]['qty'], 5000)
        legacy_grind(self.e, m['id'], 5); self.assertEqual(self.it(type='ground')['origin'], 'internal')
    def test_supplier_date_and_duplicates(self):
        g = self.e.add_item(name='هندي', type='green'); p = self.e.create_purchase(supplier_new='مورد 1', date='2026-01-05', lines=[{'item_id': g, 'qty': 10, 'unit_price': 100}], receive_now=True, idem='k1')
        self.assertEqual(self.e.create_purchase(supplier_new='مورد 1', lines=[{'item_id': g, 'qty': 10, 'unit_price': 100}], receive_now=True, idem='k1'), p)   # duplicate click
        self.assertEqual(self.it(name='هندي')['qty'], 10000); self.assertEqual(self.e.suppliers()[0]['name'], 'مورد 1'); self.assertEqual(self.e.purchases()[0]['date'], '2026-01-05')
        self.assertEqual(self.e.moves(item_id=g)[0]['date'], '2026-01-05')
        with self.assertRaises(AppError): self.e.create_purchase(date='2999-01-01', lines=[{'item_id': g, 'qty': 1, 'unit_price': 1}])
        with self.assertRaises(AppError): self.e.create_purchase(lines=[{'item_id': g, 'qty': 0, 'unit_price': 1}])
    def test_credit_payment_and_payables(self):
        self.e.create_purchase(supplier='م', lines=[{'new_name': 'كريمر', 'new_type': 'other', 'new_unit': 'kg', 'qty': 10, 'unit_price': 50}], paid=100, receive_now=True)
        d = self.e.purchases_due(); self.assertEqual((d[0]['total'], d[0]['due']), (500, 400)); self.assertEqual(self.e.dashboard('admin')['fin']['payables'], 400)
        for bad in (401, 0): 
            with self.assertRaises(AppError): self.e.pay_purchase(d[0]['id'], bad)
        self.e.pay_purchase(d[0]['id'], 400); self.assertEqual(self.e.purchases_due(), []); self.assertEqual(self.e.dashboard('admin')['fin']['cash'], -500)
    def test_partial_receiving_later(self):
        g = self.e.add_item(name='هندي', type='green'); self.e.create_purchase(lines=[{'item_id': g, 'qty': 10, 'unit_price': 100}]); lid = self.e.purchases()[0]['line_id']
        self.assertEqual(self.it(name='هندي')['qty'], 0); self.e.receive(lid, 4)
        with self.assertRaises(AppError): self.e.receive(lid, 7)
        self.e.receive(lid, 6); self.assertEqual(self.it(name='هندي')['qty'], 10000)

class TestOperations(Base):
    def setUp(self):
        super().setUp(); self.buy('برازيلي', 100, 300); self.g = self.it(type='green')['id']
    def test_insufficient_stock_rolls_back(self):
        before = self.e.items()
        with self.assertRaises(AppError): self.e.roast(green_id=self.g, input_qty=101, output_qty=80, roast_level='dark')
        self.assertEqual(before, self.e.items()); self.assertEqual(self.e.batches(), [])
    def test_roast_rules_and_duplicates(self):
        with self.assertRaises(AppError): self.e.roast(green_id=self.g, input_qty=10, output_qty=8)              # level required
        with self.assertRaises(AppError): self.e.roast(green_id=self.g, input_qty=10, output_qty=11, roast_level='light')
        with self.assertRaises(AppError): self.e.roast(green_id=self.g, input_qty=-1, output_qty=1, roast_level='light')
        a = self.e.roast(green_id=self.g, input_qty=10, output_qty=8.5, roast_level='light', idem='z'); b = self.e.roast(green_id=self.g, input_qty=10, output_qty=8.5, roast_level='light', idem='z')
        self.assertTrue(b['duplicate']); self.assertEqual(self.it(type='green')['qty'], 90000)
        self.e.roast(green_id=self.g, input_qty=10, output_qty=8.5, roast_level='dark'); self.assertEqual(len(self.e.q("SELECT 1 FROM items WHERE type='roasted'")), 2)   # levels never mixed
    def test_there_is_no_standalone_grind_any_more(self):
        self.assertFalse(hasattr(self.e, 'grind')); self.assertNotIn(('POST', '/api/grind'), ROUTES)
        self.e.roast(green_id=self.g, input_qty=10, output_qty=8, roast_level='medium'); r = self.it(type='roasted')['id']; s = self.e.sell(lines=[{'item_id': r, 'qty': 0.5, 'price': 450, 'ground': True}], idem='g1')
        self.assertTrue(self.e.sell(lines=[{'item_id': r, 'qty': 0.5, 'price': 450, 'ground': True}], idem='g1')['duplicate']); self.assertEqual(self.it(type='roasted')['qty'], 7500)       # deducted once
        with self.assertRaises(AppError): self.e.sell(lines=[{'item_id': r, 'qty': 99, 'price': 450, 'ground': True}])                                                              # stock is checked on the whole-bean item
    def test_packaging_never_adds_bag_cost(self):
        self.e.roast(green_id=self.g, input_qty=10, output_qty=8, roast_level='medium'); r = self.it(type='roasted'); self.buy('كيس', 100, 3, type='packaging')
        bag = self.it(type='packaging')['id']; cpk = r['avg_cost']
        p = self.e.pack(item_id=r['id'], size_g=250, count=4, material_id=bag)
        pk = self.it(type='packaged'); self.assertEqual(pk['qty'], 4); self.assertEqual(pk['value'], cpk)           # exactly 1 kg of coffee at 375 EGP/kg: no bag cost inside
        self.assertEqual(p['total_cost'], 375); self.assertEqual(p['cost_per_unit'], 93.75)
        self.assertEqual(self.it(type='roasted')['qty'], 7000); self.assertEqual(self.it(type='packaging')['qty'], 96)
        self.assertEqual(self.e.one("SELECT amount FROM expenses WHERE category='مواد تعبئة مستهلكة'")['amount'], 12 * M4)       # 4 bags x 3 EGP, as an expense only
        self.e.pack(item_id=r['id'], size_g=100, count=2)                                                              # no bag item at all is fine
        self.assertEqual(self.it(type='roasted')['qty'], 6800)
    def test_sale_rules_cancel_and_duplicates(self):
        self.e.roast(green_id=self.g, input_qty=10, output_qty=8, roast_level='medium'); r = self.it(type='roasted'); c = self.e.add_customer('عميل')
        with self.assertRaises(AppError): self.e.sell(lines=[{'item_id': r['id'], 'qty': 9, 'price': 400}])
        with self.assertRaises(AppError): self.e.sell(lines=[{'item_id': r['id'], 'qty': 1, 'price': 400}], paid=10)
        before = self.e.items(); cash = self.e.dashboard('admin')['fin']['cash']
        s = self.e.sell(customer_id=c, lines=[{'item_id': r['id'], 'qty': 2.125, 'price': 400}], discount=5, paid=300, idem='s1'); self.assertEqual((s['subtotal'], s['total']), (850, 845))
        self.assertTrue(self.e.sell(customer_id=c, lines=[{'item_id': r['id'], 'qty': 2.125, 'price': 400}], idem='s1')['duplicate']); self.assertEqual(self.e.customers()[0]['balance'], 545)
        self.e.cancel_sale(s['id']); self.assertEqual(before, self.e.items()); self.assertEqual(self.e.customers()[0]['balance'], 0); self.assertEqual(self.e.dashboard('admin')['fin']['cash'], cash)
        with self.assertRaises(AppError): self.e.cancel_sale(s['id'])
    def test_adjustment_with_reason(self):
        with self.assertRaises(AppError): self.e.adjust(self.g, -1, '')
        self.e.adjust(self.g, -2.5, 'تلف', 'ali'); g = self.it(type='green'); self.assertEqual((g['qty'], g['value']), (97500, 292500000))
        self.e.adjust(self.g, 1, 'جرد', 'ali'); self.assertEqual(self.it(type='green')['qty'], 98500)
        with self.assertRaises(AppError): self.e.adjust(self.g, -1000, 'x')
        self.assertEqual(len(self.e.adjustments()), 2)

class TestBlends(Base):
    def test_recipe_in_grams_and_production(self):
        ids = {}
        for n, c in [('برازيلي', 300), ('إندونيسي', 250), ('هندي', 280), ('أوغندي', 200)]:
            self.buy(n, 5, c, type='roasted', new_level='medium'); ids[n] = self.it(coffee=n, type='roasted')['id']
        lines = [{'item_id': ids[n], 'grams': g} for n, g in [('برازيلي', 200), ('إندونيسي', 100), ('هندي', 300), ('أوغندي', 400)]]; moves = len(self.e.moves())
        self.e.create_recipe('توليفة', lines, margin_pct=20); r = self.e.recipes()[0]
        self.assertEqual((r['total_g'], r['total_cost'], r['cost_per_kg'], r['suggested_price']), (1000, 249, 249, 311.25)); self.assertEqual(moves, len(self.e.moves()))
        for bad in ([{'item_id': ids['هندي'], 'grams': 0}], [{'item_id': ids['هندي'], 'grams': 5}, {'item_id': ids['هندي'], 'grams': 5}]):
            with self.assertRaises(AppError): self.e.create_recipe('x', bad)
        p = self.e.produce_custom_blend('بلند', lines, extra=15, idem='b1'); self.assertEqual(self.it(name='بلند')['qty'], 1000); self.assertEqual(p['total_cost'], 264)
        self.assertEqual(self.it(coffee='هندي', type='roasted')['qty'], 4700); self.assertTrue(self.e.produce_custom_blend('بلند', lines, idem='b1')['duplicate'])
        with self.assertRaises(AppError): self.e.produce_custom_blend('كبيرة', [{'item_id': ids['هندي'], 'grams': 99999}])

class TestSecurity(Base):
    def test_roles_stripping_branding_password(self):
        for r in (('GET', '/api/purchases'), ('POST', '/api/receive'), ('POST', '/api/purchases'), ('GET', '/api/expenses'), ('POST', '/api/sales-cancel')): self.assertNotIn('employee', ROUTES[r][0])
        self.buy('برازيلي', 1, 300); self.assertNotIn('avg_cost', strip(self.e.items())[0]); self.assertNotIn('fin', self.e.dashboard('employee'))
        self.e.save_branding(business_name='محمصة النخبة'); self.assertEqual(self.e.get_branding()['name'], 'محمصة النخبة')
        with self.assertRaises(AppError): self.e.save_branding(logo='data:text/html;base64,AAAA')
        self.e.add_user('u1', 'password1', 'employee'); self.e.change_password('u1', 'password1', 'newpassword'); self.e.login('u1', 'newpassword')
        for bad in (lambda: self.e.add_item(name='<b>x</b>', type='green'), lambda: self.e.add_customer('<i>'), lambda: self.e.add_expense('<x>', 5), lambda: self.e.create_purchase(supplier='<s>', lines=[{'new_name': 'a', 'qty': 1, 'unit_price': 1}])):
            with self.assertRaises(AppError): bad()

V7 = '/home/claude/CoddyMasterERP_Roasted_7/app.py'   # only available on the development machine

class TestMigration(unittest.TestCase):
    @unittest.skipUnless(os.path.exists(V7), 'v7 source not available here')
    def test_v7_database_migrates_without_losing_anything(self):
        src = open(V7, encoding='utf-8').read(); d = tempfile.mkdtemp(); ns = {'__name__': 'v7'}
        exec(compile(src.replace('ROOT = Path(__file__).resolve().parent', f"ROOT = Path({d!r})"), 'v7', 'exec'), ns)
        old = os.path.join(d, 'old.db'); e7 = ns['ERP'](old); e7.demo(); e7.create_purchase(supplier='مورد قديم', lines=[{'new_name': 'بن فرنساوي', 'new_type': 'green', 'qty': 7, 'unit_price': 123.45}], receive_now=True)
        before = {r['name']: (r['qty'], r['avg_cost']) for r in e7.items()}; cash7 = e7.dashboard('admin')['fin']['cash']; e7.db.close()
        new = os.path.join(d, 'new.db'); app.migrate_v7(__import__('pathlib').Path(old), __import__('pathlib').Path(new)); e8 = ERP(new)
        after = {r['name']: (r['qty'], r['avg_cost']) for r in e8.items()}
        self.assertEqual(set(before), set(after))
        for n in before: self.assertAlmostEqual(before[n][0], after[n][0], places=3); self.assertAlmostEqual(before[n][1], after[n][1], places=2)
        self.assertAlmostEqual(cash7, e8.dashboard('admin')['fin']['cash'], places=1); self.assertEqual(len(e8.suppliers()), 3)
        rr = e8.one("SELECT * FROM items WHERE name='برازيلي - محمص وسط'"); self.assertEqual((rr['coffee'], rr['roast_level'], rr['origin']), ('برازيلي', 'medium', 'internal'))
        self.assertTrue(e8.sales() and e8.batches()); e8.create_purchase(lines=[{'item_id': rr['id'] - 1 if False else e8.one("SELECT id FROM items WHERE type='green'")['id'], 'qty': 1, 'unit_price': 10}], receive_now=True)
        self.assertEqual(e8.one("SELECT sql FROM sqlite_master WHERE name='items'")['sql'].count("'other'"), 1)

class TestMixes(Base):
    def setUp(self):
        super().setUp(); self.buy('برازيلي', 20, 300); g = self.it(type='green')['id']; self.e.roast(green_id=g, input_qty=10, output_qty=8, roast_level='medium')
        self.buy('كريمر', 5, 100, type='other', new_unit='kg'); self.buy('حليب بودرة', 4, 200, type='other', new_unit='kg'); self.buy('ملعقة', 100, 1, type='other', new_unit='piece')
        self.roasted = self.it(type='roasted')['id']; self.cr = self.it(name='كريمر')['id']; self.mk = self.it(name='حليب بودرة')['id']
    def test_french_mix_with_creamer_and_milk(self):
        lines = [{'item_id': self.roasted, 'grams': 700}, {'item_id': self.cr, 'grams': 200}, {'item_id': self.mk, 'grams': 100}]
        p = self.e.produce_custom_blend('قهوة فرنساوي', lines, kind='mix', extra=10, idem='m1')
        self.assertEqual(p['kind'], 'mix'); m = self.it(name='قهوة فرنساوي'); self.assertEqual((m['type'], m['origin'], m['qty']), ('blend', 'mix', 1000))
        self.assertEqual((self.it(type='roasted')['qty'], self.it(name='كريمر')['qty'], self.it(name='حليب بودرة')['qty']), (7300, 4800, 3900))
        cost = 0.7 * 375 + 0.2 * 100 + 0.1 * 200 + 10; self.assertAlmostEqual(p['total_cost'], cost, places=3); self.assertEqual(m['value'], int(round(p['total_cost'] * M4)))
        self.assertTrue(self.e.produce_custom_blend('قهوة فرنساوي', lines, kind='mix', idem='m1')['duplicate'])
        r = [x for x in self.e.recipes() if x['name'] == 'قهوة فرنساوي'][0]; self.assertEqual((r['kind'], len(r['lines'])), ('mix', 3)); self.assertEqual({l['type'] for l in r['lines']}, {'roasted', 'other'})
        s = self.e.sell(lines=[{'item_id': m['id'], 'qty': 0.25, 'price': 500}]); self.assertEqual(s['total'], 125)             # sold like any product
        self.e.pack(item_id=m['id'], size_g=250, count=2)
        with self.assertRaises(AppError): self.e.sell(lines=[{'item_id': m['id'], 'qty': 0.1, 'price': 500, 'ground': True}])      # a mix is not ground
    def test_rules(self):
        c = {'item_id': self.cr, 'grams': 100}; before = self.e.items()
        with self.assertRaises(AppError): self.e.produce_custom_blend('توليفة', [{'item_id': self.roasted, 'grams': 100}, c], kind='blend')       # blends stay coffee-only
        with self.assertRaises(AppError): self.e.produce_custom_blend('خلطة', [{'item_id': self.it(name='ملعقة')['id'], 'grams': 100}], kind='mix')   # piece items can't be weighed in grams
        with self.assertRaises(AppError): self.e.produce_custom_blend('خلطة', [c, {'item_id': self.cr, 'grams': 50}], kind='mix')                  # duplicate ingredient
        with self.assertRaises(AppError): self.e.produce_custom_blend('خلطة', [{'item_id': self.cr, 'grams': 99999}], kind='mix')                  # not enough creamer
        self.assertEqual(before, self.e.items()); moves = len(self.e.moves())
        self.e.create_recipe('خلطة حفظ', [c, {'item_id': self.roasted, 'grams': 400}], kind='mix'); self.assertEqual(moves, len(self.e.moves()))
        with self.assertRaises(AppError): self.e.create_recipe('خلطة حفظ', [{'item_id': self.roasted, 'grams': 400}], kind='blend')                  # name belongs to a mix
    def test_v8_database_gets_recipe_kind_column(self):
        d = tempfile.mkdtemp(); p = os.path.join(d, 'v8.db'); db = sqlite3.connect(p); db.executescript(app.SCHEMA.replace(", kind TEXT NOT NULL DEFAULT 'blend'", "")); db.commit(); db.close()
        e = ERP(p); self.assertIn('kind', [r[1] for r in e.db.execute('PRAGMA table_info(recipes)')])

class TestLogDates(Base):
    def test_bad_dates_rejected(self):
        for bad in ('7/11/2026', '2026-1-1', 'abc'):
            with self.assertRaises(AppError): self.e.moves(date_from=bad)
        self.assertEqual(self.e.moves(date_from='2026-01-01', date_to='2026-12-31'), [])

class TestDailyReport(Base):
    def test_day_report_matches_transactions(self):
        e = self.e; self.buy('برازيلي', 100, 300); g = self.it(type='green')['id']; e.roast(green_id=g, input_qty=100, output_qty=85, direct_cost=1000, roast_level='medium')
        r = self.it(type='roasted')['id']
        s = e.sell(lines=[{'item_id': r, 'qty': 0.5, 'price': 450, 'ground': True}]); e.add_expense('إيجار', 50); e.pack(item_id=r, size_g=250, count=4)
        rep = e.report_day(); d = rep['day']
        self.assertEqual((d['sales'], d['cogs'], d['gross'], d['expenses'], d['net'], d['purchases'], d['invoices']), (225, 182.3529, 42.6471, 50, -7.3529, 30000, 1))
        self.assertEqual((d['roast_batches'], d['roast_in'], d['roast_out'], d['roast_loss']), (1, 100, 85, 15)); self.assertNotIn('ground', d); self.assertNotIn('packs', d)      # v28: no grinding / packing figures in the reports
        self.assertEqual((d['cash_in'], d['cash_out']), (225, 50))   # the purchase was on credit: only the expense left the till; self.assertEqual(len(rep['rows']), 31); self.assertEqual(rep['totals']['sales'], 225); self.assertEqual(rep['rows'][1]['sales'], 0)
        e.cancel_sale(s['id']); d = e.report_day()['day']; self.assertEqual((d['sales'], d['cogs'], d['invoices']), (0, 0, 0)); self.assertEqual((d['cash_in'], d['cash_out']), (225, 275))     # cancelled sales never count; the cash reversal stays visible as an entry
        self.assertEqual(e.report_day(date='2020-01-01', days=3)['rows'][0]['date'], '2020-01-01'); self.assertEqual(len(e.report_day(days=500)['rows']), 92)
        for bad in ('x', '2999-01-01'):
            with self.assertRaises(AppError): e.report_day(date=bad)
        self.assertNotIn('employee', ROUTES[('GET', '/api/report-daily')][0])

class TestSalesDashboard(Base):
    def test_percentages_and_shares(self):
        import datetime
        e = self.e; self.buy('برازيلي', 100, 300); g = self.it(type='green')['id']; e.roast(green_id=g, input_qty=100, output_qty=85, roast_level='medium'); r = self.it(type='roasted')['id']
        e.pack(item_id=r, size_g=250, count=4); pk = self.it(type='packaged')['id']
        e.sell(lines=[{'item_id': r, 'qty': 0.5, 'price': 450, 'ground': True}]); e.sell(lines=[{'item_id': pk, 'qty': 3, 'price': 75}], kind='wholesale')          # 225 ground + 225 packaged
        td = datetime.date.today(); y = td - datetime.timedelta(days=1); pl = td.replace(day=1) - datetime.timedelta(days=1); p0 = pl.replace(day=1)
        ins = lambda d, tot, kind='retail': e.db.execute("INSERT INTO sales(kind,date,subtotal,discount,total,paid,cogs,status) VALUES(?,?,?,0,?,?,0,'confirmed')", (kind, d.isoformat(), tot * M4, tot * M4, tot * M4))
        ins(y, 90); ins(p0, 200); e.db.execute("INSERT INTO sales(kind,date,subtotal,discount,total,paid,cogs,status) VALUES('retail',?,?,0,?,?,0,'cancelled')", (td.isoformat(), 999 * M4, 999 * M4, 999 * M4))
        d = e.sales_dashboard('admin'); self.assertEqual((d['today']['sales'], d['today']['invoices'], d['today']['prev'], d['today']['pct']), (450, 2, 90, 400.0))       # cancelled 999 ignored
        cur = 450 + (90 if y.month == td.month else 0); self.assertEqual(d['month']['sales'], cur); self.assertEqual(d['month']['pct'], round((cur - 200) * 100 / 200, 1))
        self.assertEqual(sorted(c['label'] for c in d['categories']), ['بن مطحون', 'عبوات جاهزة']); self.assertEqual({c['label']: c['pct'] for c in d['categories']}, {'بن مطحون': 50.0, 'عبوات جاهزة': 50.0})
        self.assertAlmostEqual(sum(k['pct'] for k in d['kinds']), 100, delta=0.2); self.assertEqual({p['label'] for p in d['top']}, {'برازيلي - محمص وسط - مطحون', self.it(type='packaged')['name']})
        self.assertEqual((d['payment']['collected_pct'], d['payment']['credit_pct']), (100.0, 0.0)); self.assertEqual(len(d['days']), 30); self.assertEqual(d['days'][-1], {'date': td.isoformat(), 'sales': 450})
        self.assertIn('gross', d['month']); self.assertEqual(d['month']['gross'], round(cur - 0 - d['month']['cogs'], 4))
        emp = e.sales_dashboard('employee'); self.assertNotIn('gross', emp['month']); self.assertNotIn('cogs', emp['month']); self.assertNotIn('margin_pct', emp['month']); self.assertIsNone(self.e.sales_dashboard('admin')['month'].get('x'))
    def test_no_history_gives_none_not_division_error(self):
        d = self.e.sales_dashboard('admin'); self.assertEqual((d['today']['sales'], d['today']['pct'], d['month']['pct'], d['categories'], d['top']), (0, None, None, [], []))
        self.assertEqual((d['payment']['collected_pct'], d['month']['avg_invoice']), (0, 0))

class TestRoastRatePerKg(Base):
    def test_expense_per_kg_of_green_used(self):
        self.buy('برازيلي', 100, 300); g = self.it(type='green')['id']
        b = self.e.roast(green_id=g, input_qty=50, output_qty=42.5, direct_rate=5, roast_level='medium')
        self.assertEqual((b['direct_cost'], b['green_cost'], b['total_cost']), (250, 15000, 15250)); self.assertEqual(b['cost_per_kg'], 358.8235)       # (50*300 + 5*50) / 42.5
        b2 = self.e.roast(green_id=g, input_qty=0.5, output_qty=0.4, direct_rate=5.5, roast_level='dark'); self.assertEqual(b2['direct_cost'], 2.75)
        self.assertEqual(self.e.roast(green_id=g, input_qty=1, output_qty=0.8, direct_cost=40, roast_level='light')['direct_cost'], 40)               # the old total-amount way still works
        with self.assertRaises(AppError): self.e.roast(green_id=g, input_qty=1, output_qty=0.8, direct_rate=-1, roast_level='light')
        r = self.it(type='roasted', roast_level='medium'); self.assertEqual(r['value'], 152500000)
        # the required scenario's 1000 EGP for 100 kg is simply 10 EGP per kg
        self.buy('هندي', 100, 300); h = self.it(name='هندي')['id']; x = self.e.roast(green_id=h, input_qty=100, output_qty=85, direct_rate=10, roast_level='medium'); self.assertEqual((x['total_cost'], x['cost_per_kg']), (31000, 364.7059))

class TestReportRange(Base):
    def test_range_presets_and_totals(self):
        import datetime
        e = self.e; self.buy('برازيلي', 100, 300); g = self.it(type='green')['id']; e.roast(green_id=g, input_qty=100, output_qty=85, direct_rate=10, roast_level='medium'); r = self.it(type='roasted')['id']
        s = e.sell(lines=[{'item_id': r, 'qty': 0.5, 'price': 450, 'ground': True}]); e.add_expense('إيجار', 50); e.add_expense('كهرباء', 20)
        td = datetime.date.today(); y = td - datetime.timedelta(days=1)
        e.db.execute("INSERT INTO sales(kind,date,subtotal,discount,total,paid,cogs,status) VALUES('retail',?,?,0,?,?,?,'confirmed')", (y.isoformat(), 100 * M4, 100 * M4, 100 * M4, 40 * M4))
        e.db.execute("INSERT INTO expenses(date,category,amount) VALUES(?,?,?)", (y.isoformat(), 'نقل', 30 * M4))
        t = e.report_range(preset='today'); self.assertEqual((t['from'], t['to'], t['days'], t['totals']['sales'], t['totals']['invoices'], t['totals']['expenses'], t['totals']['net']), (td.isoformat(), td.isoformat(), 1, 225, 1, 70, -27.3529))
        self.assertEqual((t['totals']['roast_batches'], t['totals']['roast_in']), (1, 100)); self.assertNotIn('ground', t['totals']); self.assertNotIn('packs', t['totals']); self.assertEqual([c['category'] for c in t['expenses_by_category']], ['إيجار', 'كهرباء'])
        c = e.report_range(date_from=y.isoformat(), date_to=td.isoformat()); self.assertEqual([x['date'] for x in c['rows']], [td.isoformat(), y.isoformat()])
        self.assertEqual((c['totals']['sales'], c['totals']['cogs'], c['totals']['expenses'], c['totals']['invoices'], c['totals']['avg_invoice']), (325, 222.3529, 100, 2, 162.5))
        for k in ('sales', 'cogs', 'expenses', 'invoices'): self.assertAlmostEqual(sum(x[k] for x in c['rows']), c['totals'][k], places=4)       # totals always equal the day-by-day rows
        self.assertEqual(e.report_range(preset='yesterday')['totals']['sales'], 100); self.assertEqual(e.report_range(preset='last7')['days'], 7)
        m = e.report_range(preset='month'); self.assertEqual(m['from'], td.replace(day=1).isoformat()); self.assertEqual(e.report_range(date_from=y.isoformat())['days'], 1)       # only a start date = that single day
        e.cancel_sale(s['id']); self.assertEqual(e.report_range(preset='today')['totals']['sales'], 0)                                                  # cancelled sales never count
        pm = e.report_range(preset='prevmonth'); self.assertEqual(datetime.date.fromisoformat(pm['to']) + datetime.timedelta(days=1), td.replace(day=1))
    def test_invalid_ranges(self):
        import datetime
        td = datetime.date.today(); f = td - datetime.timedelta(days=1)
        for kw in ({'date_from': td.isoformat(), 'date_to': f.isoformat()}, {'date_from': f.isoformat(), 'date_to': (td + datetime.timedelta(days=1)).isoformat()},
                   {'date_from': (td - datetime.timedelta(days=400)).isoformat(), 'date_to': td.isoformat()}, {'date_from': '1/2/2026', 'date_to': td.isoformat()}, {'preset': 'forever'}, {'date_from': '2026-02-31', 'date_to': '2026-03-01'}):
            with self.assertRaises(AppError): self.e.report_range(**kw)
        self.assertEqual(self.e.report_range()['days'], 1); self.assertNotIn('employee', ROUTES[('GET', '/api/report-range')][0])

class TestV15(Base):
    def setUp(self):
        super().setUp(); self.buy('برازيلي', 100, 300); self.g = self.it(type='green')['id']
    def rq(self, n): return self.it(name=n)['qty']
    def test_two_step_roasting(self):
        e = self.e; b = e.start_roast(green_id=self.g, input_qty=100, direct_rate=10, roast_level='medium', idem='r1')
        self.assertEqual((b['status'], b['direct_cost'], b['green_cost']), ('pending', 1000, 30000)); self.assertEqual(self.it(type='green')['qty'], 0); self.assertEqual(self.it(type='roasted')['qty'], 0)
        self.assertTrue(e.start_roast(green_id=self.g, input_qty=100, direct_rate=10, roast_level='medium', idem='r1')['duplicate'])
        c = e.confirm_roast(b['id'], 85); self.assertEqual((c['status'], c['loss_qty'], c['total_cost'], c['cost_per_kg']), ('confirmed', 15, 31000, 364.7059)); self.assertEqual(self.it(type='roasted')['qty'], 85000)
        with self.assertRaises(AppError): e.confirm_roast(b['id'], 85)
        self.assertEqual(e.report_day()['day']['roast_batches'], 1)
        e.cancel_roast(b['id']); self.assertEqual((self.it(type='green')['qty'], self.it(type='green')['value'], self.it(type='roasted')['qty']), (100000, 300000000, 0)); self.assertEqual(e.report_day()['day']['roast_batches'], 0)
        with self.assertRaises(AppError): e.cancel_roast(b['id'])
    def test_pending_cancel_and_validation(self):
        e = self.e; b = e.start_roast(green_id=self.g, input_qty=10, roast_level='dark'); e.cancel_roast(b['id']); self.assertEqual(self.it(type='green')['qty'], 100000)
        b2 = e.start_roast(green_id=self.g, input_qty=10, roast_level='dark')
        for bad in (0, 11, -1):
            with self.assertRaises(AppError): e.confirm_roast(b2['id'], bad)
        with self.assertRaises(AppError): e.start_roast(green_id=self.g, input_qty=10)
        with self.assertRaises(AppError): e.start_roast(green_id=self.g, input_qty=999, roast_level='dark')
        c = e.confirm_roast(b2['id'], 8.5); r = self.it(type='roasted')['id']; e.sell(lines=[{'item_id': r, 'qty': 8, 'price': 400}])
        with self.assertRaises(AppError): e.cancel_roast(b2['id'])                                                    # roasted coffee already sold
    def test_cancel_purchase(self):
        e = self.e; g2 = e.add_item(name='هندي', type='green'); p = e.create_purchase(supplier='م', lines=[{'item_id': g2, 'qty': 10, 'unit_price': 200}], paid=500, receive_now=True)
        self.assertEqual(e.dashboard('admin')['fin']['payables'], 1500 + 30000); e.cancel_purchase(p)
        self.assertEqual((self.it(name='هندي')['qty'], e.purchases_due()[0]['total']), (0, 30000)); self.assertEqual(e.dashboard('admin')['fin']['payables'], 30000)
        self.assertEqual(e.dashboard('admin')['fin']['cash'], 0); self.assertEqual(e.report_range(preset='today')['totals']['purchases'], 30000)           # refund of the 500 paid is a cash entry
        with self.assertRaises(AppError): e.cancel_purchase(p)
        with self.assertRaises(AppError): e.pay_purchase(p, 10)
        p0 = e.purchases()[-1]['id']; e.roast(green_id=self.g, input_qty=100, output_qty=85, roast_level='medium')
        with self.assertRaises(AppError): e.cancel_purchase(p0)                                                      # its coffee was already roasted
    def test_cancel_grind_pack_blend(self):
        e = self.e; e.roast(green_id=self.g, input_qty=100, output_qty=85, direct_cost=1000, roast_level='medium'); r = self.it(type='roasted')['id']; self.buy('كيس', 50, 3, type='packaging'); bag = self.it(type='packaging')['id']
        snap = lambda: {i['name']: (i['qty'], i['value']) for i in e.items()}; before = snap(); gr = legacy_grind(e, r, 10); e.cancel_production(gr['id'])
        after = snap(); self.assertEqual({k: v for k, v in after.items() if k in before}, before); g0 = raw(e, 'برازيلي - محمص وسط - مطحون'); self.assertEqual((g0['qty'], g0['value']), (0, 0)); self.assertNotIn('برازيلي - محمص وسط - مطحون', after)       # the (now empty) ground item stays in the database for history, but is not listed
        with self.assertRaises(AppError): e.cancel_production(gr['id'])
        pk = e.pack(item_id=r, size_g=250, count=4, material_id=bag); self.assertTrue(e.q("SELECT 1 FROM expenses WHERE status='active' AND category='مواد تعبئة مستهلكة'"))
        e.cancel_production(pk['id']); self.assertEqual({k: v for k, v in snap().items() if k in before}, before); self.assertFalse(e.q("SELECT 1 FROM expenses WHERE status='active' AND category='مواد تعبئة مستهلكة'"))
        bl = e.produce_custom_blend('ب', [{'item_id': r, 'grams': 1000}]); e.sell(lines=[{'item_id': self.it(name='ب')['id'], 'qty': 0.4, 'price': 500}])
        with self.assertRaises(AppError): e.cancel_production(bl['id'])                                              # part of the blend was sold
    def test_sales_returns(self):
        e = self.e; e.roast(green_id=self.g, input_qty=100, output_qty=85, direct_cost=1000, roast_level='medium'); r = self.it(type='roasted')['id']; c = e.add_customer('عميل')
        s = e.sell(customer_id=c, lines=[{'item_id': r, 'qty': 10, 'price': 450}], discount=100, paid=2000); d = e.sale_detail(id=s['id']); lid = d['lines'][0]['id']; self.assertEqual((s['total'], d['returned_total']), (4400, 0))
        with self.assertRaises(AppError): e.return_sale(s['id'], [{'line_id': lid, 'qty': 11}])
        with self.assertRaises(AppError): e.return_sale(s['id'], [{'line_id': lid, 'qty': 6}], method='cash')       # cash refund can't exceed what was paid (2000)
        self.assertEqual(self.it(type='roasted')['qty'], 75000)
        x = e.return_sale(s['id'], [{'line_id': lid, 'qty': 4}], method='balance'); self.assertEqual(x['amount'], 1760)                       # 4kg x 450 less its share of the 100 discount
        self.assertEqual((self.it(type='roasted')['qty'], e.customers()[0]['balance']), (79000, 640)); y = e.return_sale(s['id'], [{'line_id': lid, 'qty': 1}], method='cash'); self.assertEqual(y['amount'], 440)
        with self.assertRaises(AppError): e.return_sale(s['id'], [{'line_id': lid, 'qty': 6}], method='cash')
        self.assertAlmostEqual(sum(r['cogs'] for r in e.sale_detail(id=s['id'])['returns']), 5 * 364.7059, places=2)       # 5 kg came back at its original unit cost
        with self.assertRaises(AppError): e.cancel_sale(s['id'])                                                     # returned invoices can't be cancelled whole
        t = e.report_range(preset='today')['totals']; self.assertEqual((t['sales'], t['invoices']), (4400 - 1760 - 440, 1)); self.assertEqual(e.dashboard('admin')['fin']['sales_month'], t['sales'])
        self.assertEqual(e.sales_dashboard('admin')['today']['sales'], t['sales']); st = e.customer_statement(c); self.assertEqual(st['balance'], 640)
        self.assertEqual([r['balance'] for r in st['rows']], [4400, 2400, 640])
    def test_search_and_detail(self):
        e = self.e; e.roast(green_id=self.g, input_qty=10, output_qty=8, roast_level='medium'); r = self.it(type='roasted'); c = e.add_customer('أحمد'); s = e.sell(customer_id=c, lines=[{'item_id': r['id'], 'qty': 1, 'price': 400}])
        for q in (str(s['id']), 'أحمد', 'محمص', r['name'][:4]): self.assertEqual(e.sales_search(q=q)['count'], 1)
        self.assertEqual(e.sales_search(q='لا يوجد')['count'], 0); self.assertEqual(e.sales_search(date_from='2999-01-01')['count'], 0)
        with self.assertRaises(AppError): e.sales_search(date_from='x'); 
        self.assertEqual(e.sale_detail(id=s['id'])['lines'][0]['total'], 400)
    def test_master_data(self):
        e = self.e; g2 = e.add_item(name='كولومبي', type='green'); e.item_update(g2, name='كولومبي ممتاز'); self.assertEqual(self.it(id=g2)['coffee'], 'كولومبي ممتاز')
        with self.assertRaises(AppError): e.item_update(g2, name='برازيلي')
        with self.assertRaises(AppError): e.item_update(self.g, active=False)                                         # has stock
        e.item_update(g2, active=False)
        with self.assertRaises(AppError): e.create_purchase(lines=[{'item_id': g2, 'qty': 1, 'unit_price': 1}])
        e.item_update(g2, active=True); e.create_purchase(lines=[{'item_id': g2, 'qty': 1, 'unit_price': 1}])
        c = e.add_customer('سعيد'); e.customer_update(c, name='سعيد علي', phone='01'); self.assertEqual(e.customers()[0]['name'], 'سعيد علي'); e.customer_update(c, active=False)
        sid = e.supplier_save(name='مورد 1')['id']; e.create_purchase(supplier_id=sid, lines=[{'item_id': self.g, 'qty': 10, 'unit_price': 100}], paid=400, receive_now=True)
        sp = [x for x in e.suppliers() if x['id'] == sid][0]; self.assertEqual((sp['invoices'], sp['total'], sp['balance']), (1, 1000, 600))
        with self.assertRaises(AppError): e.supplier_save(sid, active=False)
        st = e.supplier_statement(sid); self.assertEqual([(r['debit'], r['credit'], r['balance']) for r in st['rows']], [(1000, 0, 1000), (0, 400, 600)])
        e.pay_purchase(e.purchases_due()[-1]['id'], 600); e.supplier_save(sid, name='مورد جديد الاسم', active=False); self.assertEqual(e.purchases()[0]['supplier'], 'مورد جديد الاسم')
    def test_users_sessions(self):
        e = self.e; a = e.add_user('adm', 'password1', 'admin'); b = e.add_user('emp', 'password1', 'employee'); tk = e.session_new(e.login('emp', 'password1')); self.assertEqual(e.session_user(tk)['username'], 'emp')
        e.user_update(b, new_password='newpassword'); self.assertIsNone(e.session_user(tk)); e.login('emp', 'newpassword')
        tk = e.session_new(e.login('emp', 'newpassword')); e.user_update(b, active=False); self.assertIsNone(e.session_user(tk))
        with self.assertRaises(AppError): e.login('emp', 'newpassword')
        with self.assertRaises(AppError): e.user_update(a, active=False)                                              # last admin
        with self.assertRaises(AppError): e.user_update(a, role='employee')
        e.add_user('adm2', 'password1', 'admin'); e.user_update(a, role='accountant'); self.assertEqual(e.session_user('nope'), None)
        with self.assertRaises(AppError): e.user_update(e.one("SELECT id FROM users WHERE username='adm2'")['id'], active=False, actor=e.one("SELECT id FROM users WHERE username='adm2'")['id'])
    def test_expenses_edit_cancel(self):
        e = self.e; i = e.add_expense('إيجار', 500); cash = lambda: e.dashboard('admin')['fin']['cash']; base = cash()
        e.expense_update(i, amount=700, category='إيجار المحل'); self.assertEqual((e.expenses()[0]['amount'], cash()), (700, base - 200)); e.cancel_expense(i); self.assertEqual(cash(), base + 500)
        self.assertEqual(e.report_range(preset='today')['totals']['expenses'], 0)
        with self.assertRaises(AppError): e.cancel_expense(i)
        with self.assertRaises(AppError): e.expense_update(i, amount=5)
    def test_all_12_reports_and_exports(self):
        import zipfile, io, xml.dom.minidom
        e = self.e; e.roast(green_id=self.g, input_qty=100, output_qty=85, direct_cost=1000, roast_level='medium'); r = self.it(type='roasted')['id']
        s = e.sell(lines=[{'item_id': r, 'qty': 0.5, 'price': 450, 'ground': True}]); e.add_expense('إيجار', 50); e.create_purchase(supplier='م', lines=[{'item_id': self.g, 'qty': 1, 'unit_price': 10}], receive_now=True)
        for k in ('green', 'roasted', 'purchases', 'suppliers', 'roasting', 'losses', 'roastcosts', 'sales', 'cogs', 'profit', 'expenses', 'valuation'):
            rp = e.report(kind=k); self.assertTrue(rp['rows'], k); self.assertTrue(all(len(x) == len(rp['cols']) for x in rp['rows']), k); self.assertEqual(len(rp['totals']), len(rp['cols']))
            z = zipfile.ZipFile(io.BytesIO(app.make_xlsx(rp))); xml.dom.minidom.parseString(z.read('xl/worksheets/sheet1.xml')); self.assertIn('rightToLeft', z.read('xl/worksheets/sheet1.xml').decode()); self.assertIn(rp['title'][:5], app.report_html(e, rp))
        self.assertEqual(e.report(kind='roasting')['totals'][4:7], [100, 85, 15]); self.assertEqual(e.report(kind='losses')['rows'][0][6], 15.0); self.assertEqual(e.report(kind='roastcosts')['rows'][0][6], 364.7059)
        self.assertEqual(e.report(kind='sales')['totals'][4], 225); self.assertEqual(e.report(kind='cogs')['totals'][2], 182.3529); p = e.report(kind='profit'); self.assertEqual((p['totals'][2], p['totals'][4], p['rows'][0][5]), (225, 42.6471, 19.0))
        self.assertEqual(e.report(kind='valuation')['totals'][3], m_out(self.inv_value())); self.assertEqual(e.report(kind='expenses')['totals'][2], 50); self.assertEqual(e.report(kind='green')['rows'][0][1], 1)
        e.cancel_sale(s['id']); self.assertEqual(e.report(kind='sales')['totals'][4], 0); self.assertEqual(e.report(kind='cogs')['rows'], [])
        with self.assertRaises(AppError): e.report(kind='nope')
        for gone in ('ground', 'grinding'):
            with self.assertRaises(AppError): e.report(kind=gone)                                                                       # v28: removed from the reports
        with self.assertRaises(AppError): e.report(kind='sales', date_from='2999-01-01')
        inv = app.invoice_html(e, s['id'], '80'); self.assertIn('width:72mm', inv); self.assertIn('Powered by MERQAN', inv); self.assertIn('ملغاة', inv); a4 = app.invoice_html(e, s['id'], 'a4'); self.assertIn('#0F6A62', a4); self.assertNotIn('#0F6A62', inv)
    def test_restore_backup(self):
        import pathlib
        old = app.ROOT; app.ROOT = pathlib.Path(tempfile.mkdtemp()); (app.ROOT / 'backups').mkdir()
        try:
            e = self.e; b = e.backup()['file']; e.add_customer('بعد النسخة'); self.assertEqual(len(e.customers()), 1)
            e.restore(b); self.assertEqual(e.customers(), []); self.assertEqual(self.it(type='green')['qty'], 100000); self.assertTrue(len(e.backups()) >= 2)       # restored + safety copy of the state before restoring
            for bad in ('../x.db', 'nope.db', 'x.txt'):
                with self.assertRaises(AppError): e.restore(bad)
        finally: app.ROOT = old

class TestExactCostReversals(Base):
    """Cancelling must take stock out at the exact value the original operation put in (no weighted-average drift)."""
    def green(self, name='X'): return self.e.add_item(name=name, type='green')
    def snap(self, **kw): i = self.it(**kw); return (i['qty'], i['value'])

    def test_cancel_purchase_at_original_cost(self):
        e = self.e; g = self.green(); p1 = e.create_purchase(lines=[{'item_id': g, 'qty': 10, 'unit_price': 100}], receive_now=True)
        e.create_purchase(lines=[{'item_id': g, 'qty': 10, 'unit_price': 300}], receive_now=True)
        e.cancel_purchase(p1); i = self.it(name='X')
        self.assertEqual((i['qty'], i['value'], i['avg_cost']), (10000, 3000 * M4, 300 * M4))
    def test_cancel_partially_received_purchase_at_original_cost(self):
        e = self.e; g = self.green(); pa = e.create_purchase(lines=[{'item_id': g, 'qty': 10, 'unit_price': 100}]); lid = e.purchases()[0]['line_id']
        e.receive(lid, 4); e.receive(lid, 3)                                                      # 7 of 10 received, in two receipts
        e.create_purchase(lines=[{'item_id': g, 'qty': 10, 'unit_price': 300}], receive_now=True)
        self.assertEqual(self.snap(name='X'), (17000, 700 * M4 + 3000 * M4))
        e.cancel_purchase(pa); self.assertEqual(self.snap(name='X'), (10000, 3000 * M4))
    def test_cancel_confirmed_roast_at_original_cost(self):
        e = self.e; g = self.green(); e.create_purchase(lines=[{'item_id': g, 'qty': 10, 'unit_price': 100}], receive_now=True)
        b1 = e.start_roast(green_id=g, input_qty=10, direct_cost=100, roast_level='medium'); e.confirm_roast(b1['id'], 8)
        e.create_purchase(lines=[{'item_id': g, 'qty': 10, 'unit_price': 300}], receive_now=True)
        b2 = e.start_roast(green_id=g, input_qty=10, direct_cost=100, roast_level='medium'); e.confirm_roast(b2['id'], 8)
        r = self.it(type='roasted'); self.assertEqual(r['qty'], 16000); other = e.one('SELECT total_cost FROM roasting_batches WHERE id=?', b2['id'])['total_cost']
        e.cancel_roast(b1['id'])
        self.assertEqual(self.snap(type='roasted'), (8000, other))                                  # exactly the other batch's value
        self.assertEqual(self.snap(name='X'), (10000, 1000 * M4))                                   # green is back at its original value
    def _two_layers(self):
        """Roasted stock 'X' built from two batches with very different cost per kg."""
        e = self.e; g = self.green(); e.create_purchase(lines=[{'item_id': g, 'qty': 10, 'unit_price': 100}], receive_now=True); e.roast(green_id=g, input_qty=10, output_qty=8, roast_level='medium')
        return g, self.it(type='roasted')['id']
    def _second_layer(self, g):
        self.e.create_purchase(lines=[{'item_id': g, 'qty': 10, 'unit_price': 300}], receive_now=True); self.e.roast(green_id=g, input_qty=10, output_qty=8, roast_level='medium')
    def test_cancel_grind_at_original_cost(self):
        e = self.e; g, r = self._two_layers(); legacy_grind(e, r, 4); gr = self.it(type='ground'); before = (gr['qty'], gr['value'])
        self._second_layer(g); rb = self.snap(type='roasted'); g2 = legacy_grind(e, r, 4)
        e.cancel_production(g2['id']); self.assertEqual(self.snap(type='ground'), before); self.assertEqual(self.snap(type='roasted'), rb)
    def test_cancel_pack_at_original_cost_and_expense_cancelled(self):
        e = self.e; g, r = self._two_layers(); self.buy('كيس', 50, 3, type='packaging'); bag = self.it(type='packaging')['id']
        e.pack(item_id=r, size_g=250, count=4, material_id=bag); before = self.snap(type='packaged')
        self._second_layer(g); rb = self.snap(type='roasted'); bagb = self.snap(type='packaging'); p2 = e.pack(item_id=r, size_g=250, count=4, material_id=bag)
        e.cancel_production(p2['id']); self.assertEqual(self.snap(type='packaged'), before); self.assertEqual(self.snap(type='roasted'), rb); self.assertEqual(self.snap(type='packaging'), bagb)
        self.assertFalse(e.q("SELECT 1 FROM expenses WHERE status='active' AND category='مواد تعبئة مستهلكة' AND note LIKE ?", f"تعبئة #{p2['id']} %"))
    def test_cancel_blend_at_original_cost(self):
        e = self.e; g, r = self._two_layers(); e.produce_custom_blend('ب', [{'item_id': r, 'grams': 1000}]); before = self.snap(name='ب')
        self._second_layer(g); rb = self.snap(type='roasted'); b2 = e.produce_custom_blend('ب', [{'item_id': r, 'grams': 1000}])
        e.cancel_production(b2['id']); self.assertEqual(self.snap(name='ب'), before); self.assertEqual(self.snap(type='roasted'), rb)

class TestPieceItemsWholeNumbers(Base):
    """Piece items must reject fractional quantities instead of silently rounding them."""
    def setUp(self):
        super().setUp(); e = self.e
        self.bag = e.add_item(name='كيس', type='packaging'); self.mug = e.add_item(name='مج', type='other', unit='piece', price_retail=50)
        e.create_purchase(lines=[{'item_id': self.bag, 'qty': 20, 'unit_price': 3}, {'item_id': self.mug, 'qty': 10, 'unit_price': 20}], receive_now=True)
        self.buy('برازيلي', 20, 100); self.e.roast(green_id=self.it(type='green')['id'], input_qty=10, output_qty=8, roast_level='medium'); self.r = self.it(type='roasted')['id']
    def test_purchase_and_receive_reject_fractions(self):
        e = self.e
        with self.assertRaises(AppError): e.create_purchase(lines=[{'item_id': self.bag, 'qty': 0.5, 'unit_price': 3}])
        e.create_purchase(lines=[{'item_id': self.bag, 'qty': 10, 'unit_price': 3}]); lid = e.purchases()[0]['line_id']
        with self.assertRaises(AppError): e.receive(lid, 0.5)
        e.receive(lid, 2); self.assertEqual(self.it(name='كيس')['qty'], 22)
    def test_adjust_rejects_fractions(self):
        e = self.e
        for bad in (0.5, -1.5, 2.25):
            with self.assertRaises(AppError): e.adjust(self.bag, bad, 'جرد')
        e.adjust(self.bag, 2, 'جرد'); e.adjust(self.bag, -1, 'تلف'); self.assertEqual(self.it(name='كيس')['qty'], 21)
    def test_sell_and_return_reject_fractions(self):
        e = self.e; e.pack(item_id=self.r, size_g=250, count=4); pk = self.it(type='packaged')['id']                # packaged products are the sellable piece items
        with self.assertRaises(AppError): e.sell(lines=[{'item_id': pk, 'qty': 0.5, 'price': 50}])
        self.assertEqual(self.it(type='packaged')['qty'], 4)
        s = e.sell(lines=[{'item_id': pk, 'qty': 3, 'price': 50}]); self.assertEqual(self.it(type='packaged')['qty'], 1)
        lid = e.q('SELECT id FROM sale_lines WHERE sale_id=?', s['id'])[0]['id']
        with self.assertRaises(AppError): e.return_sale(sale_id=s['id'], lines=[{'line_id': lid, 'qty': 0.5}])
        e.return_sale(sale_id=s['id'], lines=[{'line_id': lid, 'qty': 1}]); self.assertEqual(self.it(type='packaged')['qty'], 2)
    def test_pack_rejects_fractional_count_and_size(self):
        e = self.e
        for kw in ({'size_g': 250, 'count': 1.5}, {'size_g': 250.5, 'count': 2}):
            with self.assertRaises(AppError): e.pack(item_id=self.r, material_id=self.bag, **kw)
        self.assertEqual(self.it(type='roasted')['qty'], 8000)                                      # nothing was consumed by the rejected attempts
        e.pack(item_id=self.r, size_g=250, count=2, material_id=self.bag); self.assertEqual(self.it(type='packaged')['qty'], 2)
    def test_kg_items_still_accept_decimals(self):
        e = self.e; s = e.sell(lines=[{'item_id': self.r, 'qty': 0.25, 'price': 400}]); self.assertEqual(s['total'], 100); self.assertEqual(self.it(type='roasted')['qty'], 7750)
        e.adjust(self.r, -0.125, 'تلف'); self.assertEqual(self.it(type='roasted')['qty'], 7625)
    def test_master_data_rejects_fractional_min_qty_for_pieces(self):
        with self.assertRaises(AppError): self.e.add_item(name='علبة', type='packaging', min_qty=2.5)
        self.e.add_item(name='علبة', type='packaging', min_qty=3); self.e.add_item(name='بن مشترى', type='other', min_qty=0.5)   # a kg 'other' item keeps decimals

class TestStaticFiles(unittest.TestCase):
    def test_js_files_listed_served_and_referenced_once(self):
        import re, pathlib
        root = pathlib.Path(app.ROOT) / 'public'; html = (root / 'index.html').read_text(encoding='utf-8')
        refs = re.findall(r'<script[^>]+src="(/js/[^"]+\.js)"', html)
        self.assertTrue(refs, 'index.html must load the split JS files')
        for r in refs:
            self.assertIn(r, app.STATIC); fn, ct = app.STATIC[r]
            self.assertTrue((root / fn).is_file(), r); self.assertEqual(ct, 'application/javascript; charset=utf-8')
        files = sorted('/js/' + f.name for f in (root / 'js').glob('*.js'))
        self.assertEqual(sorted(refs), files)                                                       # every file in public/js is referenced...
        self.assertEqual(len(refs), len(set(refs)))                                                 # ...exactly once
        self.assertEqual(sorted(k for k in app.STATIC if k.startswith('/js/')), files)              # and nothing else is exposed under /js/

class TestReadyRoastedUnifiedStock(Base):
    """Bought-ready roasted coffee and in-house roasted coffee of the same bean + roast level are ONE stock item (average cost)."""
    def roast_inhouse(self, coffee='هندي', level='medium', kg=10, out=8, price=100):
        self.buy(coffee, kg, price); self.e.roast(green_id=self.it(name=coffee, type='green')['id'], input_qty=kg, output_qty=out, roast_level=level)
    def ready(self, coffee='هندي', level='medium', kg=10, price=300): self.buy(coffee, kg, price, type='roasted', new_level=level)

    def test_same_level_merges_into_one_item_at_average_cost(self):
        self.roast_inhouse(); self.ready()
        self.assertEqual(len([i for i in self.e.items() if i['type'] == 'roasted']), 1)
        r = self.it(type='roasted'); self.assertEqual((r['qty'], r['value'], r['name']), (18000, 4000 * M4, 'هندي - محمص وسط'))
        self.assertEqual(r['avg_cost'], app.rdiv(r['value'] * 1000, r['qty']))
        costs = sorted(m['unit_cost'] for m in self.e.q('SELECT unit_cost FROM stock_moves WHERE item_id=? AND qty>0', r['id']))
        self.assertEqual(costs, [125 * M4, 300 * M4])                                              # the stock log keeps every receipt at its own price
    def test_order_does_not_matter(self):
        self.ready(); self.roast_inhouse()
        r = self.it(type='roasted'); self.assertEqual((r['qty'], r['value']), (18000, 4000 * M4)); self.assertEqual(self.e.val("SELECT COUNT(*) FROM items WHERE type='roasted'"), 1)
    def test_different_levels_stay_separate_each_at_its_own_cost(self):
        self.roast_inhouse(level='medium'); self.ready(level='light', kg=5, price=400)
        med, lig = self.it(type='roasted', roast_level='medium'), self.it(type='roasted', roast_level='light')
        self.assertEqual((med['qty'], med['value']), (8000, 1000 * M4)); self.assertEqual((lig['qty'], lig['value']), (5000, 2000 * M4)); self.assertNotEqual(med['id'], lig['id'])
    def test_an_in_house_roasted_item_can_be_bought_by_id(self):
        self.roast_inhouse(); rid = self.it(type='roasted')['id']
        self.e.create_purchase(lines=[{'item_id': rid, 'qty': 2, 'unit_price': 200}], receive_now=True)
        r = self.it(type='roasted'); self.assertEqual((r['qty'], r['value']), (10000, 1400 * M4))
    def test_the_words_bought_ready_never_appear(self):
        self.ready(); rid = self.it(type='roasted')['id']; self.buy('كيس', 10, 3, type='packaging'); bag = self.it(type='packaging')['id']
        legacy_grind(self.e, rid, 2); self.e.pack(item_id=rid, size_g=250, count=2, material_id=bag)
        for i in self.e.items(): self.assertNotIn('مشترى', i['name'])
        import json; self.assertNotIn('مشترى', json.dumps(self.e._rp_roasted(None, None), ensure_ascii=False))
    def test_report_source_column_reflects_how_stock_came_in(self):
        import json
        self.ready(coffee='هندي', level='medium'); self.roast_inhouse(coffee='برازيلي', level='dark')
        rows = json.dumps(self.e._rp_roasted(None, None), ensure_ascii=False)
        self.assertIn('شراء', rows); self.assertIn('تحميص', rows)
        self.roast_inhouse(coffee='هندي', level='medium'); self.assertIn('تحميص + شراء', json.dumps(self.e._rp_roasted(None, None), ensure_ascii=False))

class TestMergeLegacyReadyRoasted(Base):
    """Databases created before the change keep a separate 'bought ready' item: merge it safely, keep every record."""
    def legacy(self):
        e = self.e
        self.buy('هندي', 10, 100); e.roast(green_id=self.it(name='هندي', type='green')['id'], input_qty=10, output_qty=8, roast_level='medium'); rid = self.it(type='roasted')['id']
        pid = e.db.execute("INSERT INTO items(name,type,unit,coffee,roast_level,origin) VALUES(?,?,?,?,?,?)", ('هندي - محمص وسط (مشترى جاهز)', 'roasted', 'kg', 'هندي', 'medium', 'purchased')).lastrowid
        e.create_purchase(lines=[{'item_id': pid, 'qty': 10, 'unit_price': 300}], receive_now=True)
        s = e.sell(lines=[{'item_id': pid, 'qty': 1, 'price': 500}])
        self.buy('كيس', 20, 3, type='packaging'); bag = self.it(type='packaging')['id']
        old = lambda: e.db.execute("UPDATE items SET name=name||' (مشترى جاهز)' WHERE origin='purchased' AND name NOT LIKE '%مشترى%'")   # what an old database really looks like
        legacy_grind(e, pid, 2); old(); legacy_grind(e, rid, 1); e.pack(item_id=pid, size_g=250, count=2, material_id=bag); old(); e.pack(item_id=rid, size_g=250, count=2, material_id=bag)
        return rid, pid, s['id']
    def totals(self): return self.e.one('SELECT SUM(qty) q, SUM(value) v FROM items')
    def chain_ok(self):
        for it in self.e.q('SELECT id, qty FROM items'):
            run = 0
            for m in self.e.q('SELECT qty, qty_before, qty_after FROM stock_moves WHERE item_id=? ORDER BY id', it['id']):
                if (m['qty_before'], m['qty_after']) != (run, run + m['qty']): return False
                run += m['qty']
            if run != it['qty']: return False
        return True
    def test_merge_keeps_every_quantity_value_and_record(self):
        e = self.e; rid, pid, sale = self.legacy(); before = self.totals(); moves_before = e.val('SELECT COUNT(*) FROM stock_moves')
        self.assertEqual(e.val("SELECT COUNT(*) FROM items WHERE origin='purchased'"), 3)
        e._merge_ready_roasted()
        after = self.totals(); self.assertEqual((before['q'], before['v']), (after['q'], after['v']))        # nothing lost, nothing created
        self.assertEqual(e.val('SELECT COUNT(*) FROM stock_moves'), moves_before)                           # the log is untouched (each move keeps its own price)
        self.assertEqual(e.val("SELECT COUNT(*) FROM items WHERE origin='purchased'"), 0)
        for i in e.items(): self.assertNotIn('مشترى', i['name'])
        r = self.it(type='roasted'); self.assertEqual(e.val("SELECT COUNT(*) FROM items WHERE type='roasted'"), 1); self.assertEqual(r['id'], rid)
        self.assertEqual(r['qty'], 6500 + 6500)                                                              # (8 - 1 ground - 0.5 packed) + (10 bought - 1 sold - 2 ground - 0.5 packed)
        self.assertEqual(r['avg_cost'], app.rdiv(r['value'] * 1000, r['qty']))
        self.assertEqual(e.one('SELECT item_id FROM sale_lines WHERE sale_id=?', sale)['item_id'], rid)       # sales history follows the merged item
        self.assertEqual(e.val("SELECT COUNT(*) FROM items WHERE type='ground'"), 1)
        pk = e.q("SELECT * FROM items WHERE type='packaged'"); self.assertEqual(len(pk), 1); self.assertEqual((pk[0]['qty'], pk[0]['variant'], pk[0]['name']), (4, f'src{rid}:250', 'هندي - محمص وسط - 250جم'))
        self.assertTrue(self.chain_ok())
    def test_merge_is_idempotent(self):
        e = self.e; self.legacy(); e._merge_ready_roasted(); snap = (e.q('SELECT * FROM items ORDER BY id'), e.q('SELECT * FROM stock_moves ORDER BY id'))
        e._merge_ready_roasted(); self.assertEqual(snap, (e.q('SELECT * FROM items ORDER BY id'), e.q('SELECT * FROM stock_moves ORDER BY id')))
    def test_bought_ready_without_a_twin_is_converted_in_place(self):
        e = self.e
        pid = e.db.execute("INSERT INTO items(name,type,unit,coffee,roast_level,origin) VALUES(?,?,?,?,?,?)", ('سوداني - محمص غامق (مشترى جاهز)', 'roasted', 'kg', 'سوداني', 'dark', 'purchased')).lastrowid
        e.create_purchase(lines=[{'item_id': pid, 'qty': 5, 'unit_price': 200}], receive_now=True); moves = e.q('SELECT * FROM stock_moves WHERE item_id=?', pid)
        e._merge_ready_roasted(); r = e.item(pid)
        self.assertEqual((r['origin'], r['name'], r['qty'], r['value']), ('internal', 'سوداني - محمص غامق', 5000, 1000 * M4)); self.assertEqual(e.q('SELECT * FROM stock_moves WHERE item_id=?', pid), moves)
        self.buy('سوداني', 10, 100); e.roast(green_id=self.it(name='سوداني', type='green')['id'], input_qty=10, output_qty=8, roast_level='dark')   # a later in-house roast joins it
        self.assertEqual(e.val("SELECT COUNT(*) FROM items WHERE type='roasted' AND coffee='سوداني'"), 1); self.assertEqual(self.it(type='roasted', coffee='سوداني')['qty'], 13000)
    def test_merge_runs_automatically_when_an_old_database_is_opened_and_a_backup_is_taken_first(self):
        import pathlib
        old_root, tmp = app.ROOT, tempfile.mkdtemp(); app.ROOT = pathlib.Path(tmp)
        try:
            f = os.path.join(tmp, 'old.db'); self.e = ERP(f); self.legacy(); before = self.totals(); self.e.db.close()
            e2 = ERP(f); after = e2.one('SELECT SUM(qty) q, SUM(value) v FROM items')
            self.assertEqual((before['q'], before['v']), (after['q'], after['v'])); self.assertEqual(e2.val("SELECT COUNT(*) FROM items WHERE origin='purchased'"), 0)
            self.assertTrue(list((pathlib.Path(tmp) / 'backups').glob('pre_merge*.db')))                  # safety copy of the database before touching it
            e2.db.close()
        finally: app.ROOT = old_root

class TestV27(Base):
    """v27: pick-lists, archiving, blends from blends, one-screen sales (whole bean / ground / other materials), no packing in sales."""
    def roasted(self, name='هندي', level='medium', kg=10, out=8, price=100):
        self.buy(name, kg, price); self.e.roast(green_id=self.it(name=name, type='green')['id'], input_qty=kg, output_qty=out, roast_level=level)
        return self.it(type='roasted', coffee=name)['id']
    def names(self, ctx): return [i['name'] for i in self.e.item_choices(ctx)]
    def sell(self, item, qty, price=500, **kw): return self.e.sell(lines=[{'item_id': item, 'qty': qty, 'price': price, **({'ground': True} if kw.get('ground') else {})}], **({'idem': kw['idem']} if 'idem' in kw else {}))
    def ledger_ok(self):
        e = self.e
        bad = e.val('SELECT COUNT(*) FROM items i WHERE qty != COALESCE((SELECT SUM(qty) FROM stock_moves m WHERE m.item_id=i.id),0) OR value != COALESCE((SELECT SUM(value) FROM stock_moves m WHERE m.item_id=i.id),0) OR qty<0 OR value<0')
        return bad == 0 and not e.q('PRAGMA foreign_key_check')

    # 1-5 ------------------------------------------------------------------ purchases / inventory / archive
    def test_01_new_purchase_shows_in_inventory_and_in_the_purchase_list(self):
        self.buy('كاكاو', 5, 200, type='other'); i = self.it(name='كاكاو'); self.assertEqual((i['qty'], i['value']), (5000, 1000 * M4))
        self.assertIn('كاكاو', [x['name'] for x in self.e.items()]); self.assertIn('كاكاو', self.names('purchase'))
    def test_02_zero_balance_leaves_selection_lists_but_stays_restockable(self):
        r = self.roasted(); self.assertIn('هندي - محمص وسط', self.names('sale')); self.assertIn('هندي - محمص وسط', self.names('blend'))
        self.sell(r, 8); self.assertEqual(self.it(id=r)['qty'], 0)
        for ctx in ('sale', 'blend', 'mix'): self.assertNotIn('هندي - محمص وسط', self.names(ctx))
        ch = self.e.item_choices('purchase'); self.assertIn(r, [x['id'] for x in ch])                                # still active -> can be re-stocked
        flags = [x['qty'] > 0 for x in ch]; self.assertEqual(flags, sorted(flags, reverse=True))                      # available items come first, the ones that ran out after them
        self.e.create_purchase(lines=[{'item_id': r, 'qty': 3, 'unit_price': 300}], receive_now=True); self.assertEqual(self.it(id=r)['qty'], 3000)
    def test_03_archiving_a_zero_balance_item_hides_it_everywhere(self):
        r = self.roasted(); self.sell(r, 8); self.e.item_update(item_id=r, active=False)
        for ctx in ('purchase', 'blend', 'mix', 'sale'): self.assertNotIn(r, [x['id'] for x in self.e.item_choices(ctx)])
        with self.assertRaises(AppError): self.e.create_purchase(lines=[{'item_id': r, 'qty': 1, 'unit_price': 10}])
        self.assertEqual(self.e.val('SELECT COUNT(*) FROM stock_moves WHERE item_id=?', r), 2)                      # its history is untouched
    def test_04_restoring_an_archived_item_brings_it_back(self):
        r = self.roasted(); self.sell(r, 8); self.e.item_update(item_id=r, active=False); self.e.item_update(item_id=r, active=True)
        self.assertIn(r, [x['id'] for x in self.e.item_choices('purchase')])
        self.e.create_purchase(lines=[{'item_id': r, 'qty': 2, 'unit_price': 300}], receive_now=True); self.assertIn(r, [x['id'] for x in self.e.item_choices('sale')])
    def test_05_cannot_archive_an_item_with_stock_or_an_open_operation(self):
        r = self.roasted()
        with self.assertRaises(AppError): self.e.item_update(item_id=r, active=False)                              # has stock
        g = self.it(name='هندي', type='green')['id']; self.buy('هندي', 10, 100)                                     # green back in stock
        b = self.e.start_roast(green_id=g, input_qty=10, direct_cost=0, roast_level='dark'); self.assertEqual(self.it(id=g)['qty'], 0)
        with self.assertRaises(AppError): self.e.item_update(item_id=g, active=False)                              # open roast batch uses it
        self.e.confirm_roast(b['id'], 8); self.e.item_update(item_id=g, active=False)                              # finished -> allowed
        bag = self.e.add_item(name='كيس', type='packaging'); p = self.e.create_purchase(lines=[{'item_id': bag, 'qty': 5, 'unit_price': 3}])   # ordered, not received
        with self.assertRaises(AppError): self.e.item_update(item_id=bag, active=False)
        self.e.cancel_purchase(p); self.e.item_update(item_id=bag, active=False)

    # 6-8 ------------------------------------------------------------------ blends
    def test_06_blend_from_regular_roasted_items(self):
        a = self.roasted('هندي', price=100); b = self.roasted('برازيلي', price=300)
        self.e.produce_custom_blend('توليفة 1', [{'item_id': a, 'grams': 2000}, {'item_id': b, 'grams': 2000}])
        t = self.it(name='توليفة 1'); self.assertEqual(t['qty'], 4000); self.assertEqual(t['value'], (125 * 2 + 375 * 2) * M4)        # 2kg@125 + 2kg@375
        self.assertEqual((self.it(id=a)['qty'], self.it(id=b)['qty']), (6000, 6000)); self.assertTrue(self.ledger_ok())
    def test_07_blend_can_use_another_blend_from_stock_as_an_ingredient(self):
        a = self.roasted('هندي', price=100); b = self.roasted('برازيلي', price=300)
        self.e.produce_custom_blend('أ', [{'item_id': a, 'grams': 2000}, {'item_id': b, 'grams': 2000}]); ba = self.it(name='أ')
        self.assertEqual(ba['avg_cost'], 250 * M4)                                                                                # blend A: (2kg@125 + 2kg@375) / 4kg
        self.e.produce_custom_blend('ب', [{'item_id': ba['id'], 'grams': 1000}, {'item_id': a, 'grams': 1000}])
        bb = self.it(name='ب'); self.assertEqual(bb['qty'], 2000); self.assertEqual(self.it(name='أ')['qty'], 3000)               # A used 1kg, new blend B added
        self.assertEqual(bb['value'], (250 + 125) * M4)                                                                          # 1kg of A at 250 + 1kg roasted at 125, taken at real stock cost
        self.assertTrue(self.ledger_ok()); self.assertEqual(self.e.val("SELECT COUNT(*) FROM productions WHERE kind='blend'"), 2)
    def test_08_blend_blocked_when_stock_is_not_enough_and_nothing_is_half_done(self):
        a = self.roasted('هندي'); self.e.produce_custom_blend('أ', [{'item_id': a, 'grams': 1000}]); ba = self.it(name='أ')['id']
        snap = lambda: (self.it(id=a)['qty'], self.it(id=ba)['qty'], self.e.val('SELECT COUNT(*) FROM stock_moves'), self.e.val('SELECT COUNT(*) FROM productions'))
        before = snap()
        with self.assertRaises(AppError): self.e.produce_custom_blend('ج', [{'item_id': a, 'grams': 1000}, {'item_id': ba, 'grams': 5000}])   # 5kg of A but only 1kg exists
        self.assertEqual(before, snap()); self.assertEqual(self.e.val("SELECT COUNT(*) FROM items WHERE name='ج'"), 0)             # not even the new item was created
        with self.assertRaises(AppError): self.e.produce_custom_blend('أ', [{'item_id': ba, 'grams': 500}])                          # a blend can't be its own ingredient
        with self.assertRaises(AppError): self.e.produce_custom_blend('د', [{'item_id': self.it(name='هندي', type='green')['id'], 'grams': 100}])   # green coffee is not a blend ingredient
        self.assertEqual(before, snap())

    # 9-13 ----------------------------------------------------------------- sales
    def test_09_sell_whole_bean_takes_stock_from_the_roasted_item_only(self):
        r = self.roasted(); s = self.sell(r, 2)
        self.assertEqual(self.it(id=r)['qty'], 6000); self.assertEqual(self.e.val("SELECT COUNT(*) FROM items WHERE type='ground'"), 0); self.assertEqual(self.e.val("SELECT COUNT(*) FROM productions WHERE kind='grind'"), 0)
        self.assertEqual(self.e.one('SELECT item_id FROM sale_lines WHERE sale_id=?', s['id'])['item_id'], r); self.assertEqual(s['total'], 1000)
    def test_10_sell_ground_deducts_the_whole_bean_once_at_its_own_cost_with_no_ground_item(self):
        r = self.roasted(); v0 = self.it(id=r)['value']; s = self.sell(r, 2, ground=True)
        self.assertEqual(self.it(id=r)['qty'], 6000)                                                                                  # 8kg - 2kg, deducted once
        self.assertEqual(self.e.val("SELECT COUNT(*) FROM items WHERE type='ground'"), 0); self.assertEqual(self.e.val("SELECT COUNT(*) FROM productions WHERE kind='grind'"), 0)
        self.assertEqual(self.e.val("SELECT COUNT(*) FROM stock_moves WHERE ref_type='grind'"), 0)                                     # no grinding movement at all
        mv = self.e.q("SELECT * FROM stock_moves WHERE ref_type='sale'"); self.assertEqual(len(mv), 1); self.assertEqual(mv[0]['item_id'], r)
        cogs = v0 - self.it(id=r)['value']; self.assertEqual(self.e.one('SELECT cost_total, item_id, ground FROM sale_lines WHERE sale_id=?', s['id']), {'cost_total': cogs, 'item_id': r, 'ground': 1})
        self.assertEqual(s['cogs'], m_out(cogs)); self.assertEqual(s['total'], 1000); self.assertTrue(self.ledger_ok())
        whole = self.sell(r, 2); self.assertEqual(whole['cogs'], s['cogs'])                                                            # ground and whole bean cost exactly the same per kg
        d = self.e.sale_detail(id=s['id']); self.assertEqual(d['lines'][0]['name'], 'هندي - محمص وسط - مطحون'); self.assertEqual(self.e.sale_detail(id=whole['id'])['lines'][0]['name'], 'هندي - محمص وسط')
    def test_10b_ground_sale_cancel_and_return_restore_the_whole_bean_item(self):
        r = self.roasted(); before = (self.it(id=r)['qty'], self.it(id=r)['value']); s = self.sell(r, 2, ground=True); self.e.cancel_sale(s['id'])
        self.assertEqual((self.it(id=r)['qty'], self.it(id=r)['value']), before)
        s2 = self.sell(r, 2, ground=True); ln = self.e.sale_detail(id=s2['id'])['lines'][0]; self.e.return_sale(s2['id'], [{'line_id': ln['id'], 'qty': 0.5}], 'cash')
        self.assertEqual(self.it(id=r)['qty'], 6500); self.assertEqual(self.e.val("SELECT COUNT(*) FROM items WHERE type='ground'"), 0); self.assertTrue(self.ledger_ok())
    def test_10c_old_ground_sales_are_returned_to_the_whole_bean_item(self):                                                             # invoices made before v28 point at a ground item
        r = self.roasted(); legacy_grind(self.e, r, 1); gid = self.it(type='ground')['id']; s = self.sell(gid, 1); self.assertEqual(self.it(id=gid)['qty'], 0)
        ln = self.e.sale_detail(id=s['id'])['lines'][0]; self.assertEqual(ln['name'], 'هندي - محمص وسط - مطحون'); self.e.return_sale(s['id'], [{'line_id': ln['id'], 'qty': 1}], 'cash')
        self.assertEqual((self.it(id=gid)['qty'], self.it(id=r)['qty']), (0, 8000)); self.assertTrue(self.ledger_ok())
    def test_10d_ground_coffee_is_never_listed_in_inventory(self):
        r = self.roasted(); self.sell(r, 1, ground=True); self.assertNotIn('ground', {i['type'] for i in self.e.items()})
        legacy_grind(self.e, r, 1); self.assertIn('ground', {i['type'] for i in self.e.items()})                                          # an old balance stays visible until it is merged...
        self.e._fold_ground(); self.assertNotIn('ground', {i['type'] for i in self.e.items()}); self.assertEqual(self.it(id=r)['qty'], 7000)    # ...then it is part of the whole-bean stock
    def test_10e_old_ground_balance_merges_into_the_whole_bean_with_same_quantity_and_value(self):
        r = self.roasted(); legacy_grind(self.e, r, 1.5); legacy_grind(self.e, r, 0.5); tot = lambda: self.e.one('SELECT SUM(qty) q, SUM(value) v FROM items'); t0 = tot(); self.assertEqual(self.it(type='ground')['qty'], 2000)
        self.e._fold_ground(); t1 = tot(); self.assertEqual((t0['q'], t0['v']), (t1['q'], t1['v']))                                         # nothing created, nothing lost
        self.assertEqual((self.it(id=r)['qty'], self.it(type='ground')['qty'], self.it(type='ground')['value']), (8000, 0, 0)); self.assertTrue(self.ledger_ok())
        snap = self.e.q('SELECT * FROM stock_moves'); self.e._fold_ground(); self.assertEqual(self.e.q('SELECT * FROM stock_moves'), snap)    # idempotent
        self.assertEqual(self.e.val("SELECT COUNT(*) FROM productions WHERE kind='grind'"), 2)                                              # history kept
    def test_11_sell_other_materials_by_their_unit_and_never_offer_grinding(self):
        self.buy('سكر', 5, 100, type='other'); sg = self.it(name='سكر')['id']; box = self.e.add_item(name='علبة', type='other', unit='piece')
        self.e.create_purchase(lines=[{'item_id': box, 'qty': 10, 'unit_price': 20}], receive_now=True)
        s = self.sell(sg, 2, price=150); self.assertEqual((self.it(id=sg)['qty'], s['total']), (3000, 300)); s2 = self.sell(box, 3, price=40); self.assertEqual((self.it(id=box)['qty'], s2['total']), (7, 120))
        with self.assertRaises(AppError): self.sell(sg, 1, ground=True)                                                              # only coffee can be ground
        self.assertEqual(self.it(id=sg)['qty'], 3000)
        self.buy('كيس', 5, 3, type='packaging'); self.roasted(); ch = self.names('sale')
        self.assertIn('سكر', ch); self.assertIn('علبة', ch); self.assertNotIn('كيس', ch); self.assertNotIn('هندي', ch)                # bags and green coffee are not for sale
        with self.assertRaises(AppError): self.sell(self.it(name='كيس')['id'], 1)
    def test_12_selling_never_uses_bags_or_adds_packing_cost(self):
        r = self.roasted(); self.buy('كيس', 50, 3, type='packaging'); self.buy('سكر', 5, 100, type='other'); bag = self.it(name='كيس')
        self.sell(r, 1); self.sell(r, 1, ground=True); self.sell(self.it(name='سكر')['id'], 1)
        self.assertEqual(self.it(id=bag['id'])['qty'], bag['qty']); self.assertEqual(self.e.val("SELECT COUNT(*) FROM stock_moves WHERE item_id=? AND ref_type!='purchase'", bag['id']), 0)
        self.assertEqual(self.e.val("SELECT COUNT(*) FROM expenses WHERE category='مواد تعبئة مستهلكة'"), 0)
        self.assertEqual(self.e.val('SELECT SUM(total) FROM sales'), (500 + 500 + 500) * M4)                                               # invoices carry price x quantity only
    def test_13_saving_twice_never_deducts_twice(self):
        r = self.roasted(); a = self.sell(r, 2, idem='k-1'); b = self.sell(r, 2, idem='k-1'); self.assertTrue(b.get('duplicate')); self.assertEqual(a['id'], b['id']); self.assertEqual(self.it(id=r)['qty'], 6000)
        self.sell(r, 1, ground=True, idem='k-2'); d = self.sell(r, 1, ground=True, idem='k-2'); self.assertTrue(d.get('duplicate')); self.assertEqual(self.it(id=r)['qty'], 5000)
        self.assertEqual(self.e.val("SELECT COUNT(*) FROM productions WHERE kind='grind'"), 0); self.assertEqual(self.e.val('SELECT COUNT(*) FROM sales'), 2)
        x = self.e.produce_custom_blend('ت', [{'item_id': r, 'grams': 1000}], idem='b-1'); y = self.e.produce_custom_blend('ت', [{'item_id': r, 'grams': 1000}], idem='b-1'); self.assertEqual(self.it(id=r)['qty'], 4000); self.assertEqual(x['id'], y['id'])

    # 14 ------------------------------------------------------------------- history
    def test_14_history_and_legacy_operations_stay_intact(self):
        r = self.roasted(); self.buy('كيس', 20, 3, type='packaging'); bag = self.it(name='كيس')['id']
        self.e.pack(item_id=r, size_g=250, count=2, material_id=bag); pk = self.it(type='packaged'); old = self.sell(pk['id'], 1, price=200)       # legacy packing + selling a packed item still work
        legacy_grind(self.e, r, 1); self.sell(self.it(type='ground')['id'], 0.5, price=400)                                                    # an old ground item (legacy data) can still be sold
        snap = {t: self.e.q(f'SELECT * FROM {t} ORDER BY id') for t in ('sales', 'sale_lines', 'purchases', 'purchase_lines', 'stock_moves', 'productions')}
        self.sell(r, 1, ground=True)
        for t, rows in snap.items(): self.assertEqual(self.e.q(f'SELECT * FROM {t} ORDER BY id')[:len(rows)], rows, t)                            # nothing old was rewritten
        self.assertEqual(self.e.one('SELECT total FROM sales WHERE id=?', old['id'])['total'], 200 * M4); self.assertTrue(self.ledger_ok())
    def test_choices_follow_the_blend_and_mix_rules(self):
        r = self.roasted(); self.buy('سكر', 5, 100, type='other'); self.e.produce_custom_blend('أ', [{'item_id': r, 'grams': 1000}]); legacy_grind(self.e, r, 1)
        bl, mx = self.names('blend'), self.names('mix')
        self.assertIn('أ', bl); self.assertIn('هندي - محمص وسط', bl); self.assertNotIn('سكر', bl); self.assertNotIn('هندي - محمص وسط - مطحون', bl)
        self.assertIn('سكر', mx); self.assertIn('هندي - محمص وسط - مطحون', mx)
        with self.assertRaises(AppError): self.e.produce_custom_blend('ز', [{'item_id': self.it(name='سكر')['id'], 'grams': 100}])        # sugar belongs to a mix, not a blend
        with self.assertRaises(AppError): self.e.item_choices('nope')

class TestV28Parties(Base):
    """v28: customers and suppliers - search data, balances, no duplicates, purchases always linked to a real supplier record."""
    def stock(self): self.buy('هندي', 100, 100); return self.it(name='هندي', type='green')['id']
    def test_new_supplier_is_created_from_a_purchase_and_linked(self):
        g = self.stock(); n0 = self.e.val('SELECT COUNT(*) FROM suppliers')
        pid = self.e.create_purchase(supplier_new='مورد الشمال', lines=[{'item_id': g, 'qty': 10, 'unit_price': 100}], receive_now=True, paid=400)
        sp = [s for s in self.e.suppliers() if s['name'] == 'مورد الشمال']; self.assertEqual(len(sp), 1); self.assertEqual(self.e.val('SELECT COUNT(*) FROM suppliers'), n0 + 1)
        self.assertEqual(self.e.one('SELECT supplier_id FROM purchases WHERE id=?', pid)['supplier_id'], sp[0]['id'])
        self.assertEqual((sp[0]['invoices'], sp[0]['total'], sp[0]['paid'], sp[0]['balance']), (1, 1000, 400, 600))
    def test_existing_supplier_is_never_duplicated_whatever_the_spacing_or_case(self):
        g = self.stock(); line = [{'item_id': g, 'qty': 1, 'unit_price': 100}]
        a = self.e.supplier_save(name='مورد الجنوب', phone='0100')['id']; self.e.supplier_save(name='Nile Trading')
        for typed in ('مورد الجنوب', '  مورد   الجنوب ', 'nile TRADING', 'NILE  trading'): self.e.create_purchase(supplier_new=typed, lines=line, receive_now=True)
        self.e.create_purchase(supplier='مورد الجنوب', lines=line, receive_now=True); self.e.create_purchase(supplier_id=a, lines=line, receive_now=True)      # text param (old API) and chosen id
        self.assertEqual(self.e.val('SELECT COUNT(*) FROM suppliers'), 2); s = {x['name']: x for x in self.e.suppliers()}
        self.assertEqual((s['مورد الجنوب']['invoices'], s['Nile Trading']['invoices']), (4, 2)); self.assertEqual(self.e.val('SELECT COUNT(*) FROM purchases WHERE supplier_id IS NULL'), 1)   # only the stock() purchase has no supplier
        with self.assertRaises(AppError): self.e.supplier_save(name=' nile   trading ')                                                                              # nor from the supplier screen
        b = self.e.supplier_save(name='ثالث')['id']
        with self.assertRaises(AppError): self.e.supplier_save(supplier_id=b, name='مورد الجنوب')
        self.assertEqual(self.e.supplier_save(supplier_id=a, phone=' 0111 ')['id'], a); self.assertEqual(self.e.one('SELECT phone FROM suppliers WHERE id=?', a)['phone'], '0111')
    def test_supplier_account_purchases_payments_and_balance(self):
        g = self.stock(); pid = self.e.create_purchase(supplier_new='المورد س', lines=[{'item_id': g, 'qty': 10, 'unit_price': 100}], receive_now=True, paid=300)
        self.e.create_purchase(supplier_new='المورد س', lines=[{'item_id': g, 'qty': 5, 'unit_price': 100}], receive_now=True)                                       # on credit
        s = [x for x in self.e.suppliers() if x['name'] == 'المورد س'][0]; self.assertEqual((s['total'], s['paid'], s['balance']), (1500, 300, 1200))
        self.e.pay_purchase(pid, 200); s = [x for x in self.e.suppliers() if x['name'] == 'المورد س'][0]; self.assertEqual((s['paid'], s['balance']), (500, 1000))
        st = self.e.supplier_statement(supplier_id=s['id']); self.assertEqual(st['balance'], 1000); self.assertEqual((sum(r['debit'] for r in st['rows']), sum(r['credit'] for r in st['rows'])), (1500, 500))
        self.e.pay_purchase(pid, 500); self.e.pay_purchase(self.e.val('SELECT MAX(id) FROM purchases'), 500)
        s = [x for x in self.e.suppliers() if x['name'] == 'المورد س'][0]; self.assertEqual(s['balance'], 0)                                                          # zero shows as zero
    def test_a_new_purchase_brings_an_archived_supplier_back(self):
        g = self.stock(); i = self.e.supplier_save(name='قديم')['id']; self.e.supplier_save(supplier_id=i, active=False)
        self.e.create_purchase(supplier_new='قديم', lines=[{'item_id': g, 'qty': 1, 'unit_price': 100}], receive_now=True); self.assertEqual(self.e.one('SELECT active FROM suppliers WHERE id=?', i)['active'], 1)
        self.assertEqual(self.e.val('SELECT COUNT(*) FROM suppliers'), 1)
    def test_purchase_cost_and_stock_are_not_changed_by_the_supplier_link(self):
        g = self.stock(); before = self.it(id=g)
        self.e.create_purchase(supplier_new='م', lines=[{'item_id': g, 'qty': 10, 'unit_price': 200}], receive_now=True); a = self.it(id=g)
        self.assertEqual((a['qty'], a['value'], a['avg_cost']), (110000, 12000 * M4, app.rdiv(12000 * M4 * 1000, 110000)))                # weighted average exactly as before
    def test_customers_are_not_duplicated_and_keep_name_and_phone(self):
        c = self.e.add_customer(' أحمد   علي ', ' 0100 '); self.assertEqual(self.e.one('SELECT name, phone FROM customers WHERE id=?', c), {'name': 'أحمد علي', 'phone': '0100'})
        for dup in ('أحمد علي', ' أحمد  علي', 'أحمد   علي  '):
            with self.assertRaises(AppError): self.e.add_customer(dup)
        d = self.e.add_customer('Mona'); 
        with self.assertRaises(AppError): self.e.add_customer(' mona ')
        with self.assertRaises(AppError): self.e.customer_update(customer_id=d, name='أحمد علي')
        self.e.customer_update(customer_id=d, name='منى', phone='0122'); self.assertEqual(self.e.one('SELECT name, phone FROM customers WHERE id=?', d), {'name': 'منى', 'phone': '0122'})
        with self.assertRaises(AppError): self.e.add_customer('   ')
        self.assertEqual(self.e.val('SELECT COUNT(*) FROM customers'), 2)
    def test_customer_balance_follows_sales_collections_and_returns(self):
        e = self.e; self.buy('هندي', 100, 100); g = self.it(type='green')['id']; e.roast(green_id=g, input_qty=20, output_qty=16, roast_level='medium'); r = self.it(type='roasted')['id']
        c = e.add_customer('عميل'); n0 = e.val('SELECT COUNT(*) FROM customers'); show = lambda: [x for x in e.customers() if x['id'] == c][0]['balance']
        self.assertEqual(show(), 0)
        s = e.sell(customer_id=c, lines=[{'item_id': r, 'qty': 2, 'price': 500, 'ground': True}], paid=300); self.assertEqual(show(), 700)                          # sold ground on credit
        e.sell(customer_id=c, lines=[{'item_id': r, 'qty': 1, 'price': 500}], paid=0); self.assertEqual(show(), 1200)
        e.customer_payment(c, 400); self.assertEqual(show(), 800); st = e.customer_statement(customer_id=c); self.assertEqual(st['balance'], 800)
        self.assertEqual((sum(x['debit'] for x in st['rows']), sum(x['credit'] for x in st['rows'])), (1500, 700)); self.assertEqual(st['rows'][-1]['balance'], 800)
        ln = e.sale_detail(id=s['id'])['lines'][0]; e.return_sale(s['id'], [{'line_id': ln['id'], 'qty': 1}], 'balance'); self.assertEqual(show(), 300)
        with self.assertRaises(AppError): e.customer_payment(c, 999)
        e.customer_payment(c, 300); self.assertEqual(show(), 0); self.assertEqual(e.val('SELECT COUNT(*) FROM customers'), n0)                                       # no customer was created on the way
        self.assertEqual(e.customer_statement(customer_id=c)['rows'][-1]['balance'], 0)

class TestV28License(unittest.TestCase):
    def test_license_key_is_device_locked_and_deterministic(self):
        c1, c2 = app.device_code(), 'ZZZZ-ZZZZ-ZZZZ-ZZZZ'
        k1 = app.make_license_key(c1); self.assertEqual(k1, app.make_license_key(c1))                      # deterministic
        self.assertTrue(app.license_valid(c1, k1)); self.assertFalse(app.license_valid(c1, app.make_license_key(c2)))   # wrong device
        self.assertFalse(app.license_valid(c1, 'AAAA-BBBB-CCCC-DDDD')); self.assertTrue(app.license_valid(c1, k1.lower()))  # case-insensitive
        self.assertRegex(k1, r'^[A-Z2-7]{4}-[A-Z2-7]{4}-[A-Z2-7]{4}-[A-Z2-7]{4}$')
    def test_trial_anchor_survives_clearing_any_one_source_and_never_resets(self):
        e = ERP(':memory:'); app.LIC.pop('anchor', None)
        import tempfile, app as app_mod
        real_root = app_mod.ROOT
        with tempfile.TemporaryDirectory() as d:
            app_mod.ROOT = app_mod.Path(d)
            try:
                a0 = app.trial_anchor(e); self.assertEqual(a0, __import__('datetime').date.today().isoformat())
                self.assertTrue((app_mod.ROOT / '.trial').exists()); self.assertEqual(e.one("SELECT v FROM license_state WHERE k='first_run'")['v'], a0)
                old = (__import__('datetime').date.today() - __import__('datetime').timedelta(days=5)).isoformat()
                app_mod._trial_write_db(e, old); app.LIC.pop('anchor', None)         # simulate an older anchor surviving only in the database
                (app_mod.ROOT / '.trial').unlink()                                    # the file was deleted
                a1 = app.trial_anchor(e); self.assertEqual(a1, old)                   # the earliest surviving anchor wins, not "today"
                self.assertTrue((app_mod.ROOT / '.trial').exists())                   # and it heals the file back
                self.assertEqual(app.trial_days_left(e), app.TRIAL_DAYS - 5)
            finally:
                app_mod.ROOT = real_root; app.LIC.pop('anchor', None)
    def test_license_gate_blocks_or_allows_requests(self):
        import app as app_mod, tempfile
        real_root = app_mod.ROOT
        with tempfile.TemporaryDirectory() as d:
            app_mod.ROOT = app_mod.Path(d)
            try:
                app.LIC.pop('anchor', None); self.assertTrue(app.trial_days_left(ERP(':memory:')) > 0); self.assertFalse(app.is_licensed())      # fresh install: trial, not licensed
                code = app.device_code(); (app_mod.ROOT / 'license.key').write_text('bad-key'); self.assertFalse(app.is_licensed())
                (app_mod.ROOT / 'license.key').write_text(app.make_license_key(code)); self.assertTrue(app.is_licensed())
            finally:
                app_mod.ROOT = real_root; app.LIC.pop('anchor', None)

if __name__ == '__main__': unittest.main()
