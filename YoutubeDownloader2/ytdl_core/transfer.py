"""Per-batch transfer admission, feedback and bounded retries by origin."""

from __future__ import annotations

import re
import threading
import time
from collections import Counter, deque
from dataclasses import replace
from urllib.parse import urlsplit

from .ratelimit import CircuitBreaker, full_jitter_backoff

CAUSES = {
    "connection_reset": "Corte de conexión",
    "timeout": "Tiempo agotado",
    "server_error": "Error del servidor",
    "http_403": "HTTP 403",
    "http_429": "HTTP 429",
}
TRANSIENT = frozenset(CAUSES)


def classify(error):
    text = str(error).lower()
    code = re.search(r"\b(?:http(?: error)?[ :]+|status[ =:]+)([45]\d\d)\b", text)
    if code:
        if code[1] in ("403", "429"):
            return "http_" + code[1]
        if code[1] == "408":
            return "timeout"
        if code[1].startswith("5"):
            return "server_error"
        return "other"
    if any(s in text for s in ("too many requests", "rate-limit", "rate limit exceeded")):
        return "http_429"
    if any(s in text for s in ("timed out", "timeout")):
        return "timeout"
    if re.search(r"\d+ bytes read, \d+ more expected", text):
        return "connection_reset"
    if any(
        s in text
        for s in (
            "connectionreseterror",
            "10054",
            "connection reset",
            "connection broken",
            "incompleteread",
            "remote end closed",
        )
    ):
        return "connection_reset"
    return "other"


def origin(url):
    host = (urlsplit(url).hostname or "").lower()
    for domain, name in (
        ("youtube.com", "YouTube"),
        ("youtu.be", "YouTube"),
        ("soundcloud.com", "SoundCloud"),
    ):
        if host == domain or host.endswith("." + domain):
            return name
    return host or "Otra"


class Source:
    def __init__(self, maximum, clock):
        self.limit = maximum
        self.manual_waiters = 0
        self.active = self.failures = self.streak = self.generation = 0
        self.window: deque[bool] = deque(maxlen=5)
        self.breaker = CircuitBreaker(15, max_cooldown_seconds=120, clock=clock)
        self.counts: Counter[str] = Counter()
        self.until = 0.0


