import csv
import json
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def merge(events, chunk, previous_end):
    # Only pair observations from distinct windows. Consume each match once.
    candidates = []
    for i, old in enumerate(events):
        if old.seconds < chunk.start:
            continue
        for j, new in enumerate(chunk.events):
            if new.seconds >= previous_end:
                continue
            delta = abs(old.seconds - new.seconds)
            if (
                old.team == new.team
                and old.event_type == new.event_type
                and delta <= 10
            ):
                candidates.append((delta, old.jersey_number != new.jersey_number, i, j))
    used, matched = set(), set()

    def rank(e):
        return e.jersey_number != "UNKNOWN", e.number_visibility_confidence

    for _, _, i, j in sorted(candidates):
        if i not in used and j not in matched:
            events[i] = max(events[i], chunk.events[j], key=rank)
            used.add(i)
            matched.add(j)
    events.extend(e for j, e in enumerate(chunk.events) if j not in matched)
    events.sort(key=lambda e: e.seconds)


def ratio(a, b, scale=1):
    return round(scale * a / b, 2) if b else None


def scores(events, cfg, roster):
    teams, players = {}, {}

    def row(team):
        return dict(
            team=team,
            team_name=getattr(cfg, team.lower() + "_team_name"),
            **dict.fromkeys(
                [
                    "PTS",
                    "FGM",
                    "FGA",
                    "3PM",
                    "3PA",
                    "FTM",
                    "FTA",
                    "OREB",
                    "DREB",
                    "REB",
                    "AST",
                    "STL",
                    "BLK",
                    "TOV",
                    "FOUL",
                    "SUB",
                ],
                0,
            ),
        )

    def player(team, number):
        key = f"{team}_#{number}"
        if key not in players:
            players[key] = dict(
                player_id=key,
                jersey_number=number,
                player_name=getattr(roster, team).get(number)
                if number != "UNKNOWN"
                else None,
                **row(team),
            )
        return players[key]

    for team in ("HOME", "AWAY"):
        teams[team] = row(team)
        player(team, "UNKNOWN")
    for e in events:
        p = player(e.team, e.jersey_number)
        e.player_name = p["player_name"]
        kind = e.event_type
        for r in (p, teams[e.team]):
            if "_" in kind:
                shot, result = kind.split("_")
                made = int(result == "MAKE")
                r["PTS"] += made * {"FT": 1, "2PT": 2, "3PT": 3}[shot]
                prefix = "FT" if shot == "FT" else "FG"
                r[prefix + "A"] += 1
                r[prefix + "M"] += made
                if shot == "3PT":
                    r["3PA"] += 1
                    r["3PM"] += made
            else:
                r[kind] += 1
                if kind in ("OREB", "DREB"):
                    r["REB"] += 1
    pace = (
        sum(t["FGA"] + 0.44 * t["FTA"] - t["OREB"] + t["TOV"] for t in teams.values())
        / 2
    )
    for r in [*players.values(), *teams.values()]:
        for prefix in ("FG", "3P", "FT"):
            r[prefix + "%"] = ratio(r[prefix + "M"], r[prefix + "A"], 100)
    for team, t in teams.items():
        opp = teams["HOME" if team == "AWAY" else "AWAY"]
        t["eFG%"] = ratio(t["FGM"] + 0.5 * t["3PM"], t["FGA"], 100)
        t["TS%"] = ratio(t["PTS"], 2 * (t["FGA"] + 0.44 * t["FTA"]), 100)
        t["AST/TOV"] = ratio(t["AST"], t["TOV"])
        t["OREB%"] = ratio(t["OREB"], t["OREB"] + opp["DREB"], 100)
        t["Pace"] = round(pace, 2)
    return sorted(players.values(), key=lambda p: -p["PTS"]), list(teams.values())


def export(folder, events, cfg, roster, manifest):
    players, teams = scores(events, cfg, roster)
    url = urlsplit(cfg.youtube_url)
    query = [(k, v) for k, v in parse_qsl(url.query) if k not in ("t", "start", "end")]
    rows = []
    for e in events:
        link = urlunsplit(
            url._replace(query=urlencode(query + [("t", f"{e.seconds}s")]), fragment="")
        )
        rows.append(dict(**e.model_dump(), youtube_link=link))
    from .schemas import Event

    for name, data, fields in [
        ("events", rows, [*Event.model_fields, "youtube_link"]),
        ("player_box_score", players, players[0].keys()),
        ("team_box_score", teams, teams[0].keys()),
    ]:
        with (folder / f"{name}.csv").open("w", newline="", encoding="utf8") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(data)
    for name, data in [("events", rows), ("job_manifest", manifest)]:
        (folder / f"{name}.json").write_text(
            json.dumps(data, indent=2), encoding="utf8"
        )
    unknown = sum(e.jersey_number == "UNKNOWN" for e in events)
    lines = [
        "# Game summary",
        "",
        (
            f"Unattributed events: {unknown}/{len(events)} "
            f"({100 * unknown / max(len(events), 1):.1f}%)"
        ),
    ]
    for t in teams:
        lines.extend(["", f"## {t['team_name']} ({t['team']}) — {t['PTS']} points", ""])
        lines.append(
            " · ".join(
                f"{k} {t[k + 'M']}/{t[k + 'A']} ("
                + (f"{t[k + '%']}%" if t[k + "A"] else "—")
                + ")"
                for k in ("FG", "3P", "FT")
            )
        )
        leaders = [
            p
            for p in players
            if p["team"] == t["team"] and p["jersey_number"] != "UNKNOWN"
        ]
        lines.extend(["", "Scoring leaders", ""])
        lines.extend(
            f"- #{p['jersey_number']} — {p['PTS']} PTS, {p['REB']} REB, {p['AST']} AST"
            for p in leaders[:3]
        )
        if not leaders:
            lines.append("No identified players.")
    (folder / "summary_report.md").write_text("\n".join(lines) + "\n", encoding="utf8")
