"""توليد PDF بـ WeasyPrint (يحتاج Pango و HarfBuzz لتشكيل العربي).
إذا المكتبات مش مثبتة (ويندوز بدون MSYS2 مثلاً)، بنرجّع نسخة HTML جاهزة للطباعة
بدل ما يوقع النظام."""
from flask import current_app, make_response, render_template
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

_weasy = None
_weasy_error = None


def weasyprint_available():
    global _weasy, _weasy_error
    if _weasy is None and _weasy_error is None:
        try:
            import weasyprint  # noqa: F401  (الاستيراد بيفشل لو Pango ناقص)
            _weasy = weasyprint
        except (ImportError, OSError) as e:
            _weasy_error = str(e)
            current_app.logger.warning('WeasyPrint غير متوفر، سيتم عرض HTML للطباعة: %s', e)
    return _weasy is not None


def pdf_bytes(template, **ctx):
    if not weasyprint_available():
        return None
    html = render_template(template, for_pdf=True, **ctx)
    return _weasy.HTML(string=html, base_url=current_app.static_folder).write_pdf()


def pdf_response(template, filename, inline=True, **ctx):
    data = pdf_bytes(template, **ctx)
    if data is None:
        # بديل: نفس القالب كصفحة HTML مع زر طباعة
        return render_template(template, for_pdf=False, **ctx)
    resp = make_response(data)
    resp.headers['Content-Type'] = 'application/pdf'
    disp = 'inline' if inline else 'attachment'
    resp.headers['Content-Disposition'] = f"{disp}; filename=\"{filename}\""
    resp.headers['Cache-Control'] = 'private, no-store'
    return resp


# ─── روابط المشاركة الموقّعة ─────────────────────────────────────────────────

def _serializer():
    return URLSafeTimedSerializer(current_app.config['SECRET_KEY'], salt='share-link-v1')


def make_share_token(payload):
    return _serializer().dumps(payload)


def read_share_token(token):
    """يرجّع (payload, None) أو (None, 'expired'|'invalid')."""
    max_age = current_app.config['SHARE_LINK_HOURS'] * 3600
    try:
        return _serializer().loads(token, max_age=max_age), None
    except SignatureExpired:
        return None, 'expired'
    except BadSignature:
        return None, 'invalid'
