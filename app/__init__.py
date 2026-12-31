import os
from decimal import Decimal

from flask import Flask, flash, redirect, render_template, request, url_for
from flask_login import current_user
from flask_wtf.csrf import CSRFError
from werkzeug.middleware.proxy_fix import ProxyFix

from .config import BASE_DIR, Config, ConfigError

ASSET_VERSION = '4'


def create_app(config_class=None):
    app = Flask(__name__, instance_path=str(BASE_DIR / 'instance'))
    app.config.from_object(config_class or Config)
    os.makedirs(app.instance_path, exist_ok=True)

    check_config(app)

    # خلف Coolify / nginx: IP العميل الحقيقي والبروتوكول من الهيدرز
    if app.config['TRUST_PROXY']:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

    # كوكي الجلسة بتصير Secure وحدها لما ينفتح الموقع بـ HTTPS
    from flask.sessions import SecureCookieSessionInterface

    class AutoSecureSession(SecureCookieSessionInterface):
        def get_cookie_secure(self, app):
            return bool(app.config['SESSION_COOKIE_SECURE'] or request.is_secure)

    app.session_interface = AutoSecureSession()

    from .extensions import csrf, db, login_manager, migrate

    db.init_app(app)
    migrate.init_app(app, db, render_as_batch=True)  # batch: تعديل الجداول على SQLite
    csrf.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = 'auth.login'
    login_manager.login_message = 'سجّل الدخول أولاً'
    login_manager.login_message_category = 'error'

    from . import security
    login_manager.user_loader(security.load_user)
    login_manager.session_protection = 'basic'  # 'strong' بيطلّع مستخدمي الموبايل كل ما تغيّرت الشبكة

    if app.config['SQLALCHEMY_DATABASE_URI'].startswith('sqlite'):
        from sqlalchemy import event

        with app.app_context():
            @event.listens_for(db.engine, 'connect')
            def _pragmas(conn, _):
                cur = conn.cursor()
                cur.execute('PRAGMA journal_mode=WAL')
                cur.execute('PRAGMA foreign_keys=ON')
                cur.execute('PRAGMA busy_timeout=5000')
                cur.close()

    from .routes import audit_log, auth, main, operations, reports, settings
    for bp in (auth.bp, main.bp, operations.bp, reports.bp, settings.bp, audit_log.bp):
        app.register_blueprint(bp)

    from .cli import register_cli
    register_cli(app)

    register_template_helpers(app)
    register_errors(app)

    app.after_request(security.security_headers)

    return app


def check_config(app):
    """على السيرفر: المتغيرات الناقصة بتوقف التشغيل برسالة واضحة.
    على الكمبيوتر: المفتاح السري بيتعمل مرة وحدة وبينحفظ بمجلد instance."""
    from .config import DATABASE_URL_HELP
    cfg = app.config
    if cfg.get('TESTING'):
        return
    if cfg['PRODUCTION']:
        if not cfg['SECRET_KEY']:
            raise ConfigError('المتغير SECRET_KEY مطلوب على السيرفر.')
        if cfg['APP_PASSWORD'] and len(cfg['APP_PASSWORD']) < 8:
            raise ConfigError('المتغير APP_PASSWORD قصير: 8 أحرف أو أكثر.')
        if not os.environ.get('DATABASE_URL', '').strip():
            raise ConfigError(f'المتغير DATABASE_URL فارغ. {DATABASE_URL_HELP}')
    elif not cfg['SECRET_KEY']:
        import secrets
        path = os.path.join(app.instance_path, 'secret_key')
        if not os.path.exists(path):
            with open(path, 'w', encoding='ascii') as f:
                f.write(secrets.token_hex(32))
        with open(path, encoding='ascii') as f:
            cfg['SECRET_KEY'] = f.read().strip()
    if len(cfg['APP_USERNAME']) > 80:
        raise ConfigError('المتغير APP_USERNAME طويل: 80 حرف على الأكثر.')


def register_template_helpers(app):
    from .models import Operation
    from .utils import local_today, to_local

    @app.template_filter('money')
    def money(value, places=3):
        if value is None or value == '':
            return '—'
        d = Decimal(str(value)).quantize(Decimal(1).scaleb(-places))
        s = f'{d:,.{places}f}'
        if places and '.' in s:
            s = s.rstrip('0').rstrip('.')
        return '0' if s in ('-0', '') else s

    @app.template_filter('dt')
    def dt(value, fmt='%Y/%m/%d %H:%M'):
        v = to_local(value)
        return v.strftime(fmt) if v else '—'

    @app.template_filter('sign')
    def sign(value):
        v = Decimal(str(value or 0))
        return 'pos' if v > 0 else 'neg' if v < 0 else ''

    @app.context_processor
    def inject():
        from .office import office
        o = office()
        ctx = {
            'office_name': o.office_name,
            'asset_v': ASSET_VERSION,
            'LOCAL': o.local_currency,
            'BASE': o.base_currency,
            'KINDS': Operation.KINDS,
            'today': local_today,
        }
        if current_user.is_authenticated:
            from .ledger import peek_reference_no
            ctx['next_ref'] = peek_reference_no()
        return ctx


def register_errors(app):
    @app.errorhandler(CSRFError)
    def csrf_error(e):
        if request.headers.get('HX-Request') or request.accept_mimetypes.best == 'application/json':
            return {'error': 'انتهت صلاحية الصفحة، حدّثها وحاول مجدداً'}, 400
        flash('انتهت صلاحية الصفحة، أعد المحاولة', 'error')
        return redirect(request.referrer or url_for('main.dashboard'))

    @app.errorhandler(403)
    def forbidden(e):
        return render_template('error.html', code=403, message='ليس لديك صلاحية لهذه الصفحة أو العملية'), 403

    @app.errorhandler(404)
    def not_found(e):
        return render_template('error.html', code=404, message='الصفحة أو السجل غير موجود'), 404
