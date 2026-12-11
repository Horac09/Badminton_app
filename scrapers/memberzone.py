# -*- coding: utf-8 -*-
"""Adaptér a parser pro Memberzone rozpis (Ivanovice, …)."""

import datetime as dt
import html as htmlmod
import re
import requests

from config import DAYS_AHEAD, MEMBERZONE, UA
from . import register
from .utils import RE_BUTTON, RE_INPUT, RE_LINK, RE_SCRIPT, clean_txt, court_key, form_fields


class MemberzoneClient:
    DP = "ASPxFormLayout2$Datepicker2"
    VARIANTS = ["prev", "target", "prev+hf", "target+hf"]
    _known_variants = {}

    def __init__(self, cfg=None):
        self.c = cfg or MEMBERZONE[0]
        vkey = (self.c["url"], self.c.get("sport_name", ""))
        self.variant = self._known_variants.get(vkey, self.VARIANTS[0])
        self.tried = []
        self.last_error_html = ""
        self.sport_action = ""
        self._new_session()

    def _new_session(self):
        self.s = requests.Session()
        self.s.headers.update({"user-agent": UA, "accept-language": "cs,en;q=0.9"})
        self.html = ""
        self.first_html = ""
        self.sport_html = ""

    def _post(self, extra):
        f = form_fields(self.html)
        f.update(extra)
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
        if r.status_code >= 500:
            self.last_error_html = r.text
        r.raise_for_status()
        self.html = r.text
        return r.text

    @staticmethod
    def _postback_pair(s):
        m = re.search(r"__doPostBack\(\s*['\"]([^'\"]+)['\"]\s*,\s*['\"]([^'\"]*)['\"]\s*\)", htmlmod.unescape(s or ""))
        return (m.group(1), m.group(2)) if m else None

    @staticmethod
    def _has_schedule(html):
        return bool(re.search(r'id=["\'][^"\']*RADEK_DAY_\d+["\']', html or "", re.I))

    @classmethod
    def _sport_post_params(cls, html, sport, sport_button=""):
        clean = RE_SCRIPT.sub("", html)
        want = re.sub(r"\s+", " ", (sport or "")).strip().lower()
        want_btn = (sport_button or "").strip()
        controls = []

        for tag in RE_INPUT.findall(clean):
            tm = re.search(r'\btype=["\']?([a-zA-Z]+)', tag, re.I)
            itype = tm.group(1).lower() if tm else "text"
            if itype not in ("submit", "button", "image"):
                continue
            nm = re.search(r'\bname=["\']([^"\']+)["\']', tag, re.I)
            vm = re.search(r'\bvalue=["\']([^"\']*)["\']', tag, re.I)
            ttm = re.search(r'\btitle=["\']([^"\']*)["\']', tag, re.I)
            ocm = re.search(r'\bonclick=["\']([^"\']*)["\']', tag, re.I)
            name = htmlmod.unescape(nm.group(1)) if nm else ""
            val = htmlmod.unescape(vm.group(1)) if vm else ""
            title = htmlmod.unescape(ttm.group(1)) if ttm else ""
            oc = ocm.group(1) if ocm else ""
            label = val or title
            pb = cls._postback_pair(oc)
            if pb:
                params = {"__EVENTTARGET": pb[0], "__EVENTARGUMENT": pb[1]}
                desc = f"input[{itype}] __doPostBack({pb[0]!r}, {pb[1]!r}) -> {label!r}"
            elif name and itype == "image":
                params = {"__EVENTTARGET": "", "__EVENTARGUMENT": "", f"{name}.x": "1", f"{name}.y": "1"}
                desc = f"input[image] {name} -> {label!r}"
            elif name:
                params = {"__EVENTTARGET": "", "__EVENTARGUMENT": "", name: val}
                desc = f"input[{itype}] {name}={val!r}"
            else:
                continue
            controls.append((name, label, params, desc))

        for m in RE_BUTTON.finditer(clean):
            attrs, inner = m.groups()
            nm = re.search(r'\bname=["\']([^"\']+)["\']', attrs, re.I)
            vm = re.search(r'\bvalue=["\']([^"\']*)["\']', attrs, re.I)
            ocm = re.search(r'\bonclick=["\']([^"\']*)["\']', attrs, re.I)
            name = htmlmod.unescape(nm.group(1)) if nm else ""
            val = htmlmod.unescape(vm.group(1)) if vm else ""
            oc = ocm.group(1) if ocm else ""
            label = clean_txt(inner) or val
            pb = cls._postback_pair(oc)
            if pb:
                params = {"__EVENTTARGET": pb[0], "__EVENTARGUMENT": pb[1]}
                desc = f"button __doPostBack({pb[0]!r}, {pb[1]!r}) -> {label!r}"
            elif name:
                params = {"__EVENTTARGET": "", "__EVENTARGUMENT": "", name: val or label}
                desc = f"button {name}={val or label!r}"
            else:
                continue
            controls.append((name, label, params, desc))

        for m in RE_LINK.finditer(clean):
            attrs, inner = m.groups()
            hm = re.search(r'\bhref=["\']([^"\']*)["\']', attrs, re.I)
            ocm = re.search(r'\bonclick=["\']([^"\']*)["\']', attrs, re.I)
            href = hm.group(1) if hm else ""
            oc = ocm.group(1) if ocm else ""
            pb = cls._postback_pair(href) or cls._postback_pair(oc)
            if not pb:
                continue
            label = clean_txt(inner)
            params = {"__EVENTTARGET": pb[0], "__EVENTARGUMENT": pb[1]}
            desc = f"a __doPostBack({pb[0]!r}, {pb[1]!r}) -> {label!r}"
            controls.append(("", label, params, desc))

        found_labels = [f"{lbl} ({nm})" if nm else lbl for nm, lbl, _, _ in controls if lbl]
        if want_btn:
            for nm, lbl, params, desc in controls:
                if nm == want_btn:
                    return params, desc, found_labels
        if want:
            for nm, lbl, params, desc in controls:
                if re.sub(r"\s+", " ", lbl).strip().lower() == want:
                    return params, desc, found_labels
            for nm, lbl, params, desc in controls:
                if want in re.sub(r"\s+", " ", lbl).strip().lower():
                    return params, desc, found_labels
        return None, "", found_labels

    def _init_session(self):
        r = self.s.get(self.c["url"], timeout=(8, 25))
        r.raise_for_status()
        self.first_html = self.html = r.text
        params, desc, found = self._sport_post_params(
            r.text, self.c["sport_name"], self.c.get("sport_button", "")
        )
        if not params:
            raise RuntimeError(
                f"sport „{self.c['sport_name']}“ nebyl na stránce nalezen "
                f"(tlačítka/odkazy: {', '.join(found) or 'žádné'})"
            )
        self.sport_action = desc
        self._post(params)
        self.sport_html = self.html
        if not self._has_schedule(self.html):
            raise RuntimeError(
                f"po výběru sportu „{self.c['sport_name']}“ ({self.sport_action}) stránka nevrátila tabulku rozpisu"
            )

    @staticmethod
    def shown_date(html):
        for field in (r"ASPxFormLayout2\$Datepicker2", r"DATUM_HF"):
            m = (
                re.search(rf'name=["\']{field}["\'][^>]*value=["\'](\d{{1,2}})\.(\d{{1,2}})\.(\d{{4}})["\']', html, re.I)
                or re.search(rf'value=["\'](\d{{1,2}})\.(\d{{1,2}})\.(\d{{4}})["\'][^>]*name=["\']{field}["\']', html, re.I)
            )
            if m:
                return dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        return None

    @staticmethod
    def error_title(html):
        for pat in (r"<title>\s*(.*?)\s*</title>", r"<h2>\s*<i>(.*?)</i>"):
            m = re.search(pat, html or "", re.S | re.I)
            if m and m.group(1).strip():
                return re.sub(r"<[^>]+>|\s+", " ", m.group(1)).strip()[:200]
        return ""

    def _form(self, date, variant):
        q = "&quot;"
        prev = self.shown_date(self.html) or dt.date.today()
        vis = prev if variant.startswith("prev") else date
        us = lambda d: f"{d.month:02d}/{d.day:02d}/{d.year}"
        ms = int(dt.datetime.combine(date, dt.time()).replace(tzinfo=dt.timezone.utc).timestamp() * 1000)
        f = {
            "__EVENTTARGET": self.DP,
            "__EVENTARGUMENT": "",
            self.DP: date.strftime("%d.%m.%Y"),
            self.DP + "$State": f"{{{q}rawValue{q}:{q}{ms}{q},{q}useMinDateInsteadOfNull{q}:false}}",
            self.DP + "$DDD$C": (
                f"{{{q}visibleDate{q}:{q}{us(vis)}{q},{q}initialVisibleDate{q}:{q}{us(prev)}{q},"
                f"{q}selectedDates{q}:[{q}{us(date)}{q}]}}"
            ),
        }
        if variant.endswith("+hf"):
            f["DATUM_HF"] = date.strftime("%d.%m.%Y")
        return f

    def fetch(self, date):
        if not self.html:
            self._init_session()
        if self.shown_date(self.html) == date and self._has_schedule(self.html):
            return self.html
        self.tried = []
        refreshed = False
        idx = 0
        vkey = (self.c["url"], self.c.get("sport_name", ""))
        first_v = self._known_variants.get(vkey, self.variant)
        order = [first_v] + [v for v in self.VARIANTS if v != first_v]
        while idx < len(order):
            variant = order[idx]
            try:
                html = self._post(self._form(date, variant))
            except requests.HTTPError as e:
                code = e.response.status_code if e.response is not None else "?"
                self.tried.append(f"{variant} -> HTTP {code}")
                self._new_session()
                self._init_session()
                if not refreshed:
                    refreshed = True
                    continue
                idx += 1
                continue
            got = self.shown_date(html)
            if (got and got != date) or not self._has_schedule(html):
                self.tried.append(f"{variant} -> den {got:%d.%m.}" if got else f"{variant} -> bez rozpisu")
                idx += 1
                continue
            self.variant = variant
            self._known_variants[vkey] = variant
            return html
        detail = self.error_title(self.last_error_html)
        raise RuntimeError(
            f"Memberzone neukázal {date:%d.%m.%Y} (zkoušeno: {'; '.join(self.tried)})"
            + (f" – server: {detail}" if detail else "")
        )


