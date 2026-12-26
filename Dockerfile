FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    RELAY_DB=/data/relay.db \
    PORT=7860

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app

RUN mkdir -p /data
EXPOSE 7860
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import httpx,os;httpx.get('http://127.0.0.1:'+os.getenv('PORT','7860')+'/healthz',timeout=4)"
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-7860}"]
