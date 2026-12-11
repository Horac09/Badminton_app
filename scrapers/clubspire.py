# -*- coding: utf-8 -*-
"""Adaptér a parser pro rezervační systém Clubspire timeline (Viktoria, Kuklenská, …)."""

import datetime as dt
import re
import requests

from config import DAYS_AHEAD, TIMEOUT, UA, VIKTORIA
from . import register
from .utils import TZ, court_key


class ClubspireClient:
    _cache = {}

    def __init__(self, cfg=VIKTORIA):
        self.c = cfg
        cached = self._cache.get(cfg["base"])
        self.count = cfg.get("sport_count") if cfg.get("sport_count") is not None else (cached["count"] if cached else None)
        self.sports = dict(cached["sports"]) if cached else {}
        self.index = cfg.get("sport_index")
        if self.index is None and self.sports:
            self.index = self._match_sport(self.sports, cfg.get("sport_name"))
        self._new_session()

    @staticmethod
    def _match_sport(sports, sport_name):
        want = (sport_name or "badminton").lower()
        for i, label in sorted(sports.items()):
            if want in label.lower():
                return i
        return None

    def _new_session(self):
        self.s = requests.Session()
        self.s.headers.update({"user-agent": UA, "accept-language": "cs,en;q=0.9"})
        self.csrf = None
        self.first_html = ""

    @staticmethod
    def _csrf(html):
        m = (
            re.search(r'name="_csrf"[^>]*value="([^"]+)"', html)
            or re.search(r'value="([^"]+)"[^>]*name="_csrf"', html)
            or re.search(r'<meta[^>]*name="_csrf"[^>]*content="([^"]+)"', html)
            or re.search(r'<meta[^>]*content="([^"]+)"[^>]*name="_csrf"', html)
        )
        return m.group(1) if m else None

    def _detect_sports(self, html):
        idx = sorted({int(i) for i in re.findall(r'name="_?tc\[(\d+)\]\.s"', html)})
        if idx and not self.count:
            self.count = max(idx) + 1
        for i, label in re.findall(r'<label[^>]*for="tc(\d+)\.s\d*"[^>]*>(.*?)</label>', html, re.S):
            self.sports[int(i)] = re.sub(r"<[^>]+>|\s+", " ", label).strip()
        if not self.sports:
            pos = [(int(m.group(1)), m.start()) for m in re.finditer(r'name="tc\[(\d+)\]\.s"', html)]
            for k, (i, p) in enumerate(pos):
                end = pos[k + 1][1] if k + 1 < len(pos) else p + 800
                txt = re.sub(r"<[^>]+>|\s+", " ", html[p:end])
                txt = re.sub(r"^.*?>", "", txt).strip()
                self.sports[i] = txt[:60]
        if self.sports:
            self._cache[self.c["base"]] = {"count": self.count, "sports": dict(self.sports)}
        if self.index is None:
            self.index = self._match_sport(self.sports, self.c.get("sport_name"))

    def _init_session(self):
        r = self.s.get(self.c["base"] + "/timeline/day?lang=cs", timeout=TIMEOUT)
        r.raise_for_status()
        self.first_html = r.text
        self.csrf = self._csrf(r.text)
        if self.index is None or self.count is None:
            self._detect_sports(r.text)
        if self.index is None:
            raise RuntimeError(
                f"nenašel jsem sport „{self.c.get('sport_name')}“ (nalezeno: "
                f"{', '.join(f'{k}={v}' for k, v in sorted(self.sports.items())) or 'nic'})"
            )

    @staticmethod
    def _ts(date):
        noon = dt.datetime.combine(date, dt.time(12, 0))
        if TZ:
            return int(noon.replace(tzinfo=TZ).timestamp() * 1000)
        return int((noon - dt.timedelta(hours=1)).replace(tzinfo=dt.timezone.utc).timestamp() * 1000)

    def _post(self, date):
        if not self.csrf:
            self._init_session()
        data = []
        for i in range(self.count or (self.index + 1)):
            if i == self.index:
                data.append((f"tc[{i}].s", "true"))
            data.append((f"_tc[{i}].s", "on"))
        data += list(self.c.get("extra", {}).items())
        data += [("criteriaTimestamp", str(self._ts(date))), ("_csrf", self.csrf or "")]
        return self.s.post(
            self.c["base"] + "/timeline/day",
            data=data,
            timeout=TIMEOUT,
            headers={
                "Accept": "*/*",
                "Origin": self.c["base"],
                "Referer": self.c["base"] + "/timeline/day",
                "X-Ajax-call": "true",
                "X-Requested-With": "XMLHttpRequest",
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            },
        )

    def fetch(self, date):
        r = self._post(date)
        if r.status_code in (401, 403):
            self._new_session()
            r = self._post(date)
        r.raise_for_status()
        self.csrf = self._csrf(r.text) or self.csrf
        return r.text


