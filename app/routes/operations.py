import secrets
from urllib.parse import quote

from flask import (Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request,
                   url_for)
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..office import office
from ..ledger import next_reference_no, rates
from ..models import Client, Currency, Operation, User, Vault
from ..pdf import make_share_token, pdf_response
from ..security import safe_next
from ..utils import (Q3, Q6, FormError, admin_required, audit, filter_dates, parse_day, snapshot, to_dec, to_int,
                     whatsapp_number)

bp = Blueprint('operations', __name__)

OP_FIELDS = ('reference_no', 'kind', 'client_id', 'vault_id', 'to_vault_id', 'currency', 'amount', 'rate',
             'equiv_amount', 'equiv_currency', 'commission_amount', 'commission_currency', 'commission_type',
             'commission_vault_id', 'note')

PAGES = {
    'exchange': {'kinds': ('buy', 'sell'), 'roles': (User.ROLE_TX,), 'template': 'operations/exchange.html'},
    'cash': {'kinds': ('deposit', 'withdraw'), 'roles': (User.ROLE_CASH,), 'template': 'operations/cash.html'},
    'transfers': {'kinds': ('transfer',), 'roles': (User.ROLE_CASH,), 'template': 'operations/transfer.html'},
}


# ─── قوائم العمليات ───────────────────────────────────────────────────────────

def filtered_ops(kinds, args):
    q = Operation.query.filter(Operation.kind.in_(kinds))
    kind = args.get('kind')
    if kind in kinds:
        q = q.filter(Operation.kind == kind)
    if cid := to_int(args.get('client_id')):
        q = q.filter(Operation.client_id == cid)
    if vid := to_int(args.get('vault_id')):
        q = q.filter((Operation.vault_id == vid) | (Operation.to_vault_id == vid))
    if cur := (args.get('currency') or '').upper():
        q = q.filter(Operation.currency == cur)
    q = filter_dates(q, Operation.date, parse_day(args.get('from')), parse_day(args.get('to')))
    limit = min(max(to_int(args.get('limit'), 50), 10), 2000)
    rows = q.order_by(Operation.id.desc()).limit(limit + 1).all()
    return rows[:limit], len(rows) > limit, limit


def form_context():
    clients = Client.query.order_by(Client.name).all()
    currencies = Currency.query.order_by(Currency.id).all()
    return {
        'clients': clients,
        'clients_data': [{'id': c.id, 'name': c.name, 'phone': c.phone} for c in clients],
        'vaults': Vault.query.order_by(Vault.id).all(),
        'currencies_data': [{'code': c.code, 'name': c.name} for c in currencies],
        'currencies': currencies,
        'rates_data': {c.code: {'buy': float(c.buy_rate), 'sell': float(c.sell_rate)} for c in currencies},
        'picked': to_int(request.args.get('pick')),
    }


def render_page(page, form=None, status=200):
    cfg = PAGES[page]
    ops, more, limit = filtered_ops(cfg['kinds'], request.args)
    ctx = dict(page=page, ops=ops, more=more, limit=limit, filters=request.args, form=form or {},
               can_create=current_user.can(*cfg['roles']),
               form_token=(form or {}).get('form_token') or secrets.token_urlsafe(24), **form_context())
    if request.headers.get('HX-Request') and request.method == 'GET':
        return render_template('partials/ops_table.html', **ctx)
    return render_template(cfg['template'], **ctx), status


# ─── التحقق والإنشاء ──────────────────────────────────────────────────────────

def _get(Model, oid, label):
    obj = db.session.get(Model, to_int(oid)) if to_int(oid) else None
    if not obj:
        raise FormError(f'اختر {label}')
    return obj


def _currency(code, label='العملة'):
    code = (code or '').strip().upper()
    if not code or not Currency.query.filter_by(code=code).first():
        raise FormError(f'{label} غير معرّفة')
    return code


