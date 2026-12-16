# C2: Digest-Pin (node:20-alpine, aktuell Node 20.x auf Alpine).
FROM node:20-alpine@sha256:fb4cd12c85ee03686f6af5362a0b0d56d50c58a04632e6c0fb8363f609372293 AS build

WORKDIR /app
COPY package.json package-lock.json* ./
RUN npm ci
COPY . .
# Base-Domain zur Build-Zeit injizieren — Vite legt VITE_*-Variablen in
# import.meta.env ab (siehe src/config.ts). Default example.com; Produktion
# übergibt den Wert via docker-compose build.args (aus $BASE_DOMAIN).
ARG VITE_BASE_DOMAIN=example.com
ENV VITE_BASE_DOMAIN=$VITE_BASE_DOMAIN
RUN npm run build

# C2: Digest-Pin (nginx:alpine, aktuell nginx 1.x auf Alpine).
FROM nginx:alpine@sha256:5616878291a2eed594aee8db4dade5878cf7edcb475e59193904b198d9b830de
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
