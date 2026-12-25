"""الأمان: الجلسات، كلمة المرور قبل الحذف، قفل الدخول، التحويلات الآمنة."""
import functools
from datetime import timedelta
from urllib.parse import urlsplit

from flask import current_app, flash, redirect, request, url_for
from flask_login import current_user

from .extensions import db
from .models import LoginAttempt, User, utcnow

# ─── تحميل المستخدم من الجلسة ─────────────────────────────────────────────────

def load_user(raw_id):
    """المعرّف بالجلسة = "id:version". لو المستخدم انعطّل أو تغيّرت كلمة سره أو دوره،
    الـ version بيتغير وكل الجلسات القديمة (وكوكيز تذكرني) بتبطل فوراً."""
    try:
        uid, ver = str(raw_id).split(':', 1)
        user = db.session.get(User, int(uid))
    except (ValueError, TypeError):
        return None
    if not user or not user.active or str(user.session_version) != ver:
        return None
    return user


# ─── كلمة المرور قبل الحذف ────────────────────────────────────────────────────

def password_required(fn):
    """الحذف (خزينة، عميل، عملة، مستخدم) بيطلب كلمة مرور المستخدم الحالي بكل مرة —
    مش كبسة زر وبتروح. النموذج فيه حقل confirm_password."""
    @functools.wraps(fn)
    def wrapped(*a, **kw):
        pw = request.form.get('confirm_password') or ''
        if not pw or not current_user.check_password(pw):
            flash('اكتب كلمة المرور الصحيحة لتأكيد الحذف' if pw else 'الحذف بيحتاج كلمة المرور', 'error')
            return redirect(safe_next(request.form.get('next')) or request.referrer or url_for('main.dashboard'))
        return fn(*a, **kw)
    return wrapped


# ─── قفل الدخول (محفوظ بالقاعدة) ─────────────────────────────────────────────

def login_blocked(username):
    cfg = current_app.config
    since = utcnow() - timedelta(seconds=cfg['LOGIN_LOCK_SECONDS'])
    ip = request.remote_addr or '-'
    q = LoginAttempt.query.filter(LoginAttempt.timestamp >= since, LoginAttempt.success.is_(False))
    per_user = q.filter(LoginAttempt.ip_address == ip, LoginAttempt.username == username.lower()).count()
    per_ip = q.filter(LoginAttempt.ip_address == ip).count()
    return per_user >= cfg['LOGIN_MAX_ATTEMPTS'] or per_ip >= cfg['LOGIN_MAX_PER_IP']


def record_login(username, success):
    ip = request.remote_addr or '-'
    if success:  # نجاح بيمسح المحاولات الفاشلة لنفس المستخدم من نفس الجهاز
        LoginAttempt.query.filter_by(ip_address=ip, username=username.lower(), success=False).delete()
    db.session.add(LoginAttempt(ip_address=ip, username=username.lower()[:80], success=success))
    # تنظيف السجلات الأقدم من 30 يوم
    LoginAttempt.query.filter(LoginAttempt.timestamp < utcnow() - timedelta(days=30)).delete()


# ─── كلمات السر ──────────────────────────────────────────────────────────────

def password_problem(password, username=''):
    if len(password) < 8:
        return 'كلمة المرور لازم تكون 8 أحرف على الأقل'
    return None


# ─── تحويل آمن (يمنع Open Redirect) ──────────────────────────────────────────

def safe_next(target):
    if not target:
        return None
    target = target.strip()
    parts = urlsplit(target)
    if parts.scheme or parts.netloc or not target.startswith('/') or target.startswith('//') or '\\' in target:
        return None
    return target


# ─── ترويسات الأمان ──────────────────────────────────────────────────────────

def security_headers(resp):
    h = resp.headers
    h.setdefault('X-Content-Type-Options', 'nosniff')
    h.setdefault('X-Frame-Options', 'DENY')
    h.setdefault('Referrer-Policy', 'same-origin')
    h.setdefault('Cross-Origin-Opener-Policy', 'same-origin')
    h.setdefault('Permissions-Policy', 'camera=(), microphone=(), geolocation=(), payment=(), usb=()')
    # Alpine CSP build — ما في unsafe-eval ولا سكربتات مضمّنة
    h.setdefault('Content-Security-Policy',
                 "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                 "img-src 'self' data: blob:; font-src 'self'; connect-src 'self'; worker-src 'self'; "
                 "manifest-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'self'; "
                 "form-action 'self'")
    if current_app.config.get('SESSION_COOKIE_SECURE'):
        h.setdefault('Strict-Transport-Security', 'max-age=31536000; includeSubDomains')
    if current_user.is_authenticated and resp.mimetype == 'text/html':
        # صفحات فيها بيانات مالية ما تنحفظ بكاش المتصفح (زر رجوع بعد الخروج مثلاً)
        h['Cache-Control'] = 'no-store'
    return resp