def build_operation(page, f):
    local = office().local_currency
    note = (f.get('note') or '').strip()[:1000]
    if page == 'exchange':
        kind = f.get('kind')
        if kind not in ('buy', 'sell'):
            raise FormError('اختر شراء أو بيع')
        client = _get(Client, f.get('client_id'), 'العميل')
        vault = _get(Vault, f.get('vault_id'), 'الخزينة')
        currency = _currency(f.get('currency'))
        if currency == local:
            raise FormError('لا يمكن صرف العملة المحلية مقابل نفسها')
        amount = to_dec(f.get('amount'), 'المبلغ', positive=True)
        rate = to_dec(f.get('rate'), 'السعر', positive=True, places=Q6)
        equiv = to_dec(f.get('equiv_amount'), 'المقابل', required=False)
        if equiv <= 0:
            equiv = (amount * rate).quantize(Q3)
        return Operation(kind=kind, client_id=client.id, vault_id=vault.id, currency=currency, amount=amount,
                         rate=rate, equiv_amount=equiv, equiv_currency=local, note=note)

    if page == 'cash':
        kind = f.get('kind')
        if kind not in ('deposit', 'withdraw'):
            raise FormError('اختر قبض أو صرف')
        client = _get(Client, f.get('client_id'), 'العميل') if f.get('client_id') else None
        vault = _get(Vault, f.get('vault_id'), 'الخزينة')
        return Operation(kind=kind, client_id=client.id if client else None, vault_id=vault.id,
                         currency=_currency(f.get('currency')),
                         amount=to_dec(f.get('amount'), 'المبلغ', positive=True), note=note)

    # transfers
    client = _get(Client, f.get('client_id'), 'العميل')
    from_v = _get(Vault, f.get('vault_id'), 'خزينة الخروج')
    to_v = _get(Vault, f.get('to_vault_id'), 'خزينة الدخول')
    if from_v.id == to_v.id:
        raise FormError('لا يمكن التحويل من الخزينة إلى نفسها')
    op = Operation(kind='transfer', client_id=client.id, vault_id=from_v.id, to_vault_id=to_v.id,
                   currency=_currency(f.get('currency')), amount=to_dec(f.get('amount'), 'المبلغ', positive=True),
                   note=note)
    commission = to_dec(f.get('commission_amount'), 'العمولة', required=False)
    if commission > 0:
        ctype = f.get('commission_type') or 'علينا'
        if ctype not in Operation.COMMISSION_TYPES:
            raise FormError('نوع العمولة غير صالح')
        op.commission_amount = commission
        op.commission_type = ctype
        op.commission_currency = _currency(f.get('commission_currency'), 'عملة العمولة')
        op.commission_vault_id = _get(Vault, f.get('commission_vault_id'), 'خزينة العمولة').id
    return op


def create_view(page):
    cfg = PAGES[page]
    if not current_user.can(*cfg['roles']):
        abort(403)
    f = request.form
    token = (f.get('form_token') or '')[:64] or None

    # نفس النموذج انبعت مرتين (ضغط مزدوج / تحديث الصفحة) → ما منسجّل نسخة تانية
    if token and (dup := Operation.query.filter_by(form_token=token).first()):
        flash(f'العملية مسجّلة مسبقاً ({dup.reference_no}) — ما تم تسجيلها مرة ثانية', 'error')
        return redirect(url_for('operations.receipt', op_id=dup.id))

    try:
        op = build_operation(page, f)
    except FormError as e:
        flash(str(e), 'error')
        return render_page(page, form=f, status=422)

    op.reference_no = next_reference_no()
    op.created_by = current_user.id
    op.form_token = token
    db.session.add(op)
    try:
        db.session.flush()
    except IntegrityError:  # نفس الرمز انبعت بنفس اللحظة من تبويبين
        db.session.rollback()
        dup = Operation.query.filter_by(form_token=token).first()
        flash('العملية مسجّلة مسبقاً — ما تم تسجيلها مرة ثانية', 'error')
        return redirect(url_for('operations.receipt', op_id=dup.id) if dup else url_for(f'operations.{page}'))
    audit('create', 'operation', op.id, f'{op.kind_label} {op.reference_no} — {op.amount} {op.currency}',
          after=snapshot(op, OP_FIELDS))
    db.session.commit()
    flash(f'تمت العملية بنجاح — {op.reference_no}', 'success')
    return redirect(url_for('operations.receipt', op_id=op.id, new=1))


