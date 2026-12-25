from flask import Blueprint, render_template, request

from ..models import AuditLog, User
from ..utils import admin_required, filter_dates, parse_day, to_int

bp = Blueprint('audit_log', __name__, url_prefix='/audit')


@bp.get('/')
@admin_required
def index():
    q = AuditLog.query
    if uid := to_int(request.args.get('user_id')):
        q = q.filter(AuditLog.user_id == uid)
    if (action := request.args.get('action')) in AuditLog.ACTIONS:
        q = q.filter(AuditLog.action == action)
    if (entity := request.args.get('entity')) in AuditLog.ENTITIES:
        q = q.filter(AuditLog.entity == entity)
    if s := (request.args.get('q') or '').strip():
        q = q.filter(AuditLog.summary.ilike(f'%{s}%'))
    q = filter_dates(q, AuditLog.timestamp, parse_day(request.args.get('from')), parse_day(request.args.get('to')))
    limit = min(max(to_int(request.args.get('limit'), 100), 20), 2000)
    rows = q.order_by(AuditLog.id.desc()).limit(limit + 1).all()
    ctx = dict(logs=rows[:limit], more=len(rows) > limit, limit=limit, filters=request.args,
               users=User.query.order_by(User.id).all(), ACTIONS=AuditLog.ACTIONS, ENTITIES=AuditLog.ENTITIES)
    tpl = 'partials/audit_table.html' if request.headers.get('HX-Request') else 'audit/index.html'
    return render_template(tpl, **ctx)
