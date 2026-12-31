FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --system --uid 10001 --create-home concierge \
    && mkdir -p /app \
    && chown concierge:concierge /app

COPY --chown=concierge:concierge . .

USER concierge
EXPOSE 8000

CMD ["python", "server.py"]
