"""GitHub profil README uchun o'zbekcha statistika kartalarini yasaydi.

GitHub Actions ichida har kuni ishlaydi va SVG fayllarni assets/stats/ ga yozadi.
Faqat Python standart kutubxonasidan foydalanadi.

Muhit o'zgaruvchilari:
  GITHUB_TOKEN   – GitHub API uchun token (Actions'dagi GITHUB_TOKEN yetarli)
  GH_USER        – GitHub foydalanuvchi nomi
  HF_USER        – Hugging Face foydalanuvchi nomi (ixtiyoriy)
  KAGGLE_USER    – Kaggle foydalanuvchi nomi (ixtiyoriy)
  KAGGLE_KEY     – Kaggle API kaliti (ixtiyoriy; bo'lmasa Kaggle soni ko'rsatilmaydi)
  STATS_TZ_OFFSET – "bugun"ni hisoblash uchun UTC farqi soatda (standart: 5, Toshkent)
  STATS_FIXTURE  – sinov uchun: API o'rniga shu JSON fayldan o'qiydi
  STATS_TODAY    – sinov uchun: bugungi sana (YYYY-MM-DD)
"""

import base64
import datetime as dt
import json
import os
import sys
import urllib.error
import urllib.request
from xml.sax.saxutils import escape

OUT_DIR = os.path.join("assets", "stats")

MONTHS = ["yan", "fev", "mar", "apr", "may", "iyn",
          "iyl", "avg", "sen", "okt", "noy", "dek"]

THEMES = {
    "dark": {
        "bg": "#0D1117", "border": "#30363D", "text": "#E6EDF3",
        "muted": "#8B949E", "accent": "#3FB950", "track": "#21262D",
        "grid": "#21262D",
    },
    "light": {
        "bg": "#FFFFFF", "border": "#D0D7DE", "text": "#1F2328",
        "muted": "#57606A", "accent": "#1A7F37", "track": "#EAEEF2",
        "grid": "#EAEEF2",
    },
}

FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif"


# --------------------------------------------------------------------------
# Ma'lumot yig'ish
# --------------------------------------------------------------------------

