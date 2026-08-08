# Warm-slot bot image: python:3.12-slim + uv-locked deps, bytecode precompiled
# so the (measured ~20s) import cost is as small as possible — and always paid
# at container start, never on a caller's path.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /uvx /usr/local/bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-install-project --no-dev

COPY bot.py entrypoint.sh ./
RUN chmod +x entrypoint.sh \
    && useradd --create-home --uid 1000 bot \
    && chown -R bot:bot /app
USER bot

# 7860 = pipecat runner (WebRTC signaling), 7861 = control (/ready, /status)
EXPOSE 7860 7861

ENTRYPOINT ["./entrypoint.sh"]
