# -*- coding: utf-8 -*-
"""Sdílené pomocné funkce pro parsování HTML, formulářů, časů a řazení kurtů."""

import datetime as dt
import html as htmlmod
import re

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo("Europe/Prague")
except Exception:
    TZ = None

DOW_CS = "Po Út St Čt Pá So Ne".split()
DOW_EN = "Mon Tue Wed Thu Fri Sat Sun".split()

RE_SCRIPT = re.compile(r"<script\b[^>]*>.*?</script>", re.S | re.I)
RE_INPUT = re.compile(r"<input\b[^>]*>", re.I)
RE_BUTTON = re.compile(r"<button\b([^>]*)>(.*?)</button>", re.S | re.I)
RE_LINK = re.compile(r"<a\b([^>]*)>(.*?)</a>", re.S | re.I)
RE_SELECT = re.compile(r'<select\b[^>]*name=["\']([^"\']+)["\'][^>]*>(.*?)</select>', re.S | re.I)


def parse_iso_local(s):
    d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    if d.tzinfo is None:
        return d
    if TZ:
        return d.astimezone(TZ).replace(tzinfo=None)
    y = d.year
    last_sun = lambda m: max(dt.date(y, m, x) for x in range(25, 32) if dt.date(y, m, x).weekday() == 6)
    naive = d.replace(tzinfo=None)
    summer = dt.datetime.combine(last_sun(3), dt.time(1)) <= naive < dt.datetime.combine(last_sun(10), dt.time(1))
    return naive + dt.timedelta(hours=2 if summer else 1)


def merge_intervals(iv):
    res = []
    for a, b in sorted(iv):
        if res and a <= res[-1][1]:
            res[-1] = (res[-1][0], max(res[-1][1], b))
        else:
            res.append((a, b))
    return res


def parse_duration(s, default_h):
    try:
        h, m, sec = (int(x) for x in str(s).split(":"))
        return dt.timedelta(hours=h, minutes=m, seconds=sec)
    except Exception:
        return dt.timedelta(hours=default_h)


def format_when(t, now):
    t = max(t, now)
    if t - now < dt.timedelta(minutes=1):
        return ("právě teď", "right now")
    if t.date() == now.date():
        return (f"dnes {t:%H:%M}", f"today {t:%H:%M}")
    if t.date() == now.date() + dt.timedelta(days=1):
        return (f"zítra {t:%H:%M}", f"tomorrow {t:%H:%M}")
    return (
        f'{"po út st čt pá so ne".split()[t.weekday()]} {t:%d.%m. %H:%M}',
        f'{DOW_EN[t.weekday()]} {t:%d/%m %H:%M}',
    )


def clean_txt(s):
    return re.sub(r"\s+", " ", htmlmod.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def court_key(c):
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", c)]


def normalize_court_name(name):
    return re.sub(r"(?i)(?:badminton|tenis|squash|padel)\s+kurt\s*č?\.?\s*", "Kurt ", name).strip()


def form_fields(html):
    """Všechna pole ASP.NET formuláře: <input> (kromě tlačítek) + <select> (vybraná hodnota)."""
    clean = RE_SCRIPT.sub("", html)
    out = {}
    for tag in RE_INPUT.findall(clean):
        n = re.search(r'\bname=["\']([^"\']+)["\']', tag, re.I)
        if not n:
            continue
        t = re.search(r'\btype=["\']([^"\']+)["\']', tag, re.I)
        if t and t.group(1).lower() in ("submit", "button", "image", "checkbox", "radio"):
            continue
        v = re.search(r'\bvalue=["\']([^"\']*)["\']', tag, re.I)
        out[htmlmod.unescape(n.group(1))] = htmlmod.unescape(v.group(1)) if v else ""
    for m in RE_SELECT.finditer(clean):
        opts = re.findall(r'<option\b([^>]*)value=["\']([^"\']*)["\']', m.group(2), re.I)
        sel = [v for a, v in opts if "selected" in a.lower()] or [v for a, v in opts[:1]]
        if sel:
            out[htmlmod.unescape(m.group(1))] = htmlmod.unescape(sel[0])
    return out
