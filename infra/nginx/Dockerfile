FROM node:22-alpine AS web-builder

WORKDIR /build
COPY web/package.json web/build.js ./
COPY web/src ./src

ARG WEB_API_BASE_URL=""
ARG ALLOW_UNSAFE_BUNDLE="false"
ENV WEB_API_BASE_URL=${WEB_API_BASE_URL}
ENV ALLOW_UNSAFE_BUNDLE=${ALLOW_UNSAFE_BUNDLE}

RUN node build.js

FROM nginx:1.27-alpine

COPY infra/nginx/nginx.conf /etc/nginx/nginx.conf
COPY --from=web-builder /build/dist /usr/share/nginx/html

EXPOSE 8080

HEALTHCHECK --interval=15s --timeout=5s --start-period=5s --retries=3 \
  CMD wget -qO- http://127.0.0.1:8080/healthz >/dev/null || exit 1
