# syntax=docker/dockerfile:1
# Multi-stage build for frontend and Caddy reverse proxy (master guide §4.1, §13.5, T16)

# Stage 1: Build React frontend with Node 24 and locked package-lock.json
FROM node:24-bookworm-slim AS builder

WORKDIR /app/frontend

COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

COPY frontend/ ./
RUN npm run build

# Stage 2: Caddy reverse proxy serving static assets and proxying API
FROM caddy:2-alpine

COPY --from=builder /app/frontend/dist /srv
COPY ops/Caddyfile /etc/caddy/Caddyfile

EXPOSE 80 443

HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD wget -q --spider http://127.0.0.1:80/ || exit 1
