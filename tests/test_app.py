import pytest
import time
from decimal import Decimal

from app.extensions import db
from app.ledger import client_balances, vault_balances
from app.models import AuditLog, Currency, Operation, User
from tests.conftest import login
from app.pdf import make_share_token


def balances(app):
    with app.app_context():
        return {vid: {k: float(v) for k, v in b.items()} for vid, b in vault_balances().items()}


def client_bal(app, cid=1):
    with app.app_context():
        return {k: float(v) for k, v in client_balances(cid).get(cid, {}).items()}


def open_vault(boss):
    """خزينة جديدة برصيد افتتاحي (بتنسجل كعملية opening)."""
    r = boss.post('/settings/vaults/new', data={'name': 'خزينة الاختبار', 'opening_USD': '1000', 'opening_LYD': '5000'})
    assert r.status_code == 302
    return 3


# ─── الأرصدة محسوبة من العمليات ───────────────────────────────────────────────

def test_buy_sell_balances_and_delete(app, boss, teller):
    vid = open_vault(boss)
    assert balances(app)[vid] == {'USD': 1000, 'LYD': 5000}

    r = teller.post('/exchange', data={'kind': 'buy', 'client_id': 1, 'vault_id': vid, 'currency': 'USD',
                                       'amount': '100', 'rate': '5.1'})
    assert r.status_code == 302 and '/ops/' in r.headers['Location']
    assert balances(app)[vid] == {'USD': 1100, 'LYD': 4490}
    assert client_bal(app) == {'USD': 100, 'LYD': -510}

    teller.post('/exchange', data={'kind': 'sell', 'client_id': 1, 'vault_id': vid, 'currency': 'USD',
                                   'amount': '50', 'rate': '5.2', 'equiv_amount': '260'})
    assert balances(app)[vid] == {'USD': 1050, 'LYD': 4750}

    with app.app_context():
        tx = Operation.query.filter_by(kind='buy').first()
        tx_id, ref = tx.id, tx.reference_no
    assert teller.post(f'/ops/{tx_id}/delete').status_code == 403
    assert boss.post(f'/ops/{tx_id}/delete').status_code == 302
    assert boss.post(f'/ops/{tx_id}/delete').status_code == 404
    # الحذف بيصحح الرصيد تلقائياً لأنه محسوب
    assert balances(app)[vid] == {'USD': 950, 'LYD': 5260}
    with app.app_context():
        log = AuditLog.query.filter_by(action='delete', entity='operation').one()
        assert log.before['reference_no'] == ref and log.before['amount'] == '100'


def test_cash_and_transfer_with_commission(app, boss, cashier):
    vid = open_vault(boss)
    assert cashier.post('/cash', data={'kind': 'deposit', 'client_id': 1, 'vault_id': vid, 'currency': 'USD',
                                       'amount': '200'}).status_code == 302
    # عمولة بدون خزينة → مرفوض
    r = cashier.post('/transfers', data={'client_id': 1, 'vault_id': vid, 'to_vault_id': 1, 'currency': 'USD',
                                         'amount': '100', 'commission_amount': '5', 'commission_currency': 'USD',
                                         'commission_type': 'لنا'})
    assert r.status_code == 422
    r = cashier.post('/transfers', data={'client_id': 1, 'vault_id': vid, 'to_vault_id': 1, 'currency': 'USD',
                                         'amount': '100', 'commission_amount': '5', 'commission_currency': 'USD',
                                         'commission_type': 'لنا', 'commission_vault_id': vid})
    assert r.status_code == 302
    b = balances(app)
    assert b[vid]['USD'] == 1000 + 200 - 100 + 5 and b[1]['USD'] == 100
    # إيداع 200 (له عندنا) + عمولة لنا 5 → 205
    assert client_bal(app) == {'USD': 205}


