import json
import urllib.request
from decimal import Decimal

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func

from ..extensions import db
from ..office import office
from ..ledger import currency_in_use, next_reference_no, vault_balances
from ..models import Client, Currency, Operation, User, Vault
from ..security import password_problem, password_required, safe_next
from ..utils import FormError, Q6, admin_required, audit, snapshot, to_dec

bp = Blueprint('settings', __name__, url_prefix='/settings')

CLIENT_FIELDS = ('name', 'phone', 'note')
CUR_FIELDS = ('code', 'name', 'buy_rate', 'sell_rate')
USER_FIELDS = ('username', 'full_name', 'role', 'active')


def _get_or_404(Model, oid):
    obj = db.session.get(Model, oid)
    if not obj:
        abort(404)
    return obj


# ═══ العملاء ══════════════════════════════════════════════════════════════════
# أي مستخدم بيضيف ويعدّل. الحذف للمدير وبكلمة المرور.

def _client_from_form(c):
    name = (request.form.get('name') or '').strip()[:200]
    if not name:
        raise FormError('اسم العميل مطلوب')
    c.name = name
    c.phone = (request.form.get('phone') or '').strip()[:50]
    c.note = (request.form.get('note') or '').strip()[:2000]


@bp.route('/clients/new', methods=['GET', 'POST'])
@login_required
def client_new():
    c = Client()
    if request.method == 'POST':
        try:
            _client_from_form(c)
        except FormError as e:
            flash(str(e), 'error')
            return render_template('settings/client_form.html', client=c, form=request.form), 422
        db.session.add(c)
        db.session.flush()
        audit('create', 'client', c.id, f'إضافة عميل {c.name}', after=snapshot(c, CLIENT_FIELDS))
        db.session.commit()
        flash(f'تمت إضافة العميل {c.name}', 'success')
        nxt = safe_next(request.form.get('next'))
        if nxt:  # نرجع لنفس النموذج مع اختيار العميل الجديد تلقائياً
            return redirect(f"{nxt}{'&' if '?' in nxt else '?'}pick={c.id}")
        return redirect(url_for('reports.statement', cid=c.id))
    return render_template('settings/client_form.html', client=c,
                           form={'name': request.args.get('name', ''), 'next': request.args.get('next', '')})


@bp.route('/clients/<int:cid>/edit', methods=['GET', 'POST'])
@login_required
def client_edit(cid):
    c = _get_or_404(Client, cid)
    if request.method == 'POST':
        before = snapshot(c, CLIENT_FIELDS)
        try:
            _client_from_form(c)
        except FormError as e:
            db.session.rollback()
            flash(str(e), 'error')
            return render_template('settings/client_form.html', client=c, form=request.form), 422
        audit('update', 'client', c.id, f'تعديل عميل {c.name}', before=before, after=snapshot(c, CLIENT_FIELDS))
        db.session.commit()
        flash('تم حفظ بيانات العميل', 'success')
        return redirect(url_for('reports.statement', cid=c.id))
    return render_template('settings/client_form.html', client=c, form={})


@bp.post('/clients/<int:cid>/delete')
@admin_required
@password_required
def client_delete(cid):
    c = _get_or_404(Client, cid)
    # مش cascade: ما منمسح عمليات العميل معه — إذا إله عمليات ما بينحذف أصلاً
    if (n := Operation.query.filter_by(client_id=cid).count()):
        flash(f'ما بيمكن حذف العميل — إله {n} عملية بالسجل. احذف عملياته أولاً إذا لازم.', 'error')
        return redirect(url_for('reports.statement', cid=cid))
    audit('delete', 'client', c.id, f'حذف عميل {c.name}', before=snapshot(c, CLIENT_FIELDS))
    db.session.delete(c)
    db.session.commit()
    flash('تم حذف العميل', 'success')
    return redirect(url_for('reports.clients'))


# ═══ الخزائن ══════════════════════════════════════════════════════════════════

