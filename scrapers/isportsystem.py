# -*- coding: utf-8 -*-
"""Adaptér a parser pro rezervační systém iSportSystem (*.isportsystem.cz – Draken Brno, …)."""

import atexit
import datetime as dt
import html as htmlmod
import json
import random
import re
import threading
import time
from urllib.parse import urljoin, urlparse
import requests

from config import DAYS_AHEAD, ISPORTSYSTEM, RETRIES, TIMEOUT, UA
from . import register
from .utils import RE_SCRIPT, clean_txt, court_key, form_fields, normalize_court_name

OVERLOAD_HTTP_CODES = {429, 502, 503, 504}


def _format_day_url(base, id_sport, date):
    q = [f"datum={date.isoformat()}"]
    if id_sport:
        q.append(f"id_sport={id_sport}")
    return f"{base}/?{'&'.join(q)}"


class ISportSystemClient:
    """Klient pro *.isportsystem.cz s týdenním načítáním (7 dní najednou) a podporou Cloudflare."""

    _known_modes = {}
    _resolved_sports = {}
    _cf_hosts = set()

    def __init__(self, cfg=None):
        self.c = cfg or ISPORTSYSTEM[0]
        self.base = self.c["base"].rstrip("/")
        self.id_sport = str(self.c.get("id_sport") or "")
        self.sports = {}
        self.first_html = ""
        self.last_html = ""
        self._ajax_url = None
        self._use_playwright = bool(self.c.get("playwright")) or (self.base in self._cf_hosts)
        self._pw = None
        self._browser = None
        self._context = None
        self._page = None
        self._pw_thread_id = None
        atexit.register(self.close)
        self._new_session()

    def _new_session(self):
        self.s = requests.Session()
        self.s.headers.update({
            "user-agent": UA,
            "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "accept-language": "cs-CZ,cs;q=0.9,en;q=0.8",
        })
        self.initialized = False
        self.first_html = ""

    def close(self):
        """Bezpečně ukončí případnou instanci Playwright/Patchright prohlížeče."""
        try:
            atexit.unregister(self.close)
        except Exception:
            pass
        page, context, browser, pw = self._page, self._context, self._browser, self._pw
        self._page = None
        self._context = None
        self._browser = None
        self._pw = None
        self._pw_thread_id = None
        for obj, method in ((page, "close"), (context, "close"), (browser, "close"), (pw, "stop")):
            if obj is not None:
                try:
                    getattr(obj, method)()
                except Exception:
                    pass

    def day_url(self, date):
        return _format_day_url(self.base, self.id_sport, date)

    @staticmethod
    def _is_cf_challenge(html):
        if not html:
            return False
        low = html.lower()
        # Skutečná stránka s rozvrhem obsahuje pasivní jsd/main.js, ale nejde o blokaci
        if (
            ("just a moment" not in low)
            and ("_cf_chl_opt" not in low)
            and ("schemafullcontainer" in low or "trschemalane_" in low or "stamp_interval=" in low)
        ):
            return False
        return any(
            marker in low
            for marker in (
                "just a moment...",
                "cf-mitigated",
                "cf-browser-verification",
                "_cf_chl_opt",
                "challenge-form",
                "/cdn-cgi/challenge-platform/h/",
            )
        )

    @staticmethod
    def _has_schedule(html):
        if not html or len(html) < 200 or ISportSystemClient._is_cf_challenge(html):
            return False
        has_time = bool(re.search(r"\b\d{1,2}:\d{2}\b|\b\d{1,2}\s*[–-]\s*\d{1,2}\b", html))
        has_grid = bool(re.search(r"<t[dh]\b", html, re.I))
        return has_time and has_grid

    @staticmethod
    def _returned_date(html):
        if not html:
            return None
        patterns = [
            r'name=["\'](?:datum|date)["\'][^>]*value=["\'](\d{1,2})\.(\d{1,2})\.(\d{4})["\']',
            r'value=["\'](\d{1,2})\.(\d{1,2})\.(\d{4})["\'][^>]*name=["\'](?:datum|date)["\']',
            r'name=["\'](?:datum|date)["\'][^>]*value=["\'](\d{4})-(\d{2})-(\d{2})["\']',
            r'data-(?:datum|date)=["\'](\d{4})-(\d{2})-(\d{2})["\']',
            r'data-(?:datum|date)=["\'](\d{1,2})\.(\d{1,2})\.(\d{4})["\']',
            r'class=["\'][^"\']*(?:datum|date|aktualni-den|selected-day)[^"\']*["\'][^>]*>[^<]*?(\d{1,2})\.\s*(\d{1,2})\.\s*(\d{4})',
        ]
        for pat in patterns:
            m = re.search(pat, html, re.I)
            if not m:
                continue
            g1, g2, g3 = int(m.group(1)), int(m.group(2)), int(m.group(3))
            try:
                if g1 > 1900:
                    return dt.date(g1, g2, g3)
                return dt.date(g3, g2, g1)
            except ValueError:
                continue
        return None

    @staticmethod
    def _next_week_date(html):
        """Vrátí cílové datum ze šipky dalšího týdne (a.nextWeek), pokud je v HTML."""
        if not html:
            return None
        m = re.search(r"<a\b[^>]*\bnextWeek\b[^>]*>", html, re.I)
        if not m:
            return None
        tag = m.group(0)
        dm = re.search(r'\bdata-day=["\'](\d{1,2})["\']', tag, re.I)
        mm = re.search(r'\bdata-month=["\'](\d{1,2})["\']', tag, re.I)
        ym = re.search(r'\bdata-year=["\'](\d{4})["\']', tag, re.I)
        if dm and mm and ym:
            try:
                return dt.date(int(ym.group(1)), int(mm.group(1)), int(dm.group(1)))
            except ValueError:
                return None
        return None

    def _discover_from_html(self, html):
        found = {}
        for sid, label in re.findall(r'id_sport=(\d+)[^>]*>(.*?)</a>', html, re.S | re.I):
            txt = clean_txt(label)
            if txt:
                found[sid] = txt
        sel = re.search(r'<select[^>]*name=["\']id_sport["\'][^>]*>(.*?)</select>', html, re.S | re.I)
        if sel:
            for sid, label in re.findall(r'<option[^>]*value=["\'](\d+)["\'][^>]*>(.*?)</option>', sel.group(1), re.S | re.I):
                txt = clean_txt(label)
                if txt:
                    found[sid] = txt
        if found:
            self.sports = found
            want = (self.c.get("sport_name") or "").strip().lower()
            cache_key = (self.base, want)
            if cache_key in self._resolved_sports:
                self.id_sport = self._resolved_sports[cache_key]
            elif want:
                for sid, lbl in found.items():
                    if want in lbl.lower():
                        self.id_sport = sid
                        self._resolved_sports[cache_key] = sid
                        break

        aj = re.search(r'["\']([^"\']*ajax[^"\']*\.php[^"\']*)["\']', html, re.I)
        if aj:
            self._ajax_url = urljoin(self.base + "/", aj.group(1).split("?")[0])

    def _init_playwright(self):
        """Otevře stránku mimo obrazovku (off-screen) a vyřeší případnou Cloudflare výzvu."""
        if (
            self._page is not None
            and self._pw_thread_id == threading.get_ident()
            and not self._page.is_closed()
        ):
            return

        self.close()
        import os
        import sys

        using_patchright = False
        try:
            from patchright.sync_api import sync_playwright
            using_patchright = True
        except ImportError:
            try:
                from playwright.sync_api import sync_playwright
            except ImportError as e:
                raise RuntimeError(
                    "Chybí knihovna patchright (spusť: python -m pip install patchright)"
                ) from e

        raw_timeout = sum(TIMEOUT) if isinstance(TIMEOUT, (tuple, list)) else TIMEOUT
        timeout_ms = max(int(float(raw_timeout) * 1000), 45000)
        self._pw_thread_id = threading.get_ident()
        self._pw = sync_playwright().start()
        try:
            if "headless" in self.c:
                headless_cfg = bool(self.c["headless"])
            elif sys.platform.startswith("win") or sys.platform == "darwin":
                headless_cfg = False
            else:
                headless_cfg = not bool(os.environ.get("DISPLAY"))

            base_args = [
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ]
            if not headless_cfg and sys.platform.startswith("win"):
                base_args.append("--window-position=-2400,-2400")

            channels = ["msedge", "chrome", None] if sys.platform.startswith("win") else [None, "chrome", "msedge"]
            last_err = None

            for ch in channels:
                try:
                    kw = {
                        "headless": headless_cfg,
                        "args": base_args,
                    }
                    if not using_patchright:
                        kw["ignore_default_args"] = ["--enable-automation"]
                    if ch:
                        kw["channel"] = ch
                    self._browser = self._pw.chromium.launch(**kw)
                    break
                except Exception as e:
                    last_err = e

            if self._browser is None:
                raise last_err

            self._context = self._browser.new_context(
                locale="cs-CZ",
                timezone_id="Europe/Prague",
                viewport={"width": 1280, "height": 800},
            )
            if not using_patchright:
                self._context.add_init_script(
                    "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
                )

            self._page = self._context.new_page()
            self._page.goto(self.base + "/", wait_until="domcontentloaded", timeout=timeout_ms)

            deadline = time.monotonic() + (timeout_ms / 1000.0)
            passed = False
            while time.monotonic() < deadline:
                dom = self._page.content()
                is_challenge = self._is_cf_challenge(dom)
                has_sched = self._has_schedule(dom)

                if not is_challenge and has_sched:
                    passed = True
                    break
                self._page.wait_for_timeout(400)

            self.first_html = self._page.content()
            self.last_html = self.first_html

            if not passed:
                raise TimeoutError(f"Cloudflare ověření na {self.base} neproběhlo do {timeout_ms // 1000} s.")

            self._discover_from_html(self.first_html)
            self._cf_hosts.add(self.base)
            self.initialized = True
        except Exception:
            self.close()
            raise

    @staticmethod
    def _unwrap_ajax_html(html):
        if html and html.lstrip().startswith("{"):
            try:
                payload = json.loads(html)
                if isinstance(payload, dict):
                    for k in ("html", "schema", "content", "data", "table"):
                        if isinstance(payload.get(k), str) and "<" in payload[k]:
                            return payload[k]
            except Exception:
                pass
        return html

    def _fetch_via_playwright(self, date):
        """Vrátí HTML rozvrhu (týdenní nebo denní) z DOMu nebo přes POST /ajax/ajax.schema.php."""
        self._init_playwright()

        dom_now = self._page.content()
        if self._has_schedule(dom_now):
            by_day = parse_isportsystem_all(dom_now, dt.datetime(2000, 1, 1), date)
            if date in by_day:
                self.last_html = dom_now
                return dom_now
            shown = self._returned_date(dom_now)
            sport_ok = (not self.id_sport) or (f"id_sport={self.id_sport}" in dom_now) or (len(self.sports) <= 1)
            if (shown == date or (shown is None and date == dt.date.today())) and sport_ok:
                self.last_html = dom_now
                return dom_now

        ajax_path = urlparse(self._ajax_url).path if self._ajax_url else "/ajax/ajax.schema.php"
        id_sport = self.id_sport or str(self.c.get("id_sport") or next(iter(self.sports), "1"))

        html = self._page.evaluate(
            """async ({ ajaxPath, idSport, day, month, year }) => {
                const body = new URLSearchParams({
                    id_sport: String(idSport),
                    day: String(day),
                    month: String(month),
                    year: String(year),
                    event: "tabClick",
                    timetableWidth: "1210",
                    noticeCheckRequested: "0",
                    noticeCheck: "0",
                    idNoticeCheck: "0",
                });

                const res = await fetch(ajaxPath, {
                    method: "POST",
                    headers: {
                        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                        "X-Requested-With": "XMLHttpRequest",
                    },
                    body: body.toString(),
                });

                const text = await res.text();
                if (!res.ok) {
                    throw new Error(`HTTP ${res.status}: ${text.slice(0, 120)}`);
                }
                return text;
            }""",
            {
                "ajaxPath": ajax_path,
                "idSport": id_sport,
                "day": date.day,
                "month": date.month,
                "year": date.year,
            },
        )

        html = self._unwrap_ajax_html(html)
        if not self._has_schedule(html):
            self.last_html = html or ""
            raise RuntimeError(
                f'{self.c["name"]} nevrátila rozvrh pro {date:%d.%m.%Y} (délka: {len(html or "")} B)'
            )

        self.last_html = html
        return html

    def _init_session(self):
        if self._use_playwright:
            self._init_playwright()
            return

        r = self.s.get(self.base + "/", timeout=TIMEOUT)
        if r.status_code in OVERLOAD_HTTP_CODES and not self._is_cf_challenge(r.text):
            r.raise_for_status()
        if r.status_code in (403, 503) or self._is_cf_challenge(r.text):
            self._use_playwright = True
            self._init_playwright()
            return
        r.raise_for_status()
        self.first_html = r.text
        self._discover_from_html(r.text)
        self.initialized = True

    def _candidate_requests(self, date):
        iso = date.isoformat()
        cz = date.strftime("%d.%m.%Y")
        sp = {"id_sport": self.id_sport} if self.id_sport else {}
        id_sport = self.id_sport or str(self.c.get("id_sport") or next(iter(self.sports), "1"))
        ajax_schema = self._ajax_url or f"{self.base}/ajax/ajax.schema.php"
        hdrs = {
            "X-Requested-With": "XMLHttpRequest",
            "Referer": self.base + "/",
            "Origin": self.base,
        }

        modes = [
            (
                "ajax_schema",
                lambda: self.s.post(
                    ajax_schema,
                    data={
                        "id_sport": str(id_sport),
                        "day": str(date.day),
                        "month": str(date.month),
                        "year": str(date.year),
                        "event": "tabClick",
                        "timetableWidth": "1210",
                        "noticeCheckRequested": "0",
                        "noticeCheck": "0",
                        "idNoticeCheck": "0",
                    },
                    headers=hdrs,
                    timeout=TIMEOUT,
                ),
            ),
            ("get_iso", lambda: self.s.get(self.base + "/", params={"datum": iso, **sp}, timeout=TIMEOUT)),
            ("get_cz", lambda: self.s.get(self.base + "/", params={"datum": cz, **sp}, timeout=TIMEOUT)),
            ("get_date_iso", lambda: self.s.get(self.base + "/", params={"date": iso, **sp}, timeout=TIMEOUT)),
            ("idx_iso", lambda: self.s.get(self.base + "/index.php", params={"datum": iso, **sp}, timeout=TIMEOUT)),
            ("post_cz", lambda: self.s.post(self.base + "/", data={**form_fields(self.first_html), "datum": cz, **sp}, timeout=TIMEOUT)),
            ("post_iso", lambda: self.s.post(self.base + "/", data={**form_fields(self.first_html), "datum": iso, **sp}, timeout=TIMEOUT)),
        ]

        known = self._known_modes.get(self.base)
        if known:
            modes.sort(key=lambda item: 0 if item[0] == known else 1)
        return modes

    def fetch(self, date):
        if not self.initialized:
            self._init_session()

        if self._use_playwright:
            return self._fetch_via_playwright(date)

        if self.first_html and self._has_schedule(self.first_html):
            by_day = parse_isportsystem_all(self.first_html, dt.datetime(2000, 1, 1), date)
            shown = self._returned_date(self.first_html)
            sport_ok = (not self.id_sport) or (f"id_sport={self.id_sport}" in self.first_html) or (len(self.sports) <= 1)
            if (date in by_day or shown == date) and sport_ok:
                html = self.first_html
                self.first_html = ""
                self.last_html = html
                return html

        tried = []
        fallback_html = None
        for idx_m, (mode_name, req_fn) in enumerate(self._candidate_requests(date)):
            if idx_m > 0:
                time.sleep(0.5)
            try:
                r = req_fn()
                if r.status_code in OVERLOAD_HTTP_CODES and not self._is_cf_challenge(r.text):
                    r.raise_for_status()
                if r.status_code in (403, 503) or self._is_cf_challenge(r.text):
                    self._use_playwright = True
                    return self._fetch_via_playwright(date)
                r.raise_for_status()
            except requests.HTTPError as e:
                if e.response is not None and e.response.status_code in OVERLOAD_HTTP_CODES:
                    raise
                tried.append(f"{mode_name} -> HTTP {e.response.status_code if e.response is not None else '?'}")
                continue
            except Exception as e:
                tried.append(f"{mode_name} -> {e.__class__.__name__}")
                continue
            html = self._unwrap_ajax_html(r.text)
            if not self._has_schedule(html):
                tried.append(f"{mode_name} -> bez tabulky ({len(html)} B)")
                continue
            if fallback_html is None:
                fallback_html = html
            by_day = parse_isportsystem_all(html, dt.datetime(2000, 1, 1), date)
            got = self._returned_date(html)
            if date in by_day or got == date or got is None:
                self._known_modes[self.base] = mode_name
                self.last_html = html
                return html
            tried.append(f"{mode_name} -> vrátil {got:%d.%m.%Y}")

        if fallback_html is not None and date == dt.date.today():
            self.last_html = fallback_html
            return fallback_html

        raise RuntimeError(
            f'{self.c["name"]} nevrátila rozvrh pro {date:%d.%m.%Y} (zkoušeno: {"; ".join(tried) or "nic"})'
        )

    def fetch_all(self, until):
        """Stáhne všechny týdenní přehledy (po 7 dnech najednou) až do cílového data `until`."""
        if not self.initialized:
            self._init_session()

        delay = float(self.c.get("delay", 1.5))
        today = dt.date.today()
        pages = []
        covered = today - dt.timedelta(days=1)

        html = self.first_html if self._has_schedule(self.first_html) else self.fetch(today)
        self.first_html = ""
        pages.append(html)

        found_days = sorted(parse_isportsystem_all(html, dt.datetime(2000, 1, 1), today))
        covered = max([covered, today] + found_days)

        for _ in range(6):
            if covered >= until:
                break
            if delay > 0:
                time.sleep(delay * random.uniform(0.85, 1.35))
            nxt = self._next_week_date(html)
            if nxt is None or nxt <= covered:
                nxt = covered + dt.timedelta(days=1)
            html = self.fetch(nxt)
            pages.append(html)
            new_days = sorted(parse_isportsystem_all(html, dt.datetime(2000, 1, 1), nxt))
            new_max = max([nxt] + new_days)
            if new_max <= covered:
                break
            covered = new_max

        return pages


