"""Embedding function used for the ChromaDB schema index."""
import hashlib
import math
import re

from . import config


class HashEmbedding:
    """Tiny deterministic bag-of-words embedder (no downloads).

    Only meant for tests / offline demos; quality is far below MiniLM.
    """

    DIM = 256

    def __init__(self):
        pass

    @staticmethod
    def name() -> str:
        return "querybae_hash"

    def get_config(self) -> dict:
        return {}

    @staticmethod
    def build_from_config(cfg):
        return HashEmbedding()

    def is_legacy(self) -> bool:
        return False

    def default_space(self):
        return "cosine"

    def supported_spaces(self):
        return ["cosine", "l2", "ip"]

    def embed_query(self, input):
        return self(input)

    def __call__(self, input):
        vectors = []
        for text in input:
            v = [0.0] * self.DIM
            for word in re.findall(r"[a-z0-9]+", text.lower()):
                stem = word.rstrip("s")
                h = int(hashlib.md5(stem.encode()).hexdigest(), 16)
                v[h % self.DIM] += 1.0
            norm = math.sqrt(sum(x * x for x in v)) or 1.0
            vectors.append([x / norm for x in v])
        return vectors


def get_embedding_function():
    if config.EMBEDDINGS == "hash":
        return HashEmbedding()
    from chromadb.utils.embedding_functions import DefaultEmbeddingFunction

    return DefaultEmbeddingFunction()
