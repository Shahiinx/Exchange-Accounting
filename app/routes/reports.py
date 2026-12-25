from datetime import timedelta
from urllib.parse import quote

from flask import (Blueprint, abort, current_app, jsonify, render_template, request, url_for)
from flask_login import login_required
from sqlalchemy import func

from ..extensions import db
from ..ledger import (average_rate, client_balances, client_vault_balances, op_effects, rates, to_usd,
                      usd_total)
from ..models import Client, Operation, Vault
from ..pdf import make_share_token, pdf_response, read_share_token
from ..utils import audit, filter_dates, local_today, parse_day, whatsapp_number

bp = Blueprint('reports', __name__)


# ─── قائمة العملاء وأرصدتهم ───────────────────────────────────────────────────

def clients_summary(q='', show=None):
    """جدول أرصدة العملاء: عمود لكل عملة + المتوسط + الصافي بالدولار (نفس النظام القديم)."""
    query = Client.query
    if q:
        like = f'%{q}%'
        query = query.filter(Client.name.ilike(like) | Client.phone.ilike(like))
    rows = query.order_by(Client.name).all()
    bals = client_balances()
    rate_map = rates()
    counts = dict(db.session.query(Operation.client_id, func.count()).group_by(Operation.client_id).all())
    data = []
    for c in rows:
        b = bals.get(c.id, {})
        data.append({'client': c, 'balances': b, 'usd': usd_total(b, rate_map), 'avg': average_rate(b),
                     'ops': counts.get(c.id, 0)})
    if show == 'debtors':
        data = [d for d in data if d['usd'] < 0]
    elif show == 'creditors':
        data = [d for d in data if d['usd'] > 0]
    base, local = current_app.config['BASE_CURRENCY'], current_app.config['LOCAL_CURRENCY']
    codes = sorted({code for d in data for code in d['balances']},
                   key=lambda x: (x != base, x != local, x))
    return data, codes


@bp.get('/clients')
@login_required
def clients():
    q = (request.args.get('q') or '').strip()
    show = request.args.get('show')
    data, codes = clients_summary(q, show)
    tpl = 'partials/clients_table.html' if request.headers.get('HX-Request') else 'reports/clients.html'
    return render_template(tpl, rows=data, codes=codes, q=q, show=show)


# ─── كشف الحساب ───────────────────────────────────────────────────────────────

def build_statement(client, date_from=None, date_to=None):
    rate_map = rates()
    closing = client_balances(client.id, date_to).get(client.id, {})
    opening = client_balances(client.id, date_from - timedelta(days=1)).get(client.id, {}) if date_from else {}

    ops = filter_dates(Operation.query.filter(Operation.client_id == client.id), Operation.date, date_from, date_to) \
        .order_by(Operation.date, Operation.id).all()
    rows = [{'op': op, 'effects': op_effects(op)} for op in ops]

    vault_names = {v.id: v.name for v in Vault.query.all()}
    per_vault = []
    for vid, b in client_vault_balances(client.id, date_to).items():
        per_vault.append({'name': vault_names.get(vid, f'#{vid}'), 'balances': b, 'usd': usd_total(b, rate_map),
                          'avg': average_rate(b)})
    per_vault.sort(key=lambda x: x['name'])

    codes = sorted(set(closing) | set(opening), key=lambda c: (c != current_app.config['BASE_CURRENCY'], c))
    summary = [{'code': c, 'name': rate_map[c].name if c in rate_map else c,
                'opening': opening.get(c, 0), 'closing': closing.get(c, 0),
                'usd': to_usd(closing.get(c, 0), c, rate_map)} for c in codes]
    return {
        'client': client, 'rows': rows, 'summary': summary, 'per_vault': per_vault,
        'total_usd': usd_total(closing, rate_map), 'avg': average_rate(closing),
        'date_from': date_from, 'date_to': date_to,
        'generated': local_today(),
    }


def _range():
    return parse_day(request.args.get('from')), parse_day(request.args.get('to'))


def _client_or_404(cid):
    c = db.session.get(Client, cid)
    if not c:
        abort(404)
    return c


@bp.get('/clients/<int:cid>')
@login_required
def statement(cid):
    st = build_statement(_client_or_404(cid), *_range())
    return render_template('reports/statement.html', st=st, newest_first=list(reversed(st['rows'])))


@bp.get('/clients/<int:cid>/statement.pdf')
@login_required
def statement_pdf(cid):
    st = build_statement(_client_or_404(cid), *_range())
    return pdf_response('pdf/statement.html', f'statement-{cid}-{local_today()}.pdf', st=st)


@bp.post('/clients/<int:cid>/share')
@login_required
def statement_share(cid):
    c = _client_or_404(cid)
    f, t = _range()
    token = make_share_token({'t': 'st', 'id': c.id, 'f': f.isoformat() if f else None,
                              't2': t.isoformat() if t else None})
    url = url_for('reports.shared', token=token, _external=True)
    office = current_app.config['OFFICE_NAME']
    text = f'كشف حساب {c.name} — {office}\n{url}'
    phone = whatsapp_number(c.phone)
    audit('share', 'statement', c.id, f'مشاركة كشف {c.name}')
    db.session.commit()
    args = {k: v for k, v in (('from', f), ('to', t)) if v}
    return jsonify(url=url, text=text, filename=f'statement-{c.id}.pdf',
                   pdf_url=url_for('reports.statement_pdf', cid=c.id, **args),
                   wa_url=f"https://wa.me/{phone}?text={quote(text)}" if phone else f"https://wa.me/?text={quote(text)}",
                   hours=current_app.config['SHARE_LINK_HOURS'])


# ─── الرابط العام الموقّع (بدون تسجيل دخول) ──────────────────────────────────

@bp.get('/s/<token>')
def shared(token):
    payload, err = read_share_token(token)
    if err:
        return render_template('reports/share_invalid.html', reason=err), 410 if err == 'expired' else 404
    if payload.get('t') == 'st':
        c = _client_or_404(payload['id'])
        st = build_statement(c, parse_day(payload.get('f')), parse_day(payload.get('t2')))
        return pdf_response('pdf/statement.html', f'statement-{c.id}.pdf', st=st)
    if payload.get('t') == 'op':
        op = db.session.get(Operation, payload['id'])
        if not op:
            return render_template('reports/share_invalid.html', reason='deleted'), 404
        return pdf_response('pdf/receipt.html', f'receipt-{op.reference_no}.pdf', op=op)
    abort(404)
