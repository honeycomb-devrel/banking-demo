# The browser load generator: Node, Playwright and only the three headless browsers it uses (Chromium's headless shell, Firefox,
# WebKit) with their system libraries. About half the size of Microsoft's Playwright image, which also has full Chromium and more.
FROM node:22-bookworm-slim
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund \
 && npx playwright install --with-deps --only-shell chromium firefox webkit \
 && rm -rf /var/lib/apt/lists/* /root/.npm /tmp/*
COPY loadgen.mjs ./
USER node
CMD ["node", "loadgen.mjs"]
