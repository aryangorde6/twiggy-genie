FROM ghcr.io/astral-sh/uv:0.12.5 AS uv
FROM python:3.12-slim
COPY --from=uv /uv /usr/local/bin/uv
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    PATH="/srv/.venv/bin:$PATH" DATABASE_URL=sqlite:////var/lib/twiggy/twiggy.db PORT=8080
WORKDIR /srv
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-cache --no-python-downloads \
    && useradd --system --create-home --home-dir /var/lib/twiggy twiggy
COPY app ./app
COPY data/restaurants.json data/dishes.json ./data/
USER twiggy
EXPOSE 8080
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port \"$PORT\" --no-proxy-headers"]
