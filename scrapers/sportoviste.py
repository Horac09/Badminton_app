# -*- coding: utf-8 -*-
"""Adaptér a parser pro Memberzone Sportoviste.aspx (Hala Sprint, …)."""

import datetime as dt
import html as htmlmod
import re
import time
import requests

from config import DAYS_AHEAD, RETRIES, UA
from . import register
from .utils import form_fields, merge_intervals, normalize_court_name


class SportovisteClient:
    def __init__(self, cfg):
        self.c = cfg
        self.s = requests.Session()
        self.s.headers.update({"user-agent": UA, "accept-language": "cs,en;q=0.9"})
        self.pages = []

    @staticmethod
    def shown_date(html):
        m = re.search(r'name="myDate"[^>]*value="(\d{4}-\d\d-\d\d)"', html)
        return dt.date.fromisoformat(m.group(1)) if m else None

    def _post(self, html, target, my_date=None):
        f = form_fields(html)
        f.update({"__EVENTTARGET": target, "__EVENTARGUMENT": ""})
        if my_date:
            f["myDate"] = my_date.isoformat()
        r = self.s.post(
            self.c["url"],
            data=f,
            timeout=(8, 25),
            headers={
                "origin": "https://memberzone.cz",
                "referer": self.c["url"],
                "content-type": "application/x-www-form-urlencoded",
            },
        )
        r.raise_for_status()
        return r.text

    def fetch_all(self, until):
        delay = self.c.get("delay", 0.25)
        r = self.s.get(self.c["url"], timeout=(8, 25))
        r.raise_for_status()
        html = r.text
        self.pages = [html]
        covered = dt.date.today() - dt.timedelta(days=1)
        for _ in range(8):
            start = self.shown_date(html) or covered
            days = [dt.date.fromisoformat(s["start"][:10]) for s in parse_sportoviste(html, dt.datetime(2000, 1, 1))]
            last = max(days) if days else start + dt.timedelta(days=6)
            covered = max(covered, last, start)
            if covered >= until:
                break
            if delay:
                time.sleep(delay)
            nxt = covered + dt.timedelta(days=1)
            html = self._post(html, "btnHidePom", nxt)
            if self.shown_date(html) != nxt:
                html = self._post(html, "btnNext")
            self.pages.append(html)
        return self.pages


_SP_FIELD = re.compile(r'<input\b[^>]*name="(ctl\d+)\$(hfDatumCas|hfDelka|hfKurtyName)"[^>]*>', re.I)


def parse_sportoviste(html, now=None):
    now = (now or dt.datetime.now()).replace(second=0, microsecond=0)
    blocks = {}
    for m in _SP_FIELD.finditer(html):
        v = re.search(r'\bvalue="([^"]*)"', m.group(0))
        blocks.setdefault(m.group(1), {})[m.group(2)] = htmlmod.unescape(v.group(1)) if v else ""
    free = {}
    for b in blocks.values():
        m = re.match(r"\s*(\d{1,2})\.\s*(\d{1,2})\.\s*(\d{4})\s+(\d{1,2}):(\d{2})", b.get("hfDatumCas", ""))
        if not m:
            continue
        t0 = dt.datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)), int(m.group(4)), int(m.group(5)))
        t1 = t0 + dt.timedelta(minutes=int(b.get("hfDelka") or 60))
        for court in filter(None, (c.strip() for c in b.get("hfKurtyName", "").split(","))):
            free.setdefault(court, []).append((t0, t1))
    out, step = [], dt.timedelta(minutes=30)
    for court, iv in free.items():
        name = normalize_court_name(court)
        for a, b in merge_intervals(iv):
            t = a
            while t + step <= b:
                if t >= now:
                    out.append({
                        "court": name,
                        "start": t.strftime("%Y-%m-%d %H:%M"),
                        "end": (t + step).strftime("%Y-%m-%d %H:%M"),
                        "free": True,
                        "opens": None,
                        "price": None,
                        "block": 30,
                    })
                t += step
    return out


@register("sportoviste")
class SportovisteScraper:
    config_attr = "SPORTOVISTE"

    @staticmethod
    def build_tasks(cfg, ctx):
        city = cfg.get("city", "brno")
        sport = cfg.get("sport", "badminton")

        def run():
            until = dt.date.today() + dt.timedelta(days=cfg.get("days_ahead", DAYS_AHEAD))
            ckey = ("sportoviste", city, sport, cfg["name"])
            with ctx.host_slot(cfg["url"], 1):
                pages = None
                for attempt in range(1, RETRIES + 1):
                    try:
                        client = ctx.get_client(ckey, lambda: SportovisteClient(cfg))
                        pages = client.fetch_all(until)
                        break
                    except requests.Timeout:
                        ctx.reset_client(ckey, lambda: SportovisteClient(cfg))
                        raise
                    except ctx.conn_errors:
                        ctx.reset_client(ckey, lambda: SportovisteClient(cfg))
                        if attempt == RETRIES:
                            raise
                        time.sleep(2.0 * attempt)

            def view(now):
                seen, res = set(), []
                for html in pages:
                    for t in parse_sportoviste(html, now):
                        k = (t["court"], t["start"])
                        if k not in seen and t["start"][:10] <= until.isoformat():
                            seen.add(k)
                            res.append({**t, "city": city, "sport": sport, "venue": cfg["name"], "link": cfg["url"]})
                return res

            return view

        yield (f'sportoviste|{city}|{sport}|{cfg["name"]}', run)

    @staticmethod
    def dump(cfg, day=None):
        pages = SportovisteClient(cfg).fetch_all(dt.date.today() + dt.timedelta(days=cfg.get("days_ahead", DAYS_AHEAD)))
        for i, h in enumerate(pages):
            with open(f"sprint_dump_{i}.html", "w", encoding="utf-8") as f:
                f.write(h)
            sl = parse_sportoviste(h, dt.datetime(2000, 1, 1))
            ds = sorted({s["start"][:10] for s in sl})
            print(f"Stránka {i}: {len(sl)} volných 30min bloků, dny {ds[0] if ds else '–'} … {ds[-1] if ds else '–'}")
