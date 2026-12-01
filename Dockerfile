FROM python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Library sistem yang dibutuhkan OpenCV/MediaPipe pada image Linux headless.
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates libgl1 libglib2.0-0 libsm6 libxext6 libxrender1 \
    libgomp1 libstdc++6 \
    && rm -rf /var/lib/apt/lists/*

# Akun tanpa hak istimewa: kompromi aplikasi tidak langsung menjadi root di container.
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /app --shell /usr/sbin/nologin app

COPY requirements-deploy.txt requirements.txt ./
RUN pip install --no-cache-dir -r requirements-deploy.txt

COPY . .
RUN mkdir -p /var/data && python -m compileall -q . \
    && chmod 0755 /app/docker-entrypoint.sh \
    && chown -R app:app /app /var/data

EXPOSE 10000
# Entrypoint berjalan sebagai root HANYA untuk memperbaiki kepemilikan disk persisten (Render memasangnya
# milik root), lalu langsung menurunkan hak ke user "app" sebelum menjalankan aplikasi.
ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["python", "run.py"]