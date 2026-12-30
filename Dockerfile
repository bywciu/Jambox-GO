FROM python:3.12-alpine

WORKDIR /app

RUN apk add --no-cache ffmpeg font-dejavu

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

COPY *.py ./
COPY providers/ ./providers/
COPY services/ ./services/
COPY streaming/ ./streaming/
COPY server/ ./server/

RUN addgroup -g 1000 tv && adduser -D -u 1000 -G tv tv && mkdir -p /app/data && chown tv:tv /app/data
USER tv
HEALTHCHECK --interval=30s --timeout=5s --start-period=180s --retries=3 CMD python -c "import json,urllib.request; port=json.load(open('/app/data/config.json'))['port']; urllib.request.urlopen(f'http://127.0.0.1:{port}/health',timeout=3)"

VOLUME ["/app/data"]

CMD ["python", "main.py"]
