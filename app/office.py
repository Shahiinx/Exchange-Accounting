"""إعدادات المكتب الحالية: من جدول office_settings، وإذا لسا ما انحفظت فمن متغيرات البيئة.

كل الكود بيقرأها من هون (مش من config) حتى كل زبون يضبط عملته ومنطقته الزمنية من الموقع.
"""
from types import SimpleNamespace

from flask import current_app, g
from sqlalchemy.exc import SQLAlchemyError

FIELDS = ('office_name', 'local_currency', 'base_currency', 'timezone', 'phone_country_code')


def env_defaults():
    c = current_app.config
    return {'office_name': c['OFFICE_NAME'], 'local_currency': c['LOCAL_CURRENCY'],
            'base_currency': c['BASE_CURRENCY'], 'timezone': c['APP_TIMEZONE'],
            'phone_country_code': c['PHONE_COUNTRY_CODE']}


def office():
    """SimpleNamespace بالحقول FIELDS. محفوظة على g طول الطلب."""
    cached = g.get('_office')
    if cached is not None:
        return cached
    from .extensions import db
    from .models import OfficeSettings
    values = env_defaults()
    try:
        row = db.session.get(OfficeSettings, 1)
    except SQLAlchemyError:  # قبل ما ينعمل الجدول (أول migration)
        db.session.rollback()
        row = None
    if row:
        values.update({f: getattr(row, f) for f in FIELDS})
    g._office = SimpleNamespace(**values)
    return g._office


def forget():
    g.pop('_office', None)


def ensure_row():
    """بينشئ صف الإعدادات من متغيرات البيئة إذا مش موجود (عند التشغيل)."""
    from .extensions import db
    from .models import OfficeSettings
    if not db.session.get(OfficeSettings, 1):
        db.session.add(OfficeSettings(id=1, **env_defaults()))
        db.session.commit()
    forget()
