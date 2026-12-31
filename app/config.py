import os
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

# لازم يتحمّل .env قبل تعريف Config — قيم الكلاس بتنقرأ لحظة الاستيراد
load_dotenv(BASE_DIR / '.env')


def _bool(name, default=False):
    return os.environ.get(name, str(default)).strip().lower() in ('1', 'true', 'yes', 'on')


def _database_url():
    url = os.environ.get('DATABASE_URL', '').strip()
    if not url:
        return f"sqlite:///{BASE_DIR / 'instance' / 'exchange_accounting.db'}"
    # Render وHeroku بيعطوا postgres:// — SQLAlchemy 2 بيطلب postgresql://
    # والمشروع بيستخدم psycopg 3
    for prefix in ('postgres://', 'postgresql://'):
        if url.startswith(prefix):
            url = 'postgresql+psycopg://' + url[len(prefix):]
    return url


class ConfigError(RuntimeError):
    """شي ناقص بمتغيرات البيئة — الرسالة بتذكر اسم المتغير بدون قيمته."""


DATABASE_URL_HELP = 'الشكل الصحيح: postgresql://USER:PASSWORD@HOST:5432/DATABASE'


class Config:
    DEBUG = _bool('FLASK_DEBUG', False)
    SECRET_KEY = os.environ.get('SECRET_KEY', '')

    # على السيرفر (Docker) APP_ENV=production: المتغيرات المطلوبة بتنفحص عند التشغيل
    PRODUCTION = os.environ.get('APP_ENV', '').strip().lower() == 'production'
    # حساب المدير العام: بيتعمل (أو بتتحدّث كلمة مروره) عند كل تشغيل — شوف app/bootstrap.py
    APP_USERNAME = os.environ.get('APP_USERNAME', '').strip()
    APP_PASSWORD = os.environ.get('APP_PASSWORD', '')
    # خلف proxy (Coolify/nginx/PythonAnywhere): IP العميل والبروتوكول من الهيدرز. للإيقاف: TRUST_PROXY=0
    TRUST_PROXY = _bool('TRUST_PROXY', True)

    SQLALCHEMY_DATABASE_URI = _database_url()
    SQLALCHEMY_ENGINE_OPTIONS = {'pool_pre_ping': True}

    # الكوكيز
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    SESSION_COOKIE_SECURE = _bool('SESSION_COOKIE_SECURE', False)
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = 'Lax'
    REMEMBER_COOKIE_SECURE = SESSION_COOKIE_SECURE
    REMEMBER_COOKIE_DURATION = timedelta(days=int(os.environ.get('REMEMBER_DAYS', 14)))
    PERMANENT_SESSION_LIFETIME = timedelta(hours=12)

    # CSRF (Flask-WTF) — التوكن صالح طول الجلسة
    WTF_CSRF_TIME_LIMIT = None
    WTF_CSRF_HEADERS = ['X-CSRFToken', 'X-CSRF-Token']

    OFFICE_NAME = os.environ.get('OFFICE_NAME', 'مكتب الصرافة')
    APP_TIMEZONE = os.environ.get('APP_TIMEZONE', 'Africa/Tripoli')
    # قيم أولية بس — بعدها بتتغيّر من صفحة الإعدادات (app/office.py)
    LOCAL_CURRENCY = os.environ.get('LOCAL_CURRENCY', 'LYD').strip().upper() or 'LYD'
    BASE_CURRENCY = os.environ.get('BASE_CURRENCY', 'USD').strip().upper() or 'USD'
    # رمز الدولة لتحويل أرقام الهواتف المحلية (09x...) لصيغة واتساب الدولية
    PHONE_COUNTRY_CODE = os.environ.get('PHONE_COUNTRY_CODE', '218')

    # روابط مشاركة الكشوف والإيصالات عبر واتساب
    SHARE_LINK_HOURS = int(os.environ.get('SHARE_LINK_HOURS', 72))

    # ─── الأمان ───────────────────────────────────────────────────────────
    # الدومينات المسموحة (يمنع تزوير Host) — مثال: ALLOWED_HOSTS=exchange.example.com
    TRUSTED_HOSTS = [h.strip() for h in os.environ.get('ALLOWED_HOSTS', '').split(',') if h.strip()] or None
    LOGIN_MAX_ATTEMPTS = int(os.environ.get('LOGIN_MAX_ATTEMPTS', 5))      # لكل (IP + مستخدم)
    LOGIN_MAX_PER_IP = int(os.environ.get('LOGIN_MAX_PER_IP', 20))         # لكل IP مهما كان المستخدم
    LOGIN_LOCK_SECONDS = int(os.environ.get('LOGIN_LOCK_SECONDS', 900))

    LIVE_RATES_URL = 'https://open.er-api.com/v6/latest/{base}'
    PAGE_SIZE = 50


class TestConfig(Config):
    TESTING = True
    PRODUCTION = False
    APP_USERNAME = ''
    APP_PASSWORD = ''
    SECRET_KEY = 'test-secret'
    SQLALCHEMY_DATABASE_URI = os.environ.get('TEST_DATABASE_URL', 'sqlite://').replace(
        'postgresql://', 'postgresql+psycopg://')
    WTF_CSRF_ENABLED = False
