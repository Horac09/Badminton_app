# -*- coding: utf-8 -*-
"""Adaptér a parser pro Fit4All online rezervace."""

import datetime as dt
import re
import requests

from config import DAYS_AHEAD, FIT4ALL, TIMEOUT, UA
from . import register
from .utils import normalize_court_name


class Fit4AllClient:
    def __init__(self, cfg=None):
        self.c = cfg or FIT4ALL[0]
        self.s = requests.Session()
        self.s.headers.update({
            "user-agent": UA,
            "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "accept-language": "cs-CZ,cs;q=0.9,en;q=0.8",
            "referer": "https://www.fit4all.cz/cs/online-rezervace",
        })
        self.s.cookies.set("cookie_consent_user_accepted", "true", domain="www.fit4all.cz")

    def day_url(self, date):
        return f'{self.c["url"]}?date={date.isoformat()}&activity={self.c["activity"]}'

    def fetch(self, date):
        r = self.s.get(self.day_url(date), timeout=TIMEOUT)
        r.raise_for_status()
        if "court-cell" not in r.text:
            title = re.search(r"<title>\s*(.*?)\s*</title>", r.text, re.S | re.I)
            raise RuntimeError(
                f"stránka bez rozvrhu (HTTP {r.status_code}, {len(r.text)} znaků, "
                f"titulek: {title.group(1)[:80] if title else '–'}, adresa: {r.url})"
            )
        return r.text


_F4_CELL = re.compile(r'<div\b([^>]*class="court-cell[^"]*"[^>]*)>', re.S)


def parse_fit4all(html, now=None):
    now = (now or dt.datetime.now()).replace(second=0, microsecond=0)
    out = []
    for m in _F4_CELL.finditer(html):
        a = m.group(1)
        g = lambda k: (re.search(rf'{k}="([^"]*)"', a) or [None, ""])[1]
        d, t, name, cls = g("data-date"), g("data-start-time"), g("data-name"), g("class")
        dm, tm = re.match(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", d), re.match(r"(\d{1,2}):(\d{2})", t)
        if not (dm and tm):
            continue
        b0 = dt.datetime(int(dm.group(3)), int(dm.group(2)), int(dm.group(1)), int(tm.group(1)), int(tm.group(2)))
        if b0 < now:
            continue
        out.append({
            "court": normalize_court_name(name),
            "start": b0.strftime("%Y-%m-%d %H:%M"),
            "end": (b0 + dt.timedelta(minutes=30)).strftime("%Y-%m-%d %H:%M"),
            "free": "court-cell-free" in cls,
            "opens": None,
            "price": None,
            "block": 30,
        })
    return out


@register("fit4all")
class Fit4AllScraper:
    config_attr = "FIT4ALL"

    @staticmethod
    def build_tasks(cfg, ctx):
        if not cfg.get("activity"):
            return
        city = cfg.get("city", "brno")
        sport = cfg.get("sport", "badminton")
        par = cfg.get("parallel", 2)
        days = ctx.days(cfg.get("days_ahead", DAYS_AHEAD))
        for idx, ch in enumerate(ctx.chunks(days, par)):
            def run(chunk=ch, i=idx):
                with ctx.host_slot(cfg["url"], par):
                    pages, errs = ctx.fetch_days(
                        ("fit4all", city, sport, i),
                        lambda: Fit4AllClient(cfg),
                        lambda c, d: (d, c.fetch(d)),
                        chunk,
                        f'{cfg["name"]} ({city}/{sport})',
                        cfg.get("delay", 0.25),
                    )
                ctx.report(errs)
                fc = ctx.get_client(("fit4all", city, sport, 0), lambda: Fit4AllClient(cfg))

                def view(now):
                    return [
                        {**t, "city": city, "sport": sport, "venue": cfg["name"], "link": fc.day_url(d)}
                        for d, html in pages
                        for t in parse_fit4all(html, now)
                    ]

                return view

            yield (f'fit4all|{city}|{sport}|{idx}', run)

    @staticmethod
    def dump(cfg, day):
        fc = Fit4AllClient(cfg)
        html = fc.fetch(day)
        with open("fit4all_dump.html", "w", encoding="utf-8") as f:
            f.write(html)
        sl = parse_fit4all(html, dt.datetime(2000, 1, 1))
        print(f"Staženo {fc.day_url(day)}; bloků: {len(sl)}, volných: {sum(s['free'] for s in sl)}")
