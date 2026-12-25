FROM python:3.12-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    FLASK_APP=wsgi

# Pango و HarfBuzz لتشكيل الحروف العربية بالـ PDF (WeasyPrint)
RUN apt-get update \
 && apt-get install -y --no-install-recommends libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz0b libharfbuzz-subset0 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .
RUN useradd --system --uid 1001 --home /app app && mkdir -p /app/instance && chown -R app /app/instance
USER app

EXPOSE 8000
# عند كل تشغيل: migrations ← الإعداد الأساسي ← gunicorn
CMD ["sh", "-c", "flask db upgrade && flask setup --no-admin && exec gunicorn wsgi:app --bind 0.0.0.0:${PORT:-8000} --workers 2 --threads 4 --timeout 60 --access-logfile - --error-logfile -"]
