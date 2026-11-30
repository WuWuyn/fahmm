FROM node:24-bookworm-slim AS build
WORKDIR /app/desktop
COPY desktop/package.json desktop/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY desktop/tsconfig.json desktop/tsconfig.node.json desktop/vite.config.ts desktop/vite.web-preview.config.ts desktop/web-preview.html ./
COPY desktop/src ./src
COPY desktop/protocol ./protocol
RUN npm run build:web-preview

FROM nginxinc/nginx-unprivileged:1.29-alpine
COPY docker/web-preview.nginx-main.conf /etc/nginx/nginx.conf
COPY docker/web-experimental.nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/desktop/dist-web-preview/ /usr/share/nginx/html/
EXPOSE 8080