def test_permissions(app, boss, teller, cashier):
    vid = open_vault(boss)
    assert cashier.post('/exchange', data={'kind': 'buy', 'client_id': 1, 'vault_id': vid, 'currency': 'USD',
                                           'amount': '1', 'rate': '5'}).status_code == 403
    assert teller.post('/cash', data={'kind': 'deposit', 'vault_id': vid, 'currency': 'USD',
                                      'amount': '1'}).status_code == 403
    for c in (teller, cashier):
        assert c.get('/settings/users').status_code == 403
        assert c.get('/audit/').status_code == 403
        assert c.post(f'/settings/vaults/{vid}/delete', data={'confirm_password': 'password123'}).status_code == 403
        assert c.post('/settings/clients/1/delete', data={'confirm_password': 'password123'}).status_code == 403
        assert c.post('/settings/currencies', data={'code': 'GBP', 'name': 'x', 'buy_rate': 1,
                                                    'sell_rate': 1}).status_code == 403
        assert c.post('/settings/clients/new', data={'name': f'جديد {id(c)}'}).status_code == 302
        assert c.get('/clients/1').status_code == 200


def test_cannot_delete_used_records(app, boss, teller):
    vid = open_vault(boss)
    teller.post('/exchange', data={'kind': 'buy', 'client_id': 1, 'vault_id': vid, 'currency': 'USD',
                                   'amount': '10', 'rate': '5'})
    pw = {'confirm_password': 'password123'}
    boss.post('/settings/clients/1/delete', data=pw)
    boss.post(f'/settings/vaults/{vid}/delete', data=pw)
    boss.post('/settings/currencies/USD/delete', data=pw)
    with app.app_context():
        from app.models import Client, Currency, Vault
        assert db.session.get(Client, 1) and db.session.get(Vault, vid) and Currency.query.filter_by(code='USD').first()
    # تعديل الخزينة بيغيّر الاسم بس، وما بيمس الأرصدة
    assert boss.post(f'/settings/vaults/{vid}/edit', data={'name': 'اسم جديد'}).status_code == 302
    assert balances(app)[vid]['USD'] == 1010


def test_validation(app, boss):
    vid = open_vault(boss)
    for bad in ({'amount': '-5', 'rate': '5'}, {'amount': 'abc', 'rate': '5'}, {'amount': '5', 'rate': '0'}):
        r = boss.post('/exchange', data={'kind': 'buy', 'client_id': 1, 'vault_id': vid, 'currency': 'USD', **bad})
        assert r.status_code == 422, bad
    r = boss.post('/exchange', data={'kind': 'buy', 'client_id': 1, 'vault_id': vid, 'currency': 'XXX',
                                     'amount': '5', 'rate': '5'})
    assert r.status_code == 422
    # أرقام عربية مقبولة
    r = boss.post('/cash', data={'kind': 'deposit', 'vault_id': vid, 'currency': 'USD', 'amount': '١٢٫٥'})
    assert r.status_code == 302
    assert balances(app)[vid]['USD'] == 1012.5
    assert boss.get('/exchange?limit=abc&client_id=x').status_code == 200


# ─── الكشف، الـ PDF، المشاركة ─────────────────────────────────────────────────

def test_statement_pdf_and_share(app, boss, teller):
    vid = open_vault(boss)
    teller.post('/exchange', data={'kind': 'buy', 'client_id': 1, 'vault_id': vid, 'currency': 'USD',
                                   'amount': '100', 'rate': '5'})
    page = teller.get('/clients/1')
    assert page.status_code == 200 and 'عليه لنا'.encode() in page.data

    pdf = teller.get('/clients/1/statement.pdf')
    assert pdf.status_code == 200 and pdf.data[:4] == b'%PDF'

    r = teller.post('/clients/1/share')
    data = r.get_json()
    assert data['wa_url'].startswith('https://wa.me/218912345678?text=')
    public = app.test_client().get(data['url'].replace('http://localhost', ''))
    assert public.status_code == 200 and public.data[:4] == b'%PDF'

    assert app.test_client().get('/s/not-a-token').status_code == 404
    with app.app_context():
        app.config['SHARE_LINK_HOURS'] = 0
        token = make_share_token({'t': 'st', 'id': 1})
    time.sleep(1.1)
    assert app.test_client().get(f'/s/{token}').status_code == 410
    # بدون تسجيل دخول ما في وصول للكشف العادي
    assert app.test_client().get('/clients/1/statement.pdf').status_code == 302


