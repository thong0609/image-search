"""Image preparation must preserve the original bytes even for JPEG uploads."""

import hashlib
import io
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from PIL import Image

from image_search.ingestion.worker import ImportWorker


def test_thumbnail_never_overwrites_original_jpeg(tmp_path, monkeypatch):
    data = io.BytesIO()
    Image.new("RGB", (1600, 1200), "red").save(data, "JPEG")
    original = data.getvalue()
    monkeypatch.setattr("image_search.ingestion.worker.fetch_bytes", lambda *args: original)
    worker = ImportWorker(None, None, SimpleNamespace(storage_root=tmp_path))
    item = {
        "id": uuid4(),
        "payload": {
            "source_key": "source",
            "record": {
                "entity_id": "A",
                "image_url": "https://example.com/a.jpg",
            },
        },
    }
    root = {"id": uuid4(), "payload": {"collection_id": str(uuid4())}}
    result = worker.prepare(item, root)
    path = Path(result["image"]["local_path"])
    assert path.read_bytes() == original
    assert hashlib.sha256(path.read_bytes()).hexdigest() == result["record"]["image_id"]
    with Image.open(path) as image:
        assert image.size == (1600, 1200)
    with Image.open(path.parent / "thumbnails" / path.name) as thumb:
        assert thumb.size == (640, 480)
    assert worker.prepare(item, root) == result
