"""Static, portable game pages. No secrets, source URLs or job manifests."""

import argparse
import csv
import json
import re
from collections import defaultdict
from html import escape
from pathlib import Path

from .contrast import backdrop
from .replay import replay_url
from .report import HEADINGS, STATS, line, totals
from .site_style import SCRIPT, STYLE

SIDES = ("AWAY", "HOME")
COLORS = {
    "white": "#ffffff",
    "green": "#07855b",
    "navy": "#1b3763",
    "blue": "#286dc7",
    "red": "#da4844",
    "black": "#151a23",
    "yellow": "#ffca43",
    "purple": "#783bb8",
    "maroon": "#882343",
    "orange": "#ef7827",
    "grey": "#929baa",
    "gray": "#929baa",
    "gold": "#edb845",
    "pink": "#eb91c8",
}


def team_slug(color, side):
    primary = re.split(r"\s+with\s+|[ /,]", color.strip().lower())[0]
    return re.sub("[^a-z0-9]+", "-", primary).strip("-") or side.lower()


def label(row):
    if row["jersey_number"] == "UNKNOWN":
        return "Unattributed / Team"
    return escape(
        ("#" + row["jersey_number"] + " " + (row.get("player_name") or "")).strip()
    )


def seconds(e):
    m, s = e["timestamp"].split(":")
    return int(m) * 60 + int(s)


def video(link):
    if re.fullmatch(
        r"https://(?:(?:www\.|m\.)?youtube\.com|youtu\.be)/[^\s]+", link or ""
    ):
        return escape(link)
    return ""


def plays(events, names):
    if not events:
        return ""
    blocks = []
    for e in sorted(events, key=seconds):
        stamp = escape(e["timestamp"])
        link = video(e.get("youtube_link"))
        if link:
            stamp = f'<a class="time" href="{link}" target="_blank" rel="noopener noreferrer"><svg width="12" height="12" viewBox="0 0 12 12" fill="currentColor" aria-hidden="true"><path d="M2 1L11 6L2 11Z"/></svg> {stamp}</a>'
        side = e["team"]
        classes = (" scoring" if e["event_type"].endswith("_MAKE") else "") + (
            " review" if e["jersey_number"] == "UNKNOWN" else ""
        )
        period = f" · P{escape(str(e['period']))}" if e.get("period") else ""
        blocks.append(
            f'<div class="play {side}{classes}"><div class="row"><b>{names[side]} · {label(e)}</b>{stamp}</div><div><small>{escape(e["event_type"].replace("_", " "))}{period}</small><p>{escape(e["description"])}</p></div></div>'
        )
    return (
        f'<h2>Play-by-Play</h2><div class="feed"><div class="filters"><button aria-pressed="true" data-filter="play">All ({len(events)})</button><button data-filter="scoring">Scoring</button><button data-filter="review">Unassigned</button></div>'
        + "".join(blocks)
        + "</div>"
    )


