"""Structured worker events for the task's CloudWatch stream."""

import json
import time
from threading import Lock


def log(message, **fields):
    print(json.dumps(dict(message=message, **fields)), flush=True)


class Transfer:
    """Report byte deltas from HTTP or concurrent S3 download callbacks."""

    def __init__(self, stop, total):
        self.stop = stop
        self.total = total
        self.received = 0
        self.last = time.monotonic()
        self.lock = Lock()
        log("download", received=0, total=total)

    def __call__(self, size):
        self.stop.check()
        with self.lock:
            self.received += size
            now = time.monotonic()
            if now - self.last >= 15 or self.received == self.total:
                log("download", received=self.received, total=self.total)
                self.last = now
