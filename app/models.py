from datetime import datetime, timezone
from decimal import Decimal

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db

# المبالغ Numeric(18,3) والأسعار Numeric(18,6) — مش float، حتى ما يصير خطأ تقريب
Amount = db.Numeric(18, 3)
Rate = db.Numeric(18, 6)


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ─── المستخدمون ───────────────────────────────────────────────────────────────

class User(UserMixin, db.Model):
    __tablename__ = 'users'
    ROLE_ADMIN = 'admin'
    ROLE_TX = 'tx_user'
    ROLE_CASH = 'cash_user'
    ROLES = {
        ROLE_ADMIN: 'مدير',
        ROLE_TX: 'موظف صرافة',
        ROLE_CASH: 'موظف خزينة',
    }

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    full_name = db.Column(db.String(200), nullable=False, default='')
    role = db.Column(db.String(20), nullable=False, default=ROLE_TX)
    active = db.Column(db.Boolean, nullable=False, default=True)
    # بيزيد عند تغيير كلمة السر أو الدور أو التعطيل
    # → كل الجلسات وكوكيز "تذكرني" القديمة بتبطل فوراً
    session_version = db.Column(db.Integer, nullable=False, default=0, server_default='0')
    # بصمة APP_PASSWORD اللي انعمل فيها حساب المدير العام — بتمنع إعادة التشغيل من الكتابة فوق
    # كلمة مرور غيّرها المدير، وبتسمح بتغييرها لما تتغيّر قيمة APP_PASSWORD (نسيان كلمة المرور)
    setup_hash = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    @property
    def is_active(self):
        return self.active

    def get_id(self):
        return f'{self.id}:{self.session_version}'

    def revoke_sessions(self):
        self.session_version = (self.session_version or 0) + 1

    @property
    def is_admin(self):
        return self.role == self.ROLE_ADMIN

    @property
    def role_label(self):
        return self.ROLES.get(self.role, self.role)

    def can(self, *roles):
        return self.is_admin or self.role in roles

    def set_password(self, raw):
        self.password_hash = generate_password_hash(raw)

    def check_password(self, raw):
        return check_password_hash(self.password_hash, raw)


# ─── العملات والعملاء والخزائن ────────────────────────────────────────────────

class Currency(db.Model):
    __tablename__ = 'currencies'
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(10), unique=True, nullable=False)
    name = db.Column(db.String(100), nullable=False)
    # كم دولار تساوي وحدة واحدة (الدينار الليبي ≈ 0.18)
    buy_rate = db.Column(Rate, nullable=False, default=Decimal('1'))
    sell_rate = db.Column(Rate, nullable=False, default=Decimal('1'))


class Client(db.Model):
    __tablename__ = 'clients'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False, index=True)
    phone = db.Column(db.String(50), nullable=False, default='')
    note = db.Column(db.Text, nullable=False, default='')
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)


class Vault(db.Model):
    """الخزينة ما بتخزّن رصيد — الرصيد بينحسب دائماً من العمليات (ledger.py).
    كل العملات المعرّفة بالنظام متاحة بكل الخزائن تلقائياً."""
    __tablename__ = 'vaults'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)


# ─── العمليات ─────────────────────────────────────────────────────────────────

