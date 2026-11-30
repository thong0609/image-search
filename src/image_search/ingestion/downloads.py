"""Bounded parallel image downloads for the import worker.

Only the fetch function runs in threads. Database and progress updates stay with the
caller, which schedules items a window ahead and consumes results in its own order.
"""

import time
from concurrent.futures import ThreadPoolExecutor


class Downloads:
    def __init__(self, fetch, workers):
        self.fetch = fetch
        self.workers = workers
        self.pool = ThreadPoolExecutor(workers, "import-download")
        self.pending = {}

    def scheduled(self, key):
        return key in self.pending

    def schedule(self, key, item):
        self.pending[key] = self.pool.submit(self.run, item)

    def run(self, item):
        """(result, error, seconds): a failed item never stops the others."""
        started = time.monotonic()
        try:
            return self.fetch(item), None, time.monotonic() - started
        except Exception as error:
            return None, error, time.monotonic() - started

    def take(self, key):
        return self.pending.pop(key).result()

    def batches(self, items, size, settled, before, starting):
        """Yield (item, settled value, download outcome) lists, `size` items at a time.

        settled(item) is None when the item must be downloaded. Downloads run a window
        ahead of the batch being consumed; before(offset) runs first for each batch (it
        may raise to pause), and starting(item) runs once before a download is queued.
        Items are keyed by item["id"].
        """
        window = max(size, 2 * self.workers)
        for start in range(0, len(items), size):
            before(start)
            for item in items[start : start + window]:
                key = str(item["id"])
                if not self.scheduled(key) and settled(item) is None:
                    starting(item)
                    self.schedule(key, item)
            batch = []
            for item in items[start : start + size]:
                key = str(item["id"])
                if self.scheduled(key):
                    batch.append((item, None, self.take(key)))
                else:
                    batch.append((item, settled(item), None))
            yield batch

    def close(self):
        """Drop queued downloads and wait for running ones (bounded by their timeout)."""
        self.pool.shutdown(wait=True, cancel_futures=True)
