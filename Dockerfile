FROM python:3.12-alpine

WORKDIR /app

RUN apk add --no-cache ffmpeg

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

COPY *.py ./

RUN mkdir -p /app/data

VOLUME ["/app/data"]

CMD ["python", "main.py"]
