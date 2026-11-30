FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv

# M6C share cards (D129, Q110): FriBiDi lets Pillow's bundled Raqm shape Indian scripts
# (conjuncts, vowel signs) when drawing names with the Noto fonts.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libfribidi0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PYTHONPATH=/app \
    PATH="/opt/venv/bin:$PATH"

COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev

COPY . .

EXPOSE 8000
# --proxy-headers/--forwarded-allow-ips with the same list the app trusts (GD_TRUSTED_PROXIES,
# SEC6C-M2): behind the production proxy, set it to that proxy's address.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips \"${GD_TRUSTED_PROXIES:-127.0.0.1,::1,172.16.0.0/12}\""]