@bp.get('/vaults')
@login_required
def vaults():
    from .main import vaults_with_balances
    openings = Operation.query.filter_by(kind='opening').order_by(Operation.id.desc()).all()
    return render_template('settings/vaults.html', vaults=vaults_with_balances(), openings=openings)


def _vault_from_form(v, with_openings=False):
    name = (request.form.get('name') or '').strip()[:200]
    if not name:
        raise FormError('اسم الخزينة مطلوب')
    if Vault.query.filter(func.lower(Vault.name) == name.lower(), Vault.id != (v.id or 0)).first():
        raise FormError('في خزينة بنفس الاسم')
    v.name = name
    openings = []
    if with_openings:  # الرصيد الافتتاحي بس عند إنشاء الخزينة؛ بعدها الرصيد بيتغير بالعمليات
        for c in Currency.query.order_by(Currency.id):
            amt = to_dec(request.form.get(f'opening_{c.code}'), f'الرصيد الافتتاحي ({c.code})', required=False)
            if amt > 0:
                openings.append((c.code, amt))
    return openings


@bp.route('/vaults/new', methods=['GET', 'POST'])
@admin_required
def vault_new():
    v = Vault()
    currencies = Currency.query.order_by(Currency.id).all()
    if request.method == 'POST':
        try:
            openings = _vault_from_form(v, with_openings=True)
        except FormError as e:
            flash(str(e), 'error')
            return render_template('settings/vault_form.html', vault=v, currencies=currencies, balances={},
                                   form=request.form), 422
        db.session.add(v)
        db.session.flush()
        for code, amt in openings:
            db.session.add(Operation(kind='opening', vault_id=v.id, currency=code, amount=amt, note='رصيد افتتاحي',
                                     reference_no=next_reference_no(), created_by=current_user.id))
        audit('create', 'vault', v.id, f'إضافة خزينة {v.name}',
              after={'name': v.name, 'opening': {k: str(a) for k, a in openings}})
        db.session.commit()
        flash(f'تمت إضافة الخزينة {v.name}', 'success')
        return redirect(url_for('settings.vaults'))
    return render_template('settings/vault_form.html', vault=v, currencies=currencies, balances={}, form={})


@bp.route('/vaults/<int:vid>/edit', methods=['GET', 'POST'])
@admin_required
def vault_edit(vid):
    v = _get_or_404(Vault, vid)
    currencies = Currency.query.order_by(Currency.id).all()
    balances = vault_balances().get(v.id, {})
    if request.method == 'POST':
        before = {'name': v.name}
        try:
            _vault_from_form(v)
        except FormError as e:
            db.session.rollback()
            flash(str(e), 'error')
            return render_template('settings/vault_form.html', vault=v, currencies=currencies, balances=balances,
                                   form=request.form), 422
        audit('update', 'vault', v.id, f'تعديل خزينة {v.name}', before=before, after={'name': v.name})
        db.session.commit()
        flash('تم حفظ الخزينة', 'success')
        return redirect(url_for('settings.vaults'))
    return render_template('settings/vault_form.html', vault=v, currencies=currencies, balances=balances, form={})


@bp.post('/vaults/<int:vid>/delete')
@admin_required
@password_required
def vault_delete(vid):
    v = _get_or_404(Vault, vid)
    # مش cascade: ما منمسح عمليات الخزينة (ولا رصيدها الافتتاحي) معها
    n = Operation.query.filter((Operation.vault_id == vid) | (Operation.to_vault_id == vid)
                               | (Operation.commission_vault_id == vid)).count()
    if n:
        flash(f'ما بيمكن حذف الخزينة — إلها {n} عملية بالسجل (منها الرصيد الافتتاحي). احذف عملياتها أولاً إذا لازم.', 'error')
        return redirect(url_for('settings.vaults'))
    audit('delete', 'vault', v.id, f'حذف خزينة {v.name}', before={'name': v.name})
    db.session.delete(v)
    db.session.commit()
    flash('تم حذف الخزينة', 'success')
    return redirect(url_for('settings.vaults'))


# ═══ العملات والأسعار ════════════════════════════════════════════════════════