def test_receipt_pdf_and_ref_search(app, boss, teller):
    vid = open_vault(boss)
    r = teller.post('/exchange', data={'kind': 'buy', 'client_id': 1, 'vault_id': vid, 'currency': 'USD',
                                       'amount': '10', 'rate': '5'})
    op_id = int(r.headers['Location'].split('/ops/')[1].split('?')[0])
    assert teller.get(f'/ops/{op_id}/pdf').data[:4] == b'%PDF'
    with app.app_context():
        ref = db.session.get(Operation, op_id).reference_no
    r = teller.get(f"/ref?q={ref.split('-')[1]}&go=1")
    assert r.status_code == 302 and r.headers['Location'].endswith(f'/ops/{op_id}')


def test_statement_date_range(app, boss, teller):
    vid = open_vault(boss)
    teller.post('/exchange', data={'kind': 'buy', 'client_id': 1, 'vault_id': vid, 'currency': 'USD',
                                   'amount': '100', 'rate': '5'})
    with app.app_context():
        op = Operation.query.filter_by(kind='buy').one()
        from datetime import timedelta
        op.date = op.date - timedelta(days=30)
        db.session.commit()
    from app.utils import local_today
    with app.app_context():
        today = local_today().isoformat()
    page = teller.get(f'/clients/1?from={today}')
    assert 'لا توجد حركات بهذه الفترة'.encode() in page.data
    # الرصيد الختامي لسا بيشمل العملية القديمة
    assert b'-500' in page.data


# ─── الأمان ───────────────────────────────────────────────────────────────────

def test_csrf_enforced(app):
    app.config['WTF_CSRF_ENABLED'] = True
    c = app.test_client()
    r = c.post('/login', data={'username': 'boss', 'password': 'password123'})
    assert r.status_code == 302 and '/login' not in r.headers['Location'] or r.status_code == 400
    assert c.get('/').status_code == 302  # ما سجّل دخول


def test_login_throttle(app):
    c = app.test_client()
    for _ in range(5):
        assert c.post('/login', data={'username': 'boss', 'password': 'wrong'}).status_code == 401
    r = c.post('/login', data={'username': 'boss', 'password': 'password123'})
    assert r.status_code == 429 and 'مقفل مؤقتاً'.encode() in r.data
    # القفل محفوظ بالقاعدة — متصفح جديد من نفس الـ IP كمان مقفول
    assert app.test_client().post('/login', data={'username': 'boss', 'password': 'password123'}).status_code == 429
    # مستخدم تاني من نفس الجهاز لسا بيقدر يدخل
    assert app.test_client().post('/login', data={'username': 'teller', 'password': 'password123'}).status_code == 302


def test_last_admin_protected(app, boss):
    r = boss.post('/settings/users/1/edit', data={'full_name': 'x', 'role': 'tx_user', 'active': '1'})
    assert r.status_code == 422
    r = boss.post('/settings/users/new', data={'username': 'x', 'full_name': 'x', 'role': 'tx_user', 'password': 'short'})
    assert r.status_code == 422


def test_audit_update_records_before_after(app, boss):
    boss.post('/settings/clients/1/edit', data={'name': 'أحمد علي', 'phone': '0911111111'})
    with app.app_context():
        log = AuditLog.query.filter_by(action='update', entity='client').one()
        assert log.before == {'name': 'أحمد', 'phone': '0912345678'}
        assert log.after == {'name': 'أحمد علي', 'phone': '0911111111'}


def test_pwa_and_headers(app, boss):
    m = boss.get('/manifest.webmanifest')
    assert m.get_json()['display'] == 'standalone'
    sw = boss.get('/sw.js')
    assert sw.headers['Service-Worker-Allowed'] == '/'
    r = boss.get('/')
    assert r.headers['X-Frame-Options'] == 'DENY' and 'Content-Security-Policy' in r.headers


