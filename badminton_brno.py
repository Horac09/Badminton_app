#!/usr/bin/env python3
"""
Volné kurty - přehled volných sportovišť (více měst a sportů)
  * TJ Tesla (Reenio)
  * Xarena Slatina (Bizzy / e-rezervace.cz)
  * Badminton Líšeň (Bizzy / e-rezervace.cz)
  * Badminton Jehnice (Bizzy / e-rezervace.cz)
  * Centrum Viktoria (Clubspire timeline – Badminton, Squash, Beach)
  * Kuklenská (Clubspire timeline)
  * Ivanovice (Memberzone – rozpis: Badminton, Ping-pong)
  * Hala Sprint (Memberzone – Sportoviste.aspx)
  * Fit4All (online-rezervace?date=…&activity=…)
  * Club Classic (rezervace.clubclassic.cz/index.php?page=day_overview&id=…&date=…)

Spuštění:
    pip install requests tzdata pillow
    python badminton_brno.py                             # lokální web (http://localhost:8765)
    python badminton_brno.py --host 0.0.0.0              # web dostupný i z mobilu na stejné Wi-Fi
    python badminton_brno.py --cli                       # výpis volných slotů do konzole
    python badminton_brno.py --cli --city brno --sport pingpong
    python badminton_brno.py --export site               # statický web pro GitHub Pages (github.io)
    python badminton_brno.py --dump-memberzone +1 --sport pingpong
"""
import argparse, json, os, re, shutil, struct, subprocess, tempfile, threading, time, html as htmlmod, datetime as dt
from concurrent.futures import ThreadPoolExecutor, as_completed
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn
from urllib.parse import urlparse, parse_qs, urlencode
import requests

def _prepare_icons(src_icon, out_dir):
    """Připraví ikony pro PWA výhradně ze zdrojového souboru icon.png."""
    if not os.path.isfile(src_icon):
        return [], "#079948"
    bg_hex = "#079948"
    try:
        from PIL import Image
        im = Image.open(src_icon).convert("RGBA")
        bg = im.getpixel((0, 0))
        bg_hex = f"#{bg[0]:02x}{bg[1]:02x}{bg[2]:02x}"
        icons = []
        for sz in (192, 512):
            fname = f"icon-{sz}.png"
            canvas = Image.new("RGBA", (sz, sz), bg)
            inner = int(round(sz * 0.82))
            resized = im.resize((inner, inner), Image.Resampling.LANCZOS)
            off = (sz - inner) // 2
            canvas.paste(resized, (off, off), resized)
            canvas.save(os.path.join(out_dir, fname))
            icons.append({"src": fname, "sizes": f"{sz}x{sz}", "type": "image/png", "purpose": "any maskable"})
        return icons, bg_hex
    except Exception:
        shutil.copyfile(src_icon, os.path.join(out_dir, "icon.png"))
        sizes = "512x512"
        with open(src_icon, "rb") as f:
            hdr = f.read(24)
        if hdr[:8] == b"\x89PNG\r\n\x1a\n":
            w, h = struct.unpack(">II", hdr[16:24])
            sizes = f"{w}x{h}"
        return [{"src": "icon.png", "sizes": sizes, "type": "image/png", "purpose": "any maskable"}], bg_hex

# ---------------------------------------------------------------- KONFIGURACE
BUY_ME_A_COFFEE_URL = "https://buymeacoffee.com/horac09"  # prázdné "" = tlačítko se skryje

REFRESH_MIN = 15              # obnova dat na pozadí (min)
NIGHT_PAUSE = (0, 6)          # mezi 00:00 a 06:00 neobnovovat na pozadí (None = vypnout)
MANUAL_COOLDOWN_SEC = 60      # minimální rozestup mezi ručním kliknutím na Obnovit
DAYS_AHEAD = 14               # kolik dní dopředu načítat (výchozí)
MAX_WORKERS = 8               # max. souběžných vláken napříč různými servery (1 doména = vždy max 1 spojení)
PER_HOST = 1                  # max. 1 souběžné spojení na jeden web
TIMEOUT = (8, 22)             # (connect, read) timeout v sekundách
RETRIES = 2                   # kolikrát zkusit den znovu při resetu spojení
MAX_FAILS_IN_ROW = 2          # po tolika neúspěšných dnech za sebou web v tomto kole vzdáme
GRID_STEP_MIN = 30            # řádek mřížky = 30 min
GRID_DAY_FROM = "07:00"       # mřížka vždy ukáže aspoň tento rozsah (i bez volných termínů)
GRID_DAY_TO = "22:00"

# --- Nabídka měst v horní liště (první je výchozí)
CITIES = [
    {"id": "brno",       "cs": "Brno",             "en": "Brno"},
    {"id": "praha",      "cs": "Praha",            "en": "Prague"},
    {"id": "ostrava",    "cs": "Ostrava",          "en": "Ostrava"},
    {"id": "plzen",      "cs": "Plzeň",            "en": "Pilsen"},
    {"id": "olomouc",    "cs": "Olomouc",          "en": "Olomouc"},
    {"id": "zlin",       "cs": "Zlín",             "en": "Zlín"},
    {"id": "hradec",     "cs": "Hradec Králové",   "en": "Hradec Králové"},
    {"id": "budejovice", "cs": "České Budějovice", "en": "České Budějovice"},
]

# --- Nabídka sportů v horní liště (první je výchozí)
SPORTS = [
    {"id": "badminton", "icon": "🏸", "cs": "Badminton",     "en": "Badminton"},
    {"id": "squash",    "icon": "⚫", "cs": "Squash",        "en": "Squash"},
    {"id": "tenis",     "icon": "🎾", "cs": "Tenis",         "en": "Tennis"},
    {"id": "padel",     "icon": "🥎", "cs": "Padel",         "en": "Padel"},
    {"id": "beach",     "icon": "🏐", "cs": "Beachvolejbal", "en": "Beach Volleyball"},
    {"id": "pingpong",  "icon": "🏓", "cs": "Stolní tenis",  "en": "Table Tennis"},
]

# --- Reenio
VENUES = [
    {
        "city": "brno",
        "sport": "badminton",
        "name": "TJ Tesla",
        "maps": "https://maps.app.goo.gl/5XapA5iQAs23Rf2D7",
        "base": "https://tjteslabrno.reenio.cz",
        "section": "/cs/view/lesna-f1/sportovni-hala-f290/badminton-f292",
        "delay": 0.2,
        "enabled": True,
        "resources": {
            105438: ("Badminton I", "badminton-i-sportovni-hala-badminton-hriste-i-r105438"),
            105439: ("Badminton II", "badminton-ii-sportovni-hala-badminton-hriste-ii-r105439"),
        },
    },
]

# --- Bizzy / e-rezervace.cz
BIZZY = [
    {
        "city": "brno",
        "sport": "badminton",
        "name": "Xarena Slatina",
        "maps": "https://maps.app.goo.gl/ekHmvTmJoYa74KTz5",
        "url": "https://xarena.e-rezervace.cz/Branch/pages/Schedule.faces",
        "service_id": "40106",
        "days_ahead": 14,
        "parallel": 1,
        "delay": 0.25,
        "enabled": True,
        "cookie": "",
    },
    {
        "city": "brno",
        "sport": "badminton",
        "name": "Badminton Líšeň",
        "maps": "https://maps.app.goo.gl/P7ACjNErnbhzUGvd9",
        "url": "https://badmintonlisen.e-rezervace.cz/Branch/pages/Schedule.faces",
        "service_id": "41439",
        "days_ahead": 14,
        "parallel": 1,
        "delay": 0.25,
        "enabled": True,
        "cookie": "",
    },
    {
        "city": "brno",
        "sport": "badminton",
        "name": "Badminton Jehnice",
        "maps": "https://maps.app.goo.gl/ZSatWdDgwa9md1QAA",
        "url": "https://badminton-jehnice.e-rezervace.cz/Branch/pages/Schedule.faces",
        "service_id": "40001",
        "days_ahead": 14,
        "parallel": 1,
        "delay": 0.25,
        "enabled": True,
        "cookie": "",
    },
]

# --- Clubspire timeline (Viktoria, Kuklenská, a další kluby v ČR na *.clubspire.cz)
#   sport_index = None -> zjistí se automaticky ze stránky podle "sport_name"
CLUBSPIRE = [
    {
        "city": "brno",
        "sport": "badminton",
        "name": "Centrum Viktoria",
        "maps": "https://maps.app.goo.gl/JddTpoGSQcCJxsYu8",
        "base": "https://rezervace.centrumviktoria.cz:18443",
        "sport_name": "Badminton",
        "sport_index": 1,
        "sport_count": 5,
        "days_ahead": 14,
        "parallel": 1,
        "delay": 0.75,
        "enabled": True,
    },
    {
        "city": "brno",
        "sport": "squash",
        "name": "Centrum Viktoria",
        "maps": "https://maps.app.goo.gl/JddTpoGSQcCJxsYu8",
        "base": "https://rezervace.centrumviktoria.cz:18443",
        "sport_name": "Squash",
        "sport_index": 0,
        "sport_count": 5,
        "days_ahead": 14,
        "parallel": 1,
        "delay": 0.75,
        "enabled": True,
    },
    {
        "city": "brno",
        "sport": "beach",
        "name": "Centrum Viktoria",
        "maps": "https://maps.app.goo.gl/JddTpoGSQcCJxsYu8",
        "base": "https://rezervace.centrumviktoria.cz:18443",
        "sport_name": "Beach 1-5",
        "sport_index": 2,
        "sport_count": 5,
        "days_ahead": 14,
        "parallel": 1,
        "delay": 0.75,
        "enabled": True,
    },
    {
        "city": "brno",
        "sport": "badminton",
        "name": "Kuklenská",
        "maps": "https://maps.app.goo.gl/bTSvdZsgowqxTm9M6",
        "base": "https://kuklenska.clubspire.cz",
        "sport_name": "Badminton",
        "sport_index": 0,
        "sport_count": 1,
        "extra": {"check_all": "on"},
        "block": 60,
        "days_ahead": 14,
        "parallel": 1,
        "delay": 0.75,
        "enabled": True,
    },
]
VIKTORIA = CLUBSPIRE[0]

# --- Memberzone rozpis (Ivanovice, …)
MEMBERZONE = [
    {
        "city": "brno",
        "sport": "badminton",
        "name": "Ivanovice",
        "maps": "https://maps.app.goo.gl/wHpfAQUA6p9YnEr79",
        "url": "https://memberzone.cz/ivanovice/",
        "sport_name": "Badminton",
        "sport_button": "BTN5",
        "days_ahead": 14,
        "parallel": 1,
        "delay": 0.25,
        "enabled": True,
    },
    {
        "city": "brno",
        "sport": "pingpong",
        "name": "Ivanovice",
        "maps": "https://maps.app.goo.gl/wHpfAQUA6p9YnEr79",
        "url": "https://memberzone.cz/ivanovice/",
        "sport_name": "Ping-pong",
        "sport_button": "BTN3",
        "days_ahead": 14,
        "parallel": 1,
        "delay": 0.25,
        "enabled": True,
    },
    {
        "city": "brno",
        "sport": "squash",
        "name": "Ivanovice",
        "maps": "https://maps.app.goo.gl/wHpfAQUA6p9YnEr79",
        "url": "https://memberzone.cz/ivanovice/",
        "sport_name": "Squash",
        "sport_button": "BTN4",
        "days_ahead": 14,
        "parallel": 1,
        "delay": 0.25,
        "enabled": False,
    },
]

# --- Memberzone Sportoviste.aspx (týdenní přehled volných začátků)
SPORTOVISTE = [
    {
        "city": "brno",
        "sport": "badminton",
        "name": "Hala Sprint",
        "maps": "https://maps.app.goo.gl/NgLHT3WhJdYyYNEb8",
        "url": "https://memberzone.cz/sprint_tenis/Sportoviste.aspx?ID_Sportoviste=3&NAZEV=Badminton+hala",
        "days_ahead": 14,
        "delay": 0.25,
        "enabled": True,
    },
    {
        "city": "brno",
        "sport": "tenis",
        "name": "Hala Sprint",
        "maps": "https://maps.app.goo.gl/NgLHT3WhJdYyYNEb8",
        "url": "https://memberzone.cz/sprint_tenis/Sportoviste.aspx?ID_Sportoviste=1&NAZEV=Tenis+hala",
        "days_ahead": 14,
        "delay": 0.25,
        "enabled": True,
    },
]