def _request(url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def graphql(query, variables):
    token = os.environ["GITHUB_TOKEN"]
    body = json.dumps({"query": query, "variables": variables}).encode()
    res = _request("https://api.github.com/graphql", body, {
        "Authorization": f"bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": "profile-stats-cards",
    })
    if res.get("errors"):
        raise RuntimeError(res["errors"])
    return res["data"]


USER_QUERY = """
query($login: String!) {
  user(login: $login) {
    createdAt
    followers { totalCount }
    repositories(first: 100, ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC) {
      totalCount
      nodes {
        stargazerCount
        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
          edges { size node { name color } }
        }
      }
    }
  }
}"""

YEAR_QUERY = """
query($login: String!, $from: DateTime!, $to: DateTime!) {
  user(login: $login) {
    contributionsCollection(from: $from, to: $to) {
      totalCommitContributions
      totalPullRequestContributions
      totalIssueContributions
      totalPullRequestReviewContributions
      contributionCalendar {
        weeks { contributionDays { date contributionCount } }
      }
    }
  }
}"""


def fetch_github(login):
    u = graphql(USER_QUERY, {"login": login})["user"]
    created = dt.datetime.fromisoformat(u["createdAt"].replace("Z", "+00:00"))
    now = dt.datetime.now(dt.timezone.utc)

    totals = {"commits": 0, "prs": 0, "issues": 0, "reviews": 0}
    days = {}
    year = created.year
    while year <= now.year:
        start = max(created, dt.datetime(year, 1, 1, tzinfo=dt.timezone.utc))
        end = min(now, dt.datetime(year, 12, 31, 23, 59, 59, tzinfo=dt.timezone.utc))
        c = graphql(YEAR_QUERY, {"login": login, "from": start.isoformat(),
                                 "to": end.isoformat()})["user"]["contributionsCollection"]
        totals["commits"] += c["totalCommitContributions"]
        totals["prs"] += c["totalPullRequestContributions"]
        totals["issues"] += c["totalIssueContributions"]
        totals["reviews"] += c["totalPullRequestReviewContributions"]
        for w in c["contributionCalendar"]["weeks"]:
            for d in w["contributionDays"]:
                days[d["date"]] = d["contributionCount"]
        year += 1

    langs = {}
    stars = 0
    for r in u["repositories"]["nodes"]:
        stars += r["stargazerCount"]
        for e in r["languages"]["edges"]:
            name = e["node"]["name"]
            size, color = langs.get(name, (0, e["node"]["color"]))
            langs[name] = (size + e["size"], color or "#8B949E")

    return {
        "created": created.date().isoformat(),
        "followers": u["followers"]["totalCount"],
        "repos": u["repositories"]["totalCount"],
        "stars": stars,
        "totals": totals,
        "days": sorted(days.items()),
        "langs": {k: list(v) for k, v in langs.items()},
    }


def fetch_hf(user):
    out = {"models": 0, "datasets": 0, "spaces": 0, "likes": 0, "downloads": 0}
    for kind in ("models", "datasets", "spaces"):
        items = _request(f"https://huggingface.co/api/{kind}?author={user}&full=true&limit=1000",
                         headers={"User-Agent": "profile-stats-cards"})
        out[kind] = len(items)
        out["likes"] += sum(i.get("likes", 0) for i in items)
        out["downloads"] += sum(i.get("downloads", 0) for i in items)
    return out


def fetch_kaggle(user, key):
    auth = base64.b64encode(f"{user}:{key}".encode()).decode()
    headers = {"Authorization": f"Basic {auth}", "User-Agent": "profile-stats-cards"}

    def count(kind):
        total, page = 0, 1
        while page <= 10:
            items = _request(f"https://www.kaggle.com/api/v1/{kind}/list?user={user}"
                             f"&page={page}&pageSize=100", headers=headers)
            total += len(items)
            if len(items) < 100:
                break
            page += 1
        return total

    return {"notebooks": count("kernels"), "datasets": count("datasets")}


def collect():
    fixture = os.environ.get("STATS_FIXTURE")
    if fixture:
        with open(fixture, encoding="utf-8") as f:
            return json.load(f)

    data = fetch_github(os.environ["GH_USER"])
    data["hf_user"] = os.environ.get("HF_USER") or None
    data["kaggle_user"] = os.environ.get("KAGGLE_USER") or None
    data["hf"] = None
    data["kaggle"] = None
    if data["hf_user"]:
        try:
            data["hf"] = fetch_hf(data["hf_user"])
        except Exception as e:  # tashqi xizmat ishlamasa, karta baribir yasaladi
            print(f"Hugging Face o'qilmadi: {e}", file=sys.stderr)
    if data["kaggle_user"] and os.environ.get("KAGGLE_KEY"):
        try:
            data["kaggle"] = fetch_kaggle(data["kaggle_user"], os.environ["KAGGLE_KEY"])
        except Exception as e:
            print(f"Kaggle o'qilmadi: {e}", file=sys.stderr)
    return data


# --------------------------------------------------------------------------
# Hisob-kitob
# --------------------------------------------------------------------------

def today():
    if os.environ.get("STATS_TODAY"):
        return dt.date.fromisoformat(os.environ["STATS_TODAY"])
    offset = float(os.environ.get("STATS_TZ_OFFSET", "5"))
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=offset)).date()


def streaks(days, created, now):
    counts = {dt.date.fromisoformat(d): c for d, c in days}
    start = dt.date.fromisoformat(created)
    total = sum(c for d, c in counts.items() if start <= d <= now)

    longest, longest_range = 0, None
    run, run_start = 0, None
    d = start
    while d <= now:
        if counts.get(d, 0) > 0:
            if run == 0:
                run_start = d
            run += 1
            if run > longest:
                longest, longest_range = run, (run_start, d)
        else:
            run = 0
        d += dt.timedelta(days=1)

    # Bugun hali hissa bo'lmasa, seriya kechagi kundan hisoblanadi
    cur_end = now if counts.get(now, 0) > 0 else now - dt.timedelta(days=1)
    current, d = 0, cur_end
    while counts.get(d, 0) > 0:
        current += 1
        d -= dt.timedelta(days=1)
    current_range = (d + dt.timedelta(days=1), cur_end) if current else None
    return total, (current, current_range), (longest, longest_range)


def fmt_date(d, with_year=False):
    s = f"{d.day}-{MONTHS[d.month - 1]}"
    return f"{s} {d.year}" if with_year else s


def fmt_range(r, now):
    if not r:
        return fmt_date(now)
    a, b = r
    if a == b:
        return fmt_date(a, a.year != now.year)
    show_year = a.year != b.year or b.year != now.year
    return f"{fmt_date(a, show_year)} – {fmt_date(b, show_year)}"


def fmt_num(n):
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M".replace(".0M", "M")
    if n >= 10_000:
        return f"{n / 1000:.1f}k".replace(".0k", "k")
    return f"{n:,}".replace(",", " ")


# --------------------------------------------------------------------------
# SVG chizish
# --------------------------------------------------------------------------

def svg(width, height, t, body, title):
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="{escape(title)}">'
        f'<title>{escape(title)}</title>'
        f'<style>text{{font-family:{FONT}}}</style>'
        f'<rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="8" '
        f'fill="{t["bg"]}" stroke="{t["border"]}"/>'
        f'{body}</svg>'
    )


