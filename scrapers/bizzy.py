# -*- coding: utf-8 -*-
"""Adaptér a parser pro rezervační systém Bizzy / e-rezervace.cz (Xarena, Líšeň, Jehnice)."""

import datetime as dt
import json
import re
from urllib.parse import urlparse
import requests

from config import DAYS_AHEAD, TIMEOUT, UA
from . import register


class BizzyClient:
    DEFAULT_MODES = [
        ("scheduleNavigForm:j_id209", 0),
        ("scheduleNavigForm:j_id200", -1),
        ("scheduleNavigForm:j_id205", 0),
        ("scheduleNavigForm:j_id211", 0),
        ("scheduleNavigForm:j_id204", 0),
    ]
    _known_modes = {}

    def __init__(self, cfg):
        self.c = cfg
        u = urlparse(cfg["url"])
        self.host = u.hostname or ""
        self.origin = f"{u.scheme}://{u.netloc}"
        self.modes = list(self.DEFAULT_MODES)
        known = self._known_modes.get(cfg["url"])
        if known and known in self.modes:
            self.modes.remove(known)
            self.modes.insert(0, known)
        self.select_name = "scheduleNavigForm:j_id214"
        self.last_html = ""
        self._new_session()

    def _new_session(self):
        self.s = requests.Session()
        self.s.headers.update({"user-agent": UA, "accept-language": "cs,en;q=0.9"})
        if self.c.get("cookie") and self.host:
            self.s.cookies.set("JSESSIONID", self.c["cookie"], domain=self.host)
        self.view_state = None
        self.first_html = ""
        self.initial_service_ok = False

    @staticmethod
    def _vs(html):
        m = (
            re.search(r'name="javax\.faces\.ViewState"[^>]*value="([^"]+)"', html)
            or re.search(r'value="([^"]+)"[^>]*name="javax\.faces\.ViewState"', html)
        )
        return m.group(1) if m else None

    def _learn_from_html(self, html):
        self.initial_service_ok = False
        for m in re.finditer(r'<select[^>]*name="(scheduleNavigForm:j_id\d+)"(.*?)</select>', html, re.S):
            body = m.group(2)
            if f'value="{self.c["service_id"]}"' in body:
                self.select_name = m.group(1)
                opt = re.search(rf'<option\b[^>]*value="{re.escape(self.c["service_id"])}"[^>]*>', body)
                opts = re.findall(r"<option\b", body, re.I)
                self.initial_service_ok = bool(opt and ("selected" in opt.group(0).lower() or len(opts) == 1))
                break
        extra = []
        cal = re.search(r"schedule_calendar.{0,3000}?A4J\.AJAX\.Submit\([^)]*?(scheduleNavigForm:j_id\d+)", html, re.S)
        if cal:
            extra.append((cal.group(1), 0))
        extra.append((self.select_name, 0))
        for item in extra:
            if item not in self.modes:
                self.modes.insert(0, item)
        known = self._known_modes.get(self.c["url"])
        if known and known in self.modes:
            self.modes.remove(known)
            self.modes.insert(0, known)

    def _init_session(self):
        r = self.s.get(self.c["url"], timeout=TIMEOUT)
        r.raise_for_status()
        self.first_html = r.text
        self.view_state = self._vs(r.text)
        self._learn_from_html(r.text)

    def _take_initial_for(self, date):
        if (
            self.first_html
            and self.initial_service_ok
            and self._returned_date(self.first_html) == date
            and self._has_schedule(self.first_html)
        ):
            html = self.first_html
            self.first_html = ""
            return html
        return None

    @staticmethod
    def _returned_date(html):
        m = re.search(r'schedule_calendarInputDate"[^>]*value="(\d{1,2})\.(\d{1,2})\.(\d{4})"', html)
        return dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1))) if m else None

    @staticmethod
    def _has_schedule(html):
        return "scheduleTimeHeader" in html and "horizontalRowHeader" in html

    def _post(self, post_date, submit_id):
        if not self.view_state:
            self._init_session()
        data = {
            "AJAXREQUEST": "scheduleNavigForm:schedule-navig-region",
            "scheduleNavigForm:schedule_calendarInputDate": post_date.strftime("%d.%m.%Y"),
            "scheduleNavigForm:schedule_calendarInputCurrentDate": post_date.strftime("%m/%Y"),
            self.select_name: self.c["service_id"],
            "scheduleNavigForm:view_filter_menu": "horizontal_service_day",
            "scheduleNavigForm_SUBMIT": "1",
            "javax.faces.ViewState": self.view_state or "",
            submit_id: submit_id,
        }
        r = self.s.post(
            self.c["url"],
            data=data,
            timeout=TIMEOUT,
            headers={
                "Accept": "*/*",
                "Origin": self.origin,
                "Referer": self.c["url"],
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            },
        )
        r.raise_for_status()
        self.view_state = self._vs(r.text) or self.view_state
        return r.text

    def fetch(self, date):
        if not self.view_state:
            self._init_session()
        init_html = self._take_initial_for(date)
        if init_html:
            self.last_html = init_html
            return date, init_html
        tried = []
        primary_html = None
        for mode in list(self.modes):
            sid, offset = mode
            post_date = date + dt.timedelta(days=offset)
            for fresh in (False, True):
                if fresh:
                    self._new_session()
                    self._init_session()
                    init_html = self._take_initial_for(date)
                    if init_html:
                        self.last_html = init_html
                        return date, init_html
                html = self._post(post_date, sid)
                if primary_html is None or self._has_schedule(html):
                    primary_html = html
                self.last_html = primary_html
                got = self._returned_date(html)
                if got == date or (got is None and self._has_schedule(html)):
                    if sid != self.select_name:
                        self.modes.remove(mode)
                        self.modes.insert(0, mode)
                        self._known_modes[self.c["url"]] = mode
                    return date, html
                info = (
                    got
                    if got
                    else ("rozvrh bez data" if self._has_schedule(html) else f"bez rozvrhu, {len(html)} znaků")
                )
                tried.append(f"{sid.split(':')[1]}({offset:+d}){'+nová session' if fresh else ''} -> {info}")
        raise RuntimeError(f'{self.c["name"]} nevrátila den {date:%d.%m.%Y} (zkoušeno: {"; ".join(tried)})')


