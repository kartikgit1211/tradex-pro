FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN useradd --create-home --shell /bin/bash tradex

COPY pyproject.toml alembic.ini ./
RUN pip install --upgrade pip && pip install . psycopg[binary]==3.2.4

COPY engine ./engine
COPY accounts ./accounts
COPY risk ./risk
COPY simulation ./simulation
COPY agents ./agents
COPY market_data ./market_data
COPY backtest ./backtest
COPY strategies ./strategies
COPY surveillance ./surveillance
COPY ml ./ml
COPY storage ./storage
COPY api ./api
COPY scripts ./scripts

RUN mkdir -p /app/storage/datasets /app/storage/historical /app/storage/reports \
    && chown -R tradex:tradex /app

USER tradex

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health')" || exit 1

CMD ["sh", "-c", "alembic upgrade head && uvicorn api.app:create_app --factory --host 0.0.0.0 --port 8000"]