def generate(
    folder, players, teams, events, colors, video_url=None, swatches=None, start=0
):
    folder.mkdir(parents=True, exist_ok=True)
    slugs = {s: team_slug(colors[s], s) for s in SIDES}
    if len(set(slugs.values())) < 2:
        slugs = {s: slugs[s] + "-" + s.lower() for s in SIDES}
    names = {}
    stats = {}
    squads = {}
    numbers = defaultdict(list)
    for side in SIDES:
        rows = [r for r in players if r["team"] == side]
        team = next((t for t in teams if t["team"] == side), None)
        names[side] = escape(
            (team or (rows[0] if rows else {})).get("team_name") or side.title()
        )
        stats[side] = totals([team] if team else rows)
        squads[side] = sorted(
            [r for r in rows if re.fullmatch("[0-9]+", r["jersey_number"])],
            key=lambda r: -int(r["PTS"]),
        )
        for r in squads[side]:
            numbers[r["jersey_number"]].append(r)

    palette = [
        (swatches or {}).get(side)
        or COLORS.get(team_slug(colors[side], side), fallback)
        for side, fallback in zip(SIDES, ["#407de3", "#ffa648"])
    ]

    def team_link(side, base):
        color = palette[SIDES.index(side)]
        return f'<a href="{base}team/{slugs[side]}/index.html"><i style="background:{color}"></i>{names[side]}</a>'

    def player_link(row, base):
        return f'<a href="{base}player/{row["jersey_number"]}/index.html#{row["team"]}">{label(row)}</a>'

    def write(route, title, body):
        base = "../../" if route else ""
        links = "".join(team_link(s, base) for s in SIDES)
        path = folder / route
        path.mkdir(parents=True, exist_ok=True)
        (path / "index.html").write_text(
            f"""<!doctype html><html lang="en" style="--AWAY:{palette[0]};--HOME:{palette[1]};--left:{backdrop(palette[0])};--right:{backdrop(palette[1])}"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title} · Clutchline</title>
<style>{STYLE}</style><body><nav><a class="brand" href="{base}index.html"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><circle cx="12" cy="12" r="10"/><path d="M2 12h20M12 2v20M5 5q9 7 0 14M19 5q-9 7 0 14"/></svg>Clutchline</a><div>{links}</div></nav>
<main>{body}<footer>Clutchline · Video analysis · Statistics subject to review</footer></main><script>{SCRIPT}</script></body></html>""",
            encoding="utf8",
        )

    def table(side, base):
        headers = "".join(f'<th scope="col">{h}</th>' for h in HEADINGS)
        body = ""
        for r in squads[side]:
            body += line("", totals([r])).replace(
                'scope="row"></th>', f'scope="row">{player_link(r, base)}</th>'
            )
        assigned = totals(squads[side])
        rest = {k: stats[side][k] - assigned[k] for k in STATS}
        foot = line("Unattributed / Team", rest, "unknown") + line(
            "Team total", stats[side], "total"
        )
        return f'<h2>{team_link(side, base)} · Box score</h2><div class="card scroll"><table><thead><tr>{headers}</tr></thead><tbody>{body}</tbody><tfoot>{foot}</tfoot></table></div>'

    def leaders(side, base):
        card = f'<div class="card pad"><h3>{team_link(side, base)}</h3>'
        for key, display in [
            ("PTS", "Points"),
            ("REB", "Rebounds"),
            ("AST", "Assists"),
        ]:
            best = max((int(r[key]) for r in squads[side]), default=0)
            tied = ", ".join(
                player_link(r, base)
                for r in squads[side]
                if best and int(r[key]) == best
            )
            card += f'<div class="leader"><span>{display}</span><span>{tied}</span><b>{best or "—"}</b></div>'
        return card + "</div>"

    away, home = SIDES

    def score(side):
        pts = stats[side]["PTS"]
        dim = "dim" if pts < max(t["PTS"] for t in stats.values()) else ""
        return f"""<a href="team/{slugs[side]}/index.html" class="{side}"><strong class="{dim}">{pts}</strong>
        <svg viewBox="0 0 52 58" aria-hidden="true"><path fill="var(--{side})" stroke="#ffffffaa" d="M17 3Q26 14 35 3L44 6Q41 20 50 23L48 54Q26 58 4 54L2 23Q11 20 8 6Z"/>
        <path fill="none" stroke="#07162388" stroke-width="2" d="M14 5Q26 22 38 5M5 49Q26 52 47 49M10 6Q13 20 3 26M42 6Q39 20 49 26"/>
        <text x="26" y="37" fill="white" stroke="#101823" stroke-width="3" paint-order="stroke" font-size="14" text-anchor="middle">{names[side][:3] if "&" not in names[side] else side[0]}</text></svg>
        {names[side]}<small>{side.title()} · {escape(colors[side].title())}</small></a>"""

    recording = video_url or next(
        (e["youtube_link"] for e in events if video(e.get("youtube_link"))), None
    )
    watch = video(replay_url(recording, start)) if video(recording) else ""
    hero = f'<header class="score">{score(away)}<b>Final</b>{score(home)}</header>'
    if watch:
        hero += f'<a class="watch" href="{watch}" target="_blank" rel="noreferrer"><svg width="12" height="12" viewBox="0 0 12 12" fill="currentColor" aria-hidden="true"><path d="M2 1L11 6L2 11Z"/></svg> &nbsp; Watch game</a>'
    compare = '<div class="card pad"><h3>Team Stats</h3>'
    for k, text in [
        ("FGM", "Field goals"),
        ("3PM", "Three-pointers"),
        ("FTM", "Free throws"),
        ("REB", "Rebounds"),
        ("AST", "Assists"),
        ("STL", "Steals"),
        ("BLK", "Blocks"),
        ("TOV", "Turnovers"),
    ]:
        a, b = [stats[s][k] for s in SIDES]
        compare += f'<div class="compare"><b>{a}</b><span>{text}</span><b>{b}</b></div><div class="bar"><span style="flex:{a}"></span><span style="flex:{b}"></span></div>'
    tabs = (
        '<div class="tabs"><button data-page="stats" aria-pressed="true">Stats</button>'
    )
    if events:
        tabs += '<button data-page="plays">Play-by-Play</button>'
    tabs += '<button data-page="box">Box Score</button></div>'
    body = (
        hero
        + tabs
        + '<section id="stats">'
        + compare
        + '</div><h2>Game Leaders</h2><div class="grid">'
        + "".join(leaders(s, "") for s in SIDES)
        + "</div></section>"
    )
    body += (
        '<section id="plays" hidden>'
        + plays(events, names)
        + '</section><section id="box" hidden>'
        + "".join(table(s, "") for s in SIDES)
        + "</section>"
    )
    write("", names[away] + " vs " + names[home], body)
    for side in SIDES:
        team_events = [e for e in events if e["team"] == side]
        title = f'<div class="hero"><small class="kicker">{side} · {escape(colors[side].title())}</small><div class="row"><h1>{names[side]}</h1><h1>{stats[side]["PTS"]} PTS</h1></div></div>'
        write(
            "team/" + slugs[side],
            names[side],
            title + table(side, "../../") + plays(team_events, names),
        )
    for number, group in numbers.items():
        body = ""
        for r in group:
            side = r["team"]
            metrics = "".join(
                f"<div><small>{k}</small><b>{int(r[k])}</b></div>"
                for k in ["PTS", "REB", "AST", "STL", "BLK", "TOV", "FOUL"]
            )
            body += f'<section id="{side}"><h2>{team_link(side, "../../")}</h2><div class="hero"><small class="kicker">{side} · Player stats</small><h1>{label(r)}</h1><div class="metrics">{metrics}</div></div>'
            splits = ""
            for prefix, display in [
                ("FG", "Field goals"),
                ("3P", "Three-pointers"),
                ("FT", "Free throws"),
            ]:
                m, a = int(r[prefix + "M"]), int(r[prefix + "A"])
                pct = f"{100 * m / a:.1f}%" if a else "—"
                splits += f'<div class="leader"><span>{display}</span><b>{m}/{a} · {pct}</b></div>'
            body += '<h2>Shooting</h2><div class="card pad">' + splits + "</div>"
            body += (
                plays(
                    [
                        e
                        for e in events
                        if e["team"] == side and e["jersey_number"] == number
                    ],
                    names,
                )
                + "</section>"
            )
        write("player/" + number, "#" + number, body)


