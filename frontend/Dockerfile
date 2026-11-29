# syntax=docker/dockerfile:1.7
# SeatSurge frontend: build static files with Node, serve them with nginx (no Node at runtime).
#   docker build -t seatsurge/frontend:dev frontend
#
# Runtime is Alpine + Alpine's own nginx package rather than the nginx-unprivileged image: `make scan` found
# CRITICAL nginx CVEs in that image's nginx.org package (1.30.6), already fixed in Alpine's (1.30.8). Same
# result otherwise: non-root, port 8080, read-only root filesystem.

ARG NODE_IMAGE=node:26.13.1-alpine3.24
ARG RUNTIME_IMAGE=alpine:3.24.4

FROM ${NODE_IMAGE} AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund
COPY . .
RUN npm run build

FROM ${RUNTIME_IMAGE} AS runtime
RUN apk upgrade --no-cache && apk add --no-cache nginx \
 && rm -rf /etc/nginx/http.d /var/lib/nginx/html
COPY nginx.conf /etc/nginx/nginx.conf
COPY --from=build /app/dist /usr/share/nginx/html
USER nginx
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=3 \
  CMD ["wget", "-q", "--spider", "http://127.0.0.1:8080/healthz"]
CMD ["nginx", "-g", "daemon off;"]
