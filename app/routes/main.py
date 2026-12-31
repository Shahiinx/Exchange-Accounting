from collections import defaultdict

from flask import Blueprint, current_app, render_template, send_from_directory, url_for
from flask_login import login_required
from sqlalchemy import func

from ..extensions import db
from ..office import office
from ..ledger import rates, to_usd, usd_total, vault_balances
from ..models import Client, Operation, Vault
from ..utils import ZERO, day_bounds_utc, local_today

bp = Blueprint('main', __name__)


def vaults_with_balances(rate_map=None):
    rate_map = rate_map or rates()
    bals = vault_balances()
    out = []
    for v in Vault.query.order_by(Vault.id):
        b = bals.get(v.id, {})
        # كل العملات متاحة بكل الخزائن — منعرض العملات اللي عليها رصيد بترتيب العملات
        lines = [(code, b[code]) for code in rate_map if b.get(code)]
        lines += [(code, x) for code, x in b.items() if x and code not in rate_map]
        out.append({'vault': v, 'lines': lines, 'usd': usd_total(dict(lines), rate_map)})
    return out


@bp.get('/')
@login_required
def dashboard():
    rate_map = rates()
    vaults = vaults_with_balances(rate_map)
    totals = defaultdict(lambda: ZERO)
    for v in vaults:
        for code, bal in v['lines']:
            totals[code] += bal
    totals = [(code, bal, to_usd(bal, code, rate_map)) for code, bal in totals.items()]

    start, end = day_bounds_utc(local_today())
    today_q = Operation.query.filter(Operation.date >= start, Operation.date < end, Operation.kind != 'opening')
    volume = (db.session.query(Operation.kind, Operation.currency, func.count(), func.sum(Operation.amount))
              .filter(Operation.date >= start, Operation.date < end, Operation.kind.in_(('buy', 'sell')))
              .group_by(Operation.kind, Operation.currency).order_by(Operation.kind, Operation.currency).all())
    counts = dict(db.session.query(Operation.kind, func.count()).group_by(Operation.kind).all())

    from .reports import clients_summary
    summary_rows, summary_codes = clients_summary()
    summary_rows = [r for r in summary_rows if r['balances']]
    return render_template(
        'main/dashboard.html',
        rows=summary_rows, codes=summary_codes,
        vaults=vaults,
        totals=totals,
        total_usd=sum((v['usd'] for v in vaults), ZERO),
        stats={
            'today': today_q.count(),
            'today_fx': today_q.filter(Operation.kind.in_(('buy', 'sell'))).count(),
            'clients': Client.query.count(),
            'fx': counts.get('buy', 0) + counts.get('sell', 0),
            'cash': counts.get('deposit', 0) + counts.get('withdraw', 0),
            'transfer': counts.get('transfer', 0),
        },
        volume=volume,
        recent=Operation.query.filter(Operation.kind != 'opening').order_by(Operation.id.desc()).limit(12).all(),
    )


# ─── PWA ──────────────────────────────────────────────────────────────────────

@bp.get('/manifest.webmanifest')
def manifest():
    data = {
        'name': f"Exchange-Accounting — {office().office_name}",
        'short_name': 'Exchange',
        'lang': 'ar', 'dir': 'rtl',
        'start_url': '/', 'scope': '/', 'display': 'standalone',
        'background_color': '#f4f2ec', 'theme_color': '#0b6e55',
        'icons': [
            {'src': url_for('static', filename='icons/icon-192.png'), 'sizes': '192x192', 'type': 'image/png'},
            {'src': url_for('static', filename='icons/icon-512.png'), 'sizes': '512x512', 'type': 'image/png'},
            {'src': url_for('static', filename='icons/maskable-512.png'), 'sizes': '512x512', 'type': 'image/png',
             'purpose': 'maskable'},
        ],
        'shortcuts': [
            {'name': 'صرافة', 'url': '/exchange'},
            {'name': 'قبض وصرف', 'url': '/cash'},
            {'name': 'العملاء', 'url': '/clients'},
        ],
    }
    resp = current_app.response_class(
        current_app.json.dumps(data, ensure_ascii=False), mimetype='application/manifest+json')
    return resp


@bp.get('/sw.js')
def service_worker():
    # لازم ينخدم من الجذر حتى يغطي كل الصفحات
    resp = send_from_directory(current_app.static_folder, 'js/sw.js', mimetype='application/javascript', max_age=0)
    resp.headers['Service-Worker-Allowed'] = '/'
    resp.headers['Cache-Control'] = 'no-cache'
    return resp


@bp.get('/health')
@bp.get('/healthz')
def healthz():
    """فحص الجاهزية لـ Coolify/Docker: التطبيق شغّال وقاعدة البيانات بترد."""
    try:
        db.session.execute(db.text('SELECT 1'))
    except Exception:
        return {'status': 'db-error'}, 503
    return {'status': 'ok'}


@bp.get('/offline')
def offline():
    return render_template('main/offline.html')


@bp.get('/favicon.ico')
def favicon():
    return send_from_directory(current_app.static_folder, 'icons/favicon.svg', mimetype='image/svg+xml')
