"""Report text embedding completion per batch, without loading a model."""

from types import SimpleNamespace

import torch

from image_search.embedding.siglip2 import Siglip2Embedding


def test_text_embedding_reports_completed_items_per_batch():
    class Processor:
        def __call__(self, text, **kwargs):
            if not kwargs.get("truncation"):
                return {"input_ids": [[1, 2] for _ in text]}
            return {"input_ids": torch.ones((len(text), 4))}

    encoder = Siglip2Embedding.__new__(Siglip2Embedding)
    encoder.settings = SimpleNamespace(batch_size=2)
    encoder.max_length = 4
    encoder.dimensions = 2
    encoder.processor = Processor()
    encoder.model = SimpleNamespace(
        get_text_features=lambda input_ids: torch.ones((len(input_ids), 2))
    )
    updates = []
    encoder.embedding_progress = updates.append
    vectors, _ = encoder.encode_texts(["a", "b", "c", "d", "e"])
    assert vectors.shape == (5, 2)
    assert [r["completed"] for r in updates] == [0, 2, 4, 5]
    assert all(r["total"] == 5 for r in updates)
    assert updates[-1]["state"] == "completed"
