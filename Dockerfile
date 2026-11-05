FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install .
COPY requirements-gateway.txt ./
RUN pip install -r requirements-gateway.txt
COPY gateway ./gateway
COPY scripts ./scripts
RUN useradd --create-home --uid 10001 app && chown -R app /app
USER app
ENV APP_ENV=production
EXPOSE 8000
# Render/Railway inject $PORT. Bind 0.0.0.0. Starts with ZERO configuration (setup-required mode) and never needs optional services.
# --no-proxy-headers: client IPs come from our trusted-hop X-Forwarded-For parsing (TRUSTED_PROXY_HOPS), not from uvicorn.
CMD ["sh", "-c", "exec uvicorn gateway.main:app_factory --factory --host 0.0.0.0 --port ${PORT:-8000} --no-proxy-headers"]