@bp.get('/currencies')
@login_required
def currencies():
    return render_template('settings/currencies.html', currencies=Currency.query.order_by(Currency.id).all(),
                           edit=Currency.query.filter_by(code=(request.args.get('edit') or '').upper()).first(),
                           live=None)


@bp.post('/currencies')
@admin_required
def currency_save():
    code = (request.form.get('code') or '').strip().upper()[:10]
    name = (request.form.get('name') or '').strip()[:100]
    try:
        if not code.isalpha() or not code.isascii() or not name:
            raise FormError('الرمز (أحرف إنجليزية) والاسم مطلوبين')
        buy = to_dec(request.form.get('buy_rate'), 'سعر الشراء', positive=True, places=Q6)
        sell = to_dec(request.form.get('sell_rate'), 'سعر البيع', positive=True, places=Q6)
    except FormError as e:
        flash(str(e), 'error')
        return redirect(url_for('settings.currencies', edit=code if code.isalpha() else None))
    if code == office().base_currency:
        buy = sell = Decimal('1')
    c = Currency.query.filter_by(code=code).first()
    if c:
        before = snapshot(c, CUR_FIELDS)
        c.name, c.buy_rate, c.sell_rate = name, buy, sell
        audit('update', 'currency', c.id, f'تعديل {code}', before=before, after=snapshot(c, CUR_FIELDS))
    else:
        c = Currency(code=code, name=name, buy_rate=buy, sell_rate=sell)
        db.session.add(c)
        db.session.flush()
        audit('create', 'currency', c.id, f'إضافة {code}', after=snapshot(c, CUR_FIELDS))
    db.session.commit()
    flash(f'تم حفظ {code}', 'success')
    return redirect(url_for('settings.currencies'))


@bp.post('/currencies/<code>/delete')
@admin_required
@password_required
def currency_delete(code):
    c = Currency.query.filter_by(code=code.upper()).first() or abort(404)
    if c.code in (office().base_currency, office().local_currency):
        flash('لا يمكن حذف العملات الأساسية', 'error')
    elif currency_in_use(c.code):
        flash(f'ما بيمكن حذف {c.code} — إلها عمليات بالسجل', 'error')
    else:
        audit('delete', 'currency', c.id, f'حذف {c.code}', before=snapshot(c, CUR_FIELDS))
        db.session.delete(c)
        db.session.commit()
        flash(f'تم حذف {c.code}', 'success')
    return redirect(url_for('settings.currencies'))


@bp.post('/currencies/live')
@admin_required
def rates_fetch():
    try:
        with urllib.request.urlopen(current_app.config['LIVE_RATES_URL'].format(base=office().base_currency), timeout=8) as resp:
            data = json.loads(resp.read(1_000_000).decode())
        if data.get('result') != 'success':
            raise ValueError
    except Exception:
        flash('تعذر جلب الأسعار من المصدر، حاول لاحقاً', 'error')
        return redirect(url_for('settings.currencies'))
    currencies = Currency.query.order_by(Currency.id).all()
    market = {c.code: data['rates'][c.code] for c in currencies
              if c.code in data.get('rates', {}) and c.code != office().base_currency}
    return render_template('settings/currencies.html', currencies=currencies, edit=None,
                           live={'rates': market, 'updated': data.get('time_last_update_utc', '')})


@bp.post('/currencies/apply')
@admin_required
def rates_apply():
    try:
        spread = to_dec(request.form.get('spread', '0.2'), 'الهامش', places=Q6) / 100
        if spread >= 1:
            raise FormError('الهامش لازم يكون أقل من 100%')
    except FormError as e:
        flash(str(e), 'error')
        return redirect(url_for('settings.currencies'))
    changed = {}
    for c in Currency.query.all():
        raw = request.form.get(f'rate_{c.code}')
        if not raw or c.code == office().base_currency:
            continue
        market = to_dec(raw, c.code, positive=True, places=Q6)
        per_unit = Decimal(1) / market
        old = (str(c.buy_rate), str(c.sell_rate))
        c.buy_rate = (per_unit * (1 - spread)).quantize(Q6)
        c.sell_rate = (per_unit * (1 + spread)).quantize(Q6)
        changed[c.code] = {'before': old, 'after': (str(c.buy_rate), str(c.sell_rate))}
    audit('rates', 'currency', None, f'تحديث {len(changed)} عملة بهامش {spread * 100}%',
          before={k: v['before'] for k, v in changed.items()}, after={k: v['after'] for k, v in changed.items()})
    db.session.commit()
    flash(f'تم تحديث أسعار {len(changed)} عملة', 'success')
    return redirect(url_for('settings.currencies'))


