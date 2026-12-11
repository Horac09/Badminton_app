# -*- coding: utf-8 -*-
"""Export statické PWA verze webu (pro GitHub Pages)."""

import datetime as dt
import json
import os
import shutil
import struct

from config import CITIES, SPORTS, venues_for
from core import collect, current_slots, snapshot_state
from .render import (
    CSS,
    EXPORT_SCRIPT,
    PAGE,
    SW_TEMPLATE,
    THEME_HEAD,
    common_i18n,
    day_tab,
    errs_html,
    max_days,
    render_grid,
    tr,
    venues_bar,
    wip_html,
)

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def prepare_icons(src_icon, out_dir):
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


def export_site(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    collect()
    all_slots = current_slots()
    _, _, _, upd, _, errs = snapshot_state()
    today = dt.date.today()

    cities_tabs = "".join(
        f'<a href="#c-{c["id"]}" data-c="{c["id"]}" onclick="showCity(\'{c["id"]}\');return false">'
        f'📍 {tr(c["cs"], c["en"])}</a>'
        for c in CITIES
    )
    sports_tabs = "".join(
        f'<a href="#s-{sp["id"]}" data-s="{sp["id"]}" onclick="showSport(\'{sp["id"]}\');return false">'
        f'{sp["icon"]} {tr(sp["cs"], sp["en"])}</a>'
        for sp in SPORTS
    )
    tabs = []
    for i in range(max_days()):
        d = today + dt.timedelta(days=i)
        ds = d.isoformat()
        tabs.append(day_tab(d, False, f"#{ds}", f' onclick="show(\'{ds}\');return false"'))

    panels, venues_bars = [], []
    for ci, c in enumerate(CITIES):
        for si, sp in enumerate(SPORTS):
            cid, sid = c["id"], sp["id"]
            is_first = ci == 0 and si == 0
            has_v = bool(venues_for(cid, sid))
            venues_bars.append(venues_bar(cid, sid, hidden=not (is_first and has_v)))
            if has_v:
                cs_slots = [
                    s for s in all_slots if s.get("city", "brno") == cid and s.get("sport", "badminton") == sid
                ]
                days_html = []
                for i in range(max_days()):
                    ds = (today + dt.timedelta(days=i)).isoformat()
                    days_html.append(
                        f'<div class=day data-d="{ds}" hidden>'
                        f"<div class=v-now>{render_grid(cs_slots, ds, False, c, sp, errs)}</div>"
                        f"<div class=v-later>{render_grid(cs_slots, ds, True, c, sp, errs)}</div></div>"
                    )
                panels.append(
                    f'<div class=panel id="p-{cid}-{sid}" data-has-venues=1{" hidden" if not is_first else ""}>'
                    f"{''.join(days_html)}</div>"
                )
            else:
                panels.append(
                    f'<div class=panel id="p-{cid}-{sid}" data-has-venues=0{" hidden" if not is_first else ""}>'
                    f"{wip_html(c, sp)}</div>"
                )

    first_has_v = bool(venues_for(CITIES[0]["id"], SPORTS[0]["id"]))
    hide_attr = "" if first_has_v else " hidden"
    css = CSS + ".v-later{display:none}.showlater .v-later{display:block}.showlater .v-now{display:none}"
    src_icon = os.path.join(_ROOT_DIR, "icon.png")
    icons, bg_hex = prepare_icons(src_icon, out_dir)
    primary_icon = icons[0]["src"] if icons else "icon.png"

    head = (
        f'<link rel=icon type="image/png" href="{primary_icon}">'
        "<meta name=apple-mobile-web-app-capable content=yes>"
        "<meta name=apple-mobile-web-app-status-bar-style content=black-translucent>"
        '<meta name=apple-mobile-web-app-title content="Volné kurty">'
        f'<link rel=manifest href="manifest.webmanifest"><link rel=apple-touch-icon href="{primary_icon}">'
    )
    html = PAGE % {
        **common_i18n(),
        "head": head,
        "css": css,
        "theme": THEME_HEAD,
        "status": f'{tr("Aktualizováno", "Updated")} {upd}',
        "button": '<a class="btn ghost" href="#" onclick="location.reload();return false">🔄</a>',
        "cities": cities_tabs,
        "sports": sports_tabs,
        "days": "".join(tabs),
        "bar": (
            f'<div class=bar id=view-bar{hide_attr}><a href="#" onclick="toggleLater(this);return false">'
            f'{tr("Ukázat i neotevřené rezervace", "Show not-yet-open slots")}</a></div>'
        ),
        "venues": "".join(venues_bars),
        "hide_controls": hide_attr,
        "body": "".join(panels),
        "errs": errs_html(errs),
        "script": EXPORT_SCRIPT,
    }
    with open(os.path.join(out_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write(html)
    with open(os.path.join(out_dir, "manifest.webmanifest"), "w", encoding="utf-8") as f:
        json.dump(
            {
                "name": "Volné kurty",
                "short_name": "Volné kurty",
                "start_url": "./",
                "display": "standalone",
                "background_color": bg_hex,
                "theme_color": bg_hex,
                "icons": icons,
            },
            f,
            ensure_ascii=False,
        )
    sw_assets = ["./", "index.html", "manifest.webmanifest"] + [ic["src"] for ic in icons]
    with open(os.path.join(out_dir, "sw.js"), "w", encoding="utf-8") as f:
        f.write(SW_TEMPLATE.replace("__ASSETS__", json.dumps(sw_assets)))
    open(os.path.join(out_dir, ".nojekyll"), "w").close()
    return len(all_slots), errs