# --- Fit4All (obyčejná stránka: /cs/online-rezervace?date=YYYY-MM-DD&activity=...)
FIT4ALL = [
    {
        "city": "brno",
        "sport": "badminton",
        "name": "Fit4All",
        "maps": "https://maps.app.goo.gl/iT1ABDjMrc2Z9n3B6",
        "url": "https://www.fit4all.cz/cs/online-rezervace",
        "activity": "6",
        "days_ahead": 14,
        "parallel": 2,
        "delay": 0.25,
        "enabled": True,
    },
    {
        "city": "brno",
        "sport": "tenis",
        "name": "Fit4All",
        "maps": "https://maps.app.goo.gl/iT1ABDjMrc2Z9n3B6",
        "url": "https://www.fit4all.cz/cs/online-rezervace",
        "activity": "7",
        "days_ahead": 14,
        "parallel": 2,
        "delay": 0.25,
        "enabled": True,
    },
]

# --- Club Classic (rezervace.clubclassic.cz/index.php?page=day_overview&id=...&date=YYYY-MM-DD)
CLUBCLASSIC = [
    {
        "city": "brno",
        "sport": "badminton",
        "name": "Club Classic",
        "maps": "https://maps.app.goo.gl/An6Ys4m3gGafoq4L9",
        "url": "https://rezervace.clubclassic.cz/index.php",
        "activity_id": "29",          # zima 29 / léto 22 (client umí přepnout automaticky dle menu)
        "sport_label": "Badminton",
        "days_ahead": 14,
        "parallel": 1,
        "delay": 1.0,
        "enabled": False,
    },
    {
        "city": "brno",
        "sport": "tenis",
        "name": "Club Classic",
        "maps": "https://maps.app.goo.gl/An6Ys4m3gGafoq4L9",
        "url": "https://rezervace.clubclassic.cz/index.php",
        "activity_id": "28",          # zima 28 / léto 24
        "sport_label": "Tenis",
        "days_ahead": 14,
        "parallel": 1,
        "delay": 1.0,
        "enabled": False,
    },
    {
        "city": "brno",
        "sport": "pingpong",
        "name": "Club Classic",
        "maps": "https://maps.app.goo.gl/An6Ys4m3gGafoq4L9",
        "url": "https://rezervace.clubclassic.cz/index.php",
        "activity_id": "31",          # zima 31 / léto 20
        "sport_label": "Ping pong",
        "days_ahead": 14,
        "parallel": 1,
        "delay": 1.0,
        "enabled": False,
    },
    {
        "city": "brno",
        "sport": "padel",
        "name": "Club Classic",
        "maps": "https://maps.app.goo.gl/An6Ys4m3gGafoq4L9",
        "url": "https://rezervace.clubclassic.cz/index.php",
        "activity_id": "33",          # zima 33 / léto 26
        "sport_label": "Paddle tenis",
        "days_ahead": 14,
        "parallel": 1,
        "delay": 1.0,
        "enabled": False,
    },
    {
        "city": "brno",
        "sport": "beach",
        "name": "Club Classic",
        "maps": "https://maps.app.goo.gl/An6Ys4m3gGafoq4L9",
        "url": "https://rezervace.clubclassic.cz/index.php",
        "activity_id": "21",          # pouze letní sezóna (id=21)
        "sport_label": "Beach volejbal",
        "days_ahead": 14,
        "parallel": 1,
        "delay": 1.0,
        "enabled": False,
    },
]

_ALL_CFG = [c for c in (VENUES + BIZZY + CLUBSPIRE + MEMBERZONE + SPORTOVISTE + FIT4ALL + CLUBCLASSIC)
            if c.get("enabled", True)]

def venues_for(city, sport):
    seen, out = set(), []
    for c in _ALL_CFG:
        if c.get("city", "brno") == city and c.get("sport", "badminton") == sport and c["name"] not in seen:
            seen.add(c["name"])
            out.append(c["name"])
    return out

def maps_for(city, sport):
    return {c["name"]: c.get("maps", "") for c in _ALL_CFG
            if c.get("city", "brno") == city and c.get("sport", "badminton") == sport}

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36")

_host_locks = {}
_host_locks_guard = threading.Lock()
def host_slot(url_or_host, n=PER_HOST):
    host = urlparse(url_or_host).hostname or url_or_host
    with _host_locks_guard:
        return _host_locks.setdefault(host, threading.BoundedSemaphore(n))

_CLIENT_POOL = {}
_pool_lock = threading.Lock()

def get_client(key, factory):
    with _pool_lock:
        c = _CLIENT_POOL.get(key)
        if c is None:
            c = _CLIENT_POOL[key] = factory()
        return c

def reset_client(key, factory):
    with _pool_lock:
        c = _CLIENT_POOL[key] = factory()
        return c

CONN_ERRORS = (requests.ConnectionError, requests.exceptions.ChunkedEncodingError)

def _short(e):
    s = str(e)
    m = re.search(r"(\w+Error)\((\d+),\s*'([^']+)'", s)
    if m:
        hint = " – spojení blokuje síť (VPN/firewall?)" if m.group(2) == "10054" else ""
        return f"{m.group(1)} {m.group(2)}: {m.group(3)}{hint}"
    return (e.__class__.__name__ + ": " + s)[:200]

def fetch_days(client_key, make_client, fetch, items, label, delay=0.0, fmt_item=None):
    """Stáhne dny znovupoužitým klientem; při timeoutu okamžitě přeskočí zbytek (šetrné k serveru)."""
    client = get_client(client_key, make_client)
    out, errs = [], []
    fails_in_row = 0
    for i, item in enumerate(items):
        tag = fmt_item(item) if fmt_item else f"{item:%d.%m.}"
        ok = False
        timed_out = False
        for attempt in range(1, RETRIES + 1):
            try:
                out.append(fetch(client, item))
                ok = True
                break
            except requests.Timeout as e:
                reset_client(client_key, make_client)
                rem = len(items) - i - 1
                extra = f" – zbylých {rem} dní v tomto kole přeskočeno" if rem else ""
                errs.append(f"{label} {tag}: {_short(e)}{extra}")
                timed_out = True
                break
            except CONN_ERRORS as e:
                if attempt == RETRIES:
                    errs.append(f"{label} {tag}: {_short(e)} (po {RETRIES} pokusech)")
                else:
                    time.sleep(2.0 * attempt)
                    client = reset_client(client_key, make_client)
            except Exception as e:
                errs.append(f"{label} {tag}: {_short(e)}")
                client = reset_client(client_key, make_client)
                break
        if timed_out:
            break
        fails_in_row = 0 if ok else fails_in_row + 1
        if fails_in_row >= MAX_FAILS_IN_ROW and i + 1 < len(items):
            errs.append(f"{label}: {MAX_FAILS_IN_ROW} položky za sebou selhaly – zbylých "
                        f"{len(items) - i - 1} v tomto kole přeskočeno")
            break
        if delay and i + 1 < len(items):
            time.sleep(delay)
    return out, errs

_RE_SCRIPT = re.compile(r"<script\b[^>]*>.*?</script>", re.S | re.I)
_RE_INPUT = re.compile(r"<input\b[^>]*>", re.I)
_RE_BUTTON = re.compile(r"<button\b([^>]*)>(.*?)</button>", re.S | re.I)
_RE_LINK = re.compile(r"<a\b([^>]*)>(.*?)</a>", re.S | re.I)
_RE_SELECT = re.compile(r'<select\b[^>]*name=["\']([^"\']+)["\'][^>]*>(.*?)</select>', re.S | re.I)

def form_fields(html):
    """Všechna pole ASP.NET formuláře: <input> (kromě tlačítek) + <select> (vybraná hodnota)."""
    clean = _RE_SCRIPT.sub("", html)
    out = {}
    for tag in _RE_INPUT.findall(clean):
        n = re.search(r'\bname=["\']([^"\']+)["\']', tag, re.I)
        if not n:
            continue
        t = re.search(r'\btype=["\']([^"\']+)["\']', tag, re.I)
        if t and t.group(1).lower() in ("submit", "button", "image", "checkbox", "radio"):
            continue
        v = re.search(r'\bvalue=["\']([^"\']*)["\']', tag, re.I)
        out[htmlmod.unescape(n.group(1))] = htmlmod.unescape(v.group(1)) if v else ""
    for m in _RE_SELECT.finditer(clean):
        opts = re.findall(r'<option\b([^>]*)value=["\']([^"\']*)["\']', m.group(2), re.I)
        sel = [v for a, v in opts if "selected" in a.lower()] or [v for a, v in opts[:1]]
        if sel:
            out[htmlmod.unescape(m.group(1))] = htmlmod.unescape(sel[0])
    return out

# ---------------------------------------------------------------- ADAPTÉR REENIO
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
        fields = {"date": date, "viewMode": "7-days", "page": 0,
                  "filter.pseudoTerm.resourceIds[0]": resource_id,
                  "includeColors": "false", "findNearestAvailable": "false"}
        files = {k: (None, str(v)) for k, v in fields.items()}
        url = self.v["base"] + "/cs/api/Term/List"
        r = self.s.post(url, files=files, headers=self._headers(slug, date), timeout=TIMEOUT)
        if r.status_code in (400, 401, 403):
            self.s.cookies.clear(); self._init_session(slug)
            r = self.s.post(url, files=files, headers=self._headers(slug, date), timeout=TIMEOUT)
        r.raise_for_status()
        return r.json()

