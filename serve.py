"""تشغيل الموقع: تحديث قاعدة البيانات، ثم العملات والخزائن وحساب المدير، ثم الخادم.
بيستعمله run.bat (ويندوز) والـ Dockerfile (Coolify)."""
import os
import signal
import sys
import threading
import webbrowser

from flask_migrate import upgrade
from sqlalchemy.exc import OperationalError
from waitress import serve

from app import create_app
from app.bootstrap import apply_setup_account, ensure_defaults, manager
from app.config import DATABASE_URL_HELP, ConfigError
from app.extensions import db


def check_database():
    """رسالة واضحة إذا قاعدة البيانات ما ردّت — بدون العنوان لأنه فيه كلمة مرور."""
    try:
        db.engine.connect().close()
    except OperationalError:
        raise ConfigError('تعذّر الاتصال بقاعدة البيانات. تأكد إنها شغالة، وإن العنوان واسم المستخدم '
                          f'وكلمة المرور بالمتغير DATABASE_URL صحيحين. {DATABASE_URL_HELP}') from None


def main():
    # docker stop بيبعت SIGTERM: منطلع عن طريق waitress اللي بيخلّص الطلبات المفتوحة أول
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        app = create_app()
        with app.app_context():
            check_database()
            upgrade()
            ensure_defaults()
            apply_setup_account(app.config['APP_USERNAME'], app.config['APP_PASSWORD'])
            # على السيرفر ما في صفحة "أول تشغيل": إذا ما في مدير، لازم APP_PASSWORD.
            # الزبون القديم اللي عنده مدير أصلاً بيشتغل عادي بدونها.
            if app.config['PRODUCTION'] and not manager():
                raise ConfigError('ما في حساب مدير. اكتب APP_USERNAME و APP_PASSWORD (8 أحرف أو أكثر) وأعد النشر.')
    except ConfigError as e:
        sys.exit(f'Configuration error: {e}')

    host, port = os.environ.get('HOST', '127.0.0.1'), int(os.environ.get('PORT', '8000'))
    print(f'Ready on port {port}', flush=True)
    if os.environ.get('OPEN_BROWSER') == '1':
        threading.Timer(1, webbrowser.open, [f'http://127.0.0.1:{port}']).start()
    # هيدرز الـ proxy بيفحصها ProxyFix بـ create_app، بس لما TRUST_PROXY شغّال
    serve(app, host=host, port=port, threads=int(os.environ.get('THREADS', '8')), ident=None,
          clear_untrusted_proxy_headers=not app.config['TRUST_PROXY'])


if __name__ == '__main__':
    main()
