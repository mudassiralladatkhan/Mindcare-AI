# Build from the project folder: docker build -f frontend/Dockerfile .
FROM node:22-alpine AS build

WORKDIR /app/frontend

COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

COPY frontend/ ./
RUN npm run build

# Serves the finished files. This version of nginx runs as a normal user, so it listens on 8080 instead of 80.
FROM nginxinc/nginx-unprivileged:stable-alpine

COPY --from=build /app/frontend/dist /usr/share/nginx/html

EXPOSE 8080

HEALTHCHECK --interval=15s --timeout=6s --start-period=10s --retries=3 \
    CMD wget -q -Y off -O /dev/null http://127.0.0.1:8080/ || exit 1
