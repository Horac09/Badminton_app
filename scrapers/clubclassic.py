# -*- coding: utf-8 -*-
"""Adaptér a parser pro rezervační systém Club Classic (day_overview)."""

import datetime as dt
import html as htmlmod
import os
import re
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlparse
import requests

from config import CLUBCLASSIC, DAYS_AHEAD, TIMEOUT, UA
from . import register
from .utils import RE_SCRIPT, clean_txt, court_key, normalize_court_name


class ClubClassicClient:
    _resolved_ids = {}
    _shared_sessions = {}
    _shared_lock = threading.Lock()

    def __init__(self, cfg=None):
        self.c = cfg or CLUBCLASSIC[0]
        u = urlparse(self.c["url"])
        self.host_key = f"{u.scheme}://{u.netloc}"
        self.entry_url = self.c["url"]  # https://rezervace.clubclassic.cz/index.php
        key = (self.c["url"], self.c.get("sport_label", ""))
        self.activity_id = self._resolved_ids.get(key) or str(self.c["activity_id"])
        self._checked_menu = False
        self.last_error_html = ""
        self._init_shared_state()

    def _init_shared_state(self, reset=False):
        with self._shared_lock:
            st = self._shared_sessions.get(self.host_key)
            if st is None or reset:
                s = requests.Session()
                s.headers.update({
                    "user-agent": UA,
                    "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
                    "accept-language": "cs-CZ,cs;q=0.9,en;q=0.8",
                    "upgrade-insecure-requests": "1",
                    "sec-fetch-dest": "document",
                    "sec-fetch-mode": "navigate",
                    "sec-fetch-site": "none",
                    "sec-fetch-user": "?1",
                })
                st = {
                    "session": s,
                    "initialized": False,
                    "last_url": self.entry_url,
                    "use_curl": False,
                    "cookie_file": None,
                    "last_req_ts": 0.0,
                }
                self._shared_sessions[self.host_key] = st
            self._st = st

    def day_url(self, date):
        return f'{self.c["url"]}?page=day_overview&id={self.activity_id}&date={date.isoformat()}'

    def _pace(self):
        delay = float(self.c.get("delay", 1.0))
        if delay <= 0:
            return
        now = time.monotonic()
        wait = delay - (now - self._st["last_req_ts"])
        if wait > 0:
            time.sleep(wait)
        self._st["last_req_ts"] = time.monotonic()

    def _curl_get(self, url, referer=None):
        try:
            from curl_cffi import requests as cffi_req
            r = cffi_req.get(
                url,
                impersonate="chrome",
                headers={"accept-language": "cs-CZ,cs;q=0.9,en;q=0.8", **({"referer": referer} if referer else {})},
                cookies=self._st["session"].cookies.get_dict(),
                timeout=TIMEOUT[1],
            )
            for k, v in r.cookies.items():
                self._st["session"].cookies.set(k, v)
            return r.status_code, r.text, str(r.url)
        except ImportError:
            pass

        if not self._st["cookie_file"]:
            fd, path = tempfile.mkstemp(prefix="cc_cookies_", suffix=".txt")
            os.close(fd)
            self._st["cookie_file"] = path

        cmd = [
            "curl", "-sS", "-L", "--compressed",
            "--connect-timeout", str(TIMEOUT[0]),
            "--max-time", str(TIMEOUT[1]),
            "-A", UA,
            "-H", "Accept: text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "-H", "Accept-Language: cs-CZ,cs;q=0.9,en;q=0.8",
            "-H", "Upgrade-Insecure-Requests: 1",
            "-H", "Sec-Fetch-Dest: document",
            "-H", "Sec-Fetch-Mode: navigate",
            "-H", f"Sec-Fetch-Site: {'same-origin' if referer else 'none'}",
            "-b", self._st["cookie_file"],
            "-c", self._st["cookie_file"],
            "-w", "\n__CC_STATUS__:%{http_code}",
            url,
        ]
        if referer:
            cmd.extend(["-e", referer])
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if res.returncode != 0:
            raise RuntimeError(f"curl selhal ({res.returncode}): {res.stderr.strip()[:160]}")
        body, _, code_str = res.stdout.rpartition("\n__CC_STATUS__:")
        return int(code_str.strip() or 0), body, url

    def _raw_get(self, url, referer=None):
        self._pace()
        if not self._st["use_curl"]:
            hdrs = {"sec-fetch-site": "same-origin" if referer else "none"}
            if referer:
                hdrs["referer"] = referer
            r = self._st["session"].get(url, headers=hdrs, timeout=TIMEOUT)
            if r.status_code != 403:
                return r.status_code, r.text, r.url
            self._st["use_curl"] = True
            self._pace()
        return self._curl_get(url, referer=referer)

    def _ensure_session(self):
        if self._st["initialized"]:
            return
        code, html, final_url = self._raw_get(self.root_url)
        if code == 403:
            self.last_error_html = html
            title = re.search(r"<title>\s*(.*?)\s*</title>", html, re.S | re.I)
            reason = clean_txt(title.group(1)) if title else "403 Forbidden"
            raise RuntimeError(f"HTTP 403 na úvodní stránce ({reason} – server blokuje požadavky z této IP/sítě)")
        if code >= 400:
            raise RuntimeError(f"HTTP {code} při inicializaci session na {self.root_url}")
        self._st["initialized"] = True
        self._st["last_url"] = final_url or self.root_url
        self._sync_season_id(html)

    def _sync_season_id(self, html):
        label = (self.c.get("sport_label") or "").strip().lower()
        if not label or self._checked_menu:
            return False
        self._checked_menu = True
        menu = re.search(r'<div id="page-menu">(.*?)</div>', html, re.S | re.I)
        if not menu:
            return False
        items = re.findall(
            r'page=day_overview(?:&amp;|&)id=(\d+)[^>]*>.*?<span[^>]*>([^<]+)</span>',
            menu.group(1),
            re.S | re.I,
        )
        for sid, name in items:
            if label in htmlmod.unescape(name).strip().lower():
                if sid != self.activity_id:
                    self.activity_id = sid
                    self._resolved_ids[(self.c["url"], self.c.get("sport_label", ""))] = sid
                    return True
                return False
        return False

    def fetch(self, date):
        self._ensure_session()
        url = self.day_url(date)
        code, html, final_url = self._raw_get(url, referer=self._st["last_url"])
        if code == 403:
            self._init_shared_state(reset=True)
            self._ensure_session()
            url = self.day_url(date)
            code, html, final_url = self._raw_get(url, referer=self._st["last_url"])
        if code >= 400:
            self.last_error_html = html
            title = re.search(r"<title>\s*(.*?)\s*</title>", html, re.S | re.I)
            reason = clean_txt(title.group(1)) if title else f"HTTP {code}"
            raise RuntimeError(f"HTTP {code} ({reason}) pro {url}")
        if self._sync_season_id(html):
            url = self.day_url(date)
            code, html, final_url = self._raw_get(url, referer=final_url)
            if code >= 400:
                raise RuntimeError(f"HTTP {code} po přepnutí sezónního ID pro {url}")
        self._st["last_url"] = final_url or url
        if "denni-prehled" not in html and "<table" not in html.lower():
            title = re.search(r"<title>\s*(.*?)\s*</title>", html, re.S | re.I)
            raise RuntimeError(
                f"stránka bez tabulky rozvrhu (HTTP {code}, {len(html)} znaků, "
                f"titulek: {title.group(1)[:80] if title else '–'})"
            )
        return html


