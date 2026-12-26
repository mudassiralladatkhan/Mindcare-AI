# Build from the project folder: docker build -f services/protocol-engine/Dockerfile .
FROM python:3.11-slim

WORKDIR /app/services/protocol-engine

COPY services/protocol-engine/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY services/shared/ /app/services/shared/
COPY services/protocol-engine/ ./

RUN useradd --create-home --uid 10001 mindcare
USER mindcare

ENV HOST=0.0.0.0 PORT=8004 PYTHONUNBUFFERED=1
EXPOSE 8004

HEALTHCHECK --interval=15s --timeout=6s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import http.client, os; c = http.client.HTTPConnection('127.0.0.1', int(os.environ['PORT']), timeout=5); c.request('GET', '/health'); r = c.getresponse(); raise SystemExit(r.status != 200)"]

CMD ["python", "main.py"]
