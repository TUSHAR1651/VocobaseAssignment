FROM python:3.12-slim
RUN pip install --no-cache-dir "fastapi>=0.115" "uvicorn>=0.30" "aiohttp>=3.10" \
    && useradd --create-home --uid 1000 dispatcher
WORKDIR /app
COPY main.py .
USER dispatcher
EXPOSE 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
