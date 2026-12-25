from decimal import Decimal

import pytest
from sqlalchemy.pool import StaticPool

from app import create_app
from app.config import TestConfig
from app.extensions import db
from app.models import Client, Currency, User, Vault


class Cfg(TestConfig):
    # SQLite بالذاكرة افتراضياً؛ لاختبار Postgres:  TEST_DATABASE_URL=postgresql://... pytest
    if TestConfig.SQLALCHEMY_DATABASE_URI.startswith('sqlite'):
        SQLALCHEMY_ENGINE_OPTIONS = {'connect_args': {'check_same_thread': False}, 'poolclass': StaticPool}


@pytest.fixture
def app():
    app = create_app(Cfg)
    with app.app_context():
        db.create_all()
        cur = {}
        for code, name, rate in (('USD', 'دولار', '1'), ('LYD', 'دينار', '0.2'), ('EUR', 'يورو', '1.1')):
            cur[code] = Currency(code=code, name=name, buy_rate=Decimal(rate), sell_rate=Decimal(rate))
            db.session.add(cur[code])
        for username, role in (('boss', User.ROLE_ADMIN), ('teller', User.ROLE_TX), ('cashier', User.ROLE_CASH)):
            u = User(username=username, full_name=username, role=role)
            u.set_password('password123')
            db.session.add(u)
        db.session.add_all([Vault(name='الرئيسية'), Vault(name='الفرع'),
                            Client(name='أحمد', phone='0912345678')])
        db.session.commit()
    # بدون app context مفتوح أثناء الطلبات حتى ما يتشارك current_user بين العملاء
    yield app
    with app.app_context():
        db.drop_all()


def login(app, username):
    c = app.test_client()
    r = c.post('/login', data={'username': username, 'password': 'password123'})
    assert r.status_code == 302, r.data
    return c


@pytest.fixture
def boss(app):
    return login(app, 'boss')


@pytest.fixture
def teller(app):
    return login(app, 'teller')


@pytest.fixture
def cashier(app):
    return login(app, 'cashier')
