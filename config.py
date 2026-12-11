# -*- coding: utf-8 -*-
"""Konfigurace aplikace Volné kurty – konstanty, města, sporty a seznamy hal."""

BUY_ME_A_COFFEE_URL = "https://buymeacoffee.com/horac09"  # prázdné "" = tlačítko se skryje

REFRESH_MIN = 30              # obnova dat na pozadí (min)
NIGHT_PAUSE = (0, 6)          # mezi 00:00 a 06:00 neobnovovat na pozadí (None = vypnout)
MANUAL_COOLDOWN_SEC = 60      # minimální rozestup mezi ručním kliknutím na Obnovit
DAYS_AHEAD = 14               # kolik dní dopředu načítat (výchozí)
MAX_WORKERS = 5               # max. souběžných vláken napříč různými servery (PER_HOST=1 stále chrání každý web)
PER_HOST = 1                  # max. 1 souběžné spojení na jeden web
TIMEOUT = (8, 22)             # (connect, read) timeout v sekundách
RETRIES = 2                   # 1 opakování s novou session při výpadku spojení / SSLEOFError
MAX_FAILS_IN_ROW = 2          # po 2 neúspěšných dnech za sebou web v tomto kole vzdáme
GRID_STEP_MIN = 30            # řádek mřížky = 30 min
GRID_DAY_FROM = "07:00"       # mřížka vždy ukáže aspoň tento rozsah (i bez volných termínů)
GRID_DAY_TO = "22:00"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36")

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
        "delay": 1.0,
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
        "delay": 1.2,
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
        "delay": 1.2,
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
        "delay": 1.2,
        "enabled": True,
        "cookie": "",
    },
]

# --- Clubspire timeline (Viktoria, Kuklenská, a další kluby v ČR na *.clubspire.cz)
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
        "delay": 1.2,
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
        "delay": 1.2,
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
        "delay": 1.2,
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
        "delay": 1.2,
        "enabled": True,
    },
    {
        "city": "brno",
        "sport": "squash",
        "name": "Fitness Boby",
        "maps": "https://maps.app.goo.gl/f1viLAhFfxHbN38o9",
        "base": "https://rezervace.fitnessboby.cz:28080",
        "sport_name": "Squash",
        "sport_index": 0,
        "sport_count": 2,
        "days_ahead": 14,
        "parallel": 1,
        "delay": 1.2,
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
        "delay": 1.2,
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
        "delay": 1.2,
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
        "delay": 1.2,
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
        "delay": 1.2,
        "enabled": True,
    },
    {
        "city": "brno",
        "sport": "tenis",
        "name": "Hala Sprint",
        "maps": "https://maps.app.goo.gl/NgLHT3WhJdYyYNEb8",
        "url": "https://memberzone.cz/sprint_tenis/Sportoviste.aspx?ID_Sportoviste=1&NAZEV=Tenis+hala",
        "days_ahead": 14,
        "delay": 1.2,
        "enabled": True,
    },
]

# --- Fit4All (/cs/online-rezervace?date=YYYY-MM-DD&activity=...)
FIT4ALL = [
    {
        "city": "brno",
        "sport": "badminton",
        "name": "Fit4All",
        "maps": "https://maps.app.goo.gl/iT1ABDjMrc2Z9n3B6",
        "url": "https://www.fit4all.cz/cs/online-rezervace",
        "activity": "6",
        "days_ahead": 14,
        "parallel": 1,
        "delay": 1.2,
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
        "parallel": 1,
        "delay": 1.2,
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
        "delay": 1.5,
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
        "delay": 1.5,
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
        "delay": 1.5,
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
        "delay": 1.5,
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
        "delay": 1.5,
        "enabled": False,
    },
]

# --- iSportSystem (*.isportsystem.cz – Draken Brno, …)
ISPORTSYSTEM = [
    {
        "city": "brno",
        "sport": "squash",
        "name": "Draken Brno",
        "maps": "https://www.google.com/maps/search/?api=1&query=Squash+Draken+Brno",
        "base": "https://squash-draken.isportsystem.cz",
        "sport_name": "Squash",
        "id_sport": "1",
        "days_ahead": 14,
        "parallel": 1,
        "delay": 1.5,
        "enabled": True,
    },
]

ALL_CONFIG_LISTS = (
    VENUES,
    BIZZY,
    CLUBSPIRE,
    MEMBERZONE,
    SPORTOVISTE,
    FIT4ALL,
    CLUBCLASSIC,
    ISPORTSYSTEM,
)


def enabled_configs():
    return [c for lst in ALL_CONFIG_LISTS for c in lst if c.get("enabled", True)]


def venues_for(city, sport):
    seen, out = set(), []
    for c in enabled_configs():
        if c.get("city", "brno") == city and c.get("sport", "badminton") == sport and c["name"] not in seen:
            seen.add(c["name"])
            out.append(c["name"])
    return out


def maps_for(city, sport):
    return {
        c["name"]: c.get("maps", "")
        for c in enabled_configs()
        if c.get("city", "brno") == city and c.get("sport", "badminton") == sport
    }