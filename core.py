# -*- coding: utf-8 -*-
"""Stahování termínů s řízenou zátěží na doménu, správa HTTP klientů a mezipaměti."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
import datetime as dt
import random
import re
import threading
import time
from urllib.parse import urlparse
import requests

import config
from config import MANUAL_COOLDOWN_SEC, MAX_FAILS_IN_ROW, MAX_WORKERS, NIGHT_PAUSE, PER_HOST, REFRESH_MIN, RETRIES
from scrapers import SCRAPERS

STATE = {"results": {}, "updated": None, "errors": [], "done": 0, "total": 0, "loading": False}
_lock = threading.Lock()
_collect_lock = threading.Lock()
_last_collect_ts = 0.0

_host_locks = {}
_host_locks_guard = threading.Lock()

OVERLOAD_HTTP_CODES = {429, 502, 503, 504}


@contextmanager
def host_slot(url_or_host, n=PER_HOST, cooldown=1.0):
    host = urlparse(url_or_host).hostname or url_or_host
    with _host_locks_guard:
        sem = _host_locks.setdefault(host, threading.BoundedSemaphore(n))
    sem.acquire()
    try:
        yield
    finally:
        if cooldown > 0:
            time.sleep(cooldown)
        sem.release()


_CLIENT_POOL = {}
_pool_lock = threading.Lock()


def get_client(key, factory):
    with _pool_lock:
        c = _CLIENT_POOL.get(key)
        if c is None:
            c = _CLIENT_POOL[key] = factory()
        return c


def reset_client(key, factory):
    with _pool_lock:
        c = _CLIENT_POOL[key] = factory()
        return c


CONN_ERRORS = (requests.ConnectionError, requests.exceptions.ChunkedEncodingError)


def short_err(e):
    s = str(e)
    m = re.search(r"(\w+Error)\((\d+),\s*'([^']+)'", s)
    if m:
        hint = " – spojení blokuje síť (VPN/firewall?)" if m.group(2) == "10054" else ""
        return f"{m.group(1)} {m.group(2)}: {m.group(3)}{hint}"
    return (e.__class__.__name__ + ": " + s)[:200]


def _is_server_overloaded(exc):
    if isinstance(exc, requests.Timeout):
        return True
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        return exc.response.status_code in OVERLOAD_HTTP_CODES
    return False


def fetch_days(client_key, make_client, fetch, items, label, delay=0.0, fmt_item=None):
    """Stáhne dny znovupoužitým klientem; při timeoutu či HTTP 429/503 okamžitě přeskočí zbytek."""
    client = get_client(client_key, make_client)
    out, errs = [], []
    fails_in_row = 0
    for i, item in enumerate(items):
        tag = fmt_item(item) if fmt_item else f"{item:%d.%m.}"
        ok = False
        abort_venue = False
        for attempt in range(1, RETRIES + 1):
            try:
                out.append(fetch(client, item))
                ok = True
                break
            except Exception as e:
                if _is_server_overloaded(e):
                    rem = len(items) - i - 1
                    extra = f" – zbylých {rem} dní v tomto kole přeskočeno" if rem else ""
                    errs.append(f"{label} {tag}: {short_err(e)}{extra}")
                    abort_venue = True
                    break
                if isinstance(e, CONN_ERRORS):
                    if attempt == RETRIES:
                        errs.append(f"{label} {tag}: {short_err(e)} (po {RETRIES} pokusech)")
                    else:
                        time.sleep(2.0 * attempt)
                        client = reset_client(client_key, make_client)
                else:
                    errs.append(f"{label} {tag}: {short_err(e)}")
                    client = reset_client(client_key, make_client)
                    break
        if abort_venue:
            break
        fails_in_row = 0 if ok else fails_in_row + 1
        if fails_in_row >= MAX_FAILS_IN_ROW and i + 1 < len(items):
            errs.append(
                f"{label}: {MAX_FAILS_IN_ROW} položky za sebou selhaly – zbylých "
                f"{len(items) - i - 1} v tomto kole přeskočeno"
            )
            break
        if delay and i + 1 < len(items):
            time.sleep(delay * random.uniform(0.85, 1.35))
    return out, errs


def days_range(n_ahead):
    today = dt.date.today()
    return [today + dt.timedelta(days=i) for i in range(n_ahead + 1)]


def chunks(lst, n):
    size = max(1, -(-len(lst) // n))
    return [lst[i : i + size] for i in range(0, len(lst), size)]


def report_errors(errs):
    if errs:
        with _lock:
            STATE["errors"].extend(errs)


class TaskContext:
    """Kontext předávaný jednotlivým scraperům při vytváření stahovacích úloh."""

    host_slot = staticmethod(host_slot)
    fetch_days = staticmethod(fetch_days)
    get_client = staticmethod(get_client)
    reset_client = staticmethod(reset_client)
    days = staticmethod(days_range)
    chunks = staticmethod(chunks)
    report = staticmethod(report_errors)
    conn_errors = CONN_ERRORS


def build_tasks():
    ctx = TaskContext()
    tasks = []
    for scraper in SCRAPERS.values():
        for cfg in getattr(config, scraper.config_attr, []):
            if cfg.get("enabled", True):
                tasks.extend(scraper.build_tasks(cfg, ctx))
    return tasks


def collect():
    global _last_collect_ts
    if not _collect_lock.acquire(blocking=False):
        return False
    try:
        _collect()
        _last_collect_ts = time.time()
    finally:
        _collect_lock.release()
    return True


def refresh_now():
    if _collect_lock.locked():
        return False
    if time.time() - _last_collect_ts < MANUAL_COOLDOWN_SEC:
        return False
    threading.Thread(target=collect, daemon=True).start()
    return True


def _collect():
    tasks = build_tasks()
    with _lock:
        STATE.update(loading=True, done=0, total=len(tasks), errors=[])
    t0 = time.time()
    with ThreadPoolExecutor(MAX_WORKERS) as ex:
        futs = {ex.submit(run): key for key, run in tasks}
        for f in as_completed(futs):
            key = futs[f]
            with _lock:
                try:
                    STATE["results"][key] = f.result()
                except Exception as e:
                    STATE["errors"].append(f"{key}: {short_err(e)}")
                STATE["done"] += 1
    valid = {k for k, _ in tasks}
    with _lock:
        for k in list(STATE["results"]):
            if k not in valid:
                del STATE["results"][k]
        STATE.update(
            loading=False,
            updated=dt.datetime.now().strftime("%d.%m. %H:%M"),
            duration=round(time.time() - t0, 1),
        )


def snapshot_state():
    with _lock:
        return (
            STATE["loading"],
            STATE["done"],
            STATE["total"],
            STATE["updated"],
            STATE.get("duration"),
            list(STATE["errors"]),
        )


def current_slots(city=None, sport=None):
    now = dt.datetime.now().replace(second=0, microsecond=0)
    now_str = now.strftime("%Y-%m-%d %H:%M")
    with _lock:
        views = list(STATE["results"].values())
    slots = [
        s
        for view in views
        for s in view(now)
        if s["start"] >= now_str
        and (city is None or s.get("city", "brno") == city)
        and (sport is None or s.get("sport", "badminton") == sport)
    ]
    uniq = {
        (s.get("city", "brno"), s.get("sport", "badminton"), s["venue"], s["court"], s["start"], s["free"]): s
        for s in slots
    }
    return sorted(uniq.values(), key=lambda s: (s["start"], s["venue"], s["court"]))


def refresher():
    while True:
        h = dt.datetime.now().hour
        in_night = NIGHT_PAUSE and (NIGHT_PAUSE[0] <= h < NIGHT_PAUSE[1])
        if not in_night or STATE["updated"] is None:
            collect()
        time.sleep(REFRESH_MIN * 60)