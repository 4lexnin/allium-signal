#!/usr/bin/env python3
"""
Deterministic visual generation for articles.

Charts are rendered from real query data as on-brand HTML, screenshotted to PNG via
headless Chrome (same approach as the dashboard — no matplotlib dependency, full
brand control), then uploaded to Ghost. Deterministic: values come straight from
the data, so nothing is hallucinated (Jay's one manual QA step, removed).

Produces:
  - rwa_breakdown chart (horizontal bars by asset class)
  - branded cover image (title + headline stat)
Both uploaded to Ghost; returns their URLs.
"""

import os
import json
import subprocess
import urllib.request
import urllib.error

import config
import inventory

CITATION_PY = "/Users/alexandrenin/Documents/marketing/.claude/skills/citation-to-blog/citation.py"

PURPLE, INK, MUTE = "#7B2FBE", "#0D0820", "#9985c8"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
FONT = '<link href="https://fonts.googleapis.com/css2?family=Manrope:wght@400;600;700;800&display=swap" rel="stylesheet">'


def _render_png(html: str, out: str, w: int, h: int):
    tmp = out.replace(".png", ".html")
    with open(tmp, "w") as f:
        f.write(f"<!doctype html><html><head><meta charset='utf-8'>{FONT}"
                f"<style>*{{margin:0;padding:0;box-sizing:border-box}}"
                f"html,body{{width:{w}px;height:{h}px;font-family:'Manrope',sans-serif}}</style></head>"
                f"<body>{html}</body></html>")
    subprocess.run([CHROME, "--headless", "--disable-gpu", "--hide-scrollbars",
                    f"--screenshot={out}", f"--window-size={w},{h}",
                    "--default-background-color=00000000", f"file://{tmp}"],
                   capture_output=True, timeout=60)
    return out


def chart_html(snapshot: list[dict], total_b: float, date: str) -> str:
    mx = max(r["mcap_b"] for r in snapshot) if snapshot else 1
    bars = ""
    for r in snapshot:
        w = max(r["mcap_b"] / mx * 100, 2)
        bars += (f"<div style='display:flex;align-items:center;gap:14px;margin-bottom:14px'>"
                 f"<div style='width:230px;font-size:15px;font-weight:600;color:#3d2f5c;text-align:right'>{r['label']}</div>"
                 f"<div style='flex:1;background:#f0ecfa;border-radius:7px;height:34px'>"
                 f"<div style='width:{w}%;height:100%;background:linear-gradient(90deg,{PURPLE},#a45ce0);border-radius:7px'></div></div>"
                 f"<div style='width:70px;font-size:16px;font-weight:800;color:{INK}'>${r['mcap_b']:.1f}B</div></div>")
    return (f"<div style='padding:40px 44px;background:#fff;width:100%;height:100%'>"
            f"<div style='font-size:13px;font-weight:800;letter-spacing:.12em;text-transform:uppercase;color:{PURPLE}'>Allium · onchain RWA data</div>"
            f"<div style='font-size:26px;font-weight:800;color:{INK};margin:6px 0 2px'>${total_b:.1f}B of real-world assets are tokenized onchain</div>"
            f"<div style='font-size:14px;color:{MUTE};font-weight:600;margin-bottom:28px'>By asset class · {date[:10]}</div>"
            f"{bars}"
            f"<div style='font-size:12px;color:{MUTE};margin-top:22px'>Source: Allium crosschain RWA dataset</div></div>")


def cover_html(title: str, stat_line: str) -> str:
    return (f"<div style='width:100%;height:100%;background:{INK};padding:64px;display:flex;"
            f"flex-direction:column;justify-content:space-between;position:relative;overflow:hidden'>"
            f"<div style='position:absolute;right:-120px;top:-120px;width:420px;height:420px;"
            f"background:radial-gradient(circle,{PURPLE},transparent 70%);opacity:.55'></div>"
            f"<div style='font-size:18px;font-weight:800;color:#fff;letter-spacing:-.3px'>Allium</div>"
            f"<div><div style='font-size:56px;font-weight:800;color:#fff;line-height:1.05;max-width:900px'>{title}</div>"
            f"<div style='font-size:22px;font-weight:600;color:{MUTE};margin-top:20px'>{stat_line}</div></div>"
            f"<div style='font-size:15px;font-weight:600;color:{MUTE}'>The data foundation for onchain finance</div></div>")


def ghost_upload(path: str) -> str:
    g = config.ghost_creds()
    token = inventory._ghost_jwt(g["key_id"], g["secret"])
    with open(path, "rb") as f:
        content = f.read()
    boundary = "----alliumboundary7x9"
    fname = os.path.basename(path)
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{fname}\"\r\n"
            f"Content-Type: image/png\r\n\r\n").encode() + content + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(
        f"{g['base']}/ghost/api/admin/images/upload/", data=body, method="POST",
        headers={"Authorization": f"Ghost {token}", "Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)["images"][0]["url"]
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Ghost image upload {e.code}: {e.read().decode()[:200]}")


def cover_via_citation(title: str, subtitle: str, base: str = "A") -> str:
    """Render the house-style cover using the citation-to-blog card generator
    (real Allium A/B blog backgrounds + Manrope overlay). Returns local PNG path."""
    out_png = str(config.CACHE_DIR / "cover.png")
    spec = str(config.CACHE_DIR / "cover.json")
    with open(spec, "w") as f:
        json.dump({"title": title, "subtitle": subtitle, "base": base}, f)
    subprocess.run(["python3", CITATION_PY, "card", "--file", spec, "--out", out_png, "--no-upload"],
                   capture_output=True, timeout=90, check=True)
    return out_png


def generate(snapshot: list[dict], total_b: float, date: str, title: str, stat_line: str,
             cover_title: str | None = None, cover_subtitle: str | None = None, base: str = "A") -> dict:
    # Charts are out for now (fury chart tooling is dark-themed / slide-oriented).
    # Cover only, in the house citation-to-blog style.
    config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cover_png = cover_via_citation(cover_title or title, cover_subtitle or stat_line, base)
    return {"cover_url": ghost_upload(cover_png)}


if __name__ == "__main__":
    snap = [
        {"label": "Tokenized Treasuries & MMFs", "mcap_b": 16.3},
        {"label": "Commodities (gold, etc.)", "mcap_b": 4.3},
        {"label": "Private credit & corporate debt", "mcap_b": 4.1},
        {"label": "Private funds", "mcap_b": 2.4},
        {"label": "Equities / stocks", "mcap_b": 2.3},
        {"label": "Real estate", "mcap_b": 0.1},
    ]
    res = generate(snap, 29.5, "2026-07-15", "What Is Tokenization?",
                   "$29.5B in real-world assets are now tokenized onchain, up 173% in a year")
    print("chart:", res["chart_url"])
    print("cover:", res["cover_url"])