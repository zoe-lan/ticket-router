# Ticket Router: TA console + Microsoft Graph webhook + MCP-capable service
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MPLBACKEND=Agg \
    TICKET_ROUTER_HOME=/app \
    TICKET_ROUTER_DB=/tmp/ticket_router.db \
    PORT=8000

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir -e ".[llm,agent,web]"
COPY config ./config
COPY data ./data
COPY reports ./reports

# run as a normal user, not root
RUN useradd --create-home app && mkdir -p /app/outbox && chown -R app /app
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request,os; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/healthz')"
CMD ["sh", "-c", "uvicorn ticket_router.web.app:app_from_env --factory --host 0.0.0.0 --port ${PORT}"]