# ═══ إعدادات المكتب ══════════════════════════════════════════════════════════
# كل زبون بيضبط اسمه وعملته ومنطقته الزمنية من هون، بدون تعديل الكود.

COMMON_TIMEZONES = (
    'Africa/Tripoli', 'Africa/Cairo', 'Africa/Tunis', 'Africa/Algiers', 'Africa/Casablanca', 'Africa/Khartoum',
    'Asia/Damascus', 'Asia/Beirut', 'Asia/Amman', 'Asia/Baghdad', 'Asia/Riyadh', 'Asia/Kuwait', 'Asia/Qatar',
    'Asia/Dubai', 'Asia/Muscat', 'Asia/Aden', 'Asia/Jerusalem', 'Europe/Istanbul', 'Europe/London',
    'Europe/Berlin', 'America/New_York', 'UTC',
)


@bp.route('/office', methods=['GET', 'POST'])
@admin_required
def office_settings():
    from ..models import OfficeSettings
    from ..office import ensure_row, forget
    from ..utils import _load_tz
    ensure_row()
    row = db.session.get(OfficeSettings, 1)
    currencies = Currency.query.order_by(Currency.id).all()
    if request.method == 'POST':
        f = request.form
        codes = {c.code: c for c in currencies}
        try:
            name = (f.get('office_name') or '').strip()[:120]
            if not name:
                raise FormError('اكتب اسم المكتب')
            local, base = (f.get('local_currency') or '').upper(), (f.get('base_currency') or '').upper()
            if local not in codes or base not in codes:
                raise FormError('اختر العملة من القائمة')
            if local == base:
                raise FormError('العملة المحلية وعملة التقييم لازم يكونوا مختلفين')
            tz = (f.get('timezone') or '').strip()[:60]
            try:
                from zoneinfo import ZoneInfo
                ZoneInfo(tz)
            except Exception:
                raise FormError('المنطقة الزمنية مش معروفة. اختر من القائمة (مثل Africa/Cairo)') from None
            cc = ''.join(ch for ch in (f.get('phone_country_code') or '') if ch.isdigit())[:6]
            if not cc:
                raise FormError('اكتب مفتاح الدولة (مثل 218 أو 20 أو 963)')
        except FormError as e:
            flash(str(e), 'error')
            return render_template('settings/office.html', row=row, currencies=currencies, form=f,
                                   timezones=COMMON_TIMEZONES), 422

        before = {k: getattr(row, k) for k in ('office_name', 'local_currency', 'base_currency', 'timezone',
                                               'phone_country_code')}
        if base != row.base_currency:
            # الأسعار محفوظة "كم من عملة التقييم بتساوي الوحدة" — منحوّلها للعملة الجديدة
            nb = codes[base]
            buy_div, sell_div = nb.buy_rate, nb.sell_rate
            for c in currencies:
                c.buy_rate = (c.buy_rate / buy_div).quantize(Q6)
                c.sell_rate = (c.sell_rate / sell_div).quantize(Q6)
            nb.buy_rate = nb.sell_rate = Decimal(1)
        row.office_name, row.local_currency, row.base_currency = name, local, base
        row.timezone, row.phone_country_code = tz, cc
        _load_tz.cache_clear()
        audit('update', 'settings', 1, 'تعديل إعدادات المكتب', before=before,
              after={k: getattr(row, k) for k in before})
        db.session.commit()
        forget()
        flash('تم حفظ الإعدادات' + (' — وتحوّلت الأسعار لعملة التقييم الجديدة' if before['base_currency'] != base else ''),
              'success')
        return redirect(url_for('settings.office_settings'))
    return render_template('settings/office.html', row=row, currencies=currencies, form={},
                           timezones=COMMON_TIMEZONES)


