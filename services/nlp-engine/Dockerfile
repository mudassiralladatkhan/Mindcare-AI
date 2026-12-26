# Build from the project folder: docker build -f services/nlp-engine/Dockerfile .
FROM python:3.11-slim

WORKDIR /app/services/nlp-engine

COPY services/nlp-engine/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && python -m spacy download en_core_web_sm

COPY services/shared/ /app/services/shared/
COPY services/nlp-engine/ ./

RUN useradd --create-home --uid 10001 mindcare
USER mindcare

ENV HOST=0.0.0.0 PORT=8002 PYTHONUNBUFFERED=1
EXPOSE 8002

HEALTHCHECK --interval=15s --timeout=6s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import http.client, os; c = http.client.HTTPConnection('127.0.0.1', int(os.environ['PORT']), timeout=5); c.request('GET', '/health'); r = c.getresponse(); raise SystemExit(r.status != 200)"]

CMD ["python", "main.py"]