_ISS_TABLE = re.compile(r"<table\b[^>]*>(.*?)</table>", re.S | re.I)
_ISS_TR = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.S | re.I)
_ISS_CELL = re.compile(r"<(t[dh])\b([^>]*)>(.*?)</\1>", re.S | re.I)

_BUSY_WORDS = (
    "obsaz", "busy", "reserv", "rezervov", "booked", "occupied", "closed",
    "zavren", "zavřen", "disabled", "nedostup", "turnaj", "trening",
    "trénink", "blok", "full", "past", "minul", "permanent", "skola", "škola",
)
_FREE_WORDS = ("volno", "volne", "volné", "free", "avail", "can_book", "can-book", "rezervovat")


def _iss_cell_info(attrs, inner):
    cls_m = re.search(r'\bclass=["\']([^"\']*)["\']', attrs, re.I)
    title_m = re.search(r'\btitle=["\']([^"\']*)["\']', attrs, re.I)
    cls = cls_m.group(1).lower() if cls_m else ""
    cls_tokens = set(re.split(r"[\s_-]+", cls))
    title = htmlmod.unescape(title_m.group(1)).lower() if title_m else ""
    txt = clean_txt(inner)
    full_blob = f"{cls} {title} {txt.lower()}"

    rel_m = re.search(r'\brel=["\']cell\|\d+\|\d+\|\d+\|(\d{2,4})\|', inner + " " + attrs, re.I)
    if rel_m:
        price = int(rel_m.group(1))
    else:
        pm = re.search(r"(\d{2,4})\s*(?:Kč|,-)", f"{title} {txt} {attrs}", re.I)
        price = int(pm.group(1)) if pm else None

    if cls_tokens & {"volno", "volne", "free"}:
        return True, price
    if cls_tokens & {"obsazeno", "obsazene", "busy", "rezervovano", "blokovano", "minulost", "past", "zavreno", "closed", "disabled"}:
        return False, price

    is_busy = any(w in full_blob for w in _BUSY_WORDS)
    if is_busy:
        return False, price

    is_free_word = any(w in full_blob for w in _FREE_WORDS)
    has_action = bool(re.search(r"<a\b[^>]*href=|onclick=|data-(?:cas|time|start|id)", inner + " " + attrs, re.I))
    return (is_free_word or has_action), price