@bp.route('/exchange', methods=['GET', 'POST'])
@login_required
def exchange():
    return create_view('exchange') if request.method == 'POST' else render_page('exchange')


@bp.route('/cash', methods=['GET', 'POST'])
@login_required
def cash():
    return create_view('cash') if request.method == 'POST' else render_page('cash')


@bp.route('/transfers', methods=['GET', 'POST'])
@login_required
def transfers():
    return create_view('transfers') if request.method == 'POST' else render_page('transfers')


# ─── الإيصال ──────────────────────────────────────────────────────────────────

def _op_or_404(op_id):
    op = db.session.get(Operation, op_id)
    if not op:
        abort(404)
    return op


def page_for(op):
    return {'buy': 'exchange', 'sell': 'exchange', 'deposit': 'cash', 'withdraw': 'cash'}.get(op.kind, 'transfers')


@bp.get('/ops/<int:op_id>')
@login_required
def receipt(op_id):
    op = _op_or_404(op_id)
    back = 'settings.vaults' if op.kind == 'opening' else f'operations.{page_for(op)}'
    return render_template('operations/receipt.html', op=op, back=back, new=bool(request.args.get('new')))


@bp.get('/ops/<int:op_id>/pdf')
@login_required
def receipt_pdf(op_id):
    op = _op_or_404(op_id)
    return pdf_response('pdf/receipt.html', f'receipt-{op.reference_no}.pdf', op=op)


@bp.post('/ops/<int:op_id>/share')
@login_required
def receipt_share(op_id):
    op = _op_or_404(op_id)
    token = make_share_token({'t': 'op', 'id': op.id})
    url = url_for('reports.shared', token=token, _external=True)
    text = f"{op.title} رقم {op.reference_no} — {office().office_name}\n{url}"
    phone = whatsapp_number(op.client.phone) if op.client else ''
    audit('share', 'operation', op.id, f'مشاركة إيصال {op.reference_no}')
    db.session.commit()
    return jsonify(url=url, text=text, filename=f'receipt-{op.reference_no}.pdf',
                   pdf_url=url_for('operations.receipt_pdf', op_id=op.id),
                   wa_url=_wa_link(phone, text), hours=current_app.config['SHARE_LINK_HOURS'])


def _wa_link(phone, text):
    return f"https://wa.me/{phone}?text={quote(text)}" if phone else f"https://wa.me/?text={quote(text)}"


# ─── الحذف (للمدير) ──────────────────────────────────────────────────────────

@bp.post('/ops/<int:op_id>/delete')
@admin_required
def delete(op_id):
    op = _op_or_404(op_id)
    ref, back = op.reference_no, page_for(op)
    audit('delete', 'operation', op.id, f'حذف {op.kind_label} {ref}', before=snapshot(op, OP_FIELDS))
    db.session.delete(op)  # الأرصدة بتتصحح تلقائياً لأنها محسوبة من العمليات
    db.session.commit()
    flash(f'تم حذف العملية {ref}', 'success')
    target = safe_next(request.form.get('next'))
    if target and '/ops/' not in target:
        return redirect(target)
    return redirect(url_for('settings.vaults' if op.kind == 'opening' else f'operations.{back}'))


# ─── البحث بالإشاري ───────────────────────────────────────────────────────────

@bp.get('/ref')
@login_required
def ref_search():
    q = (request.args.get('q') or '').strip()[:30]
    op = None
    if q:
        query = Operation.query
        query = query.filter(Operation.reference_no == q) if '-' in q else \
            query.filter(Operation.reference_no.endswith(f'-{q}'))
        op = query.order_by(Operation.id.desc()).first()
        if op and request.args.get('go'):
            return redirect(url_for('operations.receipt', op_id=op.id))
    return render_template('operations/ref.html', q=q, op=op)


@bp.get('/api/rates')
@login_required
def rates_json():
    """أسعار العملات لاقتراح السعر بنموذج الصرافة."""
    return jsonify({c: {'buy': float(x.buy_rate), 'sell': float(x.sell_rate)} for c, x in rates().items()})
