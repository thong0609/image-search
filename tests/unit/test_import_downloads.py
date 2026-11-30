import threading
import time

import pytest

from image_search.ingestion.downloads import Downloads


def test_downloads_run_in_parallel_within_the_limit_and_keep_item_results():
    lock, active, peak = threading.Lock(), 0, 0

    def fetch(item):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.03 if item else 0.06)  # the first item finishes last
        with lock:
            active -= 1
        if item == 3:
            raise ValueError("bad image")
        return item * 10

    downloads = Downloads(fetch, workers=4)
    try:
        for item in range(12):
            downloads.schedule(str(item), item)
        assert downloads.scheduled("0") and not downloads.scheduled("99")
        results = [downloads.take(str(item)) for item in range(12)]
    finally:
        downloads.close()
    assert 1 < peak <= 4
    assert [r[0] for r in results if r[1] is None] == [i * 10 for i in range(12) if i != 3]
    assert isinstance(results[3][1], ValueError) and results[3][0] is None
    assert all(seconds > 0 for _, _, seconds in results)
    assert not downloads.scheduled("0")  # consumed once


def test_close_drops_queued_downloads():
    started = []

    def fetch(item):
        started.append(item)
        time.sleep(0.05)

    downloads = Downloads(fetch, workers=1)
    for item in range(20):
        downloads.schedule(str(item), item)
    downloads.close()
    assert len(started) < 20


def test_batches_download_ahead_keep_order_and_skip_settled_items():
    items = [{"id": i} for i in range(10)]
    settled = {2: "staged", 7: {"record_id": "prior"}}
    fetched, started, offsets = [], [], []

    def fetch(item):
        fetched.append(item["id"])
        return item["id"] * 10

    downloads = Downloads(fetch, workers=3)
    try:
        batches = downloads.batches(
            items,
            2,
            lambda item: settled.get(item["id"]),
            offsets.append,
            lambda item: started.append(item["id"]),
        )
        first = next(batches)
        # window = 2 * workers = 6 items are queued before the first batch is returned.
        assert started == [0, 1, 3, 4, 5]
        rest = [row for batch in batches for row in batch]
    finally:
        downloads.close()
    rows = first + rest
    assert [item["id"] for item, _, _ in rows] == list(range(10))
    assert {item["id"]: done for item, done, outcome in rows if outcome is None} == settled
    assert [o[0] for _, _, o in rows if o] == [i * 10 for i in range(10) if i not in settled]
    assert started == sorted(set(fetched)) and len(fetched) == len(set(fetched)) == 8
    assert offsets == [0, 2, 4, 6, 8]


def test_a_pause_before_a_batch_stops_new_downloads():
    started = []

    def before(offset):
        if offset:
            raise RuntimeError("paused")

    downloads = Downloads(lambda item: item, workers=1)
    try:
        batches = downloads.batches(
            [{"id": i} for i in range(20)], 4, lambda _: None, before, started.append
        )
        next(batches)
        with pytest.raises(RuntimeError, match="paused"):
            next(batches)
    finally:
        downloads.close()
    assert len(started) == 4
