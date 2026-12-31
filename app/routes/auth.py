from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import func

from ..extensions import db
from ..models import User
from ..security import login_blocked, password_problem, record_login, safe_next
from ..utils import audit

bp = Blueprint('auth', __name__)


@bp.route('/setup', methods=['GET', 'POST'])
def setup():
    """أول تشغيل على الكمبيوتر (بدون APP_PASSWORD): إنشاء حساب المدير. بتشتغل بس إذا ما في ولا مستخدم."""
    if User.query.first():
        return redirect(url_for('auth.login'))
    form = request.form
    if request.method == 'POST':
        username = (form.get('username') or '').strip()[:80]
        password = form.get('password') or ''
        problem = ('اكتب اسم المستخدم' if not username else password_problem(password, username)
                   or ('تأكيد كلمة المرور مو مطابق' if password != form.get('password2') else None))
        if problem:
            flash(problem, 'error')
            return render_template('auth/setup.html', username=username, full_name=form.get('full_name', '')), 422
        from ..bootstrap import ensure_defaults
        user = User(username=username, full_name=(form.get('full_name') or '').strip()[:200] or 'المدير العام',
                    role=User.ROLE_ADMIN)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        ensure_defaults()
        session.clear()
        login_user(user)
        audit('create', 'user', user.id, f'إنشاء حساب المدير {username}', user=user)
        db.session.commit()
        return redirect(url_for('main.dashboard'))
    return render_template('auth/setup.html')


@bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('main.dashboard'))
    if not User.query.first():
        return redirect(url_for('auth.setup'))
    if request.method == 'POST':
        username = (request.form.get('username') or '').strip()[:80]
        password = request.form.get('password') or ''
        remember = bool(request.form.get('remember'))
        if username and login_blocked(username):
            flash('محاولات دخول فاشلة كثيرة. الدخول مقفل مؤقتاً، حاول بعد ربع ساعة.', 'error')
            return render_template('auth/login.html', username=username), 429
        user = User.query.filter(func.lower(User.username) == username.lower()).first()
        # نفحص كلمة السر حتى لو المستخدم مش موجود (توقيت متقارب — ما بيكشف أسماء المستخدمين)
        ok = user.check_password(password) if user else (User().set_password('x') or False)
        if user and user.active and ok:
            record_login(username, True)
            session.clear()  # جلسة جديدة بالكامل (يمنع Session Fixation)
            session.permanent = True
            login_user(user, remember=remember)
            audit('login', 'auth', user.id, 'تسجيل دخول', user=user)
            db.session.commit()
            return redirect(safe_next(request.args.get('next')) or url_for('main.dashboard'))
        record_login(username or '-', False)
        audit('login_failed', 'auth', user.id if user else None, f'محاولة دخول فاشلة: {username[:40]}',
              user=user)
        db.session.commit()
        # رسالة وحدة سواء المستخدم مش موجود أو كلمة السر غلط أو الحساب معطّل
        flash('بيانات الدخول غير صحيحة', 'error')
        return render_template('auth/login.html', username=username), 401
    return render_template('auth/login.html')


@bp.post('/logout')
@login_required
def logout():
    audit('logout', 'auth', current_user.id, 'تسجيل خروج')
    db.session.commit()
    logout_user()
    session.clear()
    return redirect(url_for('auth.login'))