def _parse_horizontal_iss(parsed_rows, day, now):
    """Horizontální rozvrh (řádky = kurty, sloupce = časy 07:00, 07:30 nebo 9–10, 10–11, …)."""
    header_idx = None
    time_cols = []
    for idx, cells in enumerate(parsed_rows):
        cand = []
        for _, attrs, inner in cells[1:]:
            txt = clean_txt(inner)
            cs_m = re.search(r'\bcolspan=["\']?(\d+)', attrs, re.I)
            cs = max(1, int(cs_m.group(1))) if cs_m else 1
            tm = re.search(r"\b(\d{1,2}):(\d{2})\b", txt)
            if tm:
                cand.append((int(tm.group(1)), int(tm.group(2)), cs))
                continue
            hm = re.search(r"\b(\d{1,2})\s*[–-]\s*\d{1,2}\b", txt)
            if hm:
                cand.append((int(hm.group(1)), 0, cs))
        if len(cand) >= 3:
            header_idx = idx
            if len(cand) >= 2:
                raw_diff = (cand[1][0] * 60 + cand[1][1]) - (cand[0][0] * 60 + cand[0][1])
                step_min = raw_diff // cand[0][2] if (raw_diff > 0 and raw_diff % cand[0][2] == 0) else 30
                if not (0 < step_min <= 120):
                    step_min = 30
            else:
                step_min = 30
            for hh, mm, cs in cand:
                base_min = hh * 60 + mm
                for k in range(cs):
                    cur = base_min + k * step_min
                    time_cols.append((cur // 60, cur % 60))
            break

    if header_idx is None or not time_cols:
        return []

    step_min = 30
    if len(time_cols) >= 2:
        diff = (time_cols[1][0] * 60 + time_cols[1][1]) - (time_cols[0][0] * 60 + time_cols[0][1])
        if 0 < diff <= 120:
            step_min = diff

    col_prices = {}
    for cells in parsed_rows[header_idx + 1 :]:
        if len(cells) < 2 or clean_txt(cells[0][2]):
            continue
        col = 0
        for _, attrs, inner in cells[1:]:
            cs_m = re.search(r'\bcolspan=["\']?(\d+)', attrs, re.I)
            cs = max(1, int(cs_m.group(1))) if cs_m else 1
            _, p = _iss_cell_info(attrs, inner)
            if p is not None:
                for k in range(cs):
                    col_prices[col + k] = p
            col += cs

    out = []
    for cells in parsed_rows[header_idx + 1 :]:
        if len(cells) < 2:
            continue
        court_raw = clean_txt(cells[0][2])
        if not court_raw or re.match(r"^\d{1,2}:\d{2}$", court_raw):
            continue
        court = normalize_court_name(court_raw)
        col = 0
        for _, attrs, inner in cells[1:]:
            if col >= len(time_cols):
                break
            cs_m = re.search(r'\bcolspan=["\']?(\d+)', attrs, re.I)
            cs = max(1, int(cs_m.group(1))) if cs_m else 1
            free, price = _iss_cell_info(attrs, inner)
            for k in range(cs):
                if col + k >= len(time_cols):
                    break
                hh, mm = time_cols[col + k]
                if hh >= 24:
                    continue
                b0 = dt.datetime.combine(day, dt.time(hh, mm))
                if b0 < now:
                    continue
                out.append({
                    "court": court,
                    "start": b0.strftime("%Y-%m-%d %H:%M"),
                    "end": (b0 + dt.timedelta(minutes=step_min)).strftime("%Y-%m-%d %H:%M"),
                    "free": free,
                    "opens": None,
                    "price": price if price is not None else col_prices.get(col + k),
                    "block": step_min,
                })
            col += cs
    return out


def _parse_vertical_iss(parsed_rows, day, now):
    """Vertikální rozvrh (řádky = časy, sloupce = kurty)."""
    courts = []
    time_rows = []
    for cells in parsed_rows:
        first_txt = clean_txt(cells[0][2])
        tm = re.match(r"^(\d{1,2}):(\d{2})(?:\s*[-–]\s*\d{1,2}:\d{2})?$", first_txt)
        if tm:
            time_rows.append((int(tm.group(1)), int(tm.group(2)), cells[1:]))
        elif not time_rows and len(cells) >= 2:
            cand = [clean_txt(inner) for _, _, inner in cells[1:]]
            if any(cand):
                courts = [normalize_court_name(c or f"Kurt {i + 1}") for i, c in enumerate(cand)]
    if not time_rows:
        return []
    if not courts:
        courts = [f"Kurt {i + 1}" for i in range(max(len(c) for _, _, c in time_rows))]

    step_min = 30
    if len(time_rows) >= 2:
        diff = (time_rows[1][0] * 60 + time_rows[1][1]) - (time_rows[0][0] * 60 + time_rows[0][1])
        if 0 < diff <= 120:
            step_min = diff

    span_left = [0] * len(courts)
    span_state = [None] * len(courts)
    out = []
    for hh, mm, cells in time_rows:
        b0 = dt.datetime.combine(day, dt.time(hh, mm))
        col = 0
        while col < len(courts) and span_left[col] > 0:
            span_left[col] -= 1
            if b0 >= now and span_state[col] is not None:
                free, price = span_state[col]
                out.append({
                    "court": courts[col],
                    "start": b0.strftime("%Y-%m-%d %H:%M"),
                    "end": (b0 + dt.timedelta(minutes=step_min)).strftime("%Y-%m-%d %H:%M"),
                    "free": free,
                    "opens": None,
                    "price": price,
                    "block": step_min,
                })
            col += 1
        for _, attrs, inner in cells:
            while col < len(courts) and span_left[col] > 0:
                span_left[col] -= 1
                if b0 >= now and span_state[col] is not None:
                    free, price = span_state[col]
                    out.append({
                        "court": courts[col],
                        "start": b0.strftime("%Y-%m-%d %H:%M"),
                        "end": (b0 + dt.timedelta(minutes=step_min)).strftime("%Y-%m-%d %H:%M"),
                        "free": free,
                        "opens": None,
                        "price": price,
                        "block": step_min,
                    })
                col += 1
            if col >= len(courts):
                break
            rs_m = re.search(r'\browspan=["\']?(\d+)', attrs, re.I)
            cs_m = re.search(r'\bcolspan=["\']?(\d+)', attrs, re.I)
            rs = max(1, int(rs_m.group(1))) if rs_m else 1
            cs = max(1, int(cs_m.group(1))) if cs_m else 1
            free, price = _iss_cell_info(attrs, inner)
            for k in range(cs):
                if col + k < len(courts):
                    if rs > 1:
                        span_left[col + k] = rs - 1
                        span_state[col + k] = (free, price)
                    if b0 >= now:
                        out.append({
                            "court": courts[col + k],
                            "start": b0.strftime("%Y-%m-%d %H:%M"),
                            "end": (b0 + dt.timedelta(minutes=step_min)).strftime("%Y-%m-%d %H:%M"),
                            "free": free,
                            "opens": None,
                            "price": price,
                            "block": step_min,
                        })
            col += cs
    return out


def _parse_rows_for_day(rows, day, now):
    parsed_rows = [r for r in (_ISS_CELL.findall(tr) for tr in rows) if r]
    if not parsed_rows:
        return []
    out = _parse_horizontal_iss(parsed_rows, day, now)
    if not out:
        out = _parse_vertical_iss(parsed_rows, day, now)
    return out


def _extract_table_date(prefix_html, ref_day=None):
    """Zjistí datum tabulky z preceding HTML (.schemaTop data-date="YYYY-MM-DD" nebo <h3>DD.MM.</h3>)."""
    iso_hits = re.findall(r'\bdata-date=["\'](\d{4})-(\d{2})-(\d{2})["\']', prefix_html, re.I)
    if iso_hits:
        y_s, m_s, d_s = iso_hits[-1]
        try:
            return dt.date(int(y_s), int(m_s), int(d_s))
        except ValueError:
            pass

    cz_hits = re.findall(r"\b(\d{1,2})\.\s*(\d{1,2})\.(?:\s*(\d{4}))?", clean_txt(prefix_html))
    if cz_hits:
        d_s, m_s, y_s = cz_hits[-1]
        day_i, mon_i = int(d_s), int(m_s)
        base_d = ref_day or dt.date.today()
        if y_s:
            year_i = int(y_s)
        else:
            year_i = base_d.year
            if base_d.month == 12 and mon_i == 1:
                year_i += 1
            elif base_d.month == 1 and mon_i == 12:
                year_i -= 1
        try:
            return dt.date(year_i, mon_i, day_i)
        except ValueError:
            pass

    return None


def parse_isportsystem_all(html, now=None, fallback_day=None):
    """Rozparsuje všechny denní tabulky (např. všech 7 .schemaFullContainer v týdnu) najednou."""
    if not html:
        return {}
    now = (now or dt.datetime.now()).replace(second=0, microsecond=0)
    clean = RE_SCRIPT.sub("", html)

    by_day = {}
    best_rows, best_score = [], 0
    prev_end = 0

    for m in _ISS_TABLE.finditer(clean):
        prefix = clean[prev_end:m.start()]
        prev_end = m.end()
        rows = _ISS_TR.findall(m.group(1))
        if not rows:
            continue

        table_day = _extract_table_date(prefix, ref_day=fallback_day)
        if table_day is not None:
            slots = _parse_rows_for_day(rows, table_day, now)
            if slots:
                by_day.setdefault(table_day, []).extend(slots)

        score = sum(len(re.findall(r"\b\d{1,2}:\d{2}\b|\b\d{1,2}\s*[–-]\s*\d{1,2}\b", r)) for r in rows)
        if score > best_score:
            best_score, best_rows = score, rows

    if not by_day and best_rows:
        single_day = fallback_day or ISportSystemClient._returned_date(html)
        if single_day is not None:
            slots = _parse_rows_for_day(best_rows, single_day, now)
            if slots:
                by_day[single_day] = slots

    return by_day


def parse_isportsystem(html, now=None, day=None):
    """Rozparsuje konkrétní den z týdenního nebo jednodenního HTML (zpětná kompatibilita)."""
    if not html:
        return []
    now = (now or dt.datetime.now()).replace(second=0, microsecond=0)
    if day is None:
        day = ISportSystemClient._returned_date(html)
    if day is None:
        return []
    by_day = parse_isportsystem_all(html, now=now, fallback_day=day)
    return by_day.get(day, [])


@register("isportsystem")
class ISportSystemScraper:
    config_attr = "ISPORTSYSTEM"

    @staticmethod
    def build_tasks(cfg, ctx):
        city = cfg.get("city", "brno")
        sport = cfg.get("sport", "squash")
        base_url = cfg["base"].rstrip("/")

        def run():
            until = dt.date.today() + dt.timedelta(days=cfg.get("days_ahead", DAYS_AHEAD))
            ckey = ("isportsystem", city, sport, cfg["name"])
            resolved_sport_id = str(cfg.get("id_sport") or "")
            with ctx.host_slot(base_url, 1):
                pages = None
                client = None
                try:
                    for attempt in range(1, RETRIES + 1):
                        try:
                            client = ctx.get_client(ckey, lambda: ISportSystemClient(cfg))
                            pages = client.fetch_all(until)
                            resolved_sport_id = client.id_sport or resolved_sport_id
                            break
                        except requests.Timeout:
                            ctx.reset_client(ckey, lambda: ISportSystemClient(cfg))
                            raise
                        except ctx.conn_errors:
                            ctx.reset_client(ckey, lambda: ISportSystemClient(cfg))
                            if attempt == RETRIES:
                                raise
                            time.sleep(2.0 * attempt)
                finally:
                    if client is not None:
                        resolved_sport_id = client.id_sport or resolved_sport_id
                        client.close()

            def view(now):
                seen, res = set(), []
                for html in pages or []:
                    for d, day_slots in sorted(parse_isportsystem_all(html, now).items()):
                        if d > until:
                            continue
                        for t in day_slots:
                            k = (t["court"], t["start"])
                            if k not in seen:
                                seen.add(k)
                                res.append({
                                    **t,
                                    "city": city,
                                    "sport": sport,
                                    "venue": cfg["name"],
                                    "link": _format_day_url(base_url, resolved_sport_id, d),
                                })
                return res

            return view

        yield (f'isportsystem|{city}|{sport}|{cfg["name"]}', run)

    @staticmethod
    def dump(cfg, day):
        slug = re.sub(r"[^a-z0-9]+", "_", cfg["name"].lower()).strip("_")
        fname = f"{slug}_dump.html"
        iss = ISportSystemClient(cfg)
        html = ""
        try:
            html = iss.fetch(day)
        except Exception as e:
            print("POZOR:", e)
            html = iss.last_html or iss.first_html
        finally:
            iss.close()
        if iss.first_html:
            with open(f"{slug}_init.html", "w", encoding="utf-8") as f:
                f.write(iss.first_html)
        with open(fname, "w", encoding="utf-8") as f:
            f.write(html)
        by_day = parse_isportsystem_all(html, dt.datetime(2000, 1, 1), day) if html else {}
        sl = by_day.get(day, [])
        courts = sorted({s["court"] for s in sl}, key=court_key)
        all_days = sorted(by_day)
        days_info = f"{all_days[0]} … {all_days[-1]} ({len(all_days)} dní)" if all_days else "–"
        print(
            f"Sporty na webu: {', '.join(f'{k}={v}' for k, v in sorted(iss.sports.items())) or '(nezjištěno)'}; "
            f"použito id_sport={iss.id_sport or '–'}"
        )
        print(
            f"Uloženo {fname}; dny v HTML: {days_info}; cílový den {day}: "
            f"bloků: {len(sl)}, volných: {sum(s['free'] for s in sl)}, kurty: {', '.join(courts) or '–'}"
        )