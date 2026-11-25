"""Sentence embeddings with a Hugging Face model (e5: "query: " / "passage: " prefixes)."""
from functools import lru_cache

from app.core.config import settings


def available() -> bool:
    try:
        import sentence_transformers  # noqa: F401
    except ImportError:
        return False
    return True


@lru_cache(maxsize=1)
def _model():
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(settings.embedding_model)


def embed(texts: list[str], *, is_query: bool) -> list[list[float]]:
    prefix = "query: " if is_query else "passage: "
    vectors = _model().encode([prefix + t for t in texts], normalize_embeddings=True)
    return [list(map(float, v)) for v in vectors]
