from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import func

from ..extensions import db
from ..models import User
from ..security import login_blocked, record_login, safe_next
from ..utils import audit

bp = Blueprint('auth', __name__)


@bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('main.dashboard'))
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
