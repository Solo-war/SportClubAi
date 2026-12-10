FROM node:22-slim

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci

COPY index.html vite.config.js jsconfig.json ./
COPY src/ ./src/
COPY public/ ./public/
COPY infra/frontend/publish.sh /usr/local/bin/publish-frontend

ENTRYPOINT ["sh", "/usr/local/bin/publish-frontend"]