# ---------------------------------------------------------------- ADAPTÉR BIZZY / E-REZERVACE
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
        m = (re.search(r'name="javax\.faces\.ViewState"[^>]*value="([^"]+)"', html) or
             re.search(r'value="([^"]+)"[^>]*name="javax\.faces\.ViewState"', html))
        return m.group(1) if m else None

    def _learn_from_html(self, html):
        self.initial_service_ok = False
        for m in re.finditer(r'<select[^>]*name="(scheduleNavigForm:j_id\d+)"(.*?)</select>', html, re.S):
            body = m.group(2)
            if f'value="{self.c["service_id"]}"' in body:
                self.select_name = m.group(1)
                opt = re.search(rf'<option\b[^>]*value="{re.escape(self.c["service_id"])}"[^>]*>', body)
                opts = re.findall(r'<option\b', body, re.I)
                self.initial_service_ok = bool(opt and ("selected" in opt.group(0).lower() or len(opts) == 1))
                break
        extra = []
        cal = re.search(r'schedule_calendar.{0,3000}?A4J\.AJAX\.Submit\([^)]*?(scheduleNavigForm:j_id\d+)', html, re.S)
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
        if (self.first_html and self.initial_service_ok
                and self._returned_date(self.first_html) == date
                and self._has_schedule(self.first_html)):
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
        r = self.s.post(self.c["url"], data=data, timeout=TIMEOUT, headers={
            "Accept": "*/*", "Origin": self.origin, "Referer": self.c["url"],
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"})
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
                info = got if got else ("rozvrh bez data" if self._has_schedule(html)
                                        else f"bez rozvrhu, {len(html)} znaků")
                tried.append(f"{sid.split(':')[1]}({offset:+d}){'+nová session' if fresh else ''} -> {info}")
        raise RuntimeError(f'{self.c["name"]} nevrátila den {date:%d.%m.%Y} (zkoušeno: {"; ".join(tried)})')

# ---------------------------------------------------------------- ADAPTÉR CLUBSPIRE (Viktoria, Kuklenská, …)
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
        m = (re.search(r'name="_csrf"[^>]*value="([^"]+)"', html) or
             re.search(r'value="([^"]+)"[^>]*name="_csrf"', html) or
             re.search(r'<meta[^>]*name="_csrf"[^>]*content="([^"]+)"', html) or
             re.search(r'<meta[^>]*content="([^"]+)"[^>]*name="_csrf"', html))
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
                txt = re.sub(r'^.*?>', "", txt).strip()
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
            raise RuntimeError(f"nenašel jsem sport „{self.c.get('sport_name')}“ (nalezeno: "
                               f"{', '.join(f'{k}={v}' for k, v in sorted(self.sports.items())) or 'nic'})")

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
        return self.s.post(self.c["base"] + "/timeline/day", data=data, timeout=TIMEOUT, headers={
            "Accept": "*/*", "Origin": self.c["base"], "Referer": self.c["base"] + "/timeline/day",
            "X-Ajax-call": "true", "X-Requested-With": "XMLHttpRequest",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"})

    def fetch(self, date):
        r = self._post(date)
        if r.status_code in (401, 403):
            self._new_session()
            r = self._post(date)
        r.raise_for_status()
        self.csrf = self._csrf(r.text) or self.csrf
        return r.text

ViktoriaClient = ClubspireClient

# ---------------------------------------------------------------- ADAPTÉR MEMBERZONE ROZPIS (Ivanovice)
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
        r = self.s.post(self.c["url"], data=f, timeout=(8, 25), headers={
            "origin": "https://memberzone.cz", "referer": self.c["url"],
            "content-type": "application/x-www-form-urlencoded"})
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
        clean = _RE_SCRIPT.sub("", html)
        want = re.sub(r"\s+", " ", (sport or "")).strip().lower()
        want_btn = (sport_button or "").strip()
        controls = []  # (name, label, params_dict, desc)

        for tag in _RE_INPUT.findall(clean):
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

        for m in _RE_BUTTON.finditer(clean):
            attrs, inner = m.groups()
            nm = re.search(r'\bname=["\']([^"\']+)["\']', attrs, re.I)
            vm = re.search(r'\bvalue=["\']([^"\']*)["\']', attrs, re.I)
            ocm = re.search(r'\bonclick=["\']([^"\']*)["\']', attrs, re.I)
            name = htmlmod.unescape(nm.group(1)) if nm else ""
            val = htmlmod.unescape(vm.group(1)) if vm else ""
            oc = ocm.group(1) if ocm else ""
            label = _clean_txt(inner) or val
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

        for m in _RE_LINK.finditer(clean):
            attrs, inner = m.groups()
            hm = re.search(r'\bhref=["\']([^"\']*)["\']', attrs, re.I)
            ocm = re.search(r'\bonclick=["\']([^"\']*)["\']', attrs, re.I)
            href = hm.group(1) if hm else ""
            oc = ocm.group(1) if ocm else ""
            pb = cls._postback_pair(href) or cls._postback_pair(oc)
            if not pb:
                continue
            label = _clean_txt(inner)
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
            raise RuntimeError(f"sport „{self.c['sport_name']}“ nebyl na stránce nalezen "
                               f"(tlačítka/odkazy: {', '.join(found) or 'žádné'})")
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
            m = (re.search(rf'name=["\']{field}["\'][^>]*value=["\'](\d{{1,2}})\.(\d{{1,2}})\.(\d{{4}})["\']', html, re.I) or
                 re.search(rf'value=["\'](\d{{1,2}})\.(\d{{1,2}})\.(\d{{4}})["\'][^>]*name=["\']{field}["\']', html, re.I))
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
            self.DP + "$DDD$C": (f"{{{q}visibleDate{q}:{q}{us(vis)}{q},{q}initialVisibleDate{q}:{q}{us(prev)}{q},"
                                 f"{q}selectedDates{q}:[{q}{us(date)}{q}]}}"),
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
                self._new_session(); self._init_session()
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
        raise RuntimeError(f"Memberzone neukázal {date:%d.%m.%Y} (zkoušeno: {'; '.join(self.tried)})"
                           + (f" – server: {detail}" if detail else ""))

# ---------------------------------------------------------------- ADAPTÉR MEMBERZONE SPORTOVISTE (Hala Sprint)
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
        r = self.s.post(self.c["url"], data=f, timeout=(8, 25), headers={
            "origin": "https://memberzone.cz", "referer": self.c["url"],
            "content-type": "application/x-www-form-urlencoded"})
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

# ---------------------------------------------------------------- ADAPTÉR FIT4ALL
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
            raise RuntimeError(f"stránka bez rozvrhu (HTTP {r.status_code}, {len(r.text)} znaků, "
                               f"titulek: {title.group(1)[:80] if title else '–'}, adresa: {r.url})")
        return r.text

# ---------------------------------------------------------------- ADAPTÉR CLUB CLASSIC
class ClubClassicClient:
    _resolved_ids = {}
    _shared_sessions = {}
    _shared_lock = threading.Lock()

    def __init__(self, cfg=None):
        self.c = cfg or CLUBCLASSIC[0]
        u = urlparse(self.c["url"])
        self.root_url = f"{u.scheme}://{u.netloc}/"
        key = (self.c["url"], self.c.get("sport_label", ""))
        self.activity_id = self._resolved_ids.get(key) or str(self.c["activity_id"])
        self._checked_menu = False
        self.last_error_html = ""
        self._init_shared_state()

    def _init_shared_state(self, reset=False):
        with self._shared_lock:
            st = self._shared_sessions.get(self.root_url)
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
                    "last_url": self.root_url,
                    "use_curl": False,
                    "cookie_file": None,
                    "last_req_ts": 0.0,
                }
                self._shared_sessions[self.root_url] = st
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
            reason = _clean_txt(title.group(1)) if title else "403 Forbidden"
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
        items = re.findall(r'page=day_overview(?:&amp;|&)id=(\d+)[^>]*>.*?<span[^>]*>([^<]+)</span>',
                           menu.group(1), re.S | re.I)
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
            reason = _clean_txt(title.group(1)) if title else f"HTTP {code}"
            raise RuntimeError(f"HTTP {code} ({reason}) pro {url}")
        if self._sync_season_id(html):
            url = self.day_url(date)
            code, html, final_url = self._raw_get(url, referer=final_url)
            if code >= 400:
                raise RuntimeError(f"HTTP {code} po přepnutí sezónního ID pro {url}")
        self._st["last_url"] = final_url or url
        if "denni-prehled" not in html and "<table" not in html.lower():
            title = re.search(r"<title>\s*(.*?)\s*</title>", html, re.S | re.I)
            raise RuntimeError(f"stránka bez tabulky rozvrhu (HTTP {code}, {len(html)} znaků, "
                               f"titulek: {title.group(1)[:80] if title else '–'})")
        return html

# ---------------------------------------------------------------- POMOCNÉ & PŘEKLADY (CZ / EN)
try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo("Europe/Prague")
except Exception:
    TZ = None

def _dt(s):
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

def _merge(iv):
    res = []
    for a, b in sorted(iv):
        if res and a <= res[-1][1]:
            res[-1] = (res[-1][0], max(res[-1][1], b))
        else:
            res.append((a, b))
    return res

def _dur(s, default_h):
    try:
        h, m, sec = (int(x) for x in str(s).split(":"))
        return dt.timedelta(hours=h, minutes=m, seconds=sec)
    except Exception:
        return dt.timedelta(hours=default_h)

DOW_CS = "Po Út St Čt Pá So Ne".split()
DOW_EN = "Mon Tue Wed Thu Fri Sat Sun".split()

def _when(t, now):
    t = max(t, now)
    if t - now < dt.timedelta(minutes=1):
        return ("právě teď", "right now")
    if t.date() == now.date():
        return (f"dnes {t:%H:%M}", f"today {t:%H:%M}")
    if t.date() == now.date() + dt.timedelta(days=1):
        return (f"zítra {t:%H:%M}", f"tomorrow {t:%H:%M}")
    return (f'{"po út st čt pá so ne".split()[t.weekday()]} {t:%d.%m. %H:%M}',
            f'{DOW_EN[t.weekday()]} {t:%d/%m %H:%M}')

def _t(cs, en):
    return f'<span data-en="{htmlmod.escape(en)}">{htmlmod.escape(cs)}</span>'

def _wip_html(city_obj, sport_obj):
    c_cs, c_en = city_obj["cs"], city_obj["en"]
    s_cs, s_en = sport_obj["cs"], sport_obj["en"]
    return (
        f'<div class=wip>'
        f'<div class=wip-ico>🛠️</div>'
        f'<h2>{_t("Na přidání tohoto sportoviště usilovně pracujeme!", "We’re actively working on adding this!")}</h2>'
        f'<p>{_t(f"Pro kombinaci {c_cs} · {s_cs} zatím nemáme napojené rezervační systémy, ale už na tom makáme. Jakmile haly přidáme, objeví se automaticky tady v přehledu.", f"Booking systems for {c_en} · {s_en} aren’t connected yet, but we’re hard at work on it. As soon as the venues are ready, they will appear right here.")}</p>'
        f'<p class=wip-sub>{_t("Díky za trpělivost – ať to na kurtu dobře padá! 🏸🎾", "Thanks for your patience—have a great game! 🏸🎾")}</p>'
        f'</div>'
    )

# ---------------------------------------------------------------- PARSER Reenio
def parse_terms(data, now=None):
    now = (now or dt.datetime.now()).replace(second=0, microsecond=0)
    out = []
    fmt = lambda x: x.strftime("%Y-%m-%d %H:%M")
    for ev in (data.get("data") or {}).get("events", []):
        w0, w1 = _dt(ev["start"]), _dt(ev["end"])
        step = dt.timedelta(minutes=ev.get("reservationIntervalSize") or 30)
        busy = [(_dt(r["start"]), _dt(r["end"])) for r in ev.get("reservations") or []]
        for lst in (ev.get("collisions") or {}).values():
            busy += [(_dt(c["start"]), _dt(c["end"])) for c in lst or []]
        busy = _merge([(a, b) for a, b in set(busy) if a < w1 and b > w0])
        price = (ev.get("priceVariants") or [{}])[0].get("price")
        open_before = _dur(ev.get("reservationOpenDate"), 240)
        due_before = _dur(ev.get("reservationDueDate"), 1)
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
                free, opens = None, _when(b0 - open_before, now)
            out.append({"start": fmt(b0), "end": fmt(b1), "free": free, "opens": opens,
                        "price": price, "block": int(step.total_seconds() // 60)})
    return out

# ---------------------------------------------------------------- PARSER Bizzy / e-rezervace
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
    sd = re.search(r'var scheduleData\s*=\s*', html)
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
            out.append({"court": court.strip().capitalize(), "start": b0.strftime("%Y-%m-%d %H:%M"),
                        "end": (b0 + dt.timedelta(minutes=step_min)).strftime("%Y-%m-%d %H:%M"),
                        "free": (c, r) not in busy, "opens": None, "price": None, "block": step_min})
    return out

# ---------------------------------------------------------------- PARSER Clubspire (Viktoria, Kuklenská, …)
_VK_CELL = re.compile(
    r'<td class="([^"]*)"[^>]*>\s*<div class=\'holder\'>\s*<a class=\'book ajax_popup_trigger\'\s+'
    r'href=\'([^\']*reservationStartTime/(\d{4}-\d\d-\d\dT\d\d:\d\d)[^\']*)\'(.*?)</td>', re.S)

def parse_clubspire(html, now=None, block=None):
    now = (now or dt.datetime.now()).replace(second=0, microsecond=0)
    out = []
    for m in _VK_CELL.finditer(html):
        cls, href, start, rest = m.groups()
        court = re.search(r"lesson_description'>\s*([^<]+?)\s*<", rest)
        price = re.search(r"<strong>(\d+)\s*Kč</strong>\s*/(\d+)\s*min", rest)
        b0 = dt.datetime.strptime(start, "%Y-%m-%dT%H:%M")
        if b0 < now:
            continue
        unit = int(price.group(2)) if price else 30
        blk = block or unit
        c = cls.split()
        free = "can_book" in c and not any(x.startswith("full") for x in c)
        out.append({"court": court.group(1) if court else "?", "start": b0.strftime("%Y-%m-%d %H:%M"),
                    "end": (b0 + dt.timedelta(minutes=blk)).strftime("%Y-%m-%d %H:%M"),
                    "free": free, "opens": None, "block": blk, "unit": unit,
                    "price": int(price.group(1)) if price else None})
    return out

parse_viktoria = parse_clubspire

# ---------------------------------------------------------------- PARSER Memberzone rozpis (Ivanovice)
_MZ_ROW = re.compile(r'<tr\b[^>]*id=["\'][^"\']*RADEK_DAY_\d+["\'][^>]*>\s*<t[dh]\b[^>]*>(.*?)</t[dh]>(.*?)</tr>', re.S | re.I)
_MZ_TD = re.compile(r'<td\b([^>]*)>(.*?)</td>', re.S | re.I)

def _mz_first_hour(html, default=6):
    hrs = [int(h) for h in re.findall(r'<t[hd]\b[^>]*colspan=["\']?4["\']?[^>]*>\s*(\d{1,2})(?::00)?\s*</t[hd]>', html, re.I)
           if 0 <= int(h) <= 12]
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
        court = _clean_txt(court_html)
        if not court:
            continue
        for td_attrs, td_inner in _MZ_TD.findall(row):
            # ID buňky končí na: {ID_KURT}{HH_IDX:02d}{QQ_IDX:02d} (poslední 4 číslice = hodina + čtvrthodina)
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
            inp = re.search(r'<(?:input|button|a)\b([^>]*)>', td_inner, re.I)
            attrs = inp.group(1) if inp else ""
            free = (bool(attrs)
                    and "disabled" not in attrs.lower()
                    and bool(re.search(r'\bclass=["\'][^"\']*\bbtnrez\b', attrs, re.I)))
            out.append({"court": court, "start": b0.strftime("%Y-%m-%d %H:%M"),
                        "end": (b0 + dt.timedelta(minutes=block)).strftime("%Y-%m-%d %H:%M"),
                        "free": free, "opens": None, "price": None, "block": block})
    return out

# ---------------------------------------------------------------- PARSER Memberzone Sportoviste (Hala Sprint)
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
        name = re.sub(r"(?i)(?:badminton|tenis|squash|padel)\s+kurt\s*č\.?\s*", "Kurt ", court)
        for a, b in _merge(iv):
            t = a
            while t + step <= b:
                if t >= now:
                    out.append({"court": name, "start": t.strftime("%Y-%m-%d %H:%M"),
                                "end": (t + step).strftime("%Y-%m-%d %H:%M"),
                                "free": True, "opens": None, "price": None, "block": 30})
                t += step
    return out

# ---------------------------------------------------------------- PARSER Fit4All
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
        court = re.sub(r"(?i)(?:badminton|tenis|squash|padel)\s+kurt\s*", "Kurt ", name).strip()
        out.append({"court": court, "start": b0.strftime("%Y-%m-%d %H:%M"),
                    "end": (b0 + dt.timedelta(minutes=30)).strftime("%Y-%m-%d %H:%M"),
                    "free": "court-cell-free" in cls, "opens": None, "price": None, "block": 30})
    return out

# ---------------------------------------------------------------- PARSER Club Classic (day_overview)
_CC_MAIN_TBL = re.compile(r'<table\b[^>]*class=["\'][^"\']*\bdenni-prehled\b[^"\']*["\'][^>]*>(.*?)</table>', re.S | re.I)
_CC_TABLE = re.compile(r"<table\b[^>]*>(.*?)</table>", re.S | re.I)
_CC_TR = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.S | re.I)
_CC_CELL = re.compile(r"<(t[dh])\b([^>]*)>(.*?)</\1>", re.S | re.I)

def _clean_txt(s):
    return re.sub(r"\s+", " ", htmlmod.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()

def _cc_cell_status(attrs, inner):
    cls_m = re.search(r'\bclass=["\']([^"\']*)["\']', attrs, re.I)
    title_m = re.search(r'\btitle=["\']([^"\']*)["\']', attrs, re.I)
    cls = cls_m.group(1).lower() if cls_m else ""
    cls_tokens = set(cls.split())
    title = htmlmod.unescape(title_m.group(1)).lower() if title_m else ""
    txt = _clean_txt(inner)
    pm = re.search(r"(\d{2,4})\s*(?:Kč|,-)", f"{title} {txt}", re.I)
    price = int(pm.group(1)) if pm else None
    if cls_tokens:
        return ("volno" in cls_tokens or "free" in cls_tokens), price
    check = f"{cls} {title} {txt.lower()}"
    is_busy = any(w in check for w in (
        "obsaz", "busy", "reserv", "rezerv", "booked", "occupied", "closed",
        "zavren", "zavřen", "disabled", "nedostup", "turnaj", "trening",
        "trénink", "blok", "full", "past", "minul", "permanent", "pernament",
        "nahrada", "náhrada", "student", "firma", "nelze",
    ))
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

    clean = _RE_SCRIPT.sub("", html)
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
        first_txt = _clean_txt(cells[0][2])
        tm = re.match(r"^(\d{1,2}):(\d{2})(?:\s*[-–]\s*\d{1,2}:\d{2})?$", first_txt)
        if tm:
            time_rows.append((int(tm.group(1)), int(tm.group(2)), cells[1:]))
        elif not time_rows and len(cells) >= 2:
            cand = []
            for _, attrs, inner in cells[1:]:
                cs_m = re.search(r'\bcolspan=["\']?(\d+)', attrs, re.I)
                cs = max(1, int(cs_m.group(1))) if cs_m else 1
                lbl = _clean_txt(inner)
                for k in range(cs):
                    cand.append(f"{lbl} ({k + 1})" if (lbl and cs > 1) else lbl)
            if any(cand):
                courts = [c or f"Kurt {i + 1}" for i, c in enumerate(cand)]
    if not time_rows:
        return []
    if not courts:
        max_cols = max(len(c) for _, _, c in time_rows)
        courts = [f"Kurt {i + 1}" for i in range(max_cols)]
    courts = [re.sub(r"(?i)(?:badminton|tenis|squash|padel)\s+kurt\s*", "Kurt ", c).strip() for c in courts]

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

# ---------------------------------------------------------------- NAČÍTÁNÍ
STATE = {"results": {}, "updated": None, "errors": [], "done": 0, "total": 0, "loading": False}
_lock = threading.Lock()
_last_collect_ts = 0.0

def _days(n_ahead):
    today = dt.date.today()
    return [today + dt.timedelta(days=i) for i in range(n_ahead + 1)]

def _chunks(lst, n):
    size = max(1, -(-len(lst) // n))
    return [lst[i:i + size] for i in range(0, len(lst), size)]

def _report(errs):
    if errs:
        with _lock:
            STATE["errors"].extend(errs)

def _reenio_task(v):
    city = v.get("city", "brno")
    sport = v.get("sport", "badminton")
    today = dt.date.today()
    items = [(rid, court, slug, (today + dt.timedelta(days=off)).isoformat())
             for rid, (court, slug) in v["resources"].items()
             for off in range(0, DAYS_AHEAD + 1, 7)]
    def run():
        with host_slot(v["base"], 1):
            res, errs = fetch_days(
                ("reenio", v["base"], city, sport),
                lambda: ReenioClient(v),
                lambda c, it: (it[1], it[2], c.term_list(it[0], it[3], it[2])),
                items,
                f'{v["name"]} ({city}/{sport})',
                v.get("delay", 0.2),
                fmt_item=lambda it: f"{it[1]} {it[3]}",
            )
        _report(errs)
        def view(now):
            return [{**t, "city": city, "sport": sport, "venue": v["name"], "court": court,
                     "link": f'{v["base"]}{v["section"]}/{slug}/{t["start"][:10]};viewMode=7-days'}
                    for court, slug, data in res for t in parse_terms(data, now)]
        return view
    return (f'reenio|{city}|{sport}|{v["name"]}', run)

def _bizzy_task(cfg, days, idx=0):
    city = cfg.get("city", "brno")
    sport = cfg.get("sport", "badminton")
    par = cfg.get("parallel", 1)
    def run():
        with host_slot(cfg["url"], par):
            pages, errs = fetch_days(
                ("bizzy", city, sport, cfg["name"], idx),
                lambda: BizzyClient(cfg),
                lambda c, d: c.fetch(d),
                days,
                f'{cfg["name"]} ({city}/{sport})',
                cfg.get("delay", 0.25),
            )
        _report(errs)
        def view(now):
            return [{**t, "city": city, "sport": sport, "venue": cfg["name"], "link": cfg["url"]}
                    for d, html in pages for t in parse_xarena(html, now, d)]
        return view
    return (f'bizzy|{city}|{sport}|{cfg["name"]}|{idx}', run)

def _clubspire_task(cfg, days, idx=0):
    city = cfg.get("city", "brno")
    sport = cfg.get("sport", "badminton")
    par = cfg.get("parallel", 1)
    def run():
        with host_slot(cfg["base"], par):
            pages, errs = fetch_days(
                ("clubspire", city, sport, cfg["name"], idx),
                lambda: ClubspireClient(cfg),
                lambda c, d: c.fetch(d),
                days,
                f'{cfg["name"]} ({city}/{sport})',
                cfg.get("delay", 0.75),
            )
        _report(errs)
        def view(now):
            return [{**t, "city": city, "sport": sport, "venue": cfg["name"], "link": cfg["base"] + "/timeline/day?lang=cs"}
                    for html in pages for t in parse_clubspire(html, now, cfg.get("block"))]
        return view
    return (f'clubspire|{city}|{sport}|{cfg["name"]}|{idx}', run)

def _memberzone_task(cfg, days, idx=0):
    city = cfg.get("city", "brno")
    sport = cfg.get("sport", "badminton")
    def run():
        with host_slot(cfg["url"], cfg.get("parallel", 1)):
            pages, errs = fetch_days(
                ("memberzone", city, sport, cfg["name"], idx),
                lambda: MemberzoneClient(cfg),
                lambda c, d: (d, c.fetch(d)),
                days,
                f'{cfg["name"]} ({city}/{sport})',
                cfg.get("delay", 0.25),
            )
        _report(errs)
        def view(now):
            return [{**t, "city": city, "sport": sport, "venue": cfg["name"], "link": cfg["url"]}
                    for d, html in pages for t in parse_memberzone(html, now, d)]
        return view
    return (f'memberzone|{city}|{sport}|{cfg["name"]}|{idx}', run)

def _sportoviste_task(cfg):
    city = cfg.get("city", "brno")
    sport = cfg.get("sport", "badminton")
    def run():
        until = dt.date.today() + dt.timedelta(days=cfg.get("days_ahead", DAYS_AHEAD))
        ckey = ("sportoviste", city, sport, cfg["name"])
        with host_slot(cfg["url"], 1):
            pages = None
            for attempt in range(1, RETRIES + 1):
                try:
                    client = get_client(ckey, lambda: SportovisteClient(cfg))
                    pages = client.fetch_all(until)
                    break
                except requests.Timeout:
                    reset_client(ckey, lambda: SportovisteClient(cfg))
                    raise
                except CONN_ERRORS:
                    reset_client(ckey, lambda: SportovisteClient(cfg))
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
    return (f'sportoviste|{city}|{sport}|{cfg["name"]}', run)

def _fit4all_task(cfg, days, idx=0):
    city = cfg.get("city", "brno")
    sport = cfg.get("sport", "badminton")
    def run():
        with host_slot(cfg["url"], cfg.get("parallel", 2)):
            pages, errs = fetch_days(
                ("fit4all", city, sport, idx),
                lambda: Fit4AllClient(cfg),
                lambda c, d: (d, c.fetch(d)),
                days,
                f'{cfg["name"]} ({city}/{sport})',
                cfg.get("delay", 0.25),
            )
        _report(errs)
        fc = get_client(("fit4all", city, sport, 0), lambda: Fit4AllClient(cfg))
        def view(now):
            return [{**t, "city": city, "sport": sport, "venue": cfg["name"], "link": fc.day_url(d)}
                    for d, html in pages for t in parse_fit4all(html, now)]
        return view
    return (f'fit4all|{city}|{sport}|{idx}', run)

def _clubclassic_task(cfg, days, idx=0):
    city = cfg.get("city", "brno")
    sport = cfg.get("sport", "badminton")
    def run():
        # Prodlevu 1.0 s mezi požadavky řídí přímo ClubClassicClient._pace() napříč všemi sporty
        with host_slot(cfg["url"], cfg.get("parallel", 1)):
            pages, errs = fetch_days(
                ("clubclassic", city, sport, cfg["name"], idx),
                lambda: ClubClassicClient(cfg),
                lambda c, d: (d, c.fetch(d)),
                days,
                f'{cfg["name"]} ({city}/{sport})',
                0.0,
            )
        _report(errs)
        cc = get_client(("clubclassic", city, sport, cfg["name"], 0), lambda: ClubClassicClient(cfg))
        def view(now):
            return [{**t, "city": city, "sport": sport, "venue": cfg["name"], "link": cc.day_url(d)}
                    for d, html in pages for t in parse_clubclassic(html, now, d)]
        return view
    return (f'clubclassic|{city}|{sport}|{cfg["name"]}|{idx}', run)

def build_tasks():
    tasks = []
    for v in VENUES:
        if v.get("enabled", True):
            tasks.append(_reenio_task(v))
    for cfg in BIZZY:
        if cfg.get("enabled", True) and cfg.get("service_id"):
            for i, ch in enumerate(_chunks(_days(cfg.get("days_ahead", DAYS_AHEAD)), cfg.get("parallel", 1))):
                tasks.append(_bizzy_task(cfg, ch, i))
    for cfg in CLUBSPIRE:
        if cfg.get("enabled", True):
            for i, ch in enumerate(_chunks(_days(cfg["days_ahead"]), cfg.get("parallel", 1))):
                tasks.append(_clubspire_task(cfg, ch, i))
    for cfg in MEMBERZONE:
        if cfg.get("enabled", True):
            for i, ch in enumerate(_chunks(_days(cfg.get("days_ahead", DAYS_AHEAD)), cfg.get("parallel", 1))):
                tasks.append(_memberzone_task(cfg, ch, i))
    for cfg in SPORTOVISTE:
        if cfg.get("enabled", True):
            tasks.append(_sportoviste_task(cfg))
    for cfg in FIT4ALL:
        if cfg.get("enabled", True) and cfg.get("activity"):
            for i, ch in enumerate(_chunks(_days(cfg.get("days_ahead", DAYS_AHEAD)), cfg.get("parallel", 2))):
                tasks.append(_fit4all_task(cfg, ch, i))
    for cfg in CLUBCLASSIC:
        if cfg.get("enabled", True) and cfg.get("activity_id"):
            for i, ch in enumerate(_chunks(_days(cfg.get("days_ahead", DAYS_AHEAD)), cfg.get("parallel", 1))):
                tasks.append(_clubclassic_task(cfg, ch, i))
    return tasks

_collect_lock = threading.Lock()

def collect():
    global _last_collect_ts
    if not _collect_lock.acquire(blocking=False):
        return False
    try:
        _collect()
        _last_collect_ts = time.time()
    finally:
        _collect_lock.release()
    return True

def refresh_now():
    if _collect_lock.locked():
        return False
    if time.time() - _last_collect_ts < MANUAL_COOLDOWN_SEC:
        return False
    threading.Thread(target=collect, daemon=True).start()
    return True

def _collect():
    tasks = build_tasks()
    with _lock:
        STATE.update(loading=True, done=0, total=len(tasks), errors=[])
    t0 = time.time()
    with ThreadPoolExecutor(MAX_WORKERS) as ex:
        futs = {ex.submit(run): key for key, run in tasks}
        for f in as_completed(futs):
            key = futs[f]
            with _lock:
                try:
                    STATE["results"][key] = f.result()
                except Exception as e:
                    STATE["errors"].append(f"{key}: {_short(e)}")
                STATE["done"] += 1
    valid = {k for k, _ in tasks}
    with _lock:
        for k in list(STATE["results"]):
            if k not in valid:
                del STATE["results"][k]
        STATE.update(loading=False, updated=dt.datetime.now().strftime("%d.%m. %H:%M"),
                     duration=round(time.time() - t0, 1))

def current_slots(city=None, sport=None):
    now = dt.datetime.now().replace(second=0, microsecond=0)
    now_str = now.strftime("%Y-%m-%d %H:%M")
    with _lock:
        views = list(STATE["results"].values())
    slots = [
        s for view in views for s in view(now)
        if s["start"] >= now_str
        and (city is None or s.get("city", "brno") == city)
        and (sport is None or s.get("sport", "badminton") == sport)
    ]
    uniq = {(s.get("city", "brno"), s.get("sport", "badminton"), s["venue"], s["court"], s["start"], s["free"]): s
            for s in slots}
    return sorted(uniq.values(), key=lambda s: (s["start"], s["venue"], s["court"]))

def refresher():
    while True:
        h = dt.datetime.now().hour
        in_night = NIGHT_PAUSE and (NIGHT_PAUSE[0] <= h < NIGHT_PAUSE[1])
        if not in_night or STATE["updated"] is None:
            collect()
        time.sleep(REFRESH_MIN * 60)

# ---------------------------------------------------------------- MŘÍŽKA & SEZNAM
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
    day_slots = [s for s in slots if s["start"].startswith(day)
                 and (day != today_iso or s["start"][11:] >= now.strftime("%H:%M"))]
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

def _court_key(c):
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", c)]

def _cell_html(lst, venue, tm):
    if not lst:
        return "none", ""
    free_now = [s for s in lst if s["free"] is True]
    later = [s for s in lst if s["free"] is None]
    n = len({s["court"] for s in free_now})
    nl = len({s["court"] for s in later})
    cls = "l3" if n >= 3 else ("l2" if n == 2 else ("l1" if n == 1 else "later"))
    label = f'<b>{n}</b>' + (f'<em>+{nl}</em>' if n and nl else "") if n else f'<b>{nl}</b>'
    items = []
    for s in sorted(lst, key=lambda s: _court_key(s["court"])):
        meta = f'{s["start"][11:]}–{s["end"][11:]}'
        if s.get("price"):
            meta += f' · {s["price"]} Kč/{s.get("unit", s["block"])} min'
        if not s["free"] and s.get("opens"):
            w_cs, w_en = s["opens"]
            meta += f' · {_t("od " + w_cs, "from " + w_en)}'
        items.append(f'<a class="court{"" if s["free"] else " dim"}" href="{htmlmod.escape(s["link"])}" '
                     f'target=_blank rel=noopener><span class=cn>{htmlmod.escape(s["court"])}</span>'
                     f'<span class=cm>{meta}</span><span class=go>↗</span></a>')
    head = f'<div class=ph><b>{htmlmod.escape(venue)}</b><span>{tm}</span></div>'
    return cls, f'<details><summary>{label}</summary><div class=courts>{head}{"".join(items)}</div></details>'

def _venue_head(v, maps_dict, err_reason=None):
    maps = maps_dict.get(v)
    pin = (f'<a class=pin href="{htmlmod.escape(maps)}" target=_blank rel=noopener '
           f'title="Otevřít v Google Mapách" data-title-en="Open in Google Maps">📍</a>') if maps else ""
    badge = ""
    if err_reason:
        r_cs, r_en = err_reason
        badge = (f'<span class=verr title="{htmlmod.escape(r_cs)}" '
                 f'data-title-en="{htmlmod.escape(r_en)}">⚠ {_t("chyba načtení", "load error")}</span>')
    return f'<th data-venue="{htmlmod.escape(v)}"><div class=vh><span>{htmlmod.escape(v)}</span>{badge}{pin}</div></th>'

def render_grid(slots, day, show_later, city_obj, sport_obj, errs=None):
    venues = venues_for(city_obj["id"], sport_obj["id"])
    maps_dict = maps_for(city_obj["id"], sport_obj["id"])
    if not venues:
        return _wip_html(city_obj, sport_obj)
    verrs = _venue_errors(errs, city_obj["id"], sport_obj["id"])
    times, cells = build_grid(slots, day, show_later)
    if not times:
        return f'<div class=empty>{_t("V tento den není nic volného 😕", "No free courts on this day 😕")}</div>'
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
            if (lst and t2 in tset
                    and all(s.get("block") == 2 * GRID_STEP_MIN and s["start"][11:] == tm for s in lst)
                    and ident(lst) == ident(cells.get(t2, {}).get(v, []))):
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
        return _wip_html(city_obj, sport_obj)
    rows = []
    for s in slots:
        if day and not s["start"].startswith(day): continue
        if s["free"] is False and not show_all: continue
        if s["free"] is None and not (show_later or show_all): continue
        if s["free"] is True:
            cls, txt = "st-free", _t("volno", "free")
        elif s["free"] is None:
            w_cs, w_en = s["opens"]
            cls, txt = "st-later", _t(f"od {w_cs}", f"from {w_en}")
        else:
            cls, txt = "st-busy", _t("obsazeno", "booked")
        price = f'{s["price"]} Kč / {s.get("unit", s.get("block", 30))} min' if s.get("price") else ""
        rows.append(f'<a class="row" data-venue="{htmlmod.escape(s["venue"])}" href="{htmlmod.escape(s["link"])}" target=_blank rel=noopener>'
                    f'<span class=rt>{s["start"][11:]}–{s["end"][11:]}</span>'
                    f'<span class=rv>{htmlmod.escape(s["venue"])}<small>{htmlmod.escape(s["court"])}</small></span>'
                    f'<span class=rp>{price}</span><span class="st {cls}">{txt}</span></a>')
    empty = f'<div class=empty>{_t("Nic nenalezeno", "Nothing found")}</div>'
    return f'<div class=list>{"".join(rows) or empty}</div>'

# ---------------------------------------------------------------- VZHLED
_DARK_VARS = """
  --bg:#0f1418;--card:#171e24;--text:#e6edf3;--muted:#8b98a5;--line:#26313a;
  --accent:#22c55e;--accent-ink:#06210f;
  --g1:#14351f;--g1t:#86efac;--g2:#166534;--g2t:#dcfce7;--g3:#22c55e;--g3t:#052e14;
  --later:#1e262d;--latert:#8b98a5;--err:#f87171;--shadow:0 1px 2px rgba(0,0,0,.4);
"""
CSS = """
:root{
  --bg:#f3f5f7;--card:#ffffff;--text:#18212b;--muted:#6b7785;--line:#e3e8ee;
  --accent:#16a34a;--accent-ink:#ffffff;
  --g1:#dcfce7;--g1t:#166534;--g2:#86efac;--g2t:#14532d;--g3:#22c55e;--g3t:#ffffff;
  --later:#eef1f4;--latert:#6b7785;--err:#dc2626;--shadow:0 1px 2px rgba(16,24,40,.06),0 1px 3px rgba(16,24,40,.08);
}
:root[data-theme=dark]{""" + _DARK_VARS + """}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){""" + _DARK_VARS + """}}
*{box-sizing:border-box}
body{margin:0;font:15px/1.4 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:var(--bg);color:var(--text);
  -webkit-tap-highlight-color:transparent}
a{color:inherit}
header{position:sticky;top:0;z-index:5;background:var(--bg);padding:12px 16px 8px;border-bottom:1px solid var(--line)}
.top{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
h1{font-size:20px;margin:0;font-weight:700;letter-spacing:-.01em;flex:1;min-width:155px}
.upd{color:var(--muted);font-size:13px}
.btn{display:inline-flex;align-items:center;gap:6px;padding:6px 12px;border-radius:999px;background:var(--accent);
  color:var(--accent-ink);text-decoration:none;font-weight:600;font-size:13px;border:0;cursor:pointer}
.btn.warn{background:var(--err);color:#fff}
.btn.ghost{background:var(--card);color:var(--text);box-shadow:var(--shadow)}
.btn.coffee{background:#ffdd00;color:#111111;box-shadow:var(--shadow)}
.pillgroup{display:inline-flex;background:var(--card);border-radius:999px;box-shadow:var(--shadow);padding:3px}
.pillgroup button{border:0;background:none;color:var(--muted);font:inherit;font-size:12px;padding:4px 9px;border-radius:999px;cursor:pointer}
.pillgroup button.on{background:var(--accent);color:var(--accent-ink);font-weight:600}
.strip{display:flex;gap:6px;overflow-x:auto;padding:8px 0 2px;scrollbar-width:none}
.strip::-webkit-scrollbar{display:none}
.strip a{flex:0 0 auto;display:inline-flex;align-items:center;gap:5px;padding:5px 12px;border-radius:999px;
  background:var(--card);box-shadow:var(--shadow);text-decoration:none;font-size:13px;font-weight:600}
.strip a.sel{background:var(--accent);color:var(--accent-ink)}
.days{display:flex;gap:6px;overflow-x:auto;padding:8px 0 4px;scrollbar-width:none}
.days::-webkit-scrollbar{display:none}
.days a{flex:0 0 auto;display:flex;flex-direction:column;align-items:center;min-width:50px;padding:6px 8px;border-radius:12px;
  background:var(--card);box-shadow:var(--shadow);text-decoration:none;color:var(--text);font-size:12px}
.days a b{font-size:16px}
.days a.sel{background:var(--accent);color:var(--accent-ink)}
.days a.we:not(.sel) b{color:var(--accent)}
.bar{display:flex;gap:8px;flex-wrap:wrap;margin-top:6px}
.bar a{font-size:13px;padding:5px 12px;border-radius:999px;background:var(--card);box-shadow:var(--shadow);text-decoration:none}
.bar a.on{background:var(--accent);color:var(--accent-ink)}
.vbar{display:flex;gap:6px;flex-wrap:wrap;margin-top:8px;align-items:center}
.vbtn{font:inherit;font-size:12px;padding:4px 10px;border-radius:999px;border:1px solid var(--line);
  background:var(--card);color:var(--muted);cursor:pointer;opacity:.65}
.vbtn.on{background:var(--accent);color:var(--accent-ink);border-color:var(--accent);font-weight:600;opacity:1}
.vbtn.vreset{background:transparent;border-style:dashed;color:var(--text);opacity:1}
.legend{display:flex;gap:10px;align-items:center;color:var(--muted);font-size:12px;margin-top:8px;flex-wrap:wrap}
.legend i{display:inline-block;width:14px;height:14px;border-radius:4px;vertical-align:-2px;margin-right:4px}
[hidden]{display:none!important}
main{padding:12px 16px 20px}
.gridwrap{overflow:auto;border-radius:16px;background:var(--card);box-shadow:var(--shadow);
  max-height:calc(100vh - var(--hh,260px) - 28px);max-height:calc(100dvh - var(--hh,260px) - 28px);overscroll-behavior:contain}
table.grid{border-collapse:separate;border-spacing:0;width:100%;table-layout:fixed}
col.ct{width:52px}
table.grid th{position:sticky;top:0;background:var(--card);z-index:2;padding:10px 3px 8px;font-size:12px;font-weight:600;
  text-align:center;border-bottom:1px solid var(--line);vertical-align:bottom;line-height:1.2}
table.grid th.tcol{left:0;z-index:4}
.vh{display:flex;flex-direction:column;align-items:center;gap:4px}
.vh span{hyphens:auto;-webkit-hyphens:auto;overflow-wrap:break-word}
.pin{text-decoration:none;font-size:13px;padding:1px 6px;border-radius:8px;background:var(--later)}
table.grid td{padding:2px 3px;vertical-align:top}
tr.full td{border-top:1px solid var(--line)}
td.tcol{position:sticky;left:0;background:var(--card);z-index:1;color:var(--muted);font-size:12px;
  font-variant-numeric:tabular-nums;padding:6px 4px 0 10px}
td.tcol.full{color:var(--text);font-weight:600}
.blk{border-radius:10px;min-height:34px}
.blk.hr{min-height:72px;display:flex;align-items:center;justify-content:center}
.blk.hr details{width:100%}
.blk.l1{background:var(--g1);color:var(--g1t)}
.blk.l2{background:var(--g2);color:var(--g2t)}
.blk.l3{background:var(--g3);color:var(--g3t)}
.blk.later{background:var(--later);color:var(--latert)}
summary{list-style:none;cursor:pointer;min-height:34px;display:flex;align-items:center;justify-content:center;gap:2px}
summary::-webkit-details-marker{display:none}
summary b{font-size:17px;line-height:1}
summary em{font-size:10px;font-style:normal;opacity:.75}
details[open] summary{outline:2px solid var(--accent);outline-offset:-2px;border-radius:10px}
.courts{display:none}
details[open] .courts{display:flex;flex-direction:column;position:fixed;z-index:50;left:50%;top:50%;
  transform:translate(-50%,-50%);width:min(340px,92vw);max-height:70vh;overflow:auto;padding:6px;
  background:var(--card);color:var(--text);border-radius:16px;box-shadow:0 12px 40px rgba(0,0,0,.35)}
.ph{display:flex;justify-content:space-between;align-items:baseline;padding:8px 10px 10px;border-bottom:1px solid var(--line);margin-bottom:4px}
.ph span{color:var(--muted);font-size:13px}
.court{display:flex;align-items:center;gap:8px;padding:10px;border-radius:10px;text-decoration:none}
.court:hover{background:var(--later)}
.court.dim{opacity:.6}
.cn{font-weight:600;font-size:14px}
.cm{color:var(--muted);font-size:12px;flex:1}
.go{color:var(--accent);font-weight:700}
.list{display:flex;flex-direction:column;gap:6px}
.row{display:grid;grid-template-columns:96px 1fr auto auto;gap:10px;align-items:center;padding:10px 14px;border-radius:12px;
  background:var(--card);box-shadow:var(--shadow);text-decoration:none}
.rt{font-weight:600;font-variant-numeric:tabular-nums}
.rv small{display:block;color:var(--muted);font-size:12px}
.rp{color:var(--muted);font-size:12px}
.st{font-size:12px;padding:3px 10px;border-radius:999px;font-weight:600}
.st-free{background:var(--g3);color:var(--g3t)}.st-later{background:var(--later);color:var(--latert)}
.st-busy{background:var(--later);color:var(--muted);text-decoration:line-through}
.empty{padding:40px;text-align:center;color:var(--muted);background:var(--card);border-radius:16px;box-shadow:var(--shadow)}
.wip{padding:44px 24px;text-align:center;background:var(--card);border-radius:16px;box-shadow:var(--shadow);
  max-width:560px;margin:20px auto}
.wip-ico{font-size:40px;margin-bottom:10px}
.wip h2{margin:0 0 10px;font-size:19px}
.wip p{margin:0 auto 10px;color:var(--muted);max-width:440px;line-height:1.5}
.wip .wip-sub{color:var(--text);font-weight:600;font-size:14px;margin-top:14px}
.errs{margin-top:14px;color:var(--err);font-size:12px}
.errs summary{color:var(--err);padding:4px 0;justify-content:flex-start}
.load{color:#d97706;font-weight:600}
.verr{font-size:10px;font-weight:600;color:var(--err);background:rgba(220,38,38,.12);padding:1px 6px;border-radius:999px;line-height:1.3}
.errbox{margin-top:16px;padding:12px 14px;border-radius:14px;background:var(--card);border:1px solid rgba(220,38,38,.35);box-shadow:var(--shadow);font-size:13px}
.errtitle{font-weight:600;color:var(--err);margin-bottom:6px}
.errbox ul{margin:0 0 6px;padding-left:18px;line-height:1.5}
.errs{margin-top:6px;color:var(--muted);font-size:12px}
.errs summary{color:var(--muted);padding:2px 0;justify-content:flex-start}
@media (max-width:700px){
  header{padding:10px 10px 6px}main{padding:8px 6px 12px}h1{font-size:18px}
  table.grid th{font-size:10px;padding:8px 1px 6px;letter-spacing:-.02em}col.ct{width:42px}td.tcol{padding-left:6px;font-size:11px}
  table.grid td{padding:2px 1px}summary b{font-size:15px}
  .row{grid-template-columns:80px 1fr auto}.rp{display:none}
}
"""

THEME_JS = """<style id="venue-filter-style"></style><script>
function getHiddenVenues(){
  try{return JSON.parse(localStorage.getItem('hidden_venues')||'[]');}catch(e){return [];}
}
function activeVenueButtons(){
  return Array.from(document.querySelectorAll('.vbar:not([hidden]) .vbtn[data-venue]'));
}
function applyVenues(){
  var hidden=getHiddenVenues();
  var st=document.getElementById('venue-filter-style');
  if(st){
    st.textContent=hidden.map(function(v){
      var esc=(window.CSS&&CSS.escape)?CSS.escape(v):v.replace(/"/g,'\\"');
      return 'table.grid [data-venue="'+esc+'"],.list [data-venue="'+esc+'"]{display:none!important}';
    }).join('');
  }
  var btns=activeVenueButtons();
  btns.forEach(function(b){b.classList.toggle('on',hidden.indexOf(b.dataset.venue)===-1);});
  var visibleHidden=btns.filter(function(b){return hidden.indexOf(b.dataset.venue)!==-1;}).length;
  var rst=document.getElementById('vreset');
  if(rst) rst.hidden=visibleHidden===0;
  var msg=document.getElementById('all-hidden-msg');
  if(msg) msg.hidden=!(btns.length>0&&visibleHidden>=btns.length);
  setHH();
}
function toggleVenue(v){
  var hidden=getHiddenVenues();
  var i=hidden.indexOf(v);
  if(i===-1) hidden.push(v); else hidden.splice(i,1);
  localStorage.setItem('hidden_venues',JSON.stringify(hidden));
  applyVenues();
}
function resetVenues(){
  var activeNames=activeVenueButtons().map(function(b){return b.dataset.venue;});
  var hidden=getHiddenVenues().filter(function(v){return activeNames.indexOf(v)===-1;});
  localStorage.setItem('hidden_venues',JSON.stringify(hidden));
  applyVenues();
}
function setLang(lang){
  localStorage.setItem('lang',lang);
  document.documentElement.lang=lang;
  document.title=(lang==='en')?'Free Courts · CZ':'Volné kurty · ČR';
  document.querySelectorAll('[data-en]').forEach(function(el){
    if(el.dataset.cs===undefined) el.dataset.cs=el.textContent;
    el.textContent=(lang==='en')?el.dataset.en:el.dataset.cs;
  });
  document.querySelectorAll('[data-title-en]').forEach(function(el){
    if(el.dataset.titleCs===undefined) el.dataset.titleCs=el.title;
    el.title=(lang==='en')?el.dataset.titleEn:el.dataset.titleCs;
  });
  document.querySelectorAll('.langsw button').forEach(function(b){
    b.classList.toggle('on',b.dataset.l===lang);
  });
  setHH();
}
(function(){
  var t=localStorage.getItem('theme')||'system';
  if(t!=='system')document.documentElement.dataset.theme=t;
  applyVenues();
})();
function setTheme(t){localStorage.setItem('theme',t);
 if(t==='system')delete document.documentElement.dataset.theme;else document.documentElement.dataset.theme=t;
 document.querySelectorAll('.themesw button').forEach(function(b){b.classList.toggle('on',b.dataset.t===t);});}
function setHH(){var h=document.querySelector('header');if(h)document.documentElement.style.setProperty('--hh',h.offsetHeight+'px');}
document.addEventListener('DOMContentLoaded',function(){
  setTheme(localStorage.getItem('theme')||'system');
  setLang(localStorage.getItem('lang')||'cs');
  applyVenues();
  setHH();
});
addEventListener('resize',setHH);addEventListener('load',setHH);
document.addEventListener('click',function(e){
  document.querySelectorAll('details[open]').forEach(function(d){
    if(!d.contains(e.target)) d.open=false;});});
document.addEventListener('toggle',function(e){
  if(e.target.open) document.querySelectorAll('details[open]').forEach(function(d){if(d!==e.target)d.open=false;});
},true);
</script>"""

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

def _coffee_btn():
    if not BUY_ME_A_COFFEE_URL:
        return ""
    return (f'<a class="btn coffee" href="{htmlmod.escape(BUY_ME_A_COFFEE_URL)}" '
            f'target=_blank rel=noopener>☕ {_t("Podpořit autora", "Buy me a coffee")}</a>')

def _venues_bar(city, sport, hidden=False):
    vlist = venues_for(city, sport)
    if not vlist:
        return f'<div class=vbar data-city="{city}" data-sport="{sport}" hidden></div>'
    btns = "".join(
        f'<button type=button class="vbtn on" data-venue="{htmlmod.escape(v)}" '
        f'onclick="toggleVenue(this.dataset.venue)">{htmlmod.escape(v)}</button>'
        for v in vlist
    )
    reset = (f'<button type=button class="vbtn vreset" id=vreset hidden '
             f'onclick="resetVenues()">{_t("Zobrazit vše", "Show all")}</button>')
    return (f'<div class=vbar data-city="{city}" data-sport="{sport}" '
            f'aria-label="Filtr hal"{" hidden" if hidden else ""}>{btns}{reset}</div>')

def _day_tab(d, sel, href, extra=""):
    we = " we" if d.weekday() >= 5 else ""
    return (f'<a class="{"sel" if sel else ""}{we}" href="{href}" data-d="{d.isoformat()}"{extra}>'
            f'{_t(DOW_CS[d.weekday()], DOW_EN[d.weekday()])}<b>{d.day}</b></a>')

def _human_err_reason(raw):
    s = raw.lower()
    if "403" in s or "forbidden" in s or "blokuje" in s:
        return ("rezervační web dočasně omezil přístup automatickým dotazům (HTTP 403)",
                "booking website temporarily blocked automated requests (HTTP 403)")
    if "timeout" in s or "timed out" in s:
        return ("rezervační server nestihl odpovědět včas (vypršel časový limit)",
                "booking server did not respond in time (timeout)")
    if "connection" in s or "10054" in s or "reset" in s or "ssl" in s:
        return ("nepodařilo se navázat spojení se serverem sportoviště",
                "could not connect to the venue booking server")
    if "500" in s or "502" in s or "503" in s or "504" in s:
        return ("rezervační systém má momentálně vlastní výpadek (chyba serveru)",
                "booking system is currently experiencing a server outage")
    if "bez tabulky" in s or "bez rozvrhu" in s or "bez rozpisu" in s or "nevrátila" in s:
        return ("web sportoviště vrátil stránku bez rozvrhu kurtů",
                "venue website returned a page without a court schedule")
    return ("data se při poslední aktualizaci nepodařilo stáhnout",
            "failed to fetch schedule data during the last update")

def _venue_errors(errs, city, sport):
    """Vrátí slovník {název_sportoviště: (důvod_cs, důvod_en)} pro zobrazení u sloupce."""
    out = {}
    venues = venues_for(city, sport)
    for e in errs or []:
        m = re.search(r"\(([a-z]+)/([a-z]+)\)", e)
        if m and (m.group(1) != city or m.group(2) != sport):
            continue
        for v in venues:
            if e.startswith(v) and v not in out:
                out[v] = _human_err_reason(e)
    return out

def _errs_html(errs):
    if not errs:
        return ""
    grouped = {}
    for e in errs:
        head = e.split(":", 1)[0].strip()
        head = re.sub(r"\s+\d{1,2}\.\d{1,2}\.$", "", head)
        reason = _human_err_reason(e)
        grouped.setdefault((head, reason), 0)
        grouped[(head, reason)] += 1

    items = []
    for (head, (r_cs, r_en)), cnt in grouped.items():
        items.append(
            f'<li><b>{htmlmod.escape(head)}</b>: {_t(r_cs, r_en)}</li>'
        )
    tech = "".join(f"<div>{htmlmod.escape(e)}</div>" for e in errs)
    return (
        f'<div class=errbox>'
        f'<div class=errtitle>⚠ {_t("Některé rozvrhy se při poslední aktualizaci nepodařilo načíst (proto jsou v tabulce prázdné):", "Some schedules failed to load during the last update (which is why their columns are empty):")}</div>'
        f'<ul>{"".join(items)}</ul>'
        f'<details class=errs><summary>{_t("Zobrazit technické detaily", "Show technical details")} ({len(errs)})</summary>{tech}</details>'
        f'</div>'
    )

def _max_days():
    return max([DAYS_AHEAD + 1] + [c.get("days_ahead", DAYS_AHEAD) + 1 for c in _ALL_CFG])

def _common_i18n():
    return {
        "title": _t("Volné kurty", "Free Courts"),
        "coffee": _coffee_btn(),
        "leg1": _t("1 kurt", "1 court"),
        "leg2": _t("2 kurty", "2 courts"),
        "leg3": _t("3 a více", "3+ courts"),
        "leg4": _t("číslo = počet volných kurtů · 📍 mapa", "number = free courts · 📍 map"),
        "all_hidden": _t("Všechny haly jsou skryté. Vyber alespoň jednu nahoře.",
                         "All venues are hidden. Select at least one above."),
    }

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/refresh":
            refresh_now()
            self.send_response(303)
            self.send_header("Location", "/" + (("?" + u.query) if u.query else ""))
            self.end_headers()
            return
        if u.path == "/icon.png":
            src_icon = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.png")
            if os.path.isfile(src_icon):
                with open(src_icon, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.end_headers()
                self.wfile.write(data)
                return
        q = parse_qs(u.query)
        today = dt.date.today()
        city_map = {c["id"]: c for c in CITIES}
        sport_map = {s["id"]: s for s in SPORTS}
        city = q.get("c", [CITIES[0]["id"]])[0]
        if city not in city_map:
            city = CITIES[0]["id"]
        sport = q.get("s", [SPORTS[0]["id"]])[0]
        if sport not in sport_map:
            sport = SPORTS[0]["id"]
        day = q.get("d", [today.isoformat()])[0]
        view = q.get("v", ["grid"])[0]
        show_later, show_all = "later" in q, "all" in q
        params = {"c": city, "s": sport, "d": day, "v": view}
        if show_later: params["later"] = 1
        if show_all: params["all"] = 1
        link = lambda **kw: "?" + urlencode({k: v for k, v in {**params, **kw}.items() if v is not None})

        cities_tabs = "".join(
            f'<a class="{"sel" if c["id"] == city else ""}" href="{link(c=c["id"])}">'
            f'📍 {_t(c["cs"], c["en"])}</a>'
            for c in CITIES
        )
        sports_tabs = "".join(
            f'<a class="{"sel" if sp["id"] == sport else ""}" href="{link(s=sp["id"])}">'
            f'{sp["icon"]} {_t(sp["cs"], sp["en"])}</a>'
            for sp in SPORTS
        )
        has_venues = bool(venues_for(city, sport))
        days = "".join(_day_tab(today + dt.timedelta(days=i), (today + dt.timedelta(days=i)).isoformat() == day,
                                link(d=(today + dt.timedelta(days=i)).isoformat()))
                       for i in range(_max_days()))
        bar = [f'<a href="{link(v="list" if view == "grid" else "grid")}">'
               f'{_t("☰ Seznam", "☰ List") if view == "grid" else _t("▦ Mřížka", "▦ Grid")}</a>',
               f'<a class="{"on" if show_later else ""}" href="{link(later=None if show_later else 1)}">'
               f'{_t("Ukázat i neotevřené rezervace", "Show not-yet-open slots")}</a>']
        if view == "list":
            bar.append(f'<a class="{"on" if show_all else ""}" href="{link(all=None if show_all else 1)}">'
                       f'{_t("i obsazené", "incl. booked")}</a>')
        slots = current_slots(city, sport) if has_venues else []
        with _lock:
            loading, done, total = STATE["loading"], STATE["done"], STATE["total"]
            upd, dur, errs = STATE["updated"], STATE.get("duration"), list(STATE["errors"])
        body = (render_grid(slots, day, show_later, city_map[city], sport_map[sport], errs) if view == "grid"
            else render_list(slots, day, show_later, show_all, city_map[city], sport_map[sport]))
        if loading:
            status = f'<span class=load>{_t("Načítám…", "Loading…")} {done}/{total}</span>'
            button = ""
        else:
            status = f'{_t("Aktualizováno", "Updated")} {upd or "–"}' + (f' · {dur} s' if dur else "")
            button = f'<a class="btn{" warn" if errs else ""}" href="/refresh?{urlencode(params)}">🔄 {_t("Obnovit", "Refresh")}</a>'
        hide_attr = "" if has_venues else " hidden"
        head_parts = ['<link rel=icon type="image/png" href="/icon.png">']
        if loading:
            head_parts.append('<meta http-equiv=refresh content=3>')
        page = PAGE % {**_common_i18n(),
                       "head": "".join(head_parts),
                       "css": CSS, "theme": THEME_JS, "status": status, "button": button,
                       "cities": cities_tabs, "sports": sports_tabs, "days": days,
                       "bar": f'<div class=bar id=view-bar{hide_attr}>{"".join(bar)}</div>',
                       "venues": _venues_bar(city, sport, hidden=not has_venues),
                       "hide_controls": hide_attr,
                       "body": body, "errs": _errs_html(errs), "script": ""}
        self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers(); self.wfile.write(page.encode())

class Server(ThreadingMixIn, HTTPServer):
    daemon_threads = True

# ---------------------------------------------------------------- EXPORT (statická PWA pro GitHub Pages)
EXPORT_JS = """<script>
var CUR_CITY='brno', CUR_SPORT='badminton', CUR_DAY='';
function updateView(){
  var pid='p-'+CUR_CITY+'-'+CUR_SPORT;
  var panel=document.getElementById(pid);
  document.querySelectorAll('.panel').forEach(function(e){e.hidden=e.id!==pid;});
  document.querySelectorAll('.cities a').forEach(function(a){a.classList.toggle('sel',a.dataset.c===CUR_CITY);});
  document.querySelectorAll('.sports a').forEach(function(a){a.classList.toggle('sel',a.dataset.s===CUR_SPORT);});
  document.querySelectorAll('.vbar[data-city]').forEach(function(v){
    v.hidden=!(v.dataset.city===CUR_CITY&&v.dataset.sport===CUR_SPORT);
  });
  var active=panel&&panel.dataset.hasVenues==='1';
  ['days-bar','view-bar','legend-bar'].forEach(function(id){
    var el=document.getElementById(id);
    if(el) el.hidden=!active;
  });
  if(active&&CUR_DAY){
    panel.querySelectorAll('.day').forEach(function(e){e.hidden=e.dataset.d!==CUR_DAY;});
    document.querySelectorAll('.days a').forEach(function(a){a.classList.toggle('sel',a.dataset.d===CUR_DAY);});
  }
  localStorage.setItem('sel_city',CUR_CITY);
  localStorage.setItem('sel_sport',CUR_SPORT);
  history.replaceState(null,'','#'+CUR_CITY+':'+CUR_SPORT+(active&&CUR_DAY?':'+CUR_DAY:''));
  applyVenues();
}
function showCity(c){CUR_CITY=c;updateView();}
function showSport(s){CUR_SPORT=s;updateView();}
function show(d){CUR_DAY=d;updateView();}
function toggleLater(a){document.body.classList.toggle('showlater');a.classList.toggle('on');}
function hidePast(){
  var now=new Date(),p=function(n){return String(n).padStart(2,'0');};
  var today=now.getFullYear()+'-'+p(now.getMonth()+1)+'-'+p(now.getDate());
  var hm=p(now.getHours())+':'+p(now.getMinutes());

  // 1. Skrýt v denní liště dny, které už skončily (např. předchozí den po půlnoci)
  var firstValidDay='';
  document.querySelectorAll('.days a[data-d]').forEach(function(a){
    var pastDay=a.dataset.d<today;
    a.hidden=pastDay;
    if(!pastDay&&!firstValidDay) firstValidDay=a.dataset.d;
  });
  if(CUR_DAY&&CUR_DAY<today&&firstValidDay){
    CUR_DAY=firstValidDay;
    updateView();
  }

  // 2. Skrýt uplynulé časy dneška se zachováním sloupců u 60min bloků (rowspan=2)
  document.querySelectorAll('.day[data-d="'+today+'"] tr[data-t]').forEach(function(r){
    if(r.hidden) return;
    if(r.dataset.t<hm){
      var nxt=r.nextElementSibling;
      if(nxt&&!nxt.hidden){
        var tbl=r.closest('table');
        var venues=Array.from(tbl.querySelectorAll('th[data-venue]')).map(function(th){return th.dataset.venue;});
        r.querySelectorAll('td[rowspan="2"]').forEach(function(td){
          td.removeAttribute('rowspan');
          var blk=td.querySelector('.blk.hr');
          if(blk) blk.classList.remove('hr');
          var idx=venues.indexOf(td.dataset.venue);
          var ref=Array.from(nxt.querySelectorAll('td[data-venue]')).find(function(c){
            return venues.indexOf(c.dataset.venue)>idx;
          });
          nxt.insertBefore(td,ref||null);
        });
      }
      r.hidden=true;
    }
  });
}
document.addEventListener('DOMContentLoaded',function(){
  var defC=document.querySelector('.cities a').dataset.c;
  var defS=document.querySelector('.sports a').dataset.s;
  var defD=document.querySelector('.days a').dataset.d;
  var c=localStorage.getItem('sel_city')||defC;
  var s=localStorage.getItem('sel_sport')||defS;
  var d=defD;
  var h=location.hash.slice(1);
  if(h){
    var parts=h.split(':');
    if(parts.length>=2&&document.getElementById('p-'+parts[0]+'-'+parts[1])){
      c=parts[0]; s=parts[1];
      if(parts[2]&&document.querySelector('.days a[data-d="'+parts[2]+'"]')) d=parts[2];
    }else if(document.querySelector('.days a[data-d="'+parts[0]+'"]')){
      d=parts[0];
    }
  }
  if(!document.getElementById('p-'+c+'-'+s)){c=defC;s=defS;}
  CUR_CITY=c; CUR_SPORT=s; CUR_DAY=d;
  updateView();
  hidePast();
  if('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js');
});
</script>"""

EXPORT_SW = """
const C='volne-kurty-v5';
const ASSETS=%s;
self.addEventListener('install',e=>{self.skipWaiting();e.waitUntil(caches.open(C).then(c=>c.addAll(ASSETS)))});
self.addEventListener('activate',e=>e.waitUntil(caches.keys().then(k=>Promise.all(k.filter(x=>x!==C).map(x=>caches.delete(x)))).then(()=>self.clients.claim())));
self.addEventListener('fetch',e=>{
  e.respondWith(fetch(e.request).then(r=>{const k=r.clone();caches.open(C).then(c=>c.put(e.request,k));return r})
    .catch(()=>caches.match(e.request)));
});
"""

def export_site(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    collect()
    all_slots = current_slots()
    with _lock:
        upd, errs = STATE["updated"], list(STATE["errors"])
    today = dt.date.today()
    cities_tabs = "".join(
        f'<a href="#c-{c["id"]}" data-c="{c["id"]}" onclick="showCity(\'{c["id"]}\');return false">'
        f'📍 {_t(c["cs"], c["en"])}</a>'
        for c in CITIES
    )
    sports_tabs = "".join(
        f'<a href="#s-{sp["id"]}" data-s="{sp["id"]}" onclick="showSport(\'{sp["id"]}\');return false">'
        f'{sp["icon"]} {_t(sp["cs"], sp["en"])}</a>'
        for sp in SPORTS
    )
    tabs = []
    for i in range(_max_days()):
        d = today + dt.timedelta(days=i)
        ds = d.isoformat()
        tabs.append(_day_tab(d, False, f"#{ds}", f' onclick="show(\'{ds}\');return false"'))

    panels, venues_bars = [], []
    for ci, c in enumerate(CITIES):
        for si, sp in enumerate(SPORTS):
            cid, sid = c["id"], sp["id"]
            is_first = (ci == 0 and si == 0)
            has_v = bool(venues_for(cid, sid))
            venues_bars.append(_venues_bar(cid, sid, hidden=not (is_first and has_v)))
            if has_v:
                cs_slots = [s for s in all_slots
                            if s.get("city", "brno") == cid and s.get("sport", "badminton") == sid]
                days_html = []
                for i in range(_max_days()):
                    ds = (today + dt.timedelta(days=i)).isoformat()
                    days_html.append(
                        f'<div class=day data-d="{ds}" hidden>'
                        f'<div class=v-now>{render_grid(cs_slots, ds, False, c, sp, errs)}</div>'
                        f'<div class=v-later>{render_grid(cs_slots, ds, True, c, sp, errs)}</div></div>'
                    )
                panels.append(f'<div class=panel id="p-{cid}-{sid}" data-has-venues=1{" hidden" if not is_first else ""}>'
                              f'{"".join(days_html)}</div>')
            else:
                panels.append(f'<div class=panel id="p-{cid}-{sid}" data-has-venues=0{" hidden" if not is_first else ""}>'
                              f'{_wip_html(c, sp)}</div>')

    first_has_v = bool(venues_for(CITIES[0]["id"], SPORTS[0]["id"]))
    hide_attr = "" if first_has_v else " hidden"
    css = CSS + ".v-later{display:none}.showlater .v-later{display:block}.showlater .v-now{display:none}"
    src_icon = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.png")
    icons, bg_hex = _prepare_icons(src_icon, out_dir)
    primary_icon = icons[0]["src"] if icons else "icon.png"

    head = (f'<link rel=icon type="image/png" href="{primary_icon}">'
            '<meta name=apple-mobile-web-app-capable content=yes>'
            '<meta name=apple-mobile-web-app-status-bar-style content=black-translucent>'
            '<meta name=apple-mobile-web-app-title content="Volné kurty">'
            f'<link rel=manifest href="manifest.webmanifest"><link rel=apple-touch-icon href="{primary_icon}">')
    html = PAGE % {**_common_i18n(),
                   "head": head, "css": css, "theme": THEME_JS,
                   "status": f'{_t("Aktualizováno", "Updated")} {upd}',
                   "button": '<a class="btn ghost" href="#" onclick="location.reload();return false">🔄</a>',
                   "cities": cities_tabs, "sports": sports_tabs, "days": "".join(tabs),
                   "bar": f'<div class=bar id=view-bar{hide_attr}><a href="#" onclick="toggleLater(this);return false">'
                          f'{_t("Ukázat i neotevřené rezervace", "Show not-yet-open slots")}</a></div>',
                   "venues": "".join(venues_bars),
                   "hide_controls": hide_attr,
                   "body": "".join(panels), "errs": _errs_html(errs), "script": EXPORT_JS}
    open(os.path.join(out_dir, "index.html"), "w", encoding="utf-8").write(html)
    json.dump({
        "name": "Volné kurty",
        "short_name": "Volné kurty",
        "start_url": "./",
        "display": "standalone",
        "background_color": bg_hex,
        "theme_color": bg_hex,
        "icons": icons,
    }, open(os.path.join(out_dir, "manifest.webmanifest"), "w", encoding="utf-8"), ensure_ascii=False)
    sw_assets = ["./", "index.html", "manifest.webmanifest"] + [ic["src"] for ic in icons]
    open(os.path.join(out_dir, "sw.js"), "w", encoding="utf-8").write(EXPORT_SW % json.dumps(sw_assets))
    open(os.path.join(out_dir, ".nojekyll"), "w").close()
    return len(all_slots), errs

# ---------------------------------------------------------------- MAIN
def _parse_day(arg):
    return (dt.date.today() + dt.timedelta(days=int(arg[1:])) if arg.startswith("+")
            else dt.datetime.strptime(arg, "%d.%m.%Y").date())

def _dump_clubspire(cfg, d, fname):
    c = ClubspireClient(cfg)
    try:
        html = c.fetch(d)
    except Exception as e:
        print(f"Chyba: {_short(e)}")
        if c.first_html:
            open(fname.replace(".html", "_page.html"), "w", encoding="utf-8").write(c.first_html)
            print(f"Úvodní stránka uložena: {fname.replace('.html', '_page.html')}")
        return
    open(fname, "w", encoding="utf-8").write(html)
    open(fname.replace(".html", "_page.html"), "w", encoding="utf-8").write(c.first_html)
    sl = parse_clubspire(html, dt.datetime(2000, 1, 1), cfg.get("block"))
    print(f"Sporty: {', '.join(f'{k}={v}' for k, v in sorted(c.sports.items())) or '(nezjištěno)'}")
    print(f"Použit sport index {c.index} z {c.count}; CSRF: {bool(c.csrf)}")
    print(f"Bloků: {len(sl)}, volných: {sum(s['free'] for s in sl)}, kurty: "
          f"{', '.join(sorted({s['court'] for s in sl}, key=_court_key)) or '–'}")
    print(f"Uloženo: {fname}")

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dump", action="store_true")
    ap.add_argument("--dump-xarena", nargs="?", const="+1", default=None)
    ap.add_argument("--dump-lisen", nargs="?", const="+1", default=None)
    ap.add_argument("--dump-jehnice", nargs="?", const="+1", default=None)
    ap.add_argument("--dump-viktoria", nargs="?", const="+1", default=None)
    ap.add_argument("--dump-kuklenska", nargs="?", const="+1", default=None)
    ap.add_argument("--dump-memberzone", nargs="?", const="+2", default=None)
    ap.add_argument("--dump-sprint", action="store_true")
    ap.add_argument("--dump-fit4all", nargs="?", const="+1", default=None)
    ap.add_argument("--dump-clubclassic", nargs="?", const="+1", default=None)
    ap.add_argument("--cli", action="store_true")
    ap.add_argument("--city", default=None, help="Filtr města pro --cli (např. brno, praha)")
    ap.add_argument("--sport", default=None, help="Filtr sportu pro --cli (např. badminton, squash, tenis, pingpong)")
    ap.add_argument("--export", metavar="SLOZKA")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()
    if a.export:
        n, errs = export_site(a.export)
        print(f"Export hotov: {a.export}/index.html ({n} slotů, {len(errs)} chyb)")
        for e in errs: print("CHYBA:", e)
    elif a.dump_clubclassic:
        d = _parse_day(a.dump_clubclassic)
        cc_cfg = next((c for c in CLUBCLASSIC if a.sport and c.get("sport") == a.sport), CLUBCLASSIC[0])
        cc = ClubClassicClient(cc_cfg)
        try:
            html = cc.fetch(d)
        except Exception as e:
            raise SystemExit(f"Chyba: {_short(e)}")
        open("clubclassic_dump.html", "w", encoding="utf-8").write(html)
        sl = parse_clubclassic(html, dt.datetime(2000, 1, 1), d)
        courts = sorted({s["court"] for s in sl}, key=_court_key)
        print(f"Staženo {cc.day_url(d)}; bloků: {len(sl)}, volných: {sum(s['free'] for s in sl)}, "
              f"kurty: {', '.join(courts) or '–'}")
    elif a.dump_fit4all:
        d = _parse_day(a.dump_fit4all)
        fc = Fit4AllClient(FIT4ALL[0])
        try:
            html = fc.fetch(d)
        except Exception as e:
            raise SystemExit(f"Chyba: {_short(e)}")
        open("fit4all_dump.html", "w", encoding="utf-8").write(html)
        sl = parse_fit4all(html, dt.datetime(2000, 1, 1))
        print(f"Staženo {fc.day_url(d)}; bloků: {len(sl)}, volných: {sum(s['free'] for s in sl)}")
    elif a.dump_sprint:
        cfg = SPORTOVISTE[0]
        pages = SportovisteClient(cfg).fetch_all(dt.date.today() + dt.timedelta(days=cfg["days_ahead"]))
        for i, h in enumerate(pages):
            open(f"sprint_dump_{i}.html", "w", encoding="utf-8").write(h)
            sl = parse_sportoviste(h, dt.datetime(2000, 1, 1))
            ds = sorted({s["start"][:10] for s in sl})
            print(f"Stránka {i}: {len(sl)} volných 30min bloků, dny {ds[0] if ds else '–'} … {ds[-1] if ds else '–'}")
    elif a.dump_memberzone:
        d = _parse_day(a.dump_memberzone)
        mz_cfg = next((c for c in MEMBERZONE if a.sport and c.get("sport") == a.sport), MEMBERZONE[0])
        mz = MemberzoneClient(mz_cfg)
        html = ""
        try:
            html = mz.fetch(d)
            print(f"OK ({mz_cfg['sport_name']}) – akce: {mz.sport_action}; varianta: {mz.variant}")
        except Exception as e:
            print("POZOR:", e)
        if mz.first_html:
            open("memberzone_init.html", "w", encoding="utf-8").write(mz.first_html)
        if mz.last_error_html:
            open("memberzone_error.html", "w", encoding="utf-8").write(mz.last_error_html)
        open("memberzone_dump.html", "w", encoding="utf-8").write(html)
        sl = parse_memberzone(html, dt.datetime(2000, 1, 1), d) if html else []
        courts = sorted({s["court"] for s in sl}, key=_court_key)
        print(f"Tabulka rozpisu: {mz._has_schedule(html)}; první hodina: {_mz_first_hour(html) if html else '–'}; "
              f"zobrazený den: {mz.shown_date(html) if html else '–'}; "
              f"bloků: {len(sl)}, volných: {sum(s['free'] for s in sl)}, kurty: {', '.join(courts) or '–'}")
    elif a.dump_kuklenska:
        _dump_clubspire(next(c for c in CLUBSPIRE if c["name"] == "Kuklenská"),
                        _parse_day(a.dump_kuklenska), "kuklenska_dump.html")
    elif a.dump_viktoria:
        _dump_clubspire(VIKTORIA, _parse_day(a.dump_viktoria), "viktoria_dump.html")
    elif a.dump_xarena or a.dump_lisen or a.dump_jehnice:
        idx = 0 if a.dump_xarena else (1 if a.dump_lisen else 2)
        arg = a.dump_xarena or a.dump_lisen or a.dump_jehnice
        fname = "xarena_dump.html" if a.dump_xarena else ("lisen_dump.html" if a.dump_lisen else "jehnice_dump.html")
        d = _parse_day(arg)
        x = BizzyClient(BIZZY[idx])
        try:
            _, html = x.fetch(d)
        except RuntimeError as e:
            print("POZOR:", e); html = x.last_html
        open(fname, "w", encoding="utf-8").write(html)
        n = len(parse_xarena(html, dt.datetime(2000, 1, 1), d)) if html else 0
        print(f"Rozvrh v odpovědi ({BIZZY[idx]['name']}): {x._has_schedule(html)}, bloků: {n}")
    elif a.dump:
        v = VENUES[0]; rid, (court, slug) = next(iter(v["resources"].items()))
        data = ReenioClient(v).term_list(rid, dt.date.today().isoformat(), slug)
        json.dump(data, open("reenio_dump.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        print("Uloženo do reenio_dump.json")
    elif a.cli:
        collect()
        for s in current_slots(a.city, a.sport):
            if s["free"] is True:
                p = f'{s["price"]} Kč/{s.get("unit", s["block"])} min' if s.get("price") else ""
                print(f'[{s.get("city", "brno")}/{s.get("sport", "badminton")}] {s["start"]}–{s["end"][11:]}  {s["venue"]}  {s["court"]}  {p}')
        for e in STATE["errors"]: print("CHYBA:", e)
        print(f'Načteno za {STATE.get("duration")} s')
    else:
        srv = None
        for port in [a.port, 8765, 5000, 8000, 18080, 0]:
            try:
                srv = Server((a.host, port), H); break
            except OSError as ex:
                print(f"Port {port} nelze použít ({ex.__class__.__name__}), zkouším další…")
        if srv is None:
            raise SystemExit("Nepodařilo se otevřít žádný port.")
        threading.Thread(target=refresher, daemon=True).start()
        print(f"Běží na http://localhost:{srv.server_address[1]}  (ukončení Ctrl+C)")
        if a.host == "0.0.0.0":
            import socket
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(("8.8.8.8", 80))
                print(f"Z mobilu (stejná Wi-Fi): http://{s.getsockname()[0]}:{srv.server_address[1]}"); s.close()
            except OSError:
                pass
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            print("Ukončeno.")