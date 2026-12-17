FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    CHROMA_DIR=/data/chroma_db \
    DEMO_DIR=/data/demo

RUN useradd --create-home --uid 10001 app && mkdir -p /data && chown app /data
WORKDIR /srv

COPY requirements.txt .
RUN pip install -r requirements.txt

USER app
# Download the embedding model during the build so the first request is fast
# and the container does not need outbound access to fetch it later.
RUN python -c "from chromadb.utils.embedding_functions import DefaultEmbeddingFunction as D; D()(['warm up'])"

COPY --chown=app . .

EXPOSE 8000
# One worker on purpose: sessions are kept in memory (see README, "Scaling").
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers"]
