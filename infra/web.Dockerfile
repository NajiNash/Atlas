FROM node:22-bookworm-slim AS dependencies
WORKDIR /app
COPY package*.json ./
COPY apps/web/package.json ./apps/web/package.json
RUN npm ci
COPY apps/web ./apps/web
ENV NEXT_TELEMETRY_DISABLED=1

FROM dependencies AS build
ARG NEXT_PUBLIC_API_URL
ENV NEXT_PUBLIC_API_URL=${NEXT_PUBLIC_API_URL}
RUN test -n "$NEXT_PUBLIC_API_URL" \
    && npm run build -w apps/web \
    && cd apps/web \
    && server="$(find .next/standalone -name server.js -not -path '*/node_modules/*' -print -quit)" \
    && test -n "$server" \
    && mkdir -p "$(dirname "$server")/.next" \
    && cp -r .next/static "$(dirname "$server")/.next/" \
    && if [ -d public ]; then cp -r public "$(dirname "$server")/"; fi \
    && ln -s "${server#.next/standalone/}" .next/standalone/atlas-server.js

FROM node:22-bookworm-slim AS production
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 HOSTNAME=0.0.0.0
COPY --from=build --chown=node:node /app/apps/web/.next/standalone/ ./
USER node
EXPOSE 3000
CMD ["node", "atlas-server.js"]

FROM dependencies AS development
EXPOSE 3000
CMD ["npm", "run", "dev", "-w", "apps/web"]