def text(x, y, s, size, fill, weight=400, anchor="start", extra=""):
    return (f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" '
            f'fill="{fill}" text-anchor="{anchor}" {extra}>{escape(str(s))}</text>')


def card_streak(data, t, now):
    total, (cur, cur_r), (lng, lng_r) = streaks(data["days"], data["created"], now)
    created = dt.date.fromisoformat(data["created"])
    W, H = 840, 180
    cols = [W / 6, W / 2, W * 5 / 6]
    body = []
    for x in (W / 3, W * 2 / 3):
        body.append(f'<line x1="{x}" y1="32" x2="{x}" y2="{H - 32}" stroke="{t["border"]}"/>')

    # Jami hissalar
    body.append(text(cols[0], 82, fmt_num(total), 30, t["text"], 700, "middle"))
    body.append(text(cols[0], 112, "Jami hissalar", 14, t["text"], 400, "middle"))
    body.append(text(cols[0], 134, f"{fmt_date(created, True)} – hozir", 12, t["muted"], 400, "middle"))

    # Joriy seriya – halqa ichida
    cx, cy, r = cols[1], 74, 38
    color = t["accent"] if cur else t["muted"]
    body.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{color}" stroke-width="5"/>')
    body.append(text(cx, cy + 11, cur, 30, t["text"], 700, "middle"))
    body.append(text(cx, 134, "Joriy seriya", 14, color if cur else t["text"], 700, "middle"))
    body.append(text(cx, 154, fmt_range(cur_r, now) + (f" · {cur} kun" if cur else ""),
                     12, t["muted"], 400, "middle"))

    # Eng uzun seriya
    body.append(text(cols[2], 82, lng, 30, t["text"], 700, "middle"))
    body.append(text(cols[2], 112, "Eng uzun seriya", 14, t["text"], 400, "middle"))
    body.append(text(cols[2], 134, fmt_range(lng_r, now) if lng_r else "—", 12, t["muted"], 400, "middle"))
    return svg(W, H, t, "".join(body), "GitHub seriyalari")


def card_overview(data, t):
    W, H = 415, 210
    rows = [
        ("Commitlar", data["totals"]["commits"]),
        ("Pull requestlar", data["totals"]["prs"]),
        ("Issue’lar", data["totals"]["issues"]),
        ("Yulduzlar", data["stars"]),
        ("Ochiq repozitoriyalar", data["repos"]),
        ("Kuzatuvchilar", data["followers"]),
    ]
    body = [text(24, 38, "Umumiy ko‘rsatkichlar", 16, t["text"], 600)]
    y = 72
    for label, val in rows:
        body.append(f'<circle cx="30" cy="{y - 4}" r="3" fill="{t["accent"]}"/>')
        body.append(text(42, y, label, 13, t["muted"]))
        body.append(text(W - 24, y, fmt_num(val), 13, t["text"], 600, "end"))
        y += 23
    return svg(W, H, t, "".join(body), "Umumiy ko‘rsatkichlar")


def card_languages(data, t):
    W, H = 415, 210
    langs = sorted(data["langs"].items(), key=lambda kv: -kv[1][0])
    total = sum(v[0] for _, v in langs) or 1
    top = langs[:6]
    body = [text(24, 38, "Ko‘p ishlatilgan tillar", 16, t["text"], 600)]

    bar_x, bar_y, bar_w, bar_h = 24, 58, W - 48, 10
    body.append(f'<clipPath id="bar"><rect x="{bar_x}" y="{bar_y}" width="{bar_w}" '
                f'height="{bar_h}" rx="5"/></clipPath>')
    body.append(f'<g clip-path="url(#bar)"><rect x="{bar_x}" y="{bar_y}" width="{bar_w}" '
                f'height="{bar_h}" fill="{t["track"]}"/>')
    x = bar_x
    for name, (size, color) in top:
        w = bar_w * size / total
        body.append(f'<rect x="{x:.2f}" y="{bar_y}" width="{w:.2f}" height="{bar_h}" fill="{color}"/>')
        x += w
    body.append("</g>")

    for i, (name, (size, color)) in enumerate(top):
        col, row = i % 2, i // 2
        lx = 24 + col * (W - 48) / 2
        ly = 102 + row * 30
        pct = 100 * size / total
        pct_s = f"{pct:.1f}%" if pct >= 0.1 else "<0.1%"
        body.append(f'<circle cx="{lx + 5}" cy="{ly - 4}" r="5" fill="{color}"/>')
        body.append(text(lx + 18, ly, name, 13, t["text"]))
        body.append(text(lx + (W - 48) / 2 - 16, ly, pct_s, 13, t["muted"], 400, "end"))
    if not top:
        body.append(text(W / 2, 120, "Hozircha ma’lumot yo‘q", 13, t["muted"], 400, "middle"))
    return svg(W, H, t, "".join(body), "Ko‘p ishlatilgan tillar")


