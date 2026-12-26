# Build from the project folder: docker build -f services/ml-classifier/Dockerfile .
FROM python:3.11-slim

WORKDIR /app/services/ml-classifier

COPY services/ml-classifier/requirements.txt ./
# The CPU-only build of PyTorch comes first: the normal Linux one adds several gigabytes of graphics-card files.
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu "$(grep '^torch' requirements.txt | tr -d '\r')" \
    && pip install --no-cache-dir -r requirements.txt

COPY services/shared/ /app/services/shared/
COPY services/ml-classifier/ ./

RUN useradd --create-home --uid 10001 mindcare
USER mindcare

ENV HOST=0.0.0.0 PORT=8003 PYTHONUNBUFFERED=1
EXPOSE 8003

HEALTHCHECK --interval=15s --timeout=6s --start-period=180s --retries=3 \
    CMD ["python", "-c", "import http.client, os; c = http.client.HTTPConnection('127.0.0.1', int(os.environ['PORT']), timeout=5); c.request('GET', '/health'); r = c.getresponse(); raise SystemExit(r.status != 200)"]

CMD ["python", "main.py"]