def test_migrations_apply_cleanly(tmp_path):
    """migrations/ لازم تطابق الموديلات وتشتغل على قاعدة فاضية."""
    import os
    from flask_migrate import upgrade
    from app import create_app
    from app.config import TestConfig

    class MCfg(TestConfig):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 'm.db'}"
        SQLALCHEMY_ENGINE_OPTIONS = {}
    app = create_app(MCfg)
    with app.app_context():
        upgrade(directory=os.path.join(os.path.dirname(__file__), '..', 'migrations'))
        from sqlalchemy import inspect
        tables = set(inspect(db.engine).get_table_names())
        assert {'users', 'operations', 'vaults', 'audit_logs', 'ref_counters', 'login_attempts'} <= tables
        assert 'app_settings' not in tables
        assert 'vault_currencies' not in tables


def test_pdf_falls_back_to_html_without_weasyprint(app, boss, monkeypatch):
    """ويندوز بدون Pango: بدل ما يوقع، بيرجع صفحة HTML للطباعة."""
    import app.pdf as pdf
    monkeypatch.setattr(pdf, '_weasy', None)
    monkeypatch.setattr(pdf, '_weasy_error', 'cannot load library pango')
    r = boss.get('/clients/1/statement.pdf')
    assert r.status_code == 200 and r.content_type.startswith('text/html')
    assert 'طباعة'.encode() in r.data and 'كشف حساب'.encode() in r.data


# ─── العملات متاحة بكل الخزائن تلقائياً ──────────────────────────────────────

def test_new_currency_available_in_all_vaults(app, boss, teller, cashier):
    vid = open_vault(boss)
    boss.post('/settings/currencies', data={'code': 'TRY', 'name': 'ليرة', 'buy_rate': '0.032', 'sell_rate': '0.032'})
    for v in (1, 2):
        cashier.post('/cash', data={'kind': 'deposit', 'vault_id': v, 'currency': 'LYD', 'amount': '1000'})
    cashier.post('/cash', data={'kind': 'deposit', 'vault_id': 1, 'currency': 'EUR', 'amount': '50'})
    for v in (1, 2, vid):  # أي خزينة، بدون أي إعداد إضافي
        r = teller.post('/exchange', data={'kind': 'buy', 'client_id': 1, 'vault_id': v, 'currency': 'TRY',
                                           'amount': '1000', 'rate': '0.16'})
        assert r.status_code == 302
    r = cashier.post('/transfers', data={'client_id': 1, 'vault_id': 1, 'to_vault_id': 2, 'currency': 'EUR',
                                         'amount': '5', 'commission_amount': '1', 'commission_currency': 'TRY',
                                         'commission_type': 'لنا', 'commission_vault_id': vid})
    assert r.status_code == 302
    b = balances(app)
    assert b[1]['TRY'] == 1000 and b[1]['EUR'] == 45 and b[2]['EUR'] == 5 and b[vid]['TRY'] == 1001
    # عملة غير معرّفة بالنظام مرفوضة
    r = teller.post('/exchange', data={'kind': 'buy', 'client_id': 1, 'vault_id': 1, 'currency': 'XYZ',
                                       'amount': '1', 'rate': '1'})
    assert r.status_code == 422


# ─── المتوسط ─────────────────────────────────────────────────────────────────

def test_average_rate(app, boss, teller):
    vid = open_vault(boss)
    # العميل باع لنا 100$ بسعر 5.1 و200$ بسعر 5.4 → له 300$ وعليه... لا: إحنا دفعنا له دينار
    teller.post('/exchange', data={'kind': 'buy', 'client_id': 1, 'vault_id': vid, 'currency': 'USD',
                                   'amount': '100', 'rate': '5.1'})
    teller.post('/exchange', data={'kind': 'buy', 'client_id': 1, 'vault_id': vid, 'currency': 'USD',
                                   'amount': '200', 'rate': '5.4'})
    # صافي: +300 USD، −1590 LYD → المتوسط 5.3
    with app.app_context():
        from app.ledger import average_rate
        b = client_balances(1)[1]
        avg = average_rate(b)
        assert avg['value'] == Decimal('5.3000') and avg['label'] == 'متوسط السعر' and avg['opposite']
        assert average_rate({'USD': Decimal('10')}) is None
        same = average_rate({'USD': Decimal('10'), 'LYD': Decimal('20')})
        assert same['label'] == 'نسبة LYD/USD' and not same['opposite']
    page = boss.get('/clients')
    assert 'المتوسط'.encode() in page.data and b'5.3' in page.data
    st = boss.get('/clients/1')
    assert 'متوسط السعر'.encode() in st.data and b'5.3' in st.data
    assert b'5.3' in boss.get('/').data


