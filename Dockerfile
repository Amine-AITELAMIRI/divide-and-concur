FROM node:22-bookworm-slim AS ui
WORKDIR /app/frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 ORGANIZER_DATA_DIR=/data ORGANIZER_SECURE_COOKIES=1 HOME=/home/organizer
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng && rm -rf /var/lib/apt/lists/*
COPY requirements-deploy.txt ./
RUN pip install --no-cache-dir -r requirements-deploy.txt && useradd --uid 10001 --create-home organizer && mkdir /data && chown organizer:organizer /data
COPY backend/ ./backend/
COPY scripts/serve.py scripts/container_start.py scripts/organizer_access.py ./scripts/
COPY --from=ui /app/frontend/dist ./frontend/dist
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8080')+'/api/health',timeout=3)"
CMD ["python", "-m", "scripts.container_start"]
