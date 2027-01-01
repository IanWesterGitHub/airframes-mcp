# Stage 1: install Airframes' open-source ACARS decoder (pure JavaScript, MIT).
FROM node:22-slim AS decoder
WORKDIR /decoder
COPY decoder/package.json decoder/package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund
COPY decoder/decode.mjs ./

# Stage 2: the server. Node (from Debian) runs the decoder for decode_message.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    AIRFRAMES_DECODER=/app/decoder/decode.mjs
WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*
COPY --from=decoder /decoder /app/decoder
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install . && useradd --uid 10001 --no-create-home appuser

USER appuser
EXPOSE 8000
# stdio by default (for `docker run -i`); set MCP_TRANSPORT=http for a long-running service
ENTRYPOINT ["airframes-mcp"]

LABEL org.opencontainers.image.source="https://github.com/IanWesterGitHub/airframes-mcp" \
      org.opencontainers.image.description="Unofficial MCP server for the Airframes.io API" \
      org.opencontainers.image.licenses="MIT" \
      io.modelcontextprotocol.server.name="io.github.IanWesterGitHub/airframes-mcp"
