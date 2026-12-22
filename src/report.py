"""Render a self-contained game report from current or legacy worker data."""

import argparse
import csv
import json
from html import escape
from pathlib import Path

STATS = [
    "PTS",
    "FGM",
    "FGA",
    "3PM",
    "3PA",
    "FTM",
    "FTA",
    "REB",
    "AST",
    "STL",
    "BLK",
    "TOV",
    "FOUL",
]
HEADINGS = ["Player", "PTS", "FG", "3PT", "FT", "REB", "AST", "STL", "BLK", "TOV", "PF"]


def totals(rows):
    return {key: sum(int(row.get(key) or 0) for row in rows) for key in STATS}


def line(label, stats, style=""):
    values = [
        stats["PTS"],
        *(f"{stats[k + 'M']}/{stats[k + 'A']}" for k in ("FG", "3P", "FT")),
        *(stats[k] for k in ("REB", "AST", "STL", "BLK", "TOV", "FOUL")),
    ]
    cells = "".join(f"<td>{v}</td>" for v in values)
    return f'<tr class="{style}"><th scope="row">{escape(label)}</th>{cells}</tr>'


def render(players, teams=(), events=()):
    boards, panels, names = [], [], {}
    for side in ("AWAY", "HOME"):
        rows = [r for r in players if r["team"] == side]
        team = next((r for r in teams if r["team"] == side), None)
        name = (team or (rows[0] if rows else {})).get("team_name") or side.title()
        names[side] = name
        known = [r for r in rows if r["jersey_number"] != "UNKNOWN"]
        total = totals([team] if team else rows)
        assigned = totals(known)
        # Older exports include UNKNOWN in player rows. New exports retain it only in team totals.
        residual = {k: total[k] - assigned[k] for k in STATS}
        if min(residual.values()) < 0:
            raise ValueError("Player and team files have inconsistent totals")
        body = ""
        for player in sorted(known, key=lambda p: -int(p["PTS"])):
            label = (
                "#" + player["jersey_number"] + " " + (player.get("player_name") or "")
            ).strip()
            body += line(label, totals([player]))
        foot = line("Unattributed / Team", residual, "unknown") + line(
            "Team total", total, "total"
        )
        headings = "".join(f'<th scope="col">{h}</th>' for h in HEADINGS)
        title = f'<span class="badge">{side}</span> {escape(name)}'
        boards.append(
            f'<div class="{side}"><h2>{title}</h2><strong>{total["PTS"]}</strong></div>'
        )
        panels.append(
            f'<section class="{side}"><h2>{title}</h2><div class="scroll"><table><thead><tr>{headings}</tr></thead><tbody>{body}</tbody><tfoot>{foot}</tfoot></table></div></section>'
        )
    data = json.dumps([names, list(events)], ensure_ascii=False).replace("<", "\\u003c")
    return (
        PAGE
        + "".join(boards)
        + '</header><nav><button aria-pressed="true">Box score</button><button aria-pressed="false">Play-by-play</button></nav><main>'
        + "".join(panels)
        + "</main>"
        + FEED
        + data
        + SCRIPT
    )


