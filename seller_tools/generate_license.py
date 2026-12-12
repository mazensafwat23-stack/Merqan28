#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
أداة توليد مفاتيح الترخيص — للبائع فقط. لا تُرسل هذا الملف ولا هذا الفولدر لأي عميل.

الاستخدام:
    python generate_license.py <كود الجهاز الذي أرسله العميل>

مثال:
    python generate_license.py BQO5-BROT-K6CC-T4ZZ

الناتج هو مفتاح ترخيص صالح لهذا الجهاز فقط، يُرسل للعميل ليكتبه في شاشة التفعيل.
كل عميل له كود جهاز مختلف، فكل مفتاح صالح لجهاز واحد بعينه ولا يعمل على جهاز آخر.

يجب أن يكون LICENSE_SECRET هنا مطابقًا تمامًا للقيمة الموجودة داخل app.py الذي سيُبنى
فيه الـ EXE؛ فهو نفس السر المستخدم في النظام للتحقق من المفتاح. غيّر القيمتين معًا إذا احتجت
توليد سر جديد (SECRET = secrets.token_hex(32)), ولا تشارك هذا السر مع أحد.
"""
import sys, hashlib, hmac, base64

LICENSE_SECRET = bytes.fromhex('a49cd0ccf81a768fe6bb17b7bc22b2a6f211a97f40bc9dc596eddf38454e4631')

def make_license_key(code: str) -> str:
    mac = hmac.new(LICENSE_SECRET, code.strip().upper().encode(), hashlib.sha256).digest()
    key = base64.b32encode(mac).decode().rstrip('=')[:16]
    return '-'.join(key[i:i + 4] for i in range(0, 16, 4))

def main():
    if len(sys.argv) < 2:
        print(__doc__); sys.exit(1)
    code = sys.argv[1].strip()
    print('كود الجهاز :', code.upper())
    print('مفتاح الترخيص :', make_license_key(code))

if __name__ == '__main__':
    main()
