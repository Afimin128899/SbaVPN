FROM node:24-alpine AS build
WORKDIR /web
COPY web/package*.json ./
RUN --mount=type=secret,id=ca,target=/run/secrets/ca if [ -f /run/secrets/ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/ca; fi; npm ci
COPY web/ .
RUN npm run build
FROM nginx:stable-alpine
COPY --from=build /web/dist /usr/share/nginx/html
COPY assets /usr/share/nginx/html/assets
RUN chmod -R a+rX /usr/share/nginx/html
COPY nginx/static.conf /etc/nginx/conf.d/default.conf
