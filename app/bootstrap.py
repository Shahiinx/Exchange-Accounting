"""اللي بيصير عند كل تشغيل للموقع (serve.py): العملات والخزائن الأساسية، وحساب المدير العام."""
from decimal import Decimal

from sqlalchemy import func
from werkzeug.security import check_password_hash, generate_password_hash

from .config import ConfigError
from .extensions import db
from .models import Currency, User, Vault
from .office import ensure_row, office

DEFAULT_CURRENCIES = (
    ('USD', 'دولار أمريكي', '1', '1'),
    ('LYD', 'دينار ليبي', '0.1830', '0.1838'),
    ('EUR', 'يورو', '1.0800', '1.0840'),
)
DEFAULT_VAULTS = ('الخزينة الرئيسية', 'خزينة الفرع')


def ensure_defaults():
    """العملات الثلاث والخزينتين، بس إذا مش موجودين. آمن للتشغيل كل مرة. بيرجّع عدد العملات الجديدة."""
    added = 0
    for code, name, buy, sell in DEFAULT_CURRENCIES:
        if not Currency.query.filter_by(code=code).first():
            db.session.add(Currency(code=code, name=name, buy_rate=Decimal(buy), sell_rate=Decimal(sell)))
            added += 1
    if not Vault.query.first():
        db.session.add_all(Vault(name=n) for n in DEFAULT_VAULTS)
    db.session.commit()
    ensure_row()
    # إذا المتغير LOCAL_CURRENCY أو BASE_CURRENCY عملة مش موجودة، بتنضاف بسعر 1 والمدير بيعدّله
    for code in {office().local_currency, office().base_currency}:
        if not Currency.query.filter_by(code=code).first():
            db.session.add(Currency(code=code, name=code, buy_rate=Decimal(1), sell_rate=Decimal(1)))
            added += 1
    db.session.commit()
    return added


def manager():
    """المدير العام: الحساب اللي انعمل من APP_USERNAME/APP_PASSWORD، وإلا أول مدير."""
    return (User.query.filter(User.setup_hash.isnot(None)).order_by(User.id).first()
            or User.query.filter_by(role=User.ROLE_ADMIN).order_by(User.id).first())


def apply_setup_account(username, password):
    """APP_USERNAME وAPP_PASSWORD ← حساب المدير العام.

    كلمة المرور بتنحسب مرة وحدة: إذا المدير غيّرها من صفحة المستخدمين، إعادة التشغيل ما بتغيّرها.
    إذا حطيت قيمة جديدة لـ APP_PASSWORD وأعدت التشغيل، بتصير هي كلمة المرور (لما تنتسى).
    الاسم بيتبع APP_USERNAME؛ بدونه المدير بيضل على اسمه الحالي.
    """
    if not password:
        return None
    user = manager()
    if user is None:
        user = User(username=username or 'admin', full_name='المدير العام', role=User.ROLE_ADMIN)
        db.session.add(user)
    if username and user.username != username:
        taken = User.query.filter(func.lower(User.username) == username.lower(), User.id != user.id).first()
        if taken:
            db.session.rollback()
            raise ConfigError('اسم المستخدم بالمتغير APP_USERNAME مستعمل لموظف. اختر اسم ثاني.')
        user.username = username
    user.role, user.active = User.ROLE_ADMIN, True
    if not (user.setup_hash and check_password_hash(user.setup_hash, password)):
        user.password_hash = user.setup_hash = generate_password_hash(password)
        user.revoke_sessions()
    db.session.commit()
    return user
