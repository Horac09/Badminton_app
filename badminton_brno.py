#!/usr/bin/env python3
"""
Volné kurty - přehled volných sportovišť (více měst a sportů)

Spuštění:
    pip install requests tzdata pillow
    python badminton_brno.py                             # lokální web (http://localhost:8765)
    python badminton_brno.py --host 0.0.0.0              # web dostupný i z mobilu na stejné Wi-Fi
    python badminton_brno.py --cli                       # výpis volných slotů do konzole
    python badminton_brno.py --cli --city brno --sport squash
    python badminton_brno.py --export site               # statický web pro GitHub Pages (github.io)
    python badminton_brno.py --dump-sys isportsystem +1  # diagnostické stažení HTML pro libovolný systém
    python badminton_brno.py --dump-draken +1            # zkratka pro Draken Brno
"""

import argparse
import datetime as dt

import config
from core import STATE, collect, current_slots, short_err
from scrapers import SCRAPERS
from web.export import export_site
from web.server import serve


def _parse_day(arg):
    return (
        dt.date.today() + dt.timedelta(days=int(arg[1:]))
        if arg.startswith("+")
        else dt.datetime.strptime(arg, "%d.%m.%Y").date()
    )


def _run_dump(system_name, day_arg, sport=None, venue=None):
    scraper = SCRAPERS.get(system_name)
    if not scraper:
        raise SystemExit(f"Neznámý systém '{system_name}'. Dostupné: {', '.join(sorted(SCRAPERS))}")
    cfgs = getattr(config, scraper.config_attr, [])
    if not cfgs:
        raise SystemExit(f"V config.{scraper.config_attr} nejsou žádné položky.")
    cfg = next(
        (
            c
            for c in cfgs
            if (not venue or venue.lower() in c["name"].lower())
            and (not sport or c.get("sport") == sport)
        ),
        cfgs[0],
    )
    try:
        scraper.dump(cfg, _parse_day(day_arg))
    except Exception as e:
        raise SystemExit(f"Chyba: {short_err(e)}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--export", metavar="SLOZKA")
    ap.add_argument("--cli", action="store_true")
    ap.add_argument("--city", default=None, help="Filtr města pro --cli (např. brno, praha)")
    ap.add_argument("--sport", default=None, help="Filtr sportu pro --cli a --dump (např. badminton, squash, tenis)")
    ap.add_argument("--venue", default=None, help="Filtr názvu haly pro --dump-sys")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")

    # Univerzální diagnostický dump pro libovolný registrovaný systém
    ap.add_argument("--dump-sys", nargs=2, metavar=("SYSTEM", "DEN"), help="Např. --dump-sys isportsystem +1")

    # Zpětně kompatibilní zkratky pro jednotlivé haly a systémy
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
    ap.add_argument("--dump-draken", nargs="?", const="+1", default=None)
    ap.add_argument("--dump-isportsystem", nargs="?", const="+1", default=None)
    a = ap.parse_args()

    if a.export:
        n, errs = export_site(a.export)
        print(f"Export hotov: {a.export}/index.html ({n} slotů, {len(errs)} chyb)")
        for e in errs:
            print("CHYBA:", e)
    elif a.dump_sys:
        _run_dump(a.dump_sys[0], a.dump_sys[1], sport=a.sport, venue=a.venue)
    elif a.dump_draken or a.dump_isportsystem:
        _run_dump("isportsystem", a.dump_draken or a.dump_isportsystem, sport=a.sport, venue=a.venue or "Draken")
    elif a.dump_clubclassic:
        _run_dump("clubclassic", a.dump_clubclassic, sport=a.sport, venue=a.venue)
    elif a.dump_fit4all:
        _run_dump("fit4all", a.dump_fit4all, sport=a.sport, venue=a.venue)
    elif a.dump_sprint:
        _run_dump("sportoviste", "+0", sport=a.sport, venue=a.venue)
    elif a.dump_memberzone:
        _run_dump("memberzone", a.dump_memberzone, sport=a.sport, venue=a.venue)
    elif a.dump_kuklenska:
        _run_dump("clubspire", a.dump_kuklenska, sport=a.sport, venue="Kuklenská")
    elif a.dump_viktoria:
        _run_dump("clubspire", a.dump_viktoria, sport=a.sport, venue="Viktoria")
    elif a.dump_xarena:
        _run_dump("bizzy", a.dump_xarena, sport=a.sport, venue="Xarena")
    elif a.dump_lisen:
        _run_dump("bizzy", a.dump_lisen, sport=a.sport, venue="Líšeň")
    elif a.dump_jehnice:
        _run_dump("bizzy", a.dump_jehnice, sport=a.sport, venue="Jehnice")
    elif a.dump:
        _run_dump("reenio", "+0", sport=a.sport, venue=a.venue)
    elif a.cli:
        collect()
        for s in current_slots(a.city, a.sport):
            if s["free"] is True:
                p = f'{s["price"]} Kč/{s.get("unit", s["block"])} min' if s.get("price") else ""
                print(
                    f'[{s.get("city", "brno")}/{s.get("sport", "badminton")}] '
                    f'{s["start"]}–{s["end"][11:]}  {s["venue"]}  {s["court"]}  {p}'
                )
        for e in STATE["errors"]:
            print("CHYBA:", e)
        print(f'Načteno za {STATE.get("duration")} s')
    else:
        serve(a.host, a.port)
