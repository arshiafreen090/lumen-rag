# Lumen on Hugging Face Spaces (or any Docker host).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    LUMEN_MODEL_DIR=/app/models \
    LUMEN_DEMO=1 \
    PORT=7860

# Spaces run the container as user 1000.
RUN useradd -m -u 1000 user
WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

# Bake the embedding model into the image so the app starts without downloading it.
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='/app/models')"

COPY --chown=user app ./app
COPY --chown=user static ./static
RUN mkdir -p /app/data && chown -R user /app

USER user
EXPOSE 7860

# Keep data in /data when the Space has persistent storage, otherwise inside the container.
CMD ["sh", "-c", "if [ -w /data ]; then export LUMEN_DATA_DIR=/data/lumen; else export LUMEN_DATA_DIR=/app/data; fi; exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT}"]