_CC_MAIN_TBL = re.compile(r'<table\b[^>]*class=["\'][^"\']*\bdenni-prehled\b[^"\']*["\'][^>]*>(.*?)</table>', re.S | re.I)
_CC_TABLE = re.compile(r"<table\b[^>]*>(.*?)</table>", re.S | re.I)
_CC_TR = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.S | re.I)
_CC_CELL = re.compile(r"<(t[dh])\b([^>]*)>(.*?)</\1>", re.S | re.I)


def _cc_cell_status(attrs, inner):
    cls_m = re.search(r'\bclass=["\']([^"\']*)["\']', attrs, re.I)
    title_m = re.search(r'\btitle=["\']([^"\']*)["\']', attrs, re.I)
    cls = cls_m.group(1).lower() if cls_m else ""
    cls_tokens = set(cls.split())
    title = htmlmod.unescape(title_m.group(1)).lower() if title_m else ""
    txt = clean_txt(inner)
    pm = re.search(r"(\d{2,4})\s*(?:Kč|,-)", f"{title} {txt}", re.I)
    price = int(pm.group(1)) if pm else None
    if cls_tokens:
        return ("volno" in cls_tokens or "free" in cls_tokens), price
    check = f"{cls} {title} {txt.lower()}"
    is_busy = any(
        w in check
        for w in (
            "obsaz", "busy", "reserv", "rezerv", "booked", "occupied", "closed",
            "zavren", "zavřen", "disabled", "nedostup", "turnaj", "trening",
            "trénink", "blok", "full", "past", "minul", "permanent", "pernament",
            "nahrada", "náhrada", "student", "firma", "nelze",
        )
    )
    has_action = bool(re.search(r"<a\b[^>]*href=|onclick=", inner + " " + attrs, re.I))
    is_free_word = any(w in check for w in ("free", "voln", "avail", "can_book", "can-book", "open"))
    return (not is_busy) and (has_action or is_free_word or txt == ""), price


