# syntax=docker/dockerfile:1.7
# Hörwerk Studio – Weboberfläche: statischer Build hinter nginx (unprivilegiert, read-only-tauglich)
# Build-Kontext: Repository-Wurzel   docker build -f deploy/docker/web.Dockerfile .

FROM node:22-alpine AS build
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm \
    --mount=type=secret,id=extra_ca,required=false \
    sh -c 'if [ -f /run/secrets/extra_ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/extra_ca; fi; \
           npm ci --no-audit --no-fund'
COPY frontend/ ./
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.30-alpine AS web
LABEL org.opencontainers.image.source="https://github.com/MacNite/audio-story-extension" \
      org.opencontainers.image.description="Hörwerk Studio (Weboberfläche)"
ENV HOERWERK_API_UPSTREAM=api:8000 \
    NGINX_ENVSUBST_OUTPUT_DIR=/tmp/nginx-conf
USER root
RUN rm -f /etc/nginx/conf.d/default.conf \
 && mkdir -p /etc/nginx/snippets /etc/nginx/templates \
 && sed -i 's#include /etc/nginx/conf.d/\*.conf;#include /etc/nginx/conf.d/*.conf;\n    include /tmp/nginx-conf/*.conf;#' /etc/nginx/nginx.conf
# /tmp ist im Betrieb ein leeres tmpfs (read_only-Container): Zielordner für die gerenderte
# Konfiguration vor dem envsubst-Schritt (20-envsubst-on-templates.sh) anlegen.
RUN printf '#!/bin/sh\nset -e\nmkdir -p "${NGINX_ENVSUBST_OUTPUT_DIR:-/tmp/nginx-conf}"\n' \
      > /docker-entrypoint.d/05-hoerwerk-conf-dir.sh \
 && chmod 755 /docker-entrypoint.d/05-hoerwerk-conf-dir.sh
COPY deploy/nginx/security-headers.conf /etc/nginx/snippets/security-headers.conf
COPY deploy/nginx/default.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /src/dist /usr/share/nginx/html
USER 101
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 CMD wget -qO- http://127.0.0.1:8080/healthz || exit 1
