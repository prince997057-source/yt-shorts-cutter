# yt-shorts-website — Docker image (FFmpeg pehle se included)
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1

# FFmpeg system mein install (video cutting ke liye zaroori)
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

EXPOSE 10000

# Render/Railway $PORT env dete hain, local Docker par default 10000
CMD ["sh", "-c", "gunicorn -b 0.0.0.0:${PORT:-10000} app:app --workers 1 --threads 4 --timeout 300"]
