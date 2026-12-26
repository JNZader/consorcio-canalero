# ==============================================
# Consorcio Web Frontend Dockerfile
# Multi-stage Build with Nginx
# ==============================================

# ----------------------------------------------
# Stage 1: Dependencies - Install npm packages
# ----------------------------------------------
FROM node:26-alpine@sha256:8996bb5821d62a8fd9bb27c1cb07462f3fdce6e47d640c6a881ead0b064ce216 AS deps

WORKDIR /app

# Install dependencies for native modules
RUN apk add --no-cache libc6-compat

# Copy package files and patches for postinstall.
# apply-patches.mjs replaces patch-package and runs from the postinstall
# script, so it has to be in the image before npm ci.
COPY package.json package-lock.json ./
COPY scripts/apply-patches.mjs ./scripts/apply-patches.mjs
COPY patches ./patches

# Install dependencies with clean install (runs postinstall which applies patches).
# CI-02: peer deps resolve on their own; react-is is a direct dependency.
RUN npm ci --prefer-offline --no-audit

# ----------------------------------------------
# Stage 2: Development - For local development
# ----------------------------------------------
FROM node:26-alpine@sha256:8996bb5821d62a8fd9bb27c1cb07462f3fdce6e47d640c6a881ead0b064ce216 AS development

WORKDIR /app

# Copy dependencies from deps stage
COPY --from=deps /app/node_modules ./node_modules

# Copy source files
COPY package.json package-lock.json ./
COPY vite.config.ts pwaPrecachePolicy.ts vite.modulePreload.ts tsconfig.json biome.json index.html ./
COPY public ./public
COPY src ./src

# Environment variables
ENV NODE_ENV=development \
    HOST=0.0.0.0 \
    PORT=5173

# Expose port
EXPOSE 5173

# Development command
CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0"]

# ----------------------------------------------
# Stage 3: Builder - Build the application
# ----------------------------------------------
FROM node:26-alpine@sha256:8996bb5821d62a8fd9bb27c1cb07462f3fdce6e47d640c6a881ead0b064ce216 AS builder

WORKDIR /app

# Copy dependencies
COPY --from=deps /app/node_modules ./node_modules

# Copy all source files
COPY package.json package-lock.json ./
COPY vite.config.ts pwaPrecachePolicy.ts vite.modulePreload.ts tsconfig.json biome.json index.html ./
COPY scripts/gen-version.mjs ./scripts/gen-version.mjs
COPY public ./public
COPY src ./src

# Build arguments for public build-time values (never secrets)
ARG VITE_API_URL
ARG VITE_MARTIN_URL
ARG BUILD_COMMIT_SHA

# Set environment variables for build
ENV NODE_ENV=production \
    VITE_API_URL=$VITE_API_URL \
    VITE_MARTIN_URL=$VITE_MARTIN_URL \
    CF_PAGES_COMMIT_SHA=$BUILD_COMMIT_SHA

# Build the application
RUN npm run build

# Remove dev dependencies after build
RUN npm prune --production

# ----------------------------------------------
# Stage 4: Runtime - Nginx production server
# ----------------------------------------------
FROM nginx:1.30.8-alpine3.24@sha256:8eb04fe3b385090e9aa02961f77398ad09b6bf33ab07f6669a5bb7acce22c0d3 AS runtime

# Labels
LABEL org.opencontainers.image.title="Consorcio Web Frontend" \
      org.opencontainers.image.description="React + Vite frontend for Consorcio Canalero" \
      org.opencontainers.image.vendor="Consorcio Canalero"

