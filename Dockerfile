FROM node:22-bookworm-slim@sha256:c88745c2d38bc82ba20d2bdfdb18423b1d2b8968dbcfc6dbae140044ed14b31e AS base
RUN apt-get update && apt-get install -y --no-install-recommends python3 git curl ca-certificates ripgrep libatomic1 unzip && rm -rf /var/lib/apt/lists/*
RUN mkdir -p /home/worker /work && chown node:node /home/worker /work
ENV HOME=/home/worker PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /work
FROM base AS cli
ARG CODEX_VERSION=0.180.0
ARG CLAUDE_VERSION=2.1.352
RUN npm install -g --no-fund --no-audit @openai/codex@${CODEX_VERSION} @anthropic-ai/claude-code@${CLAUDE_VERSION} && codex --version && claude --version
FROM cli AS full
RUN curl -fsSL https://antigravity.google/cli/install.sh -o /tmp/agy-install.sh && bash /tmp/agy-install.sh --dir /usr/local/bin && agy --version
USER node
