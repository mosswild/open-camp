FROM python:3.12-alpine

RUN apk add --no-cache su-exec curl tzdata ca-certificates

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY index.html app.js style.css manifest.json scraper.py server.py ./
COPY data ./data
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN sed -i 's/\r$//' /usr/local/bin/docker-entrypoint.sh && chmod +x /usr/local/bin/docker-entrypoint.sh

ENV PORT=8080 \
    DATA_DIR=/config/data \
    PUID=1000 \
    PGID=1000 \
    TZ=Etc/UTC \
    PYBANDCAMP_TRANSPORT=curl_cffi

VOLUME ["/config"]
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD curl -fsS "http://127.0.0.1:${PORT:-8080}/api/health" || exit 1

ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
