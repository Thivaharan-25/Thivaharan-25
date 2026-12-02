#!/usr/bin/env python3
"""Build the GitHub profile README and its SVG cards.

Python standard library only. Reads config/profile.json plus public GitHub API data,
writes SVG cards under assets/ and fills the marker blocks in README.md.

Safety rules:
- Every API request is made before anything is written. On any API error the script
  prints a warning, keeps all existing files and exits 0.
- Every SVG is parsed as XML before it is written. Files are written atomically and
  only when their content changes.
- The visible "last changed" date moves only when the generated data changes, so
  running the script twice in a row changes nothing.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import html
import json
import os
import re
import sys
import tempfile
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config" / "profile.json"
README = ROOT / "README.md"
STATE = ROOT / "assets" / "analytics" / "state.json"
API = "https://api.github.com"

# ---------------------------------------------------------------- design tokens
THEMES = {
    "dark": {
        "bg": "#0D1117", "card": "#161B22", "elev": "#21262D", "border": "#30363D",
        "text": "#F0F6FC", "muted": "#8B949E", "accent": "#58A6FF",
        "ok": "#3FB950", "warn": "#D29922", "off": "#8B949E",
    },
    "light": {
        "bg": "#FFFFFF", "card": "#F6F8FA", "elev": "#EAEEF2", "border": "#D0D7DE",
        "text": "#1F2328", "muted": "#59636E", "accent": "#0969DA",
        "ok": "#1A7F37", "warn": "#9A6700", "off": "#59636E",
    },
}
SANS = "Inter, 'Segoe UI', -apple-system, BlinkMacSystemFont, Helvetica, Arial, sans-serif"
MONO = "'JetBrains Mono', Consolas, 'SFMono-Regular', Menlo, monospace"

# Logos that are black in the source and would vanish on a dark background.
DARK_RECOLOR = {"github": "#F0F6FC", "expo": "#F0F6FC"}
LIGHT_RECOLOR = {"expo": "#1F2328"}
FORCE_FILL = {"linkedin": "#0A66C2"}  # source has no fill at all

LANG_COLORS = {
    "TypeScript": "#3178C6", "JavaScript": "#F1E05A", "C#": "#178600", "HTML": "#E34C26",
    "CSS": "#663399", "SCSS": "#C6538C", "Python": "#3572A5", "PLpgSQL": "#336790",
    "TSQL": "#E38C00", "PowerShell": "#5391FE", "Shell": "#89E051", "Dockerfile": "#4F8FA8",
    "Other": "#8B949E",
}
STATUS_TONE = {"in development": "accent", "released": "ok", "maintained": "ok",
               "planned": "warn", "archived": "off"}


# ---------------------------------------------------------------- small helpers
def esc(text) -> str:
    """Escape text for SVG/XML."""
    return html.escape(str(text), quote=True)


def md_esc(text) -> str:
    """Escape text for a Markdown table cell or list item."""
    s = str(text).replace("\\", "\\\\")
    for ch in "|[]<>*_`#":
        s = s.replace(ch, "\\" + ch)
    return s.replace("\n", " ")


def safe_url(url):
    return url if isinstance(url, str) and url.startswith("https://") else None


def text_width(text: str, size: float, bold: bool = False, spacing: float = 0.0,
               mono: bool = False) -> float:
    factor = 0.61 if mono else (0.56 if bold else 0.52)
    return len(text) * (size * factor + spacing)


def fit(text: str, max_px: float, size: float, bold: bool = False, mono: bool = False) -> str:
    """Shorten text with an ellipsis so it fits max_px."""
    if text_width(text, size, bold, mono=mono) <= max_px:
        return text
    while text and text_width(text + "...", size, bold, mono=mono) > max_px:
        text = text[:-1]
    return text.rstrip(" -") + "..."


def wrap(text: str, max_px: float, size: float) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for w in words:
        cand = (cur + " " + w).strip()
        if text_width(cand, size) <= max_px or not cur:
            cur = cand
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def atomic_write(path: Path, data: str) -> bool:
    """Write only if changed. Returns True when the file changed."""
    if path.exists() and path.read_text(encoding="utf-8") == data:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=path.suffix)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(data)
    os.replace(tmp, path)
    return True


def check_svg(name: str, svg: str) -> str:
    ET.fromstring(svg)  # raises on invalid XML
    lowered = svg.lower()
    if "<script" in lowered or "http://" in lowered.replace("http://www.w3.org", ""):
        raise ValueError(f"{name}: SVG contains a script or external http reference")
    return svg


# ---------------------------------------------------------------- icons
def lucide_inner(name: str) -> str:
    src = (ROOT / "assets/icons/lucide-src" / f"{name}.svg").read_text(encoding="utf-8")
    m = re.search(r"<svg[^>]*>(.*)</svg>", src, re.S)
    return re.sub(r"\s+", " ", m.group(1)).strip()


def lucide(name: str, x: float, y: float, size: float, color: str, width: float = 2) -> str:
    s = size / 24
    return (f'<g transform="translate({x} {y}) scale({s:.4f})" fill="none" stroke="{color}" '
            f'stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round">'
            f'{lucide_inner(name)}</g>')


def logo_data(name: str, theme: str) -> str:
    svg = (ROOT / "assets/icons/tech-src" / f"{name}.svg").read_text(encoding="utf-8")
    svg = re.sub(r"<!--.*?-->", "", svg, flags=re.S).strip()
    recolor = (DARK_RECOLOR if theme == "dark" else LIGHT_RECOLOR).get(name)
    fill = FORCE_FILL.get(name) or recolor
    if recolor and name == "github":
        svg = svg.replace("#181616", recolor)
    elif fill:
        svg = re.sub(r"<svg\b", f'<svg fill="{fill}"', svg, count=1)
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


def logo(name: str, x: float, y: float, size: float, theme: str) -> str:
    return (f'<image x="{x}" y="{y}" width="{size}" height="{size}" '
            f'href="{logo_data(name, theme)}"/>')


# ---------------------------------------------------------------- svg shell
def svg_doc(w: float, h: float, title: str, body: str, t: dict, bg: str | None = None) -> str:
    fill = bg or t["card"]
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
            f'viewBox="0 0 {w} {h}" role="img" aria-label="{esc(title)}">'
            f'<title>{esc(title)}</title>'
            f'<rect x="0.5" y="0.5" width="{w - 1}" height="{h - 1}" rx="12" fill="{fill}" '
            f'stroke="{t["border"]}"/>{body}</svg>\n')


def txt(x, y, s, size, color, weight=400, mono=False, anchor="start", spacing=0.0):
    fam = MONO if mono else SANS
    ls = f' letter-spacing="{spacing}"' if spacing else ""
    return (f'<text x="{x}" y="{y}" font-family="{esc(fam)}" font-size="{size}" '
            f'font-weight="{weight}" fill="{color}" text-anchor="{anchor}"{ls}>{esc(s)}</text>')


def icon_tile(name: str, x: float, y: float, t: dict, size: float = 40) -> str:
    return (f'<rect x="{x}" y="{y}" width="{size}" height="{size}" rx="9" fill="{t["elev"]}" '
            f'stroke="{t["border"]}"/>' + lucide(name, x + size * 0.25, y + size * 0.25,
                                                  size * 0.5, t["accent"]))


def pill(x, y, label, t, tone="accent", size=12.5):
    w = text_width(label, size, bold=True) + 22
    color = t[tone]
    return (f'<rect x="{x}" y="{y}" width="{w:.1f}" height="24" rx="12" fill="{t["elev"]}" '
            f'stroke="{color}" stroke-opacity="0.6"/>'
            f'<circle cx="{x + 11}" cy="{y + 12}" r="3.5" fill="{color}"/>'
            + txt(x + 19, y + 16.5, label, size, color, 600)), w + 4


def chip(x, y, label, t, size=12.5):
    w = text_width(label, size, mono=True) + 18
    return (f'<rect x="{x}" y="{y}" width="{w:.1f}" height="24" rx="6" fill="{t["elev"]}" '
            f'stroke="{t["border"]}"/>' + txt(x + 9, y + 16.5, label, size, t["muted"], 500,
                                              mono=True)), w + 6


# ---------------------------------------------------------------- static cards
def banner(cfg: dict, theme: str) -> str:
    t = THEMES[theme]
    W, H = 1200, 400
    dots = []
    for gx in range(14):
        for gy in range(9):
            op = 0.10 + 0.25 * ((gx + gy) % 5 == 0)
            dots.append(f'<circle cx="{770 + gx * 30}" cy="{80 + gy * 30}" r="1.8" '
                        f'fill="{t["accent"]}" fill-opacity="{op:.2f}"/>')
    logos = ["csharp", "dotnetcore", "angular", "typescript", "react", "microsoftsqlserver"]
    row = "".join(
        f'<rect x="{x}" y="{y}" width="64" height="64" rx="14" fill="{t["card"]}" stroke="{t["border"]}"/>'
        + logo(n, x + 14, y + 14, 36, theme)
        for i, n in enumerate(logos)
        for x, y in [(944 + (i % 3) * 80, 118 + (i // 3) * 84)])
    body = (
        f'<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0" stop-color="{t["bg"]}"/><stop offset="1" stop-color="{t["card"]}"/>'
        f'</linearGradient></defs>'
        f'<rect x="1" y="1" width="{W - 2}" height="{H - 2}" rx="18" fill="url(#g)"/>'
        + "".join(dots) + row
        + f'<rect x="72" y="92" width="56" height="5" rx="2.5" fill="{t["accent"]}"/>'
        + txt(72, 140, f"github.com/{cfg['username']}", 20, t["muted"], 500, mono=True)
        + txt(72, 212, cfg["name"], 62, t["text"], 700)
        + txt(72, 262, cfg["headline"], 26, t["accent"], 600)
        + txt(72, 302, cfg["subheadline"], 22, t["muted"], 400)
        + lucide("map-pin", 72, 326, 20, t["muted"])
        + txt(100, 343, cfg["location"], 19, t["muted"], 500)
    )
    title = f"{cfg['name']}: {cfg['headline']}"
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
            f'role="img" aria-label="{esc(title)}"><title>{esc(title)}</title>'
            f'<rect x="0.5" y="0.5" width="{W - 1}" height="{H - 1}" rx="18" fill="{t["bg"]}" '
            f'stroke="{t["border"]}"/>{body}</svg>\n')


def contact_button(c: dict, theme: str) -> str:
    t = THEMES[theme]
    W, H = 160, 44
    mark = (logo(c["logo"], 18, 12, 20, theme) if c.get("logo")
            else lucide(c["icon"], 18, 12, 20, t["accent"]))
    body = mark + txt(48, 27.5, c["label"], 15, t["text"], 600)
    return svg_doc(W, H, c["label"], body, t)


def focus_cards(cfg: dict, theme: str) -> list[str]:
    t = THEMES[theme]
    W = 410
    wrapped = [wrap(f["body"], W - 48, 14.5) for f in cfg["focus"]]
    H = 118 + 22 * max(len(w) for w in wrapped)
    out = []
    for f, lines in zip(cfg["focus"], wrapped):
        body = icon_tile(f["icon"], 24, 24, t) + txt(78, 50, f["title"], 17, t["text"], 650)
        body += "".join(txt(24, 98 + i * 22, ln, 14.5, t["muted"]) for i, ln in enumerate(lines))
        out.append(svg_doc(W, H, f"{f['title']}: {f['body']}", body, t))
    return out


def stack_cards(cfg: dict, theme: str) -> list[str]:
    t = THEMES[theme]
    W, cell = 410, 90
    has_chips = any(g.get("chips") for g in cfg["stack"])
    H = 206 + (40 if has_chips else 0)
    out = []
    for g in cfg["stack"]:
        body = icon_tile(g["icon"], 24, 24, t) + txt(78, 50, g["title"], 17, t["text"], 650)
        for i, item in enumerate(g["items"][:4]):
            cx = 24 + i * cell + cell / 2 - 6
            body += (f'<rect x="{cx - 30}" y="86" width="60" height="60" rx="12" fill="{t["elev"]}" '
                     f'stroke="{t["border"]}"/>' + logo(item["logo"], cx - 18, 98, 36, theme)
                     + txt(cx, 170, item["name"], 13, t["muted"], 500, anchor="middle"))
        x = 24
        for c in g.get("chips", []):
            frag, w = chip(x, 192, c, t, 12)
            body += frag
            x += w
        label = f"{g['title']}: " + ", ".join(i["name"] for i in g["items"] + [
            {"name": c} for c in g.get("chips", [])])
        out.append(svg_doc(W, H, label, body, t))
    return out


def lucide_copy(name: str, theme: str) -> str:
    src = (ROOT / "assets/icons/lucide-src" / f"{name}.svg").read_text(encoding="utf-8")
    src = re.sub(r"<!--.*?-->", "", src, flags=re.S).strip()
    src = re.sub(r'\s*class="[^"]*"', "", src)
    return src.replace("currentColor", THEMES[theme]["accent"]) + "\n"


# ---------------------------------------------------------------- dynamic cards
def project_cards(cfg: dict, repos: dict, theme: str) -> list[str]:
    t = THEMES[theme]
    W = 410
    wrapped = [wrap(p["description"], W - 48, 14.5) for p in cfg["projects"]]
    n = max(len(w) for w in wrapped)
    H = 232 + 22 * n
    out = []
    for p, lines in zip(cfg["projects"], wrapped):
        r = repos[p["repo"]]
        body = icon_tile("folder-git-2", 24, 24, t) + txt(78, 44, fit(p["title"], W - 78 - 20, 17, True), 17, t["text"], 650)
        body += txt(78, 64, fit(p["repo"], W - 78 - 20, 12, mono=True), 12, t["muted"], 500, mono=True)
        body += "".join(txt(24, 104 + i * 22, ln, 14.5, t["muted"]) for i, ln in enumerate(lines))
        y = 104 + 22 * n + 4
        frag, _ = pill(24, y, p["status"], t, STATUS_TONE.get(p["status"].lower(), "accent"))
        body += frag
        x, y2 = 24, y + 36
        for tech in p["tech"]:
            frag, w = chip(x, y2, tech, t, 12)
            if x + w > W - 24:
                break
            body += frag
            x += w
        fy = H - 26
        body += f'<line x1="24" y1="{fy - 24}" x2="{W - 24}" y2="{fy - 24}" stroke="{t["border"]}"/>'
        lang = r.get("language") or "n/a"
        body += (f'<circle cx="30" cy="{fy - 4.5}" r="6" fill="{LANG_COLORS.get(lang, LANG_COLORS["Other"])}"/>'
                 + txt(42, fy, lang, 13, t["muted"], 500))
        body += lucide("star", 150, fy - 13, 16, t["muted"]) + txt(172, fy, str(r["stars"]), 13, t["muted"], 500)
        body += lucide("clock", 212, fy - 13, 16, t["muted"])
        body += txt(234, fy, f"last push {r['pushed'] or 'n/a'}", 13, t["muted"], 500)
        out.append(svg_doc(W, H, f"{p['title']} ({p['status']}): {p['description']}", body, t))
    return out


def status_card(cfg: dict, data: dict, theme: str) -> str:
    t = THEMES[theme]
    W, H = 831, 122
    b = cfg["building"][0] if cfg["building"] else None
    cols = [
        ("FOCUS", "target", cfg.get("status_focus") or (cfg["focus"][0]["title"] if cfg["focus"] else "n/a"),
         cfg.get("status_focus_sub", "")),
        ("BUILDING", "hammer", b["title"] if b else "n/a", b["phase"] if b else ""),
        ("LAST PUBLIC PUSH", "git-commit-horizontal", data["last_push"]["date"] or "n/a",
         data["last_push"]["repo"].split("/")[-1] if data["last_push"]["repo"] else ""),
        ("LATEST RELEASE", "tag", data["releases"][0]["tag"] if data["releases"] else "None yet",
         data["releases"][0]["repo"].split("/")[-1] if data["releases"] else "no public releases"),
    ]
    colw = (W - 48) / 4
    body = ""
    for i, (label, icon, value, sub) in enumerate(cols):
        x = 24 + i * colw
        if i:
            body += f'<line x1="{x - 12}" y1="24" x2="{x - 12}" y2="{H - 24}" stroke="{t["border"]}"/>'
        body += lucide(icon, x, 26, 16, t["accent"])
        body += txt(x + 24, 39, label, 11, t["muted"], 600, mono=True, spacing=0.6)
        body += txt(x, 70, fit(value, colw - 20, 15, True), 15, t["text"], 650)
        body += txt(x, 94, fit(sub, colw - 20, 13), 13, t["muted"])
    label = "Status: " + "; ".join(f"{c[0].title()}: {c[2]} {c[3]}".strip() for c in cols)
    return svg_doc(W, H, label, body, t)


def stats_card(data: dict, theme: str) -> str:
    t = THEMES[theme]
    W, H = 831, 132
    contrib = data["contributions"]
    tiles = [
        ("Public repos", "folder-git-2", str(data["public_repos"])),
        ("Stars on my repos", "star", str(data["stars"])),
        ("Followers", "users", str(data["followers"])),
        ("Contributions, last 12 months", "activity", str(contrib) if contrib is not None else "n/a"),
    ]
    tw = (W - 48 - 3 * 12) / 4
    body = ""
    for i, (label, icon, value) in enumerate(tiles):
        x = 24 + i * (tw + 12)
        body += f'<rect x="{x}" y="22" width="{tw}" height="{H - 44}" rx="10" fill="{t["elev"]}"/>'
        body += lucide(icon, x + 16, 36, 18, t["accent"])
        body += txt(x + 16, 90, value, 28, t["text"], 700)
        body += txt(x + 16, 108 - 0, label if len(label) < 26 else "Contributions (12 mo)", 12.5, t["muted"], 500)
    label = "GitHub stats: " + ", ".join(f"{l}: {v}" for l, _, v in tiles)
    return svg_doc(W, H, label, body, t)


def languages_card(data: dict, theme: str) -> str:
    t = THEMES[theme]
    langs = data["languages"]
    W = 831
    rows = (len(langs) + 2) // 3
    H = 124 + rows * 28
    body = lucide("code-xml", 24, 24, 20, t["accent"]) + txt(54, 40, "Languages", 17, t["text"], 650)
    body += txt(W - 24, 40, "by code size in my public and featured repos", 12.5, t["muted"], anchor="end")
    x, bw = 24, W - 48
    body += f'<clipPath id="bar"><rect x="24" y="62" width="{bw}" height="12" rx="6"/></clipPath><g clip-path="url(#bar)">'
    for name, pct in langs:
        w = bw * pct / 100
        body += f'<rect x="{x:.2f}" y="62" width="{w + 0.5:.2f}" height="12" fill="{LANG_COLORS.get(name, LANG_COLORS["Other"])}"/>'
        x += w
    body += "</g>"
    colw = (W - 48) / 3
    for i, (name, pct) in enumerate(langs):
        cx = 24 + (i % 3) * colw
        cy = 108 + (i // 3) * 28
        body += f'<circle cx="{cx + 6}" cy="{cy - 4.5}" r="6" fill="{LANG_COLORS.get(name, LANG_COLORS["Other"])}"/>'
        body += txt(cx + 20, cy, name, 14, t["text"], 500)
        body += txt(cx + colw - 24, cy, f"{pct:.1f}%", 13, t["muted"], 500, mono=True, anchor="end")
    label = "Languages: " + ", ".join(f"{n} {p:.1f}%" for n, p in langs)
    return svg_doc(W, H, label, body, t)


# ---------------------------------------------------------------- github api
class ApiError(Exception):
    pass


def token():
    return os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")


def api(path: str, method="GET", body=None):
    url = path if path.startswith("https://") else API + path
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "profile-readme-builder",
               "X-GitHub-Api-Version": "2022-11-28"}
    if token():
        headers["Authorization"] = f"Bearer {token()}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode())
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise ApiError(f"{method} {path}: {exc}") from None


def collect(cfg: dict, state: dict) -> dict:
    user = cfg["username"]
    profile_repo = f"{user}/{user}".lower()
    owners = {o.lower() for o in cfg["activity_owners"]}
    hidden = {h.lower() for h in cfg.get("hide_repos", [])}

    u = api(f"/users/{user}")
    own = api(f"/users/{user}/repos?per_page=100&type=owner&sort=pushed")
    own = [r for r in own if not r["private"]]
    repo_info = {r["full_name"].lower(): r for r in own}

    def info(full: str) -> dict:
        key = full.lower()
        if key not in repo_info:
            repo_info[key] = api(f"/repos/{full}")
        return repo_info[key]

    # Featured projects
    projects = {}
    for p in cfg["projects"]:
        r = info(p["repo"])
        projects[p["repo"]] = {"language": r.get("language"), "stars": r["stargazers_count"],
                               "pushed": (r.get("pushed_at") or "")[:10] or None}

    # Languages: owned public non-fork repos (minus profile repo) + configured extra repos
    lang_repos = [r["full_name"] for r in own
                  if not r["fork"] and r["full_name"].lower() != profile_repo]
    lang_repos += [x for x in cfg.get("language_extra_repos", []) if x not in lang_repos]
    totals: dict[str, int] = {}
    for full in lang_repos:
        for name, size in api(f"/repos/{full}/languages").items():
            totals[name] = totals.get(name, 0) + size
    grand = sum(totals.values()) or 1
    ranked = sorted(totals.items(), key=lambda kv: (-kv[1], kv[0]))
    top = [(n, round(100 * s / grand, 1)) for n, s in ranked[:8] if 100 * s / grand >= 0.1]
    rest = round(100 - sum(p for _, p in top), 1)
    if rest >= 0.1:
        top.append(("Other", rest))

    # Releases on owned repos and featured repos
    releases = []
    for full in sorted({r["full_name"] for r in own if not r["fork"]} | set(projects)):
        for rel in api(f"/repos/{full}/releases?per_page=3"):
            if rel.get("draft") or not safe_url(rel.get("html_url")):
                continue
            releases.append({"repo": full, "tag": rel["tag_name"], "name": rel.get("name") or rel["tag_name"],
                             "date": (rel.get("published_at") or "")[:10], "url": rel["html_url"]})
    releases.sort(key=lambda r: (r["date"], r["repo"]), reverse=True)

    # Public activity: one entry per repo per day, owned repos only, no forks/bots/profile repo
    activity, seen = [], set()
    labels = {"PushEvent": "Pushed to", "CreateEvent": "Created", "ReleaseEvent": "Published a release in",
              "PullRequestEvent": "Pull request in", "IssuesEvent": "Issue in"}
    for page in (1, 2, 3):
        events = api(f"/users/{user}/events/public?per_page=100&page={page}")
        for ev in events:
            full = ev["repo"]["name"]
            if ev["type"] not in labels or ev["actor"]["login"].endswith("[bot]"):
                continue
            if (full.split("/")[0].lower() not in owners or full.lower() == profile_repo
                    or full.lower() in hidden):
                continue
            if ev["type"] == "CreateEvent" and ev["payload"].get("ref_type") != "repository":
                continue
            r = info(full)
            if r.get("fork") or r.get("private"):
                continue
            day = ev["created_at"][:10]
            if (full, day) in seen:
                continue
            seen.add((full, day))
            activity.append({"date": day, "repo": full, "what": labels[ev["type"]]})
        if len(events) < 100 or len(activity) >= 5:
            break
    activity = activity[:5]

    # Recently pushed: owned + featured, non-fork, not the profile repo
    recent = [r for r in repo_info.values()
              if not r.get("fork") and not r.get("private") and r["full_name"].lower() != profile_repo
              and r["owner"]["login"].lower() in owners and r["full_name"].lower() not in hidden]
    recent.sort(key=lambda r: r.get("pushed_at") or "", reverse=True)
    recent = [{"repo": r["full_name"], "language": r.get("language"),
               "pushed": (r.get("pushed_at") or "")[:10], "desc": r.get("description") or ""}
              for r in recent[:5]]

    contributions = state.get("data", {}).get("contributions")
    if token():
        q = {"query": "query($l:String!){user(login:$l){contributionsCollection"
                      "{contributionCalendar{totalContributions}}}}", "variables": {"l": user}}
        res = api("/graphql", "POST", q)
        if res.get("errors"):
            raise ApiError(f"GraphQL: {res['errors'][0].get('message')}")
        contributions = res["data"]["user"]["contributionsCollection"]["contributionCalendar"]["totalContributions"]

    last = recent[0] if recent else None
    return {
        "public_repos": u["public_repos"],
        "followers": u["followers"],
        "stars": sum(r["stargazers_count"] for r in own if not r["fork"]),
        "contributions": contributions,
        "languages": top,
        "projects": projects,
        "releases": releases[:5],
        "activity": activity,
        "recent": recent,
        "last_push": {"date": last["pushed"] if last else None, "repo": last["repo"] if last else None},
    }


# ---------------------------------------------------------------- markdown blocks
def picture(base: str, alt: str, width=None, height=None) -> str:
    size = (f' width="{width}"' if width else "") + (f' height="{height}"' if height else "")
    return (f'<picture><source media="(prefers-color-scheme: dark)" srcset="{base}-dark.svg">'
            f'<img src="{base}-light.svg"{size} alt="{html.escape(alt)}"></picture>')


def heading(icon: str, title: str) -> str:
    return (f'<h2>{picture(f"assets/icons/lucide/{icon}", "", 22, 22)}&nbsp;{html.escape(title)}</h2>')


def block_header(cfg):
    buttons = "\n".join(
        f'  <a href="{html.escape(c["url"])}">{picture(f"assets/cards/contact-{c["id"]}", c["label"], 160)}</a>'
        for c in cfg["contacts"] if safe_url(c["url"]))
    return ('<p align="center">\n  '
            + picture("assets/banners/banner", f"{cfg['name']}: {cfg['headline']}. {cfg['subheadline']}.", "100%")
            + f'\n</p>\n\n<p align="center">\n{buttons}\n</p>')


def grid(paths_alts: list[tuple[str, str]], width: int) -> str:
    return '<p align="center">\n' + "\n".join(
        "  " + picture(p, a, width) for p, a in paths_alts) + "\n</p>"


def block_focus(cfg):
    return grid([(f"assets/cards/focus-{i + 1}", f"{f['title']}: {f['body']}")
                 for i, f in enumerate(cfg["focus"])], 410)


def block_stack(cfg):
    return grid([(f"assets/cards/stack-{i + 1}", f"{g['title']}: " + ", ".join(
        [x["name"] for x in g["items"]] + g.get("chips", []))) for i, g in enumerate(cfg["stack"])], 410)


def block_projects(cfg):
    cells = []
    for i, p in enumerate(cfg["projects"]):
        url = f"https://github.com/{p['repo']}"
        cells.append(f'  <a href="{url}">{picture(f"assets/projects/project-{i + 1}", f"{p['title']} ({p['status']}): {p['description']}", 410)}</a>')
    return '<p align="center">\n' + "\n".join(cells) + "\n</p>"


def block_building(cfg):
    lines = []
    if cfg["building"]:
        lines += ["| Project | Phase | What it is | Repositories |", "|---|---|---|---|"]
        for b in cfg["building"]:
            repos = ", ".join(f"[{md_esc(r.split('/')[-1])}](https://github.com/{r})" for r in b["repos"])
            lines.append(f"| **{md_esc(b['title'])}** | {md_esc(b['phase'])} | {md_esc(b['summary'])} | {repos} |")
    if cfg["learning"]:
        lines += ["", "**Currently learning:** " + ", ".join(md_esc(x) for x in cfg["learning"])]
    return "\n".join(lines)


def block_status():
    return '<p align="center">\n  ' + picture("assets/analytics/status", "Current status card", "100%") + "\n</p>"


def block_analytics(data):
    return ('<p align="center">\n  ' + picture("assets/analytics/stats", (
        f"Public repos: {data['public_repos']}. Stars on my repos: {data['stars']}. "
        f"Followers: {data['followers']}. Contributions in the last 12 months: {data['contributions']}."), "100%")
        + "\n  " + picture("assets/analytics/languages", "Languages: " + ", ".join(
            f"{n} {p:.1f}%" for n, p in data["languages"]), "100%") + "\n</p>")


def block_activity(data):
    if not data["activity"]:
        return "_No recent public activity in my repositories._"
    rows = ["| Date | Activity |", "|---|---|"]
    for a in data["activity"]:
        rows.append(f"| {a['date']} | {a['what']} [{md_esc(a['repo'])}](https://github.com/{a['repo']}) |")
    rows += ["", "**Recently pushed repositories**", ""]
    for r in data["recent"]:
        lang = f" &middot; {md_esc(r['language'])}" if r["language"] else ""
        rows.append(f"- [{md_esc(r['repo'])}](https://github.com/{r['repo']}){lang} &middot; last push {r['pushed']}")
    return "\n".join(rows)


def block_releases(data):
    if not data["releases"]:
        return ""
    rows = [heading("tag", "Latest releases"), "", "| Release | Repository | Date |", "|---|---|---|"]
    for r in data["releases"]:
        rows.append(f"| [{md_esc(r['name'])}]({r['url']}) | {md_esc(r['repo'])} | {r['date']} |")
    return "\n".join(rows)


def block_articles(cfg):
    arts = [a for a in cfg.get("articles", []) if safe_url(a.get("url"))]
    if not arts:
        return ""
    rows = [heading("file-text", "Articles"), ""]
    rows += [f"- [{md_esc(a['title'])}]({a['url']}) &middot; {md_esc(a.get('date', ''))}" for a in arts]
    return "\n".join(rows)


def replace_block(text: str, name: str, content: str) -> str:
    start, end = f"<!-- PROFILE:{name}:START -->", f"<!-- PROFILE:{name}:END -->"
    pat = re.compile(re.escape(start) + r".*?" + re.escape(end), re.S)
    if not pat.search(text):
        raise SystemExit(f"README is missing the {name} markers")
    body = f"{start}\n{content}\n{end}" if content else f"{start}\n{end}"
    return pat.sub(lambda _: body, text, count=1)


# ---------------------------------------------------------------- main
SECTION_ICONS = ["user", "target", "layers", "folder-git-2", "hammer", "compass", "chart-column",
                 "activity", "tag", "file-text"]


def main() -> int:
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}

    try:
        data = collect(cfg, state)
    except ApiError as exc:
        print(f"warning: GitHub API error, keeping previous files: {exc}")
        return 0

    files: dict[Path, str] = {}
    for theme in THEMES:
        files[ROOT / f"assets/banners/banner-{theme}.svg"] = banner(cfg, theme)
        for c in cfg["contacts"]:
            files[ROOT / f"assets/cards/contact-{c['id']}-{theme}.svg"] = contact_button(c, theme)
        for i, svg in enumerate(focus_cards(cfg, theme)):
            files[ROOT / f"assets/cards/focus-{i + 1}-{theme}.svg"] = svg
        for i, svg in enumerate(stack_cards(cfg, theme)):
            files[ROOT / f"assets/cards/stack-{i + 1}-{theme}.svg"] = svg
        for name in SECTION_ICONS:
            files[ROOT / f"assets/icons/lucide/{name}-{theme}.svg"] = lucide_copy(name, theme)
        for i, svg in enumerate(project_cards(cfg, data["projects"], theme)):
            files[ROOT / f"assets/projects/project-{i + 1}-{theme}.svg"] = svg
        files[ROOT / f"assets/analytics/status-{theme}.svg"] = status_card(cfg, data, theme)
        files[ROOT / f"assets/analytics/stats-{theme}.svg"] = stats_card(data, theme)
        files[ROOT / f"assets/analytics/languages-{theme}.svg"] = languages_card(data, theme)

    for path, svg in files.items():
        check_svg(path.name, svg)

    readme = README.read_text(encoding="utf-8")
    blocks = {
        "HEADER": block_header(cfg), "STATUS": block_status(), "FOCUS": block_focus(cfg),
        "STACK": block_stack(cfg), "PROJECTS": block_projects(cfg), "BUILDING": block_building(cfg),
        "ANALYTICS": block_analytics(data), "ACTIVITY": block_activity(data),
        "RELEASES": block_releases(data), "ARTICLES": block_articles(cfg),
    }
    for name, content in blocks.items():
        readme = replace_block(readme, name, content)

    digest = hashlib.sha256()
    for path in sorted(files):
        digest.update(path.relative_to(ROOT).as_posix().encode() + files[path].encode())
    digest.update(replace_block(readme, "STAMP", "").encode())  # stamp excluded: no feedback loop
    digest = digest.hexdigest()
    last_changed = state.get("last_changed")
    if state.get("hash") != digest or not last_changed:
        last_changed = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    readme = replace_block(readme, "STAMP", (
        f'<p align="center"><sub>Cards and activity are generated from the public GitHub API by '
        f'<a href="scripts/build_profile.py">a script</a> that runs daily. Data last changed {last_changed}.</sub></p>'))
    files[README] = readme
    files[STATE] = json.dumps({"hash": digest, "last_changed": last_changed,
                               "data": {"contributions": data["contributions"]}}, indent=2) + "\n"

    changed = [p.relative_to(ROOT).as_posix() for p, c in files.items() if atomic_write(p, c)]
    print(f"{len(changed)} file(s) changed" + (": " + ", ".join(changed) if changed else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
