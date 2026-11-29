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

COPY requirements-deploy.txt requirements.txt ./
RUN pip install --no-cache-dir -r requirements-deploy.txt

COPY . .
RUN mkdir -p /var/data && python -m compileall -q .

EXPOSE 10000
CMD ["python", "run.py"]
