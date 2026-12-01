"""Warm the runtime at startup and whenever a published snapshot changes."""

import logging
from threading import Event, Thread


class SearchPreparation:
    def __init__(self, search, enabled=True, poll_seconds=1):
        self.search = search
        self.done = Event()
        self.stop = Event()
        self.wake = Event()
        self.failed = False
        self.thread = None
        self.poll_seconds = poll_seconds
        if enabled:
            search.background_preparation = True
            search.refresh_requested = self.request_refresh
            self.thread = Thread(target=self._run, name="search-preparation")
            self.thread.start()
        else:
            self.done.set()

    def request_refresh(self):
        self.done.clear()
        self.wake.set()

    def _prepare(self):
        self.done.clear()
        self.failed = False
        try:
            self.search.prepare()
            warm = getattr(self.search, "warm_requests", None)
            if callable(warm):
                warm()
        except Exception as error:
            self.failed = True
            logging.getLogger(__name__).error("Search preparation failed: %s", type(error).__name__)
        finally:
            self.done.set()

    def _run(self):
        self._prepare()
        while not self.stop.is_set():
            self.wake.wait(max(5, self.poll_seconds) if self.failed else self.poll_seconds)
            self.wake.clear()
            if self.stop.is_set():
                break
            try:
                changed = self.search.snapshot_changed()
                if changed or self.failed or not self.done.is_set():
                    self._prepare()
            except Exception as error:
                self.failed = True
                self.done.set()
                logging.getLogger(__name__).error("Snapshot check failed: %s", type(error).__name__)

    @property
    def status(self):
        if not self.done.is_set():
            return "preparing"
        if self.failed:
            return "failed"
        if self.thread is not None and not self.stop.is_set():
            try:
                if self.search.snapshot_changed():
                    self.request_refresh()
                    return "preparing"
            except Exception:
                return "failed"
        return "ready"

    def close(self):
        self.stop.set()
        self.wake.set()
        if self.thread is not None:
            self.thread.join()