_MZ_ROW = re.compile(
    r'<tr\b[^>]*id=["\'][^"\']*RADEK_DAY_\d+["\'][^>]*>\s*<t[dh]\b[^>]*>(.*?)</t[dh]>(.*?)</tr>',
    re.S | re.I,
)
_MZ_TD = re.compile(r"<td\b([^>]*)>(.*?)</td>", re.S | re.I)


def _mz_first_hour(html, default=6):
    hrs = [
        int(h)
        for h in re.findall(r'<t[hd]\b[^>]*colspan=["\']?4["\']?[^>]*>\s*(\d{1,2})(?::00)?\s*</t[hd]>', html, re.I)
        if 0 <= int(h) <= 12
    ]
    return min(hrs) if hrs else default


def parse_memberzone(html, now=None, day=None, first_hour=None):
    if not html:
        return []
    now = (now or dt.datetime.now()).replace(second=0, microsecond=0)
    parsed_day = MemberzoneClient.shown_date(html)
    if parsed_day:
        day = parsed_day
    if day is None:
        return []
    if first_hour is None:
        first_hour = _mz_first_hour(html, 6)
    day_start = dt.datetime.combine(day, dt.time(0, 0))
    out = []
    for court_html, row in _MZ_ROW.findall(html):
        court = clean_txt(court_html)
        if not court:
            continue
        for td_attrs, td_inner in _MZ_TD.findall(row):
            idm = re.search(r'\bid=["\'][^"\']*_\d+(\d{2})(\d{2})["\']', td_attrs, re.I)
            if not idm:
                continue
            hidx, q = int(idm.group(1)), int(idm.group(2))
            if not (1 <= hidx <= 24 and 1 <= q <= 4):
                continue
            csm = re.search(r'\bcolspan=["\']?(\d+)', td_attrs, re.I)
            span = int(csm.group(1)) if csm else 1
            b0 = day_start + dt.timedelta(hours=first_hour + hidx - 1, minutes=(q - 1) * 15)
            if b0 < now:
                continue
            block = span * 15
            inp = re.search(r"<(?:input|button|a)\b([^>]*)>", td_inner, re.I)
            attrs = inp.group(1) if inp else ""
            free = (
                bool(attrs)
                and "disabled" not in attrs.lower()
                and bool(re.search(r'\bclass=["\'][^"\']*\bbtnrez\b', attrs, re.I))
            )
            out.append({
                "court": court,
                "start": b0.strftime("%Y-%m-%d %H:%M"),
                "end": (b0 + dt.timedelta(minutes=block)).strftime("%Y-%m-%d %H:%M"),
                "free": free,
                "opens": None,
                "price": None,
                "block": block,
            })
    return out


