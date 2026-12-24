FROM node:24-alpine AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.12-alpine
RUN apk add --no-cache ffmpeg
WORKDIR /app
COPY requirements.lock ./
# Wheels only: the image has no compiler.
RUN pip install --no-cache-dir --only-binary=:all: -r requirements.lock
COPY pyproject.toml README.md LICENSE ./
COPY src/ ./src/
RUN pip install --no-cache-dir --no-deps .
COPY --from=web /web/dist ./web
RUN adduser -D -H -u 10001 fig \
    && mkdir /data /music \
    && chown fig:fig /data
ENV FIG_MUSIC_DIR=/music \
    FIG_DATA_DIR=/data \
    FIG_WEB_DIR=/app/web \
    PYTHONUNBUFFERED=1
USER fig
VOLUME ["/data"]
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD wget -q -O /dev/null http://127.0.0.1:8080/api/health || exit 1
# No proxy headers: the client address must be the real peer, not a header.
# A paused player keeps its connection open, so a stop must not wait for it to close.
CMD ["uvicorn", "--factory", "fig.app:create_app_from_env", \
     "--host", "0.0.0.0", "--port", "8080", "--no-proxy-headers", "--no-server-header", \
     "--timeout-graceful-shutdown", "3"]