# nginx:1.30.8-alpine3.24 (amd64 digest pinned). The nginx binary comes from
# nginx.org's Alpine repo, not from Alpine's own nginx package. 1.30.6 closed
# CVE-2026-15176/93479/97205 (1.30.5-r1 → 1.30.6-r0); 1.30.7, published
# 2026-11-19, closes the resolver use-after-free CVE-2026-123634 plus
# CVE-2026-113425 and CVE-2026-118899 (HIGH, flagged by the 2026-11-19 image
# gate on informe-area-pr3). `apk upgrade nginx` against Alpine v3.24 did not
# move older versions: that index lagged behind nginx.org. The pin is the fix.
# CVE-2026-6732 (libxml2) stays closed on this line, same as the 1.30.5 pin.
# These HIGH rows still need a surgical apk upgrade:
#   CVE-2026-93990 — libexpat 2.8.4-r0 → 2.8.5-r0
#   CVE-2026-77214 — libexpat 2.8.5-r0 → 2.9.0-r0
#   CVE-2026-103111 — pcre2 10.48-r0 → 10.49-r0
#   CVE-2026-4775 — tiff 4.7.1-r0 → 4.7.2-r0
#   CVE-2026-88806 — libx11 1.8.13-r0 → 1.8.14-r0
#   CVE-2026-111497 — brotli-libs 1.2.0-r1 → 1.2.1-r0
#   CVE-2026-87636 — libxslt 1.1.43-r3 → 1.1.43-r4 (chromium XML type confusion)
#   CVE-2026-9947 — libxslt 1.1.43-r3 → 1.1.43-r4 (chromium XML use-after-free)
#   CVE-2026-86144 — libxml2 2.13.9-r2 → 2.13.9-r3
#   CVE-2026-124747 / CVE-2026-140044 / CVE-2026-38754 — busybox,
#   busybox-binsh and ssl_client 1.37.0-r31 → 1.37.0-r35
# libcrypto3/libssl3/libuuid stay in the upgrade so a later digest that lags
# those packages does not reopen the gate. Do not add Alpine's nginx package
# here: it would replace the nginx.org build. REMOVE a package from this line
# only after a Trivy scan of the pinned digest shows it clean.
#
# The image gate caches this final runtime layer (`mode=min`). An unchanged
# `apk upgrade` then keeps the previous libexpat after Alpine publishes a
# fix. APK_REFRESH is the commit SHA, so the layer re-runs on every gate.
ARG APK_REFRESH=local
RUN echo "apk refresh ${APK_REFRESH}" \
    && apk upgrade --no-cache libcrypto3 libssl3 libexpat libuuid pcre2 tiff libx11 brotli-libs libxslt libxml2 busybox busybox-binsh ssl_client

# BusyBox wget handles health checks; remove curl inherited from the base image.
RUN apk --no-network del curl