@register("memberzone")
class MemberzoneScraper:
    config_attr = "MEMBERZONE"

    @staticmethod
    def build_tasks(cfg, ctx):
        city = cfg.get("city", "brno")
        sport = cfg.get("sport", "badminton")
        par = cfg.get("parallel", 1)
        days = ctx.days(cfg.get("days_ahead", DAYS_AHEAD))
        for idx, ch in enumerate(ctx.chunks(days, par)):
            def run(chunk=ch, i=idx):
                with ctx.host_slot(cfg["url"], par):
                    pages, errs = ctx.fetch_days(
                        ("memberzone", city, sport, cfg["name"], i),
                        lambda: MemberzoneClient(cfg),
                        lambda c, d: (d, c.fetch(d)),
                        chunk,
                        f'{cfg["name"]} ({city}/{sport})',
                        cfg.get("delay", 0.25),
                    )
                ctx.report(errs)

                def view(now):
                    return [
                        {**t, "city": city, "sport": sport, "venue": cfg["name"], "link": cfg["url"]}
                        for d, html in pages
                        for t in parse_memberzone(html, now, d)
                    ]

                return view

            yield (f'memberzone|{city}|{sport}|{cfg["name"]}|{idx}', run)

    @staticmethod
    def dump(cfg, day):
        mz = MemberzoneClient(cfg)
        html = ""
        try:
            html = mz.fetch(day)
            print(f"OK ({cfg['sport_name']}) – akce: {mz.sport_action}; varianta: {mz.variant}")
        except Exception as e:
            print("POZOR:", e)
        if mz.first_html:
            with open("memberzone_init.html", "w", encoding="utf-8") as f:
                f.write(mz.first_html)
        if mz.last_error_html:
            with open("memberzone_error.html", "w", encoding="utf-8") as f:
                f.write(mz.last_error_html)
        with open("memberzone_dump.html", "w", encoding="utf-8") as f:
            f.write(html)
        sl = parse_memberzone(html, dt.datetime(2000, 1, 1), day) if html else []
        courts = sorted({s["court"] for s in sl}, key=court_key)
        print(
            f"Tabulka rozpisu: {mz._has_schedule(html)}; první hodina: {_mz_first_hour(html) if html else '–'}; "
            f"zobrazený den: {mz.shown_date(html) if html else '–'}; "
            f"bloků: {len(sl)}, volných: {sum(s['free'] for s in sl)}, kurty: {', '.join(courts) or '–'}"
        )
