"""Small session-local cache that also shares work among simultaneous callers."""

from collections import OrderedDict
from concurrent.futures import Future
from copy import deepcopy
from threading import Lock
from time import monotonic


class SessionMemo:
    def __init__(self, capacity=128, ttl=600):
        self.lock = Lock()
        self.items: OrderedDict = OrderedDict()
        self.pending: dict = {}
        self.capacity = capacity
        self.ttl = ttl
        self.hits = self.joined = self.misses = 0

    def run(self, key, producer, valid=bool):
        with self.lock:
            item = self.items.pop(key, None)
            if item and item[0] > monotonic():
                self.items[key] = item
                self.hits += 1
                return deepcopy(item[1])
            future = self.pending.get(key)
            owner = future is None
            if owner:
                future = Future()
                self.pending[key] = future
                self.misses += 1
            else:
                self.joined += 1
        if not owner:
            return deepcopy(future.result())
        try:
            value = producer()
            copy = deepcopy(value)
            if valid(value):
                with self.lock:
                    self.items[key] = (monotonic() + self.ttl, copy)
                    if len(self.items) > self.capacity:
                        self.items.popitem(last=False)
            future.set_result(copy)
            return value
        except BaseException as error:
            future.set_exception(error)
            raise
        finally:
            with self.lock:
                self.pending.pop(key, None)

    def stats(self):
        with self.lock:
            return dict(hits=self.hits, joined=self.joined, misses=self.misses)
