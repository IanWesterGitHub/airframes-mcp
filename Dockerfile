FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install . && useradd --uid 10001 --no-create-home appuser

USER appuser
EXPOSE 8000
# stdio by default (for `docker run -i`); set MCP_TRANSPORT=http for a long-running service
ENTRYPOINT ["airframes-mcp"]

LABEL org.opencontainers.image.source="https://github.com/IanWesterGitHub/airframes-mcp" \
      org.opencontainers.image.description="Unofficial MCP server for the Airframes.io API" \
      org.opencontainers.image.licenses="MIT"