def card_activity(data, t, now):
    W, H = 840, 230
    counts = {dt.date.fromisoformat(d): c for d, c in data["days"]}
    days = [now - dt.timedelta(days=29 - i) for i in range(30)]
    vals = [counts.get(d, 0) for d in days]
    total = sum(vals)
    active = sum(1 for v in vals if v)
    peak = max(vals)

    body = [text(24, 38, "So‘nggi 30 kunlik faollik", 16, t["text"], 600)]
    summary = f"{fmt_num(total)} ta hissa · {active} ta faol kun"
    if peak:
        pd = days[vals.index(peak)]
        summary += f" · eng faol kun: {fmt_date(pd)} ({peak})"
    body.append(text(W - 24, 38, summary, 12, t["muted"], 400, "end"))

    left, right, top_y, bottom = 48, W - 24, 64, H - 40
    ph = bottom - top_y
    scale_max = max(peak, 4)
    # yordamchi chiziqlar
    for frac in (0, 0.5, 1):
        y = bottom - ph * frac
        body.append(f'<line x1="{left}" y1="{y:.1f}" x2="{right}" y2="{y:.1f}" stroke="{t["grid"]}"/>')
        body.append(text(left - 8, y + 4, round(scale_max * frac), 11, t["muted"], 400, "end"))

    step = (right - left) / 30
    bw = step * 0.62
    for i, (d, v) in enumerate(zip(days, vals)):
        x = left + i * step + (step - bw) / 2
        if v:
            h = max(3, ph * v / scale_max)
            body.append(f'<rect x="{x:.1f}" y="{bottom - h:.1f}" width="{bw:.1f}" height="{h:.1f}" '
                        f'rx="2" fill="{t["accent"]}"><title>{fmt_date(d)}: {v}</title></rect>')
        else:
            body.append(f'<rect x="{x:.1f}" y="{bottom - 2}" width="{bw:.1f}" height="2" '
                        f'rx="1" fill="{t["track"]}"/>')
        if i % 5 == 0 or i == 29:
            body.append(text(x + bw / 2, bottom + 20, fmt_date(d), 11, t["muted"], 400, "middle"))
    return svg(W, H, t, "".join(body), "So‘nggi 30 kunlik faollik")


def card_ml(data, t):
    W, H = 840, 150
    body = [text(24, 38, "ML profillar", 16, t["text"], 600)]
    half = W / 2
    body.append(f'<line x1="{half}" y1="58" x2="{half}" y2="{H - 22}" stroke="{t["border"]}"/>')

    def block(x0, name, user, stats, note):
        out = [text(x0 + 24, 70, name, 13, t["text"], 600)]
        if user:
            out.append(text(x0 + half - 24, 70, user, 12, t["muted"], 400, "end"))
        if stats:
            cw = (half - 48) / len(stats)
            for i, (label, val) in enumerate(stats):
                cx = x0 + 24 + cw * i + cw / 2
                out.append(text(cx, 106, fmt_num(val), 22, t["text"], 700, "middle"))
                out.append(text(cx, 126, label, 12, t["muted"], 400, "middle"))
        else:
            out.append(text(x0 + half / 2, 112, note, 12, t["muted"], 400, "middle"))
        return "".join(out)

    hf = data.get("hf")
    hf_stats = [("Modellar", hf["models"]), ("Datasetlar", hf["datasets"]),
                ("Space’lar", hf["spaces"]), ("Layklar", hf["likes"])] if hf else None
    body.append(block(0, "Hugging Face", data.get("hf_user"), hf_stats,
                      "Ma’lumot vaqtincha olinmadi"))

    kg = data.get("kaggle")
    kg_stats = [("Notebooklar", kg["notebooks"]), ("Datasetlar", kg["datasets"])] if kg else None
    body.append(block(half, "Kaggle", data.get("kaggle_user"), kg_stats,
                      "Profildagi natijalar uchun havolaga o‘ting"))
    return svg(W, H, t, "".join(body), "ML profillar")


def main():
    data = collect()
    now = today()
    os.makedirs(OUT_DIR, exist_ok=True)
    for name, t in THEMES.items():
        cards = {
            "streak": card_streak(data, t, now),
            "overview": card_overview(data, t),
            "languages": card_languages(data, t),
            "activity": card_activity(data, t, now),
            "ml": card_ml(data, t),
        }
        for card, content in cards.items():
            with open(os.path.join(OUT_DIR, f"{card}-{name}.svg"), "w", encoding="utf-8") as f:
                f.write(content)
    print("Kartalar yangilandi:", OUT_DIR)


if __name__ == "__main__":
    main()
