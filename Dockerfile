FROM node:22-slim AS web
WORKDIR /w
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/* && useradd -m alpha
WORKDIR /app
COPY backend/requirements.txt backend/
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend backend
COPY research research
COPY --from=web /w/out frontend/out
RUN mkdir data && chown alpha data
USER alpha
WORKDIR /app/backend
ENV ALPHA2_EXIT_ON_FAULT=1 PYTHONUNBUFFERED=1
EXPOSE 8420
HEALTHCHECK --interval=30s --start-period=120s CMD python -c "import json,urllib.request as u;assert json.load(u.urlopen('http://127.0.0.1:8420/api/health'))['ok']"
CMD ["python", "-m", "alpha2", "--host", "0.0.0.0"]