class TransferControl:
    """One controller per batch. Never hold its lock during I/O or backoff."""

    def __init__(self, maximum, config, events, *, clock=time.monotonic, observe=None):
        self.maximum = max(1, maximum)
        self.events = events
        self.config = config
        # One visible attempt per call. Avoid nested retries in yt-dlp.
        self.single = replace(
            config, RETRY_ATTEMPTS=1, YTDLP_DOWNLOAD_RETRIES=0, RESUME_DOWNLOADS=True
        )
        self.clock = clock
        self.observe = observe
        self.lock = threading.Condition()
        self.sources: dict[str, Source] = {}
        self.stats: Counter[str] = Counter()

    def _emit(self, name, src, action, **extra):
        update = dict(
            source=name,
            action=action,
            limit=src.limit,
            maximum=self.maximum,
            active=src.active,
            until=src.until,
            counts=dict(src.counts),
            **extra,
        )
        callback = getattr(self.events, "on_network", None)
        if callback:
            callback(update)
        if self.observe:
            self.observe(update)

    def _enter(self, name, stop, artist, song, manual=False):
        waiting = False
        with self.lock:
            if name not in self.sources:
                self.sources[name] = Source(self.maximum, self.clock)
            src = self.sources[name]
            while not stop.is_set():
                # A manual selection runs outside the automatic worker pool.
                # Give it the next free slot without increasing the batch limit.
                if (
                    (manual or not src.manual_waiters)
                    and src.active < src.limit
                    and sum(s.active for s in self.sources.values()) < self.maximum
                    and src.breaker.allow()
                ):
                    if waiting and manual:
                        src.manual_waiters -= 1
                    src.active += 1
                    probe = src.breaker.state == CircuitBreaker.HALF_OPEN
                    self._emit(name, src, "probe" if probe else "start")
                    if waiting:
                        self.events.on_download_resume(artist, song)
                    return src.generation, probe
                if not waiting:
                    notify = getattr(self.events, "on_network_wait", None)
                    if notify:
                        notify(artist, song, name)
                    if manual:
                        src.manual_waiters += 1
                    waiting = True
                self.lock.wait(0.25)
            if waiting and manual:
                src.manual_waiters -= 1
                self.lock.notify_all()
        return None

    def _leave(self, name, ticket, cause, **extra):
        generation, probe = ticket
        with self.lock:
            src = self.sources[name]
            src.active -= 1
            src.counts[cause] += 1
            action = "finish"
            # Late completions from before a pause cannot close a newer circuit.
            if generation == src.generation:
                bad = cause in TRANSIENT
                if probe and not bad:
                    src.breaker.record_success()
                    src.until = 0.0
                    action = "reopen"
                src.failures = src.failures + 1 if bad else 0
                src.streak = src.streak + 1 if cause == "ok" else 0
                src.window.append(bad)
                pause = (probe and bad) or cause == "http_429" or src.failures >= 3
                if pause:
                    src.breaker.trip()
                    src.generation += 1
                    src.until = self.clock() + src.breaker.cooldown_remaining()
                    src.failures = src.streak = 0
                    action = "pause"
                if self.config.ADAPT_WORKERS:
                    if pause or (bad and sum(src.window) >= 2):
                        old = src.limit
                        src.limit = max(1, old // 2)
                        src.window.clear()
                        if not pause and old != src.limit:
                            action = "reduce"
                    elif src.streak >= 4 and src.limit < self.maximum:
                        src.limit += 1
                        src.streak = 0
                        src.window.clear()
                        action = "increase"
            self.lock.notify_all()
            self.stats["network_attempts"] += 1
            self.stats["network_" + cause] += 1
            if action in ("reduce", "increase", "pause", "reopen"):
                self.stats["network_" + action] += 1
            if extra.get("deferred"):
                self.stats["network_deferred"] += 1
                if cause == "ok":
                    self.stats["network_recovered_late"] += 1
            elif cause == "ok" and extra.get("attempt", 1) > 1:
                self.stats["network_recovered_early"] += 1
            self._emit(name, src, action, cause=cause, **extra)

    def can_defer(self, error):
        return self.config.RETRY_ATTEMPTS > 1 and classify(error) in TRANSIENT

    def run(
        self,
        transfer,
        url,
        folder,
        fmt,
        quality,
        artist,
        song,
        stop,
        state=None,
        state_lock=None,
        cookies_browser=None,
        cookies_file=None,
        proxy=None,
        timings=None,
        *,
        deferred=False,
        manual=False,
    ):
        """The last attempt is reserved for a second pass through the batch."""
        name = origin(url)
        budget = self.config.RETRY_ATTEMPTS
        attempts = 1 if deferred else max(1, budget - 1)
        for i in range(attempts):
            start = self.clock()
            ticket = self._enter(name, stop, artist, song, manual)
            if ticket is None:
                return None, "Interrupted"
            if timings is not None:
                timings["network_wait"] = round(
                    timings.get("network_wait", 0) + (self.clock() - start) * 1000, 2
                )
            cause = "other"
            began = self.clock()
            try:
                path, error = transfer(
                    url,
                    folder,
                    fmt,
                    quality,
                    artist,
                    song,
                    self.events,
                    self.single,
                    stop,
                    state,
                    state_lock,
                    cookies_browser,
                    cookies_file,
                    proxy,
                    timings,
                )
                cause = "ok" if path else classify(error)
            finally:
                self._leave(
                    name,
                    ticket,
                    cause,
                    artist=artist,
                    song=song,
                    deferred=deferred,
                    attempt=i + 1,
                    seconds=round(self.clock() - began, 3),
                )
            if path or stop.is_set() or cause not in TRANSIENT:
                return path, error
            # A fresh extraction later is preferable to repeatedly asking for
            # the same forbidden file. A 429 also pauses new requests at source.
            if cause in ("http_403", "http_429") or i + 1 == attempts:
                return None, error
            delay = full_jitter_backoff(
                i + 1, base=self.config.RETRY_BACKOFF_BASE, cap=self.config.RETRY_BACKOFF_CAP
            )
            self.events.on_download_retry(artist, song, i + 1, budget, error, delay)
            before = self.clock()
            if stop.wait(delay):
                return None, "Interrupted"
            if timings is not None:
                timings["backoff"] = round(
                    timings.get("backoff", 0) + (self.clock() - before) * 1000, 2
                )
            self.events.on_download_resume(artist, song)
        raise AssertionError("empty retry budget")
