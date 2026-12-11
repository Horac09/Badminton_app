# -*- coding: utf-8 -*-
"""Adaptér a parser pro rezervační systém Reenio (TJ Tesla, …)."""

import datetime as dt
import json
import re
import requests

from config import DAYS_AHEAD, TIMEOUT, UA
from . import register
from .utils import format_when, merge_intervals, parse_duration, parse_iso_local


class ReenioClient:
    def __init__(self, venue, default_slug=None):
        self.v = venue
        self.default_slug = default_slug or next(iter(venue["resources"].values()))[1]
        self.s = requests.Session()
        self.s.headers.update({"user-agent": UA, "accept-language": "cs,en;q=0.9"})
        self.version = "3248"

    def page(self, slug=None):
        return f'{self.v["base"]}{self.v["section"]}/{slug or self.default_slug}'

    def _init_session(self, slug=None):
        r = self.s.get(self.page(slug), timeout=TIMEOUT)
        r.raise_for_status()
        m = re.search(r'reenio[-_]?version["\']?\s*[:=]\s*["\']?(\d+)', r.text, re.I)
        if m:
            self.version = m.group(1)

    def _headers(self, slug, date):
        return {
            "accept": "application/json, text/plain, */*",
            "origin": self.v["base"],
            "referer": f'{self.page(slug)}/{date};viewMode=7-days',
            "x-requested-with": "XMLHttpRequest",
            "x-reenio-version": self.version,
            "x-xsrf-token": self.s.cookies.get("XSRF-TOKEN", ""),
        }

    def term_list(self, resource_id, date, slug=None):
        slug = slug or self.default_slug
        if "XSRF-TOKEN" not in self.s.cookies:
            self._init_session(slug)
        fields = {
            "date": date,
            "viewMode": "7-days",
            "page": 0,
            "filter.pseudoTerm.resourceIds[0]": resource_id,
            "includeColors": "false",
            "findNearestAvailable": "false",
        }
        files = {k: (None, str(v)) for k, v in fields.items()}
        url = self.v["base"] + "/cs/api/Term/List"
        r = self.s.post(url, files=files, headers=self._headers(slug, date), timeout=TIMEOUT)
        if r.status_code in (400, 401, 403):
            self.s.cookies.clear()
            self._init_session(slug)
            r = self.s.post(url, files=files, headers=self._headers(slug, date), timeout=TIMEOUT)
        r.raise_for_status()
        return r.json()


def parse_terms(data, now=None):
    now = (now or dt.datetime.now()).replace(second=0, microsecond=0)
    out = []
    fmt = lambda x: x.strftime("%Y-%m-%d %H:%M")
    for ev in (data.get("data") or {}).get("events", []):
        w0, w1 = parse_iso_local(ev["start"]), parse_iso_local(ev["end"])
        step = dt.timedelta(minutes=ev.get("reservationIntervalSize") or 30)
        busy = [(parse_iso_local(r["start"]), parse_iso_local(r["end"])) for r in ev.get("reservations") or []]
        for lst in (ev.get("collisions") or {}).values():
            busy += [(parse_iso_local(c["start"]), parse_iso_local(c["end"])) for c in lst or []]
        busy = merge_intervals([(a, b) for a, b in set(busy) if a < w1 and b > w0])
        price = (ev.get("priceVariants") or [{}])[0].get("price")
        open_before = parse_duration(ev.get("reservationOpenDate"), 240)
        due_before = parse_duration(ev.get("reservationDueDate"), 1)
        t = w0
        while t + step <= w1:
            b0, b1 = t, t + step
            t = b1
            if b0 < now + due_before:
                continue
            if any(a < b1 and b > b0 for a, b in busy):
                free, opens = False, None
            elif b0 - open_before <= now:
                free, opens = True, None
            else:
                free, opens = None, format_when(b0 - open_before, now)
            out.append({
                "start": fmt(b0),
                "end": fmt(b1),
                "free": free,
                "opens": opens,
                "price": price,
                "block": int(step.total_seconds() // 60),
            })
    return out


@register("reenio")
class ReenioScraper:
    config_attr = "VENUES"

    @staticmethod
    def build_tasks(cfg, ctx):
        city = cfg.get("city", "brno")
        sport = cfg.get("sport", "badminton")
        today = dt.date.today()
        n_ahead = cfg.get("days_ahead", DAYS_AHEAD)
        items = [
            (rid, court, slug, (today + dt.timedelta(days=off)).isoformat())
            for rid, (court, slug) in cfg["resources"].items()
            for off in range(0, n_ahead + 1, 7)
        ]

        def run():
            with ctx.host_slot(cfg["base"], 1):
                res, errs = ctx.fetch_days(
                    ("reenio", cfg["base"], city, sport),
                    lambda: ReenioClient(cfg),
                    lambda c, it: (it[1], it[2], c.term_list(it[0], it[3], it[2])),
                    items,
                    f'{cfg["name"]} ({city}/{sport})',
                    cfg.get("delay", 0.2),
                    fmt_item=lambda it: f"{it[1]} {it[3]}",
                )
            ctx.report(errs)

            def view(now):
                return [
                    {
                        **t,
                        "city": city,
                        "sport": sport,
                        "venue": cfg["name"],
                        "court": court,
                        "link": f'{cfg["base"]}{cfg["section"]}/{slug}/{t["start"][:10]};viewMode=7-days',
                    }
                    for court, slug, data in res
                    for t in parse_terms(data, now)
                ]

            return view

        yield (f'reenio|{city}|{sport}|{cfg["name"]}', run)

    @staticmethod
    def dump(cfg, day):
        rid, (court, slug) = next(iter(cfg["resources"].items()))
        data = ReenioClient(cfg).term_list(rid, day.isoformat(), slug)
        with open("reenio_dump.json", "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        sl = parse_terms(data, dt.datetime(2000, 1, 1))
        print(f"Uloženo do reenio_dump.json ({court}, {day:%d.%m.%Y}): bloků={len(sl)}, volných={sum(bool(s['free']) for s in sl)}")