# Remove default nginx config
RUN rm -rf /etc/nginx/conf.d/default.conf /usr/share/nginx/html/*

# Shared security headers included in server and in every location that defines add_header
COPY <<'EOF' /etc/nginx/security-headers.conf
add_header X-Frame-Options "DENY" always;
add_header X-Content-Type-Options "nosniff" always;
add_header Referrer-Policy "strict-origin-when-cross-origin" always;
add_header Permissions-Policy "camera=(), microphone=(), geolocation=(self), interest-cohort=()" always;
EOF

# Copy custom nginx configuration
COPY <<'EOF' /etc/nginx/nginx.conf
worker_processes auto;
error_log /dev/stderr warn;
pid /tmp/nginx.pid;

events {
    worker_connections 1024;
    use epoll;
    multi_accept on;
}

http {
    include /etc/nginx/mime.types;
    default_type application/octet-stream;

    # Keep every writable nginx runtime path under /tmp for the non-root master.
    client_body_temp_path /tmp/nginx/client_temp;
    proxy_temp_path /tmp/nginx/proxy_temp;
    fastcgi_temp_path /tmp/nginx/fastcgi_temp;
    uwsgi_temp_path /tmp/nginx/uwsgi_temp;
    scgi_temp_path /tmp/nginx/scgi_temp;

    # Logging format
    log_format main '$remote_addr - $remote_user [$time_local] "$request" '
                    '$status $body_bytes_sent "$http_referer" '
                    '"$http_user_agent" "$http_x_forwarded_for" '
                    'rt=$request_time';

    access_log /dev/stdout main;

    # Performance optimizations
    sendfile on;
    tcp_nopush on;
    tcp_nodelay on;
    keepalive_timeout 65;
    types_hash_max_size 2048;

    # Gzip compression
    gzip on;
    gzip_vary on;
    gzip_proxied any;
    gzip_comp_level 6;
    gzip_min_length 256;
    gzip_types
        application/atom+xml
        application/javascript
        application/json
        application/ld+json
        application/manifest+json
        application/rss+xml
        application/vnd.geo+json
        application/vnd.ms-fontobject
        application/wasm
        application/x-font-ttf
        application/x-web-app-manifest+json
        application/xhtml+xml
        application/xml
        font/opentype
        image/bmp
        image/svg+xml
        image/x-icon
        text/cache-manifest
        text/css
        text/plain
        text/vcard
        text/vnd.rim.location.xloc
        text/vtt
        text/x-component
        text/x-cross-domain-policy
        text/xml;

    # Rate limiting
    limit_req_zone $binary_remote_addr zone=general:10m rate=10r/s;
    limit_conn_zone $binary_remote_addr zone=addr:10m;

    server {
        listen 8080;
        listen [::]:8080;
        server_name _;
        root /usr/share/nginx/html;
        index index.html;

        # Security
        server_tokens off;
        include /etc/nginx/security-headers.conf;

        # Rate limiting
        limit_req zone=general burst=20 nodelay;
        limit_conn addr 100;

        # Block Cloudflare Pages control files if ever present
        location ~ ^/_(worker\.js|headers|redirects)$ {
            include /etc/nginx/security-headers.conf;
            return 404;
        }

        # Service worker scripts and freshness probe must never be cached immutably
        location = /sw.js {
            expires -1;
            add_header Cache-Control "no-cache, no-store, must-revalidate" always;
            include /etc/nginx/security-headers.conf;
        }

        location = /registerSW.js {
            expires -1;
            add_header Cache-Control "no-cache, no-store, must-revalidate" always;
            include /etc/nginx/security-headers.conf;
        }

        location ~ ^/workbox-.*\.js$ {
            expires -1;
            add_header Cache-Control "no-cache, no-store, must-revalidate" always;
            include /etc/nginx/security-headers.conf;
        }

        location = /version.json {
            expires -1;
            add_header Cache-Control "no-cache, no-store, must-revalidate" always;
            include /etc/nginx/security-headers.conf;
        }

        location = /manifest.webmanifest {
            expires -1;
            add_header Cache-Control "no-cache, must-revalidate" always;
            include /etc/nginx/security-headers.conf;
        }

        # Health check endpoint
        location /health {
            access_log off;
            add_header Content-Type text/plain;
            include /etc/nginx/security-headers.conf;
            return 200 'OK';
        }

        # Static assets with aggressive caching (sw.js / registerSW.js / workbox-* handled above)
        location ~* \.(js|css|png|jpg|jpeg|gif|ico|svg|woff|woff2|ttf|eot|webp|avif)$ {
            expires 1y;
            add_header Cache-Control "public, immutable";
            include /etc/nginx/security-headers.conf;
            access_log off;
        }

        # HTML files - no cache for SPA routing
        location ~* \.html$ {
            expires -1;
            add_header Cache-Control "no-store, no-cache, must-revalidate, proxy-revalidate";
            include /etc/nginx/security-headers.conf;
        }

        # SPA fallback - serve index.html for all routes
        location / {
            try_files $uri $uri/ /index.html =404;
        }

        # Deny access to hidden files
        location ~ /\. {
            deny all;
            access_log off;
            log_not_found off;
        }

        # Missing files (a stale hashed chunk, an unknown static path).
        # SPA routes never reach this: `try_files` above serves index.html.
        # There is no root /404.html — that file disables Cloudflare Pages'
        # SPA fallback. Keep the body plain text so a chunk URL is not HTML.
        error_page 404 @plain_not_found;
        error_page 500 502 503 504 /50x.html;
        location @plain_not_found {
            internal;
            default_type text/plain;
            return 404 'Not found\n';
        }
        location = /50x.html {
            root /usr/share/nginx/html;
        }
    }
}
EOF

# Copy built files from builder stage
COPY --from=builder /app/dist /usr/share/nginx/html

# Strip Cloudflare Pages control files and set correct permissions
RUN rm -f /usr/share/nginx/html/_worker.js /usr/share/nginx/html/_headers /usr/share/nginx/html/_redirects \
    && chown -R nginx:nginx /usr/share/nginx/html \
    && chmod -R 755 /usr/share/nginx/html

# Create and own every nginx runtime temp directory before dropping privileges.
RUN mkdir -p \
        /tmp/nginx/client_temp \
        /tmp/nginx/proxy_temp \
        /tmp/nginx/fastcgi_temp \
        /tmp/nginx/uwsgi_temp \
        /tmp/nginx/scgi_temp \
    && chown -R nginx:nginx /tmp/nginx

# Expose the unprivileged HTTP port
EXPOSE 8080

# Health check uses the BusyBox wget already provided by Alpine.
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD wget -q -T 5 --spider http://127.0.0.1:8080/health || exit 1

# Run as non-root (nginx user)
USER nginx

# Start nginx
CMD ["nginx", "-g", "daemon off;"]