def test_migrations_with_linked_data_and_resume_after_failure(tmp_path):
    """التحديث لازم يشتغل على قاعدة فيها عملاء وعمليات مرتبطة (مش بس قاعدة فاضية)،
    ولازم يكمّل صح لو تحديث سابق فشل بالنص وخلّى بقايا."""
    import os
    import sqlite3
    from flask_migrate import upgrade
    from app import create_app
    from app.config import TestConfig

    path = tmp_path / 'old.db'

    class MCfg(TestConfig):
        SQLALCHEMY_DATABASE_URI = f'sqlite:///{path}'
        SQLALCHEMY_ENGINE_OPTIONS = {}
    mig = os.path.join(os.path.dirname(__file__), '..', 'migrations')
    app = create_app(MCfg)
    with app.app_context():
        upgrade(directory=mig, revision='eba68547a9a1')
    con = sqlite3.connect(path)
    con.executescript("""
        INSERT INTO users(id,username,password_hash,full_name,role,active,created_at) VALUES(1,'u','x','u','admin',1,'2026-12-01');
        INSERT INTO currencies(id,code,name,buy_rate,sell_rate) VALUES(1,'USD','d',1,1);
        INSERT INTO clients(id,name,phone,note,created_at) VALUES(1,'c','','','2026-12-01');
        INSERT INTO vaults(id,name) VALUES(1,'v');
        INSERT INTO operations(id,reference_no,date,kind,client_id,vault_id,currency,amount,commission_amount,note,created_by,created_at)
        VALUES(1,'2026-1000','2026-12-01','deposit',1,1,'USD',100,0,'',1,'2026-12-01');
        -- بقايا محاولة فاشلة (متل اللي صارت على ويندوز)
        CREATE TABLE login_attempts (id INTEGER PRIMARY KEY, ip_address VARCHAR(64) NOT NULL, username VARCHAR(80) NOT NULL,
                                     success BOOLEAN NOT NULL, timestamp DATETIME NOT NULL);
        CREATE TABLE _alembic_tmp_clients (id INTEGER);
    """)
    con.commit()
    con.close()
    with app.app_context():
        upgrade(directory=mig)
        from app.ledger import vault_balances
        assert vault_balances()[1]['USD'] == 100
        tables = set(sa_tables(db))
        assert '_alembic_tmp_clients' not in tables and 'login_attempts' in tables


def sa_tables(db):
    from sqlalchemy import inspect
    return inspect(db.engine).get_table_names()


def test_healthz_is_public(app):
    r = app.test_client().get('/healthz')
    assert r.status_code == 200 and r.get_json()['status'] == 'ok'


# ─── التنصيب: حساب المدير من APP_USERNAME / APP_PASSWORD ───────────────────────

def test_setup_account_creates_and_keeps_changed_password(app):
    from app.bootstrap import apply_setup_account
    with app.app_context():
        u = apply_setup_account('owner', 'first-pass-1')
        assert u.username == 'owner' and u.is_admin and u.check_password('first-pass-1')
        # المدير غيّر كلمة مروره من الموقع → إعادة التشغيل بنفس APP_PASSWORD ما بتغيّرها
        u.set_password('changed-by-hand')
        db.session.commit()
        u = apply_setup_account('owner', 'first-pass-1')
        assert u.check_password('changed-by-hand')
        # قيمة جديدة لـ APP_PASSWORD (نسيان كلمة المرور) → بتصير هي كلمة المرور
        u = apply_setup_account('owner', 'new-pass-22')
        assert u.check_password('new-pass-22')
        # تغيير APP_USERNAME بيغيّر اسم نفس الحساب، ما بيعمل حساب ثاني
        u2 = apply_setup_account('chief', 'new-pass-22')
        assert u2.id == u.id and u2.username == 'chief'


