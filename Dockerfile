FROM python:3.12-slim

LABEL org.opencontainers.image.source="https://github.com/DotumZane/media-manager" \
    org.opencontainers.image.title="Media Manager" \
    org.opencontainers.image.description="A self-hosted MediaValidator with a guided web setup page."

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg file ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY validator.py /app/validator.py
COPY icon.svg /app/icon.svg
COPY web /app/web

ENV WEB_HOST=0.0.0.0 \
    WEB_PORT=8080

EXPOSE 8080

# Unhealthy when a problem (ClamAV, imports) has lasted past the notification
# delay, or VPN Guard has stopped apps. /api/healthz returns no details.
HEALTHCHECK --interval=60s --timeout=10s --start-period=60s --retries=2 \
    CMD python3 -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/api/healthz' % os.getenv('WEB_PORT', '8080'), timeout=8)" || exit 1

CMD ["python", "-u", "/app/validator.py"]
