# fig's MCP service. Build from the top of the repository:
#   docker build -f mcp/Dockerfile -t fig-mcp .
FROM python:3.12-alpine
WORKDIR /app
COPY mcp/requirements.lock ./
# Wheels only: the image has no compiler.
RUN pip install --no-cache-dir --only-binary=:all: -r requirements.lock
COPY LICENSE ./
COPY mcp/pyproject.toml mcp/README.md ./
COPY mcp/src ./src
RUN pip install --no-cache-dir --no-deps .
RUN adduser -D -H -u 10001 fig
ENV PYTHONUNBUFFERED=1 \
    MCP_HTTP_BIND=0.0.0.0
USER fig
EXPOSE 8081
# /healthz answers without a sign-in, and is healthy only when fig answers too.
HEALTHCHECK --interval=30s --timeout=10s --start-period=10s \
    CMD wget -q -O /dev/null "http://127.0.0.1:${MCP_HTTP_PORT:-8081}/healthz" || exit 1
CMD ["python", "-m", "fig_mcp.http"]
