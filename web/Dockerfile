FROM node:24-alpine AS build
COPY web/ /web/
# Keep npm's cache across builds without storing a second dependency tree per layer.
RUN --mount=type=secret,id=ca,target=/run/secrets/ca \
    --mount=type=cache,target=/root/.npm \
    if [ -f /run/secrets/ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/ca; fi; \
    cd /web && npm ci && npm run build && chmod -R a+rX dist

FROM nginx:stable-alpine
COPY nginx/static.conf /etc/nginx/conf.d/default.conf
COPY --from=build /web/dist /usr/share/nginx/html
COPY assets /usr/share/nginx/html/assets
RUN chmod -R a+rX /usr/share/nginx/html/assets
