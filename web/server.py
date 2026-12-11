# -*- coding: utf-8 -*-
"""Lokální HTTP server pro živé prohlížení a ruční aktualizaci dat."""

import datetime as dt
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
from socketserver import ThreadingMixIn
import threading
from urllib.parse import parse_qs, urlencode, urlparse

from config import CITIES, SPORTS, venues_for
from core import current_slots, refresh_now, refresher, snapshot_state
from .render import (
    CSS,
    PAGE,
    THEME_HEAD,
    common_i18n,
    day_tab,
    errs_html,
    max_days,
    render_grid,
    render_list,
    tr,
    venues_bar,
)

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/refresh":
            refresh_now()
            self.send_response(303)
            self.send_header("Location", "/" + (("?" + u.query) if u.query else ""))
            self.end_headers()
            return
        if u.path == "/icon.png":
            src_icon = os.path.join(_ROOT_DIR, "icon.png")
            if os.path.isfile(src_icon):
                with open(src_icon, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.end_headers()
                try:
                    self.wfile.write(page.encode())
                except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                    pass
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
        if show_later:
            params["later"] = 1
        if show_all:
            params["all"] = 1
        link = lambda **kw: "?" + urlencode({k: v for k, v in {**params, **kw}.items() if v is not None})

        cities_tabs = "".join(
            f'<a class="{"sel" if c["id"] == city else ""}" href="{link(c=c["id"])}">'
            f'📍 {tr(c["cs"], c["en"])}</a>'
            for c in CITIES
        )
        sports_tabs = "".join(
            f'<a class="{"sel" if sp["id"] == sport else ""}" href="{link(s=sp["id"])}">'
            f'{sp["icon"]} {tr(sp["cs"], sp["en"])}</a>'
            for sp in SPORTS
        )
        has_venues = bool(venues_for(city, sport))
        days = "".join(
            day_tab(
                today + dt.timedelta(days=i),
                (today + dt.timedelta(days=i)).isoformat() == day,
                link(d=(today + dt.timedelta(days=i)).isoformat()),
            )
            for i in range(max_days())
        )
        bar = [
            f'<a href="{link(v="list" if view == "grid" else "grid")}">'
            f'{tr("☰ Seznam", "☰ List") if view == "grid" else tr("▦ Mřížka", "▦ Grid")}</a>',
            f'<a class="{"on" if show_later else ""}" href="{link(later=None if show_later else 1)}">'
            f'{tr("Ukázat i neotevřené rezervace", "Show not-yet-open slots")}</a>',
        ]
        if view == "list":
            bar.append(
                f'<a class="{"on" if show_all else ""}" href="{link(all=None if show_all else 1)}">'
                f'{tr("i obsazené", "incl. booked")}</a>'
            )

        slots = current_slots(city, sport) if has_venues else []
        loading, done, total, upd, dur, errs = snapshot_state()

        body = (
            render_grid(slots, day, show_later, city_map[city], sport_map[sport], errs)
            if view == "grid"
            else render_list(slots, day, show_later, show_all, city_map[city], sport_map[sport])
        )
        if loading:
            status = f'<span class=load>{tr("Načítám…", "Loading…")} {done}/{total}</span>'
            button = ""
        else:
            status = f'{tr("Aktualizováno", "Updated")} {upd or "–"}' + (f" · {dur} s" if dur else "")
            button = f'<a class="btn{" warn" if errs else ""}" href="/refresh?{urlencode(params)}">🔄 {tr("Obnovit", "Refresh")}</a>'

        hide_attr = "" if has_venues else " hidden"
        head_parts = ['<link rel=icon type="image/png" href="/icon.png">']
        if loading:
            head_parts.append("<meta http-equiv=refresh content=3>")
        page = PAGE % {
            **common_i18n(),
            "head": "".join(head_parts),
            "css": CSS,
            "theme": THEME_HEAD,
            "status": status,
            "button": button,
            "cities": cities_tabs,
            "sports": sports_tabs,
            "days": days,
            "bar": f"<div class=bar id=view-bar{hide_attr}>{''.join(bar)}</div>",
            "venues": venues_bar(city, sport, hidden=not has_venues),
            "hide_controls": hide_attr,
            "body": body,
            "errs": errs_html(errs),
            "script": "",
        }
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        try:
            self.wfile.write(page.encode())
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            pass


class Server(ThreadingMixIn, HTTPServer):
    daemon_threads = True


def serve(host="127.0.0.1", port=8765):
    srv = None
    for p in [port, 8765, 5000, 8000, 18080, 0]:
        try:
            srv = Server((host, p), H)
            break
        except OSError as ex:
            print(f"Port {p} nelze použít ({ex.__class__.__name__}), zkouším další…")
    if srv is None:
        raise SystemExit("Nepodařilo se otevřít žádný port.")
    threading.Thread(target=refresher, daemon=True).start()
    print(f"Běží na http://localhost:{srv.server_address[1]}  (ukončení Ctrl+C)")
    if host == "0.0.0.0":
        import socket
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            print(f"Z mobilu (stejná Wi-Fi): http://{s.getsockname()[0]}:{srv.server_address[1]}")
            s.close()
        except OSError:
            pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("Ukončeno.")
