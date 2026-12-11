FROM node:22-bookworm-slim AS js
FROM python:3.12-slim-bookworm
COPY --from=js /usr/local/bin/node /usr/local/bin/node
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libstdc++6 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --create-home media
COPY app.py media.py ./
COPY index.html ./
USER media
CMD ["sh","-c","exec gunicorn --workers 1 --threads 4 --bind 0.0.0.0:${PORT:-10000} app:app"]