def publish(
    client,
    bucket,
    domain,
    job,
    source,
    colors,
    video_url,
    private,
    check,
    swatches=None,
):
    from tempfile import TemporaryDirectory

    prefix = f"games/{job}/"

    def put(key, body):
        check()
        client.put_object(
            Bucket=bucket,
            Key=key,
            Body=body,
            ContentType="text/html; charset=utf-8",
            CacheControl="max-age=30",
        )

    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        build(source, root, colors, video_url, private, swatches)
        for page in sorted(
            root.rglob("index.html"), key=lambda p: p == root / "index.html"
        ):
            put(prefix + page.relative_to(root).as_posix(), page.read_bytes())
    # Publish a single latest-game pointer after all pages are available.
    pointer = rf"""<!doctype html><meta charset="utf-8"><title>Clutchline</title>
    <script>
    const path=location.pathname;
    const route=/^\/(team|player)\/[a-z0-9-]+\/(index\.html)?$/.test(path)?path.slice(1):"";
    location.replace("/{prefix}"+route+location.hash)
    </script><a href="/{prefix}">Open latest game</a>"""
    put("index.html", pointer.encode())
    return domain.rstrip("/") + "/" + prefix


def build(source, folder, colors, video_url=None, private=False, swatches=None):
    def read(file):
        with (source / file).open(encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))

    players = read("player_box_score.csv")
    teams = (
        read("team_box_score.csv") if (source / "team_box_score.csv").exists() else []
    )
    events = (
        json.loads((source / "events.json").read_text())
        if (source / "events.json").exists()
        else read("events.csv")
        if (source / "events.csv").exists()
        else []
    )
    if private:
        video_url = None
        for event in events:
            event["youtube_link"] = None
    manifest = source / "job_manifest.json"
    start = (
        json.loads(manifest.read_text()).get("start_from_seconds", 0)
        if manifest.exists()
        else 0
    )
    generate(folder, players, teams, events, colors, video_url, swatches, start)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--home-color", default="white")
    parser.add_argument("--away-color", default="green")
    parser.add_argument("--home-hex")
    parser.add_argument("--away-hex")
    parser.add_argument("--publish", metavar="JOB_ID")
    args = parser.parse_args()
    manifest = args.folder / "job_manifest.json"
    metadata = json.loads(manifest.read_text()) if manifest.exists() else {}
    colors = {"HOME": args.home_color, "AWAY": args.away_color}
    swatches = metadata.get("jersey_hex", {})
    for side, value in zip(SIDES, [args.away_hex, args.home_hex]):
        if value:
            swatches[side] = value
    private = (
        metadata.get("youtube_privacy") in ("private", "unknown")
        or metadata.get("requested_privacy") == "private"
    )
    url = metadata.get("youtube_url")
    if args.publish:
        import boto3

        if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}", args.publish):
            parser.error("Invalid job ID")
        settings = dict(
            line.split("=", 1)
            for line in Path(".env.aws").read_text().splitlines()
            if "=" in line
        )
        client = boto3.client("s3", region_name=settings["AWS_DEFAULT_REGION"])
        print(
            publish(
                client,
                settings["SITE_BUCKET"],
                settings["SITE_URL"],
                args.publish,
                args.folder,
                colors,
                url,
                private,
                lambda: None,
                swatches,
            )
        )
    else:
        build(args.folder, args.folder / "site", colors, url, private, swatches)
        print(args.folder / "site" / "index.html")