# ═══ المستخدمون ══════════════════════════════════════════════════════════════

def _other_active_admins(uid):
    return User.query.filter(User.role == User.ROLE_ADMIN, User.active.is_(True), User.id != uid).count()


@bp.get('/users')
@admin_required
def users():
    return render_template('settings/users.html', users=User.query.order_by(User.id).all())


@bp.route('/users/new', methods=['GET', 'POST'])
@bp.route('/users/<int:uid>/edit', methods=['GET', 'POST'])
@admin_required
def user_form(uid=None):
    u = _get_or_404(User, uid) if uid else User(role=User.ROLE_TX, active=True)
    if request.method == 'POST':
        return _user_save(u, uid)
    return render_template('settings/user_form.html', user=u, form={})


def _user_save(u, uid):
    before = snapshot(u, USER_FIELDS) if uid else None
    try:
        if not uid:
            username = (request.form.get('username') or '').strip()[:80]
            if not username or not all(ch.isalnum() or ch in '._-' for ch in username):
                raise FormError('اسم المستخدم مطلوب (أحرف وأرقام و . _ - فقط)')
            if User.query.filter(func.lower(User.username) == username.lower()).first():
                raise FormError('اسم المستخدم موجود مسبقاً')
            u.username = username
        u.full_name = (request.form.get('full_name') or '').strip()[:200]
        if not u.full_name:
            raise FormError('الاسم الكامل مطلوب')
        role = request.form.get('role')
        if role not in User.ROLES:
            raise FormError('الدور غير صالح')
        active = bool(request.form.get('active')) if uid else True
        if uid and u.role == User.ROLE_ADMIN and (role != User.ROLE_ADMIN or not active) \
                and _other_active_admins(u.id) == 0:
            raise FormError('لازم يبقى مدير فعّال واحد على الأقل')
        if uid == current_user.id and not active:
            raise FormError('لا يمكنك تعطيل حسابك')
        pw = request.form.get('password') or ''
        if pw or not uid:
            if problem := password_problem(pw, u.username):
                raise FormError(problem)
        changed_security = uid and (role != u.role or active != u.active or pw)
        u.role, u.active = role, active
        if pw:
            u.set_password(pw)
        if changed_security:  # تغيير الدور أو كلمة السر أو التعطيل → يطلع من كل الأجهزة
            u.revoke_sessions()
    except FormError as e:
        db.session.rollback()
        flash(str(e), 'error')
        return render_template('settings/user_form.html', user=u, form=request.form), 422
    if not uid:
        db.session.add(u)
        db.session.flush()
    audit('update' if uid else 'create', 'user', u.id, f'{"تعديل" if uid else "إضافة"} مستخدم {u.username}',
          before=before, after=snapshot(u, USER_FIELDS))
    db.session.commit()
    if uid == current_user.id and pw:
        flash('تم تغيير كلمة المرور — سجّل الدخول من جديد', 'success')
        return redirect(url_for('auth.login'))
    flash('تم حفظ المستخدم', 'success')
    return redirect(url_for('settings.users'))


@bp.post('/users/<int:uid>/delete')
@admin_required
@password_required
def user_delete(uid):
    u = _get_or_404(User, uid)
    if uid == current_user.id:
        flash('لا يمكنك حذف حسابك', 'error')
    elif u.role == User.ROLE_ADMIN and _other_active_admins(uid) == 0:
        flash('لازم يبقى مدير فعّال واحد على الأقل', 'error')
    else:
        # مش cascade: عمليات المستخدم وسجله بيضلوا (بس بيصيروا بدون اسم موظف)
        audit('delete', 'user', u.id, f'حذف مستخدم {u.username}', before=snapshot(u, USER_FIELDS))
        db.session.delete(u)
        db.session.commit()
        flash('تم حذف المستخدم — عملياته محفوظة', 'success')
    return redirect(url_for('settings.users'))
