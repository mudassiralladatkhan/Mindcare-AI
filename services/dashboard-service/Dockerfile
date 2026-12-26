# Build from the project folder: docker build -f services/dashboard-service/Dockerfile .
FROM python:3.11-slim

WORKDIR /app/services/dashboard-service

COPY services/dashboard-service/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY services/shared/ /app/services/shared/
COPY services/dashboard-service/ ./

# /app/data is a volume shared with the other database service, so both must use the same user number.
RUN useradd --create-home --uid 10001 mindcare \
    && mkdir /app/data \
    && chown mindcare /app/data
USER mindcare

ENV HOST=0.0.0.0 PORT=8006 PYTHONUNBUFFERED=1
EXPOSE 8006

# "degraded" counts as unhealthy here, because it means the database cannot be reached.
HEALTHCHECK --interval=15s --timeout=6s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import http.client, json, os; c = http.client.HTTPConnection('127.0.0.1', int(os.environ['PORT']), timeout=5); c.request('GET', '/health'); r = c.getresponse(); raise SystemExit(json.load(r)['status'] != 'healthy')"]

CMD ["python", "main.py"]
