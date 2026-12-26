# Build from the project folder: docker build -f nginx/Dockerfile .
# This version of nginx runs as a normal user, so it listens on 8080 instead of 80.
FROM nginxinc/nginx-unprivileged:stable-alpine

COPY nginx/nginx.conf /etc/nginx/nginx.conf

EXPOSE 8080

HEALTHCHECK --interval=15s --timeout=6s --start-period=10s --retries=3 \
    CMD wget -q -Y off -O /dev/null http://127.0.0.1:8080/ || exit 1