class Operation(db.Model):
    """جدول واحد لكل أنواع العمليات. أثر كل نوع على الأرصدة معرّف بـ ledger.py:

    opening   رصيد افتتاحي:  + amount على (vault, currency)
    buy       شراء عملة:      + amount (currency)   − equiv_amount (equiv_currency)
    sell      بيع عملة:       − amount (currency)   + equiv_amount (equiv_currency)
    deposit   قبض:            + amount
    withdraw  صرف:            − amount
    transfer  بدل:            − amount من vault،  + amount على to_vault،
                               ± العمولة على commission_vault (لنا +، علينا −)
    """
    __tablename__ = 'operations'
    KINDS = {
        'opening': 'رصيد افتتاحي', 'buy': 'شراء', 'sell': 'بيع',
        'deposit': 'قبض', 'withdraw': 'صرف', 'transfer': 'بدل',
    }
    TITLES = {
        'opening': 'رصيد افتتاحي', 'buy': 'إيصال شراء عملة', 'sell': 'إيصال بيع عملة',
        'deposit': 'إيصال قبض', 'withdraw': 'إيصال صرف', 'transfer': 'إيصال بدل',
    }
    COMMISSION_TYPES = ('علينا', 'لنا')

    id = db.Column(db.Integer, primary_key=True)
    reference_no = db.Column(db.String(20), unique=True, nullable=False, index=True)
    date = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    kind = db.Column(db.String(12), nullable=False, index=True)

    client_id = db.Column(db.Integer, db.ForeignKey('clients.id'), nullable=True, index=True)
    vault_id = db.Column(db.Integer, db.ForeignKey('vaults.id'), nullable=False, index=True)
    to_vault_id = db.Column(db.Integer, db.ForeignKey('vaults.id'), nullable=True, index=True)

    currency = db.Column(db.String(10), nullable=False)
    amount = db.Column(Amount, nullable=False)

    rate = db.Column(Rate, nullable=True)
    equiv_amount = db.Column(Amount, nullable=True)
    equiv_currency = db.Column(db.String(10), nullable=True)

    commission_amount = db.Column(Amount, nullable=False, default=Decimal('0'))
    commission_currency = db.Column(db.String(10), nullable=True)
    commission_type = db.Column(db.String(10), nullable=True)
    commission_vault_id = db.Column(db.Integer, db.ForeignKey('vaults.id'), nullable=True)

    note = db.Column(db.Text, nullable=False, default='')
    created_by = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    # رمز فريد لكل نموذج — بيمنع تسجيل نفس العملية مرتين (ضغط مزدوج أو إعادة إرسال)
    form_token = db.Column(db.String(64), unique=True, nullable=True)

    client = db.relationship('Client', lazy='joined')
    vault = db.relationship('Vault', foreign_keys=[vault_id], lazy='joined')
    to_vault = db.relationship('Vault', foreign_keys=[to_vault_id], lazy='joined')
    commission_vault = db.relationship('Vault', foreign_keys=[commission_vault_id], lazy='joined')
    creator = db.relationship('User', foreign_keys=[created_by], lazy='joined')

    @property
    def kind_label(self):
        return self.KINDS.get(self.kind, self.kind)

    @property
    def title(self):
        return self.TITLES.get(self.kind, self.kind_label)

    @property
    def vault_label(self):
        if self.kind == 'transfer':
            return f'{self.vault.name} ← {self.to_vault.name}'
        return self.vault.name


class OfficeSettings(db.Model):
    """إعدادات المكتب — صف واحد (id=1). كل زبون بيضبطها من صفحة الإعدادات بدون تعديل الكود.
    أول قيم بتنوخد من متغيرات البيئة (OFFICE_NAME، APP_TIMEZONE، PHONE_COUNTRY_CODE)."""
    __tablename__ = 'office_settings'
    id = db.Column(db.Integer, primary_key=True)
    office_name = db.Column(db.String(120), nullable=False)
    local_currency = db.Column(db.String(10), nullable=False)   # العملة المحلية: مقابلها الصرافة والمتوسط
    base_currency = db.Column(db.String(10), nullable=False)    # عملة التقييم: الأسعار والصافي بتنحسب فيها
    timezone = db.Column(db.String(60), nullable=False)
    phone_country_code = db.Column(db.String(6), nullable=False)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class RefCounter(db.Model):
    """عدّاد الرقم الإشاري لكل سنة."""
    __tablename__ = 'ref_counters'
    year = db.Column(db.Integer, primary_key=True)
    last = db.Column(db.Integer, nullable=False)


class LoginAttempt(db.Model):
    """محاولات الدخول محفوظة بالقاعدة — القفل بيشتغل عبر كل workers وبعد إعادة التشغيل."""
    __tablename__ = 'login_attempts'
    id = db.Column(db.Integer, primary_key=True)
    ip_address = db.Column(db.String(64), nullable=False, index=True)
    username = db.Column(db.String(80), nullable=False, index=True)
    success = db.Column(db.Boolean, nullable=False, default=False)
    timestamp = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)


# ─── سجل العمليات ─────────────────────────────────────────────────────────────

class AuditLog(db.Model):
    __tablename__ = 'audit_logs'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True, index=True)
    username = db.Column(db.String(80), nullable=False)
    action = db.Column(db.String(20), nullable=False)       # create | update | delete | login | logout | share
    entity = db.Column(db.String(30), nullable=False)       # operation | client | vault | currency | user | auth
    entity_id = db.Column(db.Integer, nullable=True)
    summary = db.Column(db.String(300), nullable=False, default='')
    before = db.Column(db.JSON, nullable=True)
    after = db.Column(db.JSON, nullable=True)
    ip_address = db.Column(db.String(64), nullable=True)
    timestamp = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)

    ACTIONS = {'create': 'إضافة', 'update': 'تعديل', 'delete': 'حذف', 'login': 'دخول',
               'login_failed': 'دخول فاشل', 'logout': 'خروج', 'share': 'مشاركة', 'rates': 'تحديث أسعار'}
    ENTITIES = {'operation': 'عملية', 'client': 'عميل', 'vault': 'خزينة', 'currency': 'عملة',
                'user': 'مستخدم', 'auth': 'الجلسة', 'statement': 'كشف', 'settings': 'إعدادات'}
