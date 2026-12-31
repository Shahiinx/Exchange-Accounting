"""أدوات مشتركة: الأرقام، التوقيت، الصلاحيات، سجل العمليات، حماية الدخول."""
import functools
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import abort, current_app, request
from flask_login import current_user

from .extensions import db
from .models import AuditLog

ZERO = Decimal('0')
Q3 = Decimal('0.001')
Q6 = Decimal('0.000001')


class FormError(Exception):
    """خطأ تحقق من مدخلات — رسالته بتنعرض للمستخدم كما هي."""


# ─── الأرقام ──────────────────────────────────────────────────────────────────

def to_dec(value, label='القيمة', required=True, positive=False, places=Q3):
    s = str(value if value is not None else '').replace(',', '').replace('٫', '.').strip()
    s = s.translate(str.maketrans('٠١٢٣٤٥٦٧٨٩', '0123456789'))
    if not s:
        if required:
            raise FormError(f'{label} مطلوب')
        return ZERO
    try:
        d = Decimal(s)
    except InvalidOperation:
        raise FormError(f'{label} غير صالح')
    if not d.is_finite() or d < 0:
        raise FormError(f'{label} غير صالح')
    if positive and d <= 0:
        raise FormError(f'{label} لازم يكون أكبر من صفر')
    return d.quantize(places)


def to_int(value, default=None):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


# ─── التوقيت ──────────────────────────────────────────────────────────────────
# التواريخ مخزّنة UTC، وبتتحوّل لتوقيت المكتب عند العرض والفلترة.

FALLBACK_OFFSETS = {'Africa/Tripoli': 2}


@lru_cache(maxsize=8)
def _load_tz(key):
    try:
        return ZoneInfo(key)
    except ZoneInfoNotFoundError:
        hours = FALLBACK_OFFSETS.get(key, 0)
        current_app.logger.warning('المنطقة الزمنية %s غير متوفرة — ثبّت tzdata. مؤقتاً UTC%+d', key, hours)
        return timezone(timedelta(hours=hours), key)


def office_tz():
    from .office import office
    return _load_tz(office().timezone)


def local_now():
    return datetime.now(office_tz())


def local_today():
    return local_now().date()


def to_local(dt):
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc).astimezone(office_tz())


def day_bounds_utc(d):
    tz = office_tz()
    start = datetime.combine(d, time.min, tzinfo=tz).astimezone(timezone.utc).replace(tzinfo=None)
    end = datetime.combine(d + timedelta(days=1), time.min, tzinfo=tz).astimezone(timezone.utc).replace(tzinfo=None)
    return start, end


def parse_day(s):
    if not s:
        return None
    if isinstance(s, date):
        return s
    try:
        return datetime.strptime(str(s), '%Y-%m-%d').date()
    except ValueError:
        return None


def filter_dates(query, column, date_from=None, date_to=None):
    if date_from:
        query = query.filter(column >= day_bounds_utc(date_from)[0])
    if date_to:
        query = query.filter(column < day_bounds_utc(date_to)[1])
    return query


# ─── الصلاحيات ────────────────────────────────────────────────────────────────

def roles_required(*roles):
    """يفحص الدور بالسيرفر. المدير مسموح له دائماً."""
    def deco(fn):
        @functools.wraps(fn)
        def wrapped(*a, **kw):
            if not current_user.is_authenticated:
                return current_app.login_manager.unauthorized()
            if not current_user.can(*roles):
                abort(403)
            return fn(*a, **kw)
        return wrapped
    return deco


admin_required = roles_required()


# ─── سجل العمليات ─────────────────────────────────────────────────────────────

def _jsonable(v):
    if isinstance(v, Decimal):
        return format(v.normalize(), 'f') if v == v.to_integral() else str(v)
    if isinstance(v, datetime):
        return v.isoformat()
    return v


def snapshot(obj, fields):
    return {f: _jsonable(getattr(obj, f)) for f in fields}


def audit(action, entity, entity_id=None, summary='', before=None, after=None, user=None):
    user = user or (current_user if current_user.is_authenticated else None)
    if before and after:  # خزّن الحقول اللي تغيّرت بس
        changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
        before = {k: before.get(k) for k in changed}
        after = {k: after.get(k) for k in changed}
    db.session.add(AuditLog(
        user_id=user.id if user else None, username=user.username if user else '—',
        action=action, entity=entity, entity_id=entity_id, summary=summary[:300],
        before=before or None, after=after or None, ip_address=request.remote_addr,
    ))


# ─── واتساب ───────────────────────────────────────────────────────────────────

def whatsapp_number(phone):
    """09x xxx xxxx → 2189xxxxxxxx (بدون + للرابط wa.me)."""
    digits = ''.join(ch for ch in (phone or '') if ch.isdigit())
    if not digits:
        return ''
    if digits.startswith('00'):
        return digits[2:]
    from .office import office
    cc = office().phone_country_code
    if digits.startswith(cc):
        return digits
    if digits.startswith('0'):
        return cc + digits[1:]
    return digits
