import os
import random
from datetime import timedelta
from decimal import Decimal

import click

from .extensions import db
from .models import Client, Currency, Operation, User, Vault, utcnow

DEFAULT_CURRENCIES = (
    ('USD', 'دولار أمريكي', '1', '1'),
    ('LYD', 'دينار ليبي', '0.1830', '0.1838'),
    ('EUR', 'يورو', '1.0800', '1.0840'),
)
DEFAULT_VAULTS = (('الخزينة الرئيسية', None), ('خزينة الفرع', None))


def _create_admin(username, password, full_name='مدير النظام'):
    from .security import password_problem
    if problem := password_problem(password, username):
        raise click.ClickException(problem)
    if User.query.filter_by(username=username).first():
        raise click.ClickException(f'المستخدم {username} موجود مسبقاً')
    u = User(username=username, full_name=full_name, role=User.ROLE_ADMIN)
    u.set_password(password)
    db.session.add(u)
    return u


def register_cli(app):
    @app.cli.command('setup')
    @click.option('--no-admin', is_flag=True, help='بدون إنشاء مدير (للتشغيل التلقائي عند كل نشر)')
    def setup(no_admin):
        """العملات والخزينتين والمدير الأول — آمن للتشغيل أكثر من مرة."""
        added = 0
        for code, name, buy, sell in DEFAULT_CURRENCIES:
            if not Currency.query.filter_by(code=code).first():
                db.session.add(Currency(code=code, name=name, buy_rate=Decimal(buy), sell_rate=Decimal(sell)))
                added += 1
        db.session.flush()
        if not Vault.query.first():
            for name, codes in DEFAULT_VAULTS:
                db.session.add(Vault(name=name))
        if not no_admin and not User.query.filter_by(role=User.ROLE_ADMIN).first():
            username = os.environ.get('ADMIN_USERNAME') or click.prompt('اسم المستخدم للمدير', default='admin')
            password = os.environ.get('ADMIN_PASSWORD') or click.prompt(
                'كلمة المرور', hide_input=True, confirmation_prompt='تأكيد كلمة المرور')
            _create_admin(username, password)
            click.echo(f'✓ تم إنشاء المدير {username}')
        db.session.commit()
        click.echo(f'✓ الإعداد جاهز (عملات جديدة: {added})')

    @app.cli.command('create-admin')
    @click.option('--username', prompt='اسم المستخدم')
    @click.option('--full-name', prompt='الاسم الكامل', default='مدير النظام')
    @click.password_option(prompt='كلمة المرور', confirmation_prompt='تأكيد كلمة المرور')
    def create_admin(username, full_name, password):
        """إنشاء مدير إضافي."""
        _create_admin(username, password, full_name)
        db.session.commit()
        click.echo(f'✓ تم إنشاء المدير {username}')

    @app.cli.command('backup')
    @click.option('--keep', default=30, show_default=True, help='عدد النسخ اللي بتنحفظ')
    def backup(keep):
        """نسخة احتياطية لقاعدة SQLite بمجلد instance/backups (للجدولة اليومية)."""
        import sqlite3
        from datetime import datetime
        from pathlib import Path
        uri = app.config['SQLALCHEMY_DATABASE_URI']
        if not uri.startswith('sqlite:///'):
            raise click.ClickException('لقاعدة PostgreSQL استخدم pg_dump أو نسخ Render التلقائية')
        folder = Path(app.instance_path) / 'backups'
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"exchange-{datetime.now():%Y%m%d-%H%M%S}.db"
        src, dst = sqlite3.connect(uri[len('sqlite:///'):]), sqlite3.connect(target)
        with dst:
            src.backup(dst)
        src.close()
        dst.close()
        old = sorted(folder.glob('exchange-*.db'))[:-keep]
        for f in old:
            f.unlink()
        click.echo(f'✓ {target} (محذوف {len(old)} نسخة قديمة)')

    @app.cli.command('seed-demo')
    @click.option('--force', is_flag=True, help='يسمح بالتشغيل حتى لو فيه بيانات')
    def seed_demo(force):
        """بيانات تجريبية للتطوير فقط (مستخدمين بكلمة سر demo12345)."""
        if Operation.query.first() and not force:
            raise click.ClickException('قاعدة البيانات فيها عمليات — استخدم --force لو متأكد')
        from .ledger import next_reference_no
        rnd = random.Random(7)
        for code, name, buy, sell in DEFAULT_CURRENCIES + (('TRY', 'ليرة تركية', '0.0292', '0.0294'),):
            if not Currency.query.filter_by(code=code).first():
                db.session.add(Currency(code=code, name=name, buy_rate=Decimal(buy), sell_rate=Decimal(sell)))
        db.session.flush()

        for uname, full, role in (('admin', 'أحمد المدير', User.ROLE_ADMIN), ('salem', 'سالم الصراف', User.ROLE_TX),
                                  ('huda', 'هدى الخزينة', User.ROLE_CASH)):
            if not User.query.filter_by(username=uname).first():
                u = User(username=uname, full_name=full, role=role)
                u.set_password('demo12345')
                db.session.add(u)
        vaults = []
        for name, codes in (('الخزينة الرئيسية', ['USD', 'LYD', 'EUR', 'TRY']), ('فرع سوق الجمعة', ['USD', 'LYD', 'EUR']),
                            ('حساب تركيا', ['USD', 'TRY'])):
            v = Vault.query.filter_by(name=name).first() or Vault(name=name)
            v.demo_codes = codes
            db.session.add(v)
            vaults.append(v)
        names = ['محمد الورفلي', 'شركة النخيل للتجارة', 'عبدالله الترهوني', 'فاطمة الزوي', 'مكتب البركة',
                 'خالد المصراتي', 'يوسف بن علي', 'سارة القماطي']
        clients = [Client(name=n, phone=f'09{rnd.randint(1, 4)}{rnd.randint(1000000, 9999999)}') for n in names]
        db.session.add_all(clients)
        db.session.flush()
        admin = User.query.filter_by(username='admin').first()
        start = utcnow() - timedelta(days=20)

        def add(**kw):
            db.session.add(Operation(reference_no=next_reference_no(), created_by=admin.id, **kw))

        for v, opening in zip(vaults, ({'USD': 25000, 'LYD': 180000, 'EUR': 6000}, {'USD': 8000, 'LYD': 60000},
                                        {'TRY': 350000, 'USD': 2000})):
            for code, amt in opening.items():
                add(kind='opening', vault_id=v.id, currency=code, amount=Decimal(amt), note='رصيد افتتاحي', date=start)
        fx = {'USD': 5.45, 'EUR': 5.9, 'TRY': 0.16}
        for i in range(70):
            when = start + timedelta(hours=6 * i + rnd.randint(0, 5))
            r = rnd.random()
            if r < 0.6:
                vault = rnd.choice(vaults[:2])
                code = rnd.choice([c for c in vault.demo_codes if c != 'LYD'] + ['USD'])
                amount = Decimal(rnd.choice([100, 250, 500, 1000, 1500, 3000]) * (30 if code == 'TRY' else 1))
                rate = Decimal(str(round(fx[code] * (1 + rnd.uniform(-.01, .01)), 4)))
                add(kind=rnd.choice(['buy', 'sell']), client_id=rnd.choice(clients).id, vault_id=vault.id,
                    currency=code, amount=amount, rate=rate, equiv_amount=(amount * rate).quantize(Decimal('0.001')),
                    equiv_currency='LYD', date=when)
            elif r < 0.85:
                add(kind=rnd.choice(['deposit', 'withdraw']), client_id=rnd.choice(clients).id,
                    vault_id=rnd.choice(vaults[:2]).id, currency=rnd.choice(['USD', 'LYD']),
                    amount=Decimal(rnd.choice([500, 1000, 2000, 10000])), note='دفعة نقدية', date=when)
            else:
                add(kind='transfer', client_id=rnd.choice(clients).id, vault_id=vaults[0].id, to_vault_id=vaults[2].id,
                    currency='USD', amount=Decimal(rnd.choice([1000, 2000, 5000])), commission_amount=Decimal(20),
                    commission_currency='USD', commission_type=rnd.choice(['علينا', 'لنا']),
                    commission_vault_id=vaults[0].id, note='تحويل اسطنبول', date=when)
        db.session.commit()
        click.echo('✓ تمت إضافة البيانات التجريبية (admin / salem / huda — كلمة السر demo12345)')