def parse_xarena(html, now=None, day=None):
    if not html:
        return []
    now = (now or dt.datetime.now()).replace(second=0, microsecond=0)
    m = re.search(r'schedule_calendarInputDate"[^>]*value="(\d{1,2})\.(\d{1,2})\.(\d{4})"', html)
    if m:
        day = dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    if day is None:
        return []
    times = re.findall(r'class="scheduleTimeHeader[^"]*"[^>]*>\s*(\d{1,2}):(\d{2})\s*<', html)
    courts = re.findall(r'class="horizontalRowHeader[^"]*"[^>]*title="([^"]+)"', html)
    if not times or not courts:
        return []
    step_min = 60
    if len(times) >= 2:
        diff = (int(times[1][0]) * 60 + int(times[1][1])) - (int(times[0][0]) * 60 + int(times[0][1]))
        if 0 < diff <= 120:
            step_min = diff
    events = []
    sd = re.search(r"var scheduleData\s*=\s*", html)
    if sd:
        try:
            obj, _ = json.JSONDecoder().raw_decode(html, sd.end())
            events = obj.get("events", [])
        except Exception:
            pass
    busy = set()
    for e in events:
        (c0, r0), (c1, r1) = e["start"], e["end"]
        for r in range(min(r0, r1), max(r0, r1) + 1):
            for c in range(min(c0, c1), max(c0, c1) + 1):
                busy.add((c, r))
    out = []
    for r, court in enumerate(courts):
        for c, (hh, mm) in enumerate(times):
            b0 = dt.datetime.combine(day, dt.time(int(hh), int(mm)))
            if b0 < now:
                continue
            out.append({
                "court": court.strip().capitalize(),
                "start": b0.strftime("%Y-%m-%d %H:%M"),
                "end": (b0 + dt.timedelta(minutes=step_min)).strftime("%Y-%m-%d %H:%M"),
                "free": (c, r) not in busy,
                "opens": None,
                "price": None,
                "block": step_min,
            })
    return out


@register("bizzy")
class BizzyScraper:
    config_attr = "BIZZY"

    @staticmethod
    def build_tasks(cfg, ctx):
        if not cfg.get("service_id"):
            return
        city = cfg.get("city", "brno")
        sport = cfg.get("sport", "badminton")
        par = cfg.get("parallel", 1)
        days = ctx.days(cfg.get("days_ahead", DAYS_AHEAD))
        for idx, ch in enumerate(ctx.chunks(days, par)):
            def run(chunk=ch, i=idx):
                with ctx.host_slot(cfg["url"], par):
                    pages, errs = ctx.fetch_days(
                        ("bizzy", city, sport, cfg["name"], i),
                        lambda: BizzyClient(cfg),
                        lambda c, d: c.fetch(d),
                        chunk,
                        f'{cfg["name"]} ({city}/{sport})',
                        cfg.get("delay", 0.25),
                    )
                ctx.report(errs)

                def view(now):
                    return [
                        {**t, "city": city, "sport": sport, "venue": cfg["name"], "link": cfg["url"]}
                        for d, html in pages
                        for t in parse_xarena(html, now, d)
                    ]

                return view

            yield (f'bizzy|{city}|{sport}|{cfg["name"]}|{idx}', run)

    @staticmethod
    def dump(cfg, day):
        slug = re.sub(r"[^a-z0-9]+", "_", cfg["name"].lower()).strip("_")
        fname = f"{slug}_dump.html"
        x = BizzyClient(cfg)
        try:
            _, html = x.fetch(day)
        except RuntimeError as e:
            print("POZOR:", e)
            html = x.last_html
        with open(fname, "w", encoding="utf-8") as f:
            f.write(html)
        n = len(parse_xarena(html, dt.datetime(2000, 1, 1), day)) if html else 0
        print(f"Rozvrh v odpovědi ({cfg['name']}): {x._has_schedule(html)}, bloků: {n} -> {fname}")