PAGE = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Clutchline • Game report</title>
<style>
*{box-sizing:border-box}body{margin:0 auto;max-width:1100px;padding:24px 3%;background:#f2f4f5;color:#162631;font:15px system-ui}
h1{font-size:14px;letter-spacing:2px;text-transform:uppercase;margin:0 0 18px}h1 span{color:#61747c;font-weight:500}
header{display:grid;grid-template-columns:1fr 1fr;gap:1px;background:#38505a;border-radius:16px;overflow:hidden}
header div{background:#102632;color:white;display:flex;align-items:center;padding:20px 6%;justify-content:space-between;flex-wrap:wrap}
strong{font-size:clamp(38px,6vw,66px);letter-spacing:-2px;font-variant-numeric:tabular-nums}
h2{display:flex;align-items:center;gap:12px;font-size:21px;margin:0;flex-wrap:wrap}
.badge{display:inline-block;padding:5px 8px;border:1px solid #bcc9cd;background:white;color:#162631;border-radius:5px;font-size:11px;font-weight:750;letter-spacing:1px}
.AWAY .badge{background:#08754d;border-color:#189264;color:white}
section{background:white;border-radius:14px;margin:18px 0;border:1px solid #dae2e4;overflow:hidden}
section h2{padding:18px 16px}.scroll{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:14px;font-variant-numeric:tabular-nums;white-space:nowrap}
th,td{text-align:right;padding:10px 13px;border-top:1px solid #e5ebed}
th:first-child{text-align:left;position:sticky;left:0;background:inherit}
tr{background:white}thead tr{background:#f5f8f9;color:#52646e;font-size:12px}
td:first-of-type,.total{font-weight:750}tbody tr:hover{background:#eef7f9}
.unknown{background:#fff4d9;color:#754312}.total{background:#e9eff1}
nav{display:flex;gap:10px;margin-top:20px}button{cursor:pointer;background:white;color:#162631;border:1px solid #ccd5da;font:inherit;font-weight:600;border-radius:8px;padding:9px 16px}
button[aria-pressed=true]{background:#143746;color:white}
#feed{padding:18px}article{display:grid;grid-template-columns:65px 1fr;gap:12px;padding:15px 0;border-top:1px solid #dae2e4}
a{color:#006797;font-weight:700}p{margin:6px 0;color:#52646e}input{max-width:100%}#count{margin:15px 0}
</style><body><h1>Clutchline <span> / Game report</span></h1><header>"""

FEED = """<section hidden id="feed">
<label><input type="checkbox" id="unknown"> Unattributed plays only</label>
<p id="load">Select the same game's events.json to see plays and video links. <input id="file" type="file" accept=".json"></p>
<p id="count" role="status"></p><div id="plays"></div></section>
<script type="application/json" id="data">"""

SCRIPT = r"""</script><script>
const el=id=>document.getElementById(id);
let [names,events]=JSON.parse(el('data').textContent);
const tabs=document.querySelectorAll('nav button');
tabs.forEach((tab,index)=>tab.onclick=()=>{
  tabs.forEach(b=>b.setAttribute('aria-pressed',String(b===tab)));
  document.querySelector('main').hidden=index===1;
  el('feed').hidden=index===0;
});
function videoTime(e){
  const m=/^(\d+):([0-5]\d)$/.exec(e.timestamp);
  if(m) return Number(m[1])*60+Number(m[2]);
  const t=/[?&]t=(\d+)s?(?:&|$)/.exec(e.youtube_link);
  return t ? Number(t[1]) : Infinity;
}
function draw(){
  const list=events.filter(e=>!el('unknown').checked||e.jersey_number==='UNKNOWN')
    .sort((a,b)=>videoTime(a)-videoTime(b));
  el('count').textContent=list.length+' of '+events.length+' events';
  el('plays').replaceChildren();
  for(const e of list){
    const row=document.createElement('article');
    row.className=e.team;
    const time=document.createElement('a'), sec=videoTime(e);
    time.textContent=Number.isFinite(sec)?String(Math.floor(sec/60)).padStart(2,'0')+':'+String(sec%60).padStart(2,'0'):'—';
    try{
      const u=new URL(e.youtube_link);
      if(u.protocol==='https:' && ['youtube.com','www.youtube.com','m.youtube.com','youtu.be'].includes(u.hostname)){
        if(Number.isFinite(sec)) u.searchParams.set('t',sec+'s');
        time.href=u.href;time.target='_blank';time.rel='noopener noreferrer';
      }
    }catch{}
    const info=document.createElement('div'), badge=document.createElement('span'), desc=document.createElement('p');
    badge.className='badge';badge.textContent=names[e.team];
    const label=e.jersey_number==='UNKNOWN'?'Unattributed / Team':'#'+e.jersey_number+(e.player_name?' '+e.player_name:'');
    info.append(badge,'  '+label+' · '+e.event_type.replaceAll('_',' ')+(e.period?' · P'+e.period:''));
    desc.textContent=e.description||'';info.append(desc);row.append(time,info);el('plays').append(row);
  }
}
el('load').hidden=events.length>0;
el('unknown').onchange=draw;
el('file').onchange=async ev=>{
  try{
    const input=JSON.parse(await ev.target.files[0].text());
    if(!Array.isArray(input)||!input.every(e=>e&&['HOME','AWAY'].includes(e.team)&&typeof e.event_type==='string')) throw Error();
    events=input;draw();
  }catch{el('count').textContent='Select a valid events.json file.'}
};
draw();
</script></body></html>"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    folder = parser.parse_args().folder

    def read(filename):
        with (folder / filename).open(encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))

    teams = (
        read("team_box_score.csv") if (folder / "team_box_score.csv").exists() else []
    )
    events = []
    if (folder / "events.json").exists():
        events = json.loads((folder / "events.json").read_text(encoding="utf8"))
    elif (folder / "events.csv").exists():
        events = read("events.csv")
    (folder / "game_report.html").write_text(
        render(read("player_box_score.csv"), teams, events), encoding="utf8"
    )
