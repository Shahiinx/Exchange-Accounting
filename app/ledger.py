"""الأرصدة ما بتنخزن أبداً — بتنحسب بكل مرة من جدول العمليات بـ SUM(CASE ...).

كل عملية بتنتج "أرجل" (legs): (الخزينة، العملة، المبلغ بإشارته). رصيد أي خزينة
بأي عملة = مجموع أرجلها. ورصيد العميل = مجموع أرجل عملياته (بنفس الإشارات):
موجب = له عندنا، سالب = عليه لنا.
"""
from collections import defaultdict
from decimal import Decimal

from flask import current_app
from sqlalchemy import and_, case, func, select, union_all, update
from sqlalchemy.exc import IntegrityError

from .extensions import db
from .models import Currency, Operation as O, RefCounter
from .utils import ZERO, Q3, day_bounds_utc, local_today

POSITIVE_MAIN = ('opening', 'buy', 'deposit')


def legs_subquery(*where):
    """كل الأرجل كاستعلام فرعي واحد: id, client_id, date, vault_id, currency, amount."""
    base = [O.id.label('op_id'), O.client_id.label('client_id'), O.date.label('date')]

    main = select(*base, O.vault_id.label('vault_id'), O.currency.label('currency'),
                  case((O.kind.in_(POSITIVE_MAIN), O.amount), else_=-O.amount).label('amount'))
    equiv = select(*base, O.vault_id, O.equiv_currency,
                   case((O.kind == 'buy', -O.equiv_amount), else_=O.equiv_amount)) \
        .where(O.kind.in_(('buy', 'sell')))
    incoming = select(*base, O.to_vault_id, O.currency, O.amount).where(O.kind == 'transfer')
    commission = select(*base, O.commission_vault_id, O.commission_currency,
                        case((O.commission_type == 'لنا', O.commission_amount), else_=-O.commission_amount)) \
        .where(and_(O.kind == 'transfer', O.commission_amount > 0, O.commission_vault_id.isnot(None)))

    parts = [main, equiv, incoming, commission]
    if where:
        parts = [p.where(*where) for p in parts]
    return union_all(*parts).subquery('legs')


def _q(v):
    return Decimal(str(v or 0)).quantize(Q3)


# ─── أرصدة الخزائن ────────────────────────────────────────────────────────────

def vault_balances(date_to=None):
    """{vault_id: {currency: Decimal}}"""
    where = [O.date < day_bounds_utc(date_to)[1]] if date_to else []
    legs = legs_subquery(*where)
    rows = db.session.execute(
        select(legs.c.vault_id, legs.c.currency, func.sum(legs.c.amount))
        .group_by(legs.c.vault_id, legs.c.currency)
    ).all()
    out = defaultdict(dict)
    for vid, code, total in rows:
        out[vid][code] = _q(total)
    return out


# ─── أرصدة العملاء ────────────────────────────────────────────────────────────

def client_balances(client_id=None, date_to=None):
    """{client_id: {currency: Decimal}} — موجب: له عندنا، سالب: عليه لنا."""
    where = [O.client_id.isnot(None)]
    if client_id is not None:
        where = [O.client_id == client_id]
    if date_to:
        where.append(O.date < day_bounds_utc(date_to)[1])
    legs = legs_subquery(*where)
    rows = db.session.execute(
        select(legs.c.client_id, legs.c.currency, func.sum(legs.c.amount))
        .group_by(legs.c.client_id, legs.c.currency)
    ).all()
    out = defaultdict(dict)
    for cid, code, total in rows:
        v = _q(total)
        if v != 0:
            out[cid][code] = v
    return out


def client_vault_balances(client_id, date_to=None):
    """{vault_id: {currency: Decimal}} لعميل واحد."""
    where = [O.client_id == client_id]
    if date_to:
        where.append(O.date < day_bounds_utc(date_to)[1])
    legs = legs_subquery(*where)
    rows = db.session.execute(
        select(legs.c.vault_id, legs.c.currency, func.sum(legs.c.amount))
        .group_by(legs.c.vault_id, legs.c.currency)
    ).all()
    out = defaultdict(dict)
    for vid, code, total in rows:
        v = _q(total)
        if v != 0:
            out[vid][code] = v
    return out


