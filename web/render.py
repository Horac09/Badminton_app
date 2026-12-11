# -*- coding: utf-8 -*-
"""Renderování mřížky, seznamu, chybových hlášení a HTML stránky."""

import datetime as dt
import html as htmlmod
import os
import re

from config import (
    BUY_ME_A_COFFEE_URL,
    DAYS_AHEAD,
    GRID_DAY_FROM,
    GRID_DAY_TO,
    GRID_STEP_MIN,
    enabled_configs,
    maps_for,
    venues_for,
)
from scrapers.utils import DOW_CS, DOW_EN, court_key

_WEB_DIR = os.path.dirname(os.path.abspath(__file__))


def _read_asset(name):
    with open(os.path.join(_WEB_DIR, name), "r", encoding="utf-8") as f:
        return f.read()


CSS = _read_asset("style.css")
APP_JS = _read_asset("app.js")
EXPORT_JS_BODY = _read_asset("export.js")
SW_TEMPLATE = _read_asset("sw.js")

THEME_HEAD = f'<style id="venue-filter-style"></style><script>{APP_JS}</script>'
EXPORT_SCRIPT = f"<script>{EXPORT_JS_BODY}</script>"

PAGE = """<!doctype html><html lang=cs><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<meta name=color-scheme content="light dark">
<meta name=theme-color media="(prefers-color-scheme: light)" content="#f3f5f7">
<meta name=theme-color media="(prefers-color-scheme: dark)" content="#0f1418">
%(head)s<title>Volné kurty · ČR</title><style>%(css)s</style>
%(theme)s
<header>
  <div class=top>
    <h1>🏟 %(title)s</h1>
    <span class=upd>%(status)s</span>
    %(button)s
    %(coffee)s
    <span class="pillgroup langsw"><button data-l=cs class=on onclick="setLang('cs')">CZ</button><button data-l=en onclick="setLang('en')">EN</button></span>
    <span class="pillgroup themesw"><button data-t=light onclick="setTheme('light')">☀</button><button data-t=dark onclick="setTheme('dark')">☾</button><button data-t=system class=on onclick="setTheme('system')">Auto</button></span>
  </div>
  <div class="strip cities">%(cities)s</div>
  <div class="strip sports">%(sports)s</div>
  <div class=days id=days-bar%(hide_controls)s>%(days)s</div>
  %(bar)s
  %(venues)s
  <div class=legend id=legend-bar%(hide_controls)s>
    <span><i style="background:var(--g1)"></i>%(leg1)s</span>
    <span><i style="background:var(--g2)"></i>%(leg2)s</span>
    <span><i style="background:var(--g3)"></i>%(leg3)s</span>
    <span>%(leg4)s</span>
  </div>
</header>
<main><div class=empty id=all-hidden-msg hidden>%(all_hidden)s</div>%(body)s%(errs)s</main>
%(script)s</html>"""


def tr(cs, en):
    return f'<span data-en="{htmlmod.escape(en)}">{htmlmod.escape(cs)}</span>'


def wip_html(city_obj, sport_obj):
    c_cs, c_en = city_obj["cs"], city_obj["en"]
    s_cs, s_en = sport_obj["cs"], sport_obj["en"]
    return (
        f"<div class=wip>"
        f"<div class=wip-ico>🛠️</div>"
        f"<h2>{tr('Na přidání tohoto sportoviště usilovně pracujeme!', 'We’re actively working on adding this!')}</h2>"
        f"<p>{tr(f'Pro kombinaci {c_cs} · {s_cs} zatím nemáme napojené rezervační systémy, ale už na tom makáme. Jakmile haly přidáme, objeví se automaticky tady v přehledu.', f'Booking systems for {c_en} · {s_en} aren’t connected yet, but we’re hard at work on it. As soon as the venues are ready, they will appear right here.')}</p>"
        f"<p class=wip-sub>{tr('Díky za trpělivost – ať to na kurtu dobře padá! 🏸🎾', 'Thanks for your patience—have a great game! 🏸🎾')}</p>"
        f"</div>"
    )


def coffee_btn():
    if not BUY_ME_A_COFFEE_URL:
        return ""
    return (
        f'<a class="btn coffee" href="{htmlmod.escape(BUY_ME_A_COFFEE_URL)}" '
        f'target=_blank rel=noopener>☕ {tr("Podpořit autora", "Buy me a coffee")}</a>'
    )