def parse_clubclassic(html, now=None, day=None):
    if not html:
        return []
    now = (now or dt.datetime.now()).replace(second=0, microsecond=0)
    if day is None:
        dp = re.search(r'id="datepicker"[^>]*value="(\d{1,2})\.(\d{1,2})\.(\d{4})"', html)
        if dp:
            day = dt.date(int(dp.group(3)), int(dp.group(2)), int(dp.group(1)))
        else:
            m = re.search(r"date=(\d{4}-\d\d-\d\d)", html)
            if m:
                day = dt.date.fromisoformat(m.group(1))
    if day is None:
        return []

    clean = RE_SCRIPT.sub("", html)
    main = _CC_MAIN_TBL.search(clean)
    if main:
        best_rows = _CC_TR.findall(main.group(1))
    else:
        best_rows, best_score = [], 0
        for tbl in _CC_TABLE.findall(clean):
            rows = _CC_TR.findall(tbl)
            score = sum(1 for r in rows if re.search(r"\b\d{1,2}:\d{2}\b", r))
            if score > best_score:
                best_score, best_rows = score, rows
    if not best_rows:
        return []

    parsed_rows = [r for r in (_CC_CELL.findall(tr) for tr in best_rows) if r]
    if not parsed_rows:
        return []

    courts = []
    time_rows = []
    for cells in parsed_rows:
        first_txt = clean_txt(cells[0][2])
        tm = re.match(r"^(\d{1,2}):(\d{2})(?:\s*[-–]\s*\d{1,2}:\d{2})?$", first_txt)
        if tm:
            time_rows.append((int(tm.group(1)), int(tm.group(2)), cells[1:]))
        elif not time_rows and len(cells) >= 2:
            cand = []
            for _, attrs, inner in cells[1:]:
                cs_m = re.search(r'\bcolspan=["\']?(\d+)', attrs, re.I)
                cs = max(1, int(cs_m.group(1))) if cs_m else 1
                lbl = clean_txt(inner)
                for k in range(cs):
                    cand.append(f"{lbl} ({k + 1})" if (lbl and cs > 1) else lbl)
            if any(cand):
                courts = [c or f"Kurt {i + 1}" for i, c in enumerate(cand)]
    if not time_rows:
        return []
    if not courts:
        max_cols = max(len(c) for _, _, c in time_rows)
        courts = [f"Kurt {i + 1}" for i in range(max_cols)]
    courts = [normalize_court_name(c) for c in courts]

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
            free, price = _cc_cell_status(attrs, inner)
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


@register("clubclassic")
class ClubClassicScraper:
    config_attr = "CLUBCLASSIC"

    @staticmethod
    def build_tasks(cfg, ctx):
        if not cfg.get("activity_id"):
            return
        city = cfg.get("city", "brno")
        sport = cfg.get("sport", "badminton")
        par = cfg.get("parallel", 1)
        days = ctx.days(cfg.get("days_ahead", DAYS_AHEAD))
        for idx, ch in enumerate(ctx.chunks(days, par)):
            def run(chunk=ch, i=idx):
                with ctx.host_slot(cfg["url"], par):
                    pages, errs = ctx.fetch_days(
                        ("clubclassic", city, sport, cfg["name"], i),
                        lambda: ClubClassicClient(cfg),
                        lambda c, d: (d, c.fetch(d)),
                        chunk,
                        f'{cfg["name"]} ({city}/{sport})',
                        0.0,
                    )
                ctx.report(errs)
                cc = ctx.get_client(("clubclassic", city, sport, cfg["name"], 0), lambda: ClubClassicClient(cfg))

                def view(now):
                    return [
                        {**t, "city": city, "sport": sport, "venue": cfg["name"], "link": cc.day_url(d)}
                        for d, html in pages
                        for t in parse_clubclassic(html, now, d)
                    ]

                return view

            yield (f'clubclassic|{city}|{sport}|{cfg["name"]}|{idx}', run)

    @staticmethod
    def dump(cfg, day):
        cc = ClubClassicClient(cfg)
        html = cc.fetch(day)
        with open("clubclassic_dump.html", "w", encoding="utf-8") as f:
            f.write(html)
        sl = parse_clubclassic(html, dt.datetime(2000, 1, 1), day)
        courts = sorted({s["court"] for s in sl}, key=court_key)
        print(
            f"Staženo {cc.day_url(day)}; bloků: {len(sl)}, volných: {sum(s['free'] for s in sl)}, "
            f"kurty: {', '.join(courts) or '–'}"
        )
