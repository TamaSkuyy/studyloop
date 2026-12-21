# syntax=docker/dockerfile:1

FROM node:22-alpine AS builder

ENV NEXT_TELEMETRY_DISABLED=1

RUN npm install -g pnpm@11.28.5

WORKDIR /app

COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile

COPY . .
RUN pnpm build

FROM node:22-alpine AS runtime

ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    HOSTNAME=0.0.0.0 \
    PORT=3000

WORKDIR /app

RUN addgroup -S -g 10001 studyloop && adduser -S -u 10001 -G studyloop studyloop

COPY --from=builder --chown=studyloop:studyloop /app/public ./public
COPY --from=builder --chown=studyloop:studyloop /app/.next/standalone ./
COPY --from=builder --chown=studyloop:studyloop /app/.next/static ./.next/static

USER studyloop
EXPOSE 3000

CMD ["node", "server.js"]
