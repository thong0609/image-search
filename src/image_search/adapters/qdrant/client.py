from qdrant_client import QdrantClient

from image_search.config import Settings


def create_qdrant_client(settings: Settings, *, timeout: float = 3) -> QdrantClient:
    return QdrantClient(url=settings.qdrant_url, timeout=timeout, check_compatibility=False)