def venues_bar(city, sport, hidden=False):
    vlist = venues_for(city, sport)
    if not vlist:
        return f'<div class=vbar data-city="{city}" data-sport="{sport}" hidden></div>'
    btns = "".join(
        f'<button type=button class="vbtn on" data-venue="{htmlmod.escape(v)}" '
        f'onclick="toggleVenue(this.dataset.venue)">{htmlmod.escape(v)}</button>'
        for v in vlist
    )
    reset = (
        f'<button type=button class="vbtn vreset" id=vreset hidden '
        f'onclick="resetVenues()">{tr("Zobrazit vše", "Show all")}</button>'
    )
    return (
        f'<div class=vbar data-city="{city}" data-sport="{sport}" '
        f'aria-label="Filtr hal"{" hidden" if hidden else ""}>{btns}{reset}</div>'
    )


def day_tab(d, sel, href, extra=""):
    we = " we" if d.weekday() >= 5 else ""
    return (
        f'<a class="{"sel" if sel else ""}{we}" href="{href}" data-d="{d.isoformat()}"{extra}>'
        f"{tr(DOW_CS[d.weekday()], DOW_EN[d.weekday()])}<b>{d.day}</b></a>"
    )


def human_err_reason(raw):
    s = raw.lower()
    if "403" in s or "forbidden" in s or "blokuje" in s:
        return (
            "rezervační web dočasně omezil přístup automatickým dotazům (HTTP 403)",
            "booking website temporarily blocked automated requests (HTTP 403)",
        )
    if "timeout" in s or "timed out" in s:
        return (
            "rezervační server nestihl odpovědět včas (vypršel časový limit)",
            "booking server did not respond in time (timeout)",
        )
    if "connection" in s or "10054" in s or "reset" in s or "ssl" in s:
        return (
            "nepodařilo se navázat spojení se serverem sportoviště",
            "could not connect to the venue booking server",
        )
    if "500" in s or "502" in s or "503" in s or "504" in s:
        return (
            "rezervační systém má momentálně vlastní výpadek (chyba serveru)",
            "booking system is currently experiencing a server outage",
        )
    if "bez tabulky" in s or "bez rozvrhu" in s or "bez rozpisu" in s or "nevrátila" in s:
        return (
            "web sportoviště vrátil stránku bez rozvrhu kurtů",
            "venue website returned a page without a court schedule",
        )
    return (
        "data se při poslední aktualizaci nepodařilo stáhnout",
        "failed to fetch schedule data during the last update",
    )


def venue_errors(errs, city, sport):
    out = {}
    venues = venues_for(city, sport)
    for e in errs or []:
        m = re.search(r"\(([a-z]+)/([a-z]+)\)", e)
        if m and (m.group(1) != city or m.group(2) != sport):
            continue
        for v in venues:
            if e.startswith(v) and v not in out:
                out[v] = human_err_reason(e)
    return out


def errs_html(errs):
    if not errs:
        return ""
    grouped = {}
    for e in errs:
        head = e.split(":", 1)[0].strip()
        head = re.sub(r"\s+\d{1,2}\.\d{1,2}\.$", "", head)
        reason = human_err_reason(e)
        grouped.setdefault((head, reason), 0)
        grouped[(head, reason)] += 1

    items = [
        f"<li><b>{htmlmod.escape(head)}</b>: {tr(r_cs, r_en)}</li>"
        for (head, (r_cs, r_en)), _ in grouped.items()
    ]
    tech = "".join(f"<div>{htmlmod.escape(e)}</div>" for e in errs)
    return (
        f"<div class=errbox>"
        f"<div class=errtitle>⚠ {tr('Některé rozvrhy se při poslední aktualizaci nepodařilo načíst (proto jsou v tabulce prázdné):', 'Some schedules failed to load during the last update (which is why their columns are empty):')}</div>"
        f"<ul>{''.join(items)}</ul>"
        f"<details class=errs><summary>{tr('Zobrazit technické detaily', 'Show technical details')} ({len(errs)})</summary>{tech}</details>"
        f"</div>"
    )


def max_days():
    return max([DAYS_AHEAD + 1] + [c.get("days_ahead", DAYS_AHEAD) + 1 for c in enabled_configs()])


