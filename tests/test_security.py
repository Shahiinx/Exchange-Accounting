"""الحذف بكلمة مرور وبدون cascade + الحمايات اللي بتشتغل بالخلفية."""
from app.extensions import db
from app.ledger import vault_balances
from app.models import AuditLog, Client, Currency, Operation, User, Vault
from app.security import safe_next
from tests.conftest import login

PW = {'confirm_password': 'password123'}


def make_vault(boss, name='خزينة', **opening):
    data = {'name': name, **{f'opening_{k}': v for k, v in opening.items()}}
    assert boss.post('/settings/vaults/new', data=data).status_code == 302
    with boss.application.app_context():
        return Vault.query.filter_by(name=name).one().id


def exists(app, Model, oid):
    with app.app_context():
        return db.session.get(Model, oid) is not None


# ═══ الحذف بيحتاج كلمة المرور ═════════════════════════════════════════════════

def test_delete_requires_password(app, boss):
    vid = make_vault(boss)  # خزينة فاضية بدون أي عملية
    boss.post('/settings/clients/new', data={'name': 'عميل للحذف'})
    with app.app_context():
        cid = Client.query.filter_by(name='عميل للحذف').one().id
    targets = [(f'/settings/vaults/{vid}/delete', Vault, vid), (f'/settings/clients/{cid}/delete', Client, cid),
               ('/settings/users/3/delete', User, 3)]
    for url, Model, oid in targets:
        boss.post(url)                                            # بدون كلمة مرور
        boss.post(url, data={'confirm_password': 'wrong-pass'})  # كلمة مرور غلط
        assert exists(app, Model, oid), url
        boss.post(url, data=PW)
        assert not exists(app, Model, oid), url
    boss.post('/settings/currencies/EUR/delete')
    with app.app_context():
        assert Currency.query.filter_by(code='EUR').first()
    boss.post('/settings/currencies/EUR/delete', data=PW)
    with app.app_context():
        assert not Currency.query.filter_by(code='EUR').first()


# ═══ الحذف مش cascade ═════════════════════════════════════════════════════════

def test_vault_with_any_operation_is_not_deleted(app, boss):
    vid = make_vault(boss, USD='500')  # الرصيد الافتتاحي نفسه عملية
    r = boss.post(f'/settings/vaults/{vid}/delete', data=PW)
    assert r.status_code == 302 and exists(app, Vault, vid)
    with app.app_context():
        assert Operation.query.filter_by(vault_id=vid).count() == 1  # ولا عملية انمسحت
        assert vault_balances()[vid]['USD'] == 500


def test_vault_used_as_transfer_target_is_not_deleted(app, boss):
    src = make_vault(boss, 'مصدر', USD='500')
    dst = make_vault(boss, 'هدف')
    boss.post('/transfers', data={'client_id': 1, 'vault_id': src, 'to_vault_id': dst, 'currency': 'USD',
                                  'amount': '100'})
    boss.post(f'/settings/vaults/{dst}/delete', data=PW)
    assert exists(app, Vault, dst)


def test_client_with_operations_is_not_deleted(app, boss):
    vid = make_vault(boss, USD='500', LYD='5000')
    boss.post('/exchange', data={'kind': 'buy', 'client_id': 1, 'vault_id': vid, 'currency': 'USD',
                                 'amount': '10', 'rate': '5'})
    boss.post('/settings/clients/1/delete', data=PW)
    assert exists(app, Client, 1)
    with app.app_context():
        assert Operation.query.filter_by(client_id=1).count() == 1


def test_deleting_user_keeps_their_operations(app, boss, teller):
    vid = make_vault(boss, USD='500', LYD='5000')
    teller.post('/exchange', data={'kind': 'buy', 'client_id': 1, 'vault_id': vid, 'currency': 'USD',
                                   'amount': '10', 'rate': '5'})
    boss.post('/settings/users/2/delete', data=PW)
    assert not exists(app, User, 2)
    with app.app_context():
        op = Operation.query.filter_by(kind='buy').one()  # العملية باقية
        assert op.created_by is None
        assert vault_balances()[vid]['USD'] == 510
        assert AuditLog.query.filter_by(action='delete', entity='user').count() == 1


def test_cannot_delete_self_or_last_admin(app, boss):
    boss.post('/settings/users/1/delete', data=PW)
    assert exists(app, User, 1)


def test_database_refuses_orphaning_operations(app, boss):
    """حتى لو حدا حاول يحذف من القاعدة مباشرة، المفاتيح الأجنبية بترفض (مش cascade)."""
    import pytest
    from sqlalchemy.exc import IntegrityError
    vid = make_vault(boss, USD='100')
    with app.app_context():
        if db.engine.dialect.name == 'sqlite':
            db.session.execute(db.text('PRAGMA foreign_keys=ON'))
        with pytest.raises(IntegrityError):
            db.session.execute(db.text('DELETE FROM vaults WHERE id = :id'), {'id': vid})
            db.session.flush()
        db.session.rollback()


# ═══ حمايات بتشتغل بالخلفية (ما بتغيّر طريقة الاستخدام) ══════════════════════

def test_duplicate_submit_creates_one_operation(app, boss):
    vid = make_vault(boss, USD='500', LYD='5000')
    data = {'kind': 'buy', 'client_id': 1, 'vault_id': vid, 'currency': 'USD', 'amount': '10', 'rate': '5',
            'form_token': 'tok-1'}
    boss.post('/exchange', data=data)
    r = boss.post('/exchange', data=data)  # ضغطة تانية / تحديث الصفحة
    assert r.status_code == 302
    with app.app_context():
        assert Operation.query.filter_by(kind='buy').count() == 1


def test_password_change_and_deactivation_end_sessions(app, boss, teller):
    assert teller.get('/exchange').status_code == 200
    boss.post('/settings/users/2/edit', data={'full_name': 'teller', 'role': 'tx_user', 'active': '1',
                                              'password': 'NewPass2026'})
    assert teller.get('/exchange').status_code == 302
    t2 = app.test_client()
    t2.post('/login', data={'username': 'teller', 'password': 'NewPass2026'})
    assert t2.get('/exchange').status_code == 200
    boss.post('/settings/users/2/edit', data={'full_name': 'teller', 'role': 'tx_user'})  # تعطيل
    assert t2.get('/exchange').status_code == 302


def test_safe_next():
    for bad in ('//evil.com', 'https://evil.com', '/\\evil.com', 'javascript:alert(1)', 'evil.com'):
        assert safe_next(bad) is None
    assert safe_next('/exchange?pick=3') == '/exchange?pick=3'


def test_login_redirect_not_open(app):
    r = app.test_client().post('/login?next=//evil.com', data={'username': 'boss', 'password': 'password123'})
    assert r.headers['Location'] == '/'


def test_strict_csp_and_cookies(app, boss):
    r = boss.get('/')
    assert 'unsafe-eval' not in r.headers['Content-Security-Policy']
    cookie = app.test_client().post('/login', data={'username': 'boss', 'password': 'password123'}) \
        .headers.get('Set-Cookie', '')
    assert 'HttpOnly' in cookie and 'SameSite=Lax' in cookie


def test_xss_escaped(app, boss):
    boss.post('/settings/clients/new', data={'name': '<script>alert(1)</script>'})
    r = boss.get('/clients')
    assert b'<script>alert(1)</script>' not in r.data and b'&lt;script&gt;' in r.data


def test_teller_still_logs_in_after_admin_lockout(app):
    login(app, 'teller')
