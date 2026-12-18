FROM node:24-bookworm-slim
WORKDIR /frontend
COPY package*.json ./
RUN npm ci
COPY index.html tsconfig.json vite.config.ts ./
COPY src src
RUN npm run typecheck && npm run build
CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0"]