def common_i18n():
    return {
        "title": tr("Volné kurty", "Free Courts"),
        "coffee": coffee_btn(),
        "leg1": tr("1 kurt", "1 court"),
        "leg2": tr("2 kurty", "2 courts"),
        "leg3": tr("3 a více", "3+ courts"),
        "leg4": tr("číslo = počet volných kurtů · 📍 mapa", "number = free courts · 📍 map"),
        "all_hidden": tr(
            "Všechny haly jsou skryté. Vyber alespoň jednu nahoře.",
            "All venues are hidden. Select at least one above.",
        ),
    }


def build_grid(slots, day, show_later):
    step = dt.timedelta(minutes=GRID_STEP_MIN)
    now = dt.datetime.now().replace(second=0, microsecond=0)
    today_iso = now.date().isoformat()
    cells = {}
    for s in slots:
        if not s["start"].startswith(day):
            continue
        if s["free"] is False or (s["free"] is None and not show_later):
            continue
        t = dt.datetime.strptime(s["start"], "%Y-%m-%d %H:%M")
        end = dt.datetime.strptime(s["end"], "%Y-%m-%d %H:%M")
        if day == today_iso and t < now:
            continue
        while t < end:
            cells.setdefault(t.strftime("%H:%M"), {}).setdefault(s["venue"], []).append(s)
            t += step
    if day < today_iso:
        return [], {}
    day_slots = [
        s
        for s in slots
        if s["start"].startswith(day) and (day != today_iso or s["start"][11:] >= now.strftime("%H:%M"))
    ]
    t0 = min([s["start"][11:] for s in day_slots] + [GRID_DAY_FROM])
    t1 = max([s["end"][11:] for s in day_slots] + [GRID_DAY_TO])
    t = dt.datetime.strptime(t0, "%H:%M")
    t = t.replace(minute=(t.minute // GRID_STEP_MIN) * GRID_STEP_MIN)
    if day == today_iso:
        min_now = now.replace(minute=(now.minute // GRID_STEP_MIN) * GRID_STEP_MIN)
        if min_now > t:
            t = min_now
    end = dt.datetime.strptime(t1, "%H:%M")
    times = set(cells)
    while t < end:
        times.add(t.strftime("%H:%M"))
        t += step
    return sorted(times), cells


def _cell_html(lst, venue, tm):
    if not lst:
        return "none", ""
    free_now = [s for s in lst if s["free"] is True]
    later = [s for s in lst if s["free"] is None]
    n = len({s["court"] for s in free_now})
    nl = len({s["court"] for s in later})
    cls = "l3" if n >= 3 else ("l2" if n == 2 else ("l1" if n == 1 else "later"))
    label = f"<b>{n}</b>" + (f"<em>+{nl}</em>" if n and nl else "") if n else f"<b>{nl}</b>"
    items = []
    for s in sorted(lst, key=lambda s: court_key(s["court"])):
        meta = f'{s["start"][11:]}–{s["end"][11:]}'
        if s.get("price"):
            meta += f' · {s["price"]} Kč/{s.get("unit", s["block"])} min'
        if not s["free"] and s.get("opens"):
            w_cs, w_en = s["opens"]
            meta += f' · {tr("od " + w_cs, "from " + w_en)}'
        items.append(
            f'<a class="court{"" if s["free"] else " dim"}" href="{htmlmod.escape(s["link"])}" '
            f'target=_blank rel=noopener><span class=cn>{htmlmod.escape(s["court"])}</span>'
            f"<span class=cm>{meta}</span><span class=go>↗</span></a>"
        )
    head = f"<div class=ph><b>{htmlmod.escape(venue)}</b><span>{tm}</span></div>"
    return cls, f"<details><summary>{label}</summary><div class=courts>{head}{''.join(items)}</div></details>"


def _venue_head(v, maps_dict, err_reason=None):
    maps = maps_dict.get(v)
    pin = (
        f'<a class=pin href="{htmlmod.escape(maps)}" target=_blank rel=noopener '
        f'title="Otevřít v Google Mapách" data-title-en="Open in Google Maps">📍</a>'
    ) if maps else ""
    badge = ""
    if err_reason:
        r_cs, r_en = err_reason
        badge = (
            f'<span class=verr title="{htmlmod.escape(r_cs)}" '
            f'data-title-en="{htmlmod.escape(r_en)}">⚠ {tr("chyba načtení", "load error")}</span>'
        )
    return f'<th data-venue="{htmlmod.escape(v)}"><div class=vh><span>{htmlmod.escape(v)}</span>{badge}{pin}</div></th>'


def render_grid(slots, day, show_later, city_obj, sport_obj, errs=None):
    venues = venues_for(city_obj["id"], sport_obj["id"])
    maps_dict = maps_for(city_obj["id"], sport_obj["id"])
    if not venues:
        return wip_html(city_obj, sport_obj)
    verrs = venue_errors(errs, city_obj["id"], sport_obj["id"])
    times, cells = build_grid(slots, day, show_later)
    if not times:
        return f"<div class=empty>{tr('V tento den není nic volného 😕', 'No free courts on this day 😕')}</div>"
    step = dt.timedelta(minutes=GRID_STEP_MIN)
    nxt = lambda tm: (dt.datetime.strptime(tm, "%H:%M") + step).strftime("%H:%M")
    ident = lambda lst: sorted((s["court"], s["start"], s["end"]) for s in lst)
    span, tset = {}, set(times)
    for v in venues:
        for tm in times:
            if span.get((tm, v)) == 0:
                continue
            lst = cells.get(tm, {}).get(v, [])
            t2 = nxt(tm)
            if (
                lst
                and t2 in tset
                and all(s.get("block") == 2 * GRID_STEP_MIN and s["start"][11:] == tm for s in lst)
                and ident(lst) == ident(cells.get(t2, {}).get(v, []))
            ):
                span[(tm, v)], span[(t2, v)] = 2, 0
            else:
                span[(tm, v)] = 1
    head = "<tr><th class=tcol></th>" + "".join(_venue_head(v, maps_dict, verrs.get(v)) for v in venues) + "</tr>"
    rows = []
    for tm in times:
        full = tm.endswith(":00")
        tds = [f'<td class="tcol{" full" if full else ""}">{tm}</td>']
        for v in venues:
            sp = span.get((tm, v), 1)
            if sp == 0:
                continue
            cls, inner = _cell_html(cells.get(tm, {}).get(v, []), v, tm if sp == 1 else f"{tm}–{nxt(nxt(tm))}")
            rs = " rowspan=2" if sp == 2 else ""
            inner = f'<div class="blk {cls}{" hr" if sp == 2 else ""}">{inner}</div>' if inner else ""
            tds.append(f'<td data-venue="{htmlmod.escape(v)}"{rs}>{inner}</td>')
        rows.append(f'<tr data-t="{tm}"{" class=full" if full else ""}>' + "".join(tds) + "</tr>")
    cols = "<colgroup><col class=ct>" + "".join(f'<col data-venue="{htmlmod.escape(v)}">' for v in venues) + "</colgroup>"
    return f"<div class=gridwrap><table class=grid>{cols}{head}{''.join(rows)}</table></div>"


def render_list(slots, day, show_later, show_all, city_obj, sport_obj):
    if not venues_for(city_obj["id"], sport_obj["id"]):
        return wip_html(city_obj, sport_obj)
    rows = []
    for s in slots:
        if day and not s["start"].startswith(day):
            continue
        if s["free"] is False and not show_all:
            continue
        if s["free"] is None and not (show_later or show_all):
            continue
        if s["free"] is True:
            cls, txt = "st-free", tr("volno", "free")
        elif s["free"] is None:
            w_cs, w_en = s["opens"]
            cls, txt = "st-later", tr(f"od {w_cs}", f"from {w_en}")
        else:
            cls, txt = "st-busy", tr("obsazeno", "booked")
        price = f'{s["price"]} Kč / {s.get("unit", s.get("block", 30))} min' if s.get("price") else ""
        rows.append(
            f'<a class="row" data-venue="{htmlmod.escape(s["venue"])}" href="{htmlmod.escape(s["link"])}" target=_blank rel=noopener>'
            f'<span class=rt>{s["start"][11:]}–{s["end"][11:]}</span>'
            f'<span class=rv>{htmlmod.escape(s["venue"])}<small>{htmlmod.escape(s["court"])}</small></span>'
            f"<span class=rp>{price}</span><span class=\"st {cls}\">{txt}</span></a>"
        )
    empty = f"<div class=empty>{tr('Nic nenalezeno', 'Nothing found')}</div>"
    return f"<div class=list>{''.join(rows) or empty}</div>"