def vault_has_operations(vault_id):
    return db.session.query(
        O.query.filter((O.vault_id == vault_id) | (O.to_vault_id == vault_id) | (O.commission_vault_id == vault_id))
        .filter(O.kind != 'opening').exists()
    ).scalar()


def currency_in_use(code):
    return db.session.query(
        O.query.filter((O.currency == code) | (O.equiv_currency == code) | (O.commission_currency == code)).exists()
    ).scalar()


# ─── التقييم بالدولار ────────────────────────────────────────────────────────

def rates():
    return {c.code: c for c in Currency.query.all()}


def to_usd(amount, code, rate_map):
    if code == current_app.config['BASE_CURRENCY']:
        return Decimal(amount)
    c = rate_map.get(code)
    return (Decimal(amount) * c.buy_rate) if c else ZERO


def usd_total(balances, rate_map):
    return sum((to_usd(v, k, rate_map) for k, v in balances.items()), ZERO).quantize(Decimal('0.01'))


# ─── الرقم الإشاري ────────────────────────────────────────────────────────────

REF_START = 1000


def next_reference_no():
    """يحجز الرقم التالي ذرياً ضمن نفس الـ transaction."""
    year = local_today().year
    for _ in range(3):
        last = db.session.execute(
            update(RefCounter).where(RefCounter.year == year)
            .values(last=RefCounter.last + 1).returning(RefCounter.last)
        ).scalar()
        if last is not None:
            return f'{year}-{last}'
        try:
            with db.session.begin_nested():
                db.session.add(RefCounter(year=year, last=REF_START))
            return f'{year}-{REF_START}'
        except IntegrityError:
            continue
    raise RuntimeError('تعذر توليد رقم إشاري')


def peek_reference_no():
    year = local_today().year
    row = db.session.get(RefCounter, year)
    return f'{year}-{(row.last + 1) if row else REF_START}'


def op_effects(op):
    """أثر عملية واحدة على رصيد العميل حسب العملة (للعرض بالكشف فقط —
    الأرصدة نفسها دائماً من SQL). نفس قواعد legs_subquery."""
    eff = defaultdict(lambda: ZERO)
    if op.kind in POSITIVE_MAIN:
        eff[op.currency] += op.amount
    else:
        eff[op.currency] -= op.amount
    if op.kind == 'buy':
        eff[op.equiv_currency] -= op.equiv_amount
    elif op.kind == 'sell':
        eff[op.equiv_currency] += op.equiv_amount
    elif op.kind == 'transfer':
        eff[op.currency] += op.amount
        if op.commission_amount and op.commission_amount > 0 and op.commission_vault_id:
            c = op.commission_amount if op.commission_type == 'لنا' else -op.commission_amount
            eff[op.commission_currency] += c
    return {k: v for k, v in eff.items() if v != 0}


def average_rate(balances):
    """المتوسط (نفس منطق النظام القديم): |صافي الدينار ÷ صافي الدولار|.
    إذا الإشارتين متعاكستين (مثلاً له دولار وعليه دينار) فهو "متوسط السعر" اللي
    انحسبت فيه صفقاته المفتوحة. إذا نفس الإشارة فهو مجرد "نسبة LYD/USD"."""
    local = current_app.config['LOCAL_CURRENCY']
    base = current_app.config['BASE_CURRENCY']
    usd = Decimal(balances.get(base, 0) or 0)
    lyd = Decimal(balances.get(local, 0) or 0)
    if not usd or not lyd:
        return None
    opposite = (usd > 0) != (lyd > 0)
    return {'value': abs(lyd / usd).quantize(Decimal('0.0001')),
            'label': 'متوسط السعر' if opposite else f'نسبة {local}/{base}',
            'opposite': opposite}