def test_setup_account_name_taken_by_employee(app):
    from app.bootstrap import apply_setup_account
    from app.config import ConfigError
    with app.app_context():
        apply_setup_account('owner', 'first-pass-1')
        with pytest.raises(ConfigError):
            apply_setup_account('teller', 'first-pass-1')


def test_first_run_setup_page(app):
    c = app.test_client()
    with app.app_context():
        Operation.query.delete()
        AuditLog.query.delete()
        User.query.delete()
        db.session.commit()
    assert c.get('/login').headers['Location'].endswith('/setup')
    r = c.post('/setup', data={'username': 'me', 'password': 'short', 'password2': 'short'})
    assert r.status_code == 422
    r = c.post('/setup', data={'username': 'me', 'full_name': 'أنا', 'password': 'good-pass-1', 'password2': 'good-pass-1'})
    assert r.status_code == 302
    assert c.get('/').status_code == 200
    # بعد ما صار في مستخدم، صفحة الإعداد بتسكّر
    assert app.test_client().get('/setup').status_code == 302


def test_health_endpoint(app):
    r = app.test_client().get('/health')
    assert r.status_code == 200 and r.get_json()['status'] == 'ok'


# ─── إعدادات المكتب: كل زبون بعملته ومنطقته ──────────────────────────────────────

def _office_post(c, **kw):
    data = {'office_name': 'مكتب النيل', 'local_currency': 'LYD', 'base_currency': 'USD',
            'timezone': 'Africa/Cairo', 'phone_country_code': '20'}
    data.update(kw)
    return c.post('/settings/office', data=data)


def test_office_settings_admin_only(app):
    assert login(app, 'teller').get('/settings/office').status_code == 403
    assert login(app, 'boss').get('/settings/office').status_code == 200


def test_office_settings_change_local_currency(app):
    from app.ledger import average_rate
    from app.office import office
    from app.utils import whatsapp_number
    c = login(app, 'boss')
    with app.app_context():
        db.session.add(Currency(code='EGP', name='جنيه', buy_rate=Decimal('0.02'), sell_rate=Decimal('0.021')))
        db.session.commit()
    assert _office_post(c, local_currency='EGP').status_code == 302
    with app.test_request_context():
        o = office()
        assert (o.office_name, o.local_currency, o.timezone, o.phone_country_code) == \
            ('مكتب النيل', 'EGP', 'Africa/Cairo', '20')
        # المتوسط صار بالجنيه، وواتساب بمفتاح مصر
        assert average_rate({'USD': Decimal(100), 'EGP': Decimal(-5000)})['value'] == Decimal(50)
        assert whatsapp_number('01012345678') == '201012345678'
    page = c.get('/exchange').get_data(as_text=True)
    assert 'مكتب النيل' in page and 'EGP' in page


def test_office_settings_base_change_rescales_rates(app):
    c = login(app, 'boss')
    assert _office_post(c, base_currency='EUR', timezone='Africa/Tripoli').status_code == 302
    with app.app_context():
        rates = {x.code: x.buy_rate for x in Currency.query.all()}
    # قبل: USD=1, LYD=0.2, EUR=1.1 (بالدولار) → بعد: باليورو
    assert rates['EUR'] == 1
    assert rates['USD'] == Decimal('0.909091')
    assert rates['LYD'] == Decimal('0.181818')


def test_office_settings_validation(app):
    c = login(app, 'boss')
    assert _office_post(c, base_currency='LYD').status_code == 422           # نفس العملة
    assert _office_post(c, timezone='Mars/Olympus').status_code == 422      # منطقة مش معروفة
    assert _office_post(c, local_currency='XXX').status_code == 422         # عملة مش معرّفة


def test_local_and_base_currency_cannot_be_deleted(app):
    c = login(app, 'boss')
    _office_post(c, local_currency='EUR', base_currency='USD', timezone='Africa/Tripoli')
    with app.app_context():
        eur = Currency.query.filter_by(code='EUR').first().code
    c.post(f'/settings/currencies/{eur}/delete', data={'confirm_password': 'password123'})
    with app.app_context():
        assert Currency.query.filter_by(code='EUR').first() is not None