ViktoriaClient = ClubspireClient

_VK_CELL = re.compile(
    r'<td class="([^"]*)"[^>]*>\s*<div class=\'holder\'>\s*<a class=\'book ajax_popup_trigger\'\s+'
    r'href=\'([^\']*reservationStartTime/(\d{4}-\d\d-\d\dT\d\d:\d\d)[^\']*)\'(.*?)</td>',
    re.S,
)


def parse_clubspire(html, now=None, block=None):
    now = (now or dt.datetime.now()).replace(second=0, microsecond=0)
    out = []
    for m in _VK_CELL.finditer(html):
        cls, href, start, rest = m.groups()
        court = re.search(r"lesson_description'>\s*([^<]+?)\s*<", rest)
        price = re.search(r"<strong>(\d+)(?:,\d+)?\s*Kč</strong>\s*/(\d+)\s*min", rest)
        b0 = dt.datetime.strptime(start, "%Y-%m-%dT%H:%M")
        if b0 < now:
            continue
        unit = int(price.group(2)) if price else 30
        blk = block or unit
        c = cls.split()
        free = "can_book" in c and not any(x.startswith("full") for x in c)
        out.append({
            "court": court.group(1) if court else "?",
            "start": b0.strftime("%Y-%m-%d %H:%M"),
            "end": (b0 + dt.timedelta(minutes=blk)).strftime("%Y-%m-%d %H:%M"),
            "free": free,
            "opens": None,
            "block": blk,
            "unit": unit,
            "price": int(price.group(1)) if price else None,
        })
    return out


parse_viktoria = parse_clubspire


@register("clubspire")
class ClubspireScraper:
    config_attr = "CLUBSPIRE"

    @staticmethod
    def build_tasks(cfg, ctx):
        city = cfg.get("city", "brno")
        sport = cfg.get("sport", "badminton")
        par = cfg.get("parallel", 1)
        days = ctx.days(cfg.get("days_ahead", DAYS_AHEAD))
        for idx, ch in enumerate(ctx.chunks(days, par)):
            def run(chunk=ch, i=idx):
                with ctx.host_slot(cfg["base"], par):
                    pages, errs = ctx.fetch_days(
                        ("clubspire", city, sport, cfg["name"], i),
                        lambda: ClubspireClient(cfg),
                        lambda c, d: c.fetch(d),
                        chunk,
                        f'{cfg["name"]} ({city}/{sport})',
                        cfg.get("delay", 0.75),
                    )
                ctx.report(errs)

                def view(now):
                    return [
                        {
                            **t,
                            "city": city,
                            "sport": sport,
                            "venue": cfg["name"],
                            "link": cfg["base"] + "/timeline/day?lang=cs",
                        }
                        for html in pages
                        for t in parse_clubspire(html, now, cfg.get("block"))
                    ]

                return view

            yield (f'clubspire|{city}|{sport}|{cfg["name"]}|{idx}', run)

    @staticmethod
    def dump(cfg, day):
        slug = re.sub(r"[^a-z0-9]+", "_", cfg["name"].lower()).strip("_")
        fname = f"{slug}_dump.html"
        c = ClubspireClient(cfg)
        try:
            html = c.fetch(day)
        except Exception as e:
            print(f"Chyba: {e}")
            if c.first_html:
                with open(fname.replace(".html", "_page.html"), "w", encoding="utf-8") as f:
                    f.write(c.first_html)
                print(f"Úvodní stránka uložena: {fname.replace('.html', '_page.html')}")
            return
        with open(fname, "w", encoding="utf-8") as f:
            f.write(html)
        with open(fname.replace(".html", "_page.html"), "w", encoding="utf-8") as f:
            f.write(c.first_html)
        sl = parse_clubspire(html, dt.datetime(2000, 1, 1), cfg.get("block"))
        print(f"Sporty: {', '.join(f'{k}={v}' for k, v in sorted(c.sports.items())) or '(nezjištěno)'}")
        print(f"Použit sport index {c.index} z {c.count}; CSRF: {bool(c.csrf)}")
        print(
            f"Bloků: {len(sl)}, volných: {sum(s['free'] for s in sl)}, kurty: "
            f"{', '.join(sorted({s['court'] for s in sl}, key=court_key)) or '–'}"
        )
        print(f"Uloženo: {fname}")
