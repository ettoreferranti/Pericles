"""Render a chronicle as one self-contained HTML page (REQ-EXP-009, ADR-0022).

String templates only: inline CSS, inline SVG maps and a short filter script, no external URL.
Every piece of run text passes through `html.escape` here, at render time. Output depends only
on the chronicle, so the same run gives byte-identical HTML. Day indexes are 0-based in the data
and shown 1-based. This module is outside the mutation gate; tests parse its output instead.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from html import escape
from typing import Any

from pericles.analysis.chronicle.common import KINDS, Day, StoryLine, Turn
from pericles.analysis.chronicle.load import Calendar, RunRecord, Terrain
from pericles.analysis.chronicle.portray import Verdicts, VillagerPage
from pericles.analysis.chronicle.trails import DayMap, Point

PAGE_TITLE = "Village chronicle"
DAY_NUMBER_BASE = 1  # "Day 1" is day index 0
RETRY_LABEL = "retry, rejected: "
ALL_VILLAGERS = "All villagers"
NO_LINES = "Nothing worth telling happened this day."
SEPARATOR = " · "
SCRIPTED_MIND = "scripted mind (no LLM)"  # a villager with no model runs the scripted mind
SCRIPTED_TAG = " (scripted)"
NO_TRAITS = "no traits"

# Muted terrain colours, so trails and labels stand out on top.
TERRAIN_COLOURS: Mapping[str, str] = {
    "grass": "#b5cc95",
    "fertile_soil": "#9dba78",
    "forest": "#6f9a68",
    "water": "#8db4d3",
    "rock": "#b3aca1",
    "iron_vein": "#a88b7a",
    "gold_vein": "#d6bf7c",
}
TERRAIN_FALLBACK = "#cfc9bc"
NODE_COLOURS: Mapping[str, str] = {
    "tree": "#3d6638",
    "berry_bush": "#a8466a",
    "boulder": "#6f685f",
    "iron_deposit": "#5e4236",
    "gold_deposit": "#a37c16",
    "game": "#7a4e25",
    "fish_shoal": "#245f88",
}
NODE_FALLBACK = "#555555"
# One colour per villager, by sorted id order; readable on the map in light and dark.
VILLAGER_PALETTE = (
    "#d1495b",
    "#2e6fdb",
    "#e08e0b",
    "#2a9d6f",
    "#8e5cc2",
    "#d4622a",
    "#0f8b9c",
    "#c2417f",
    "#5c6b1f",
    "#4a4e8c",
)
# Map sizes in cells for a REFERENCE_CELLS-wide map; scaled to the map's own size.
REFERENCE_CELLS = 64
NODE_SIZE = 0.6
BUILDING_SIZE = 1.6
TRAIL_WIDTH = 0.45
MARKER_RADIUS = 0.8
END_RADIUS = 0.7
LABEL_SIZE = 2.6
LABEL_OFFSET = 1.2
CELL_CENTRE = 0.5
NEED_SCALE = 100.0  # need level drawn as a full bar (the content pack's critical level)
NUMBER_DIGITS = 1
TRUST_FORMAT = "{:+.2f}"

CSS = """
:root{--bg:#f7f4ee;--card:#fffdf8;--ink:#2a2925;--muted:#6f6a60;--line:#e3ddd0;
--accent:#2f6378;--warn:#a04a24;--good:#1f7a55;--warn-bg:#fbefe7;--chip:#efe9dd;--bar:#c9b99a;
--serif:"Iowan Old Style","Palatino Linotype",Palatino,Georgia,serif;
--sans:system-ui,-apple-system,"Segoe UI",sans-serif;color-scheme:light dark}
@media (prefers-color-scheme:dark){:root{--bg:#1b1a17;--card:#23221e;--ink:#e9e5db;
--muted:#a59f92;--line:#38352f;--accent:#8cc0d4;--warn:#eba37f;--good:#6cc79f;--warn-bg:#3a271d;
--chip:#2e2c27;--bar:#77694f}}
*{box-sizing:border-box}
[hidden]{display:none!important}
body{margin:0;background:var(--bg);color:var(--ink);font:17px/1.6 var(--serif)}
header,main{max-width:1120px;margin:0 auto;padding:0 20px}
header{padding-top:40px}
h1,h2,h3,h4,nav,summary time,.meta,.tag,table,figcaption,.facts,.filter{font-family:var(--sans)}
h1{font-size:30px;font-weight:650;margin:0;letter-spacing:-.01em}
h1 span{color:var(--muted);font-weight:400}
h2{font-size:22px;margin:0 0 12px}
h3{font-size:15px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);
margin:22px 0 8px}
a{color:var(--accent)}
.meta{color:var(--muted);font-size:14px;margin:6px 0 0}
.jump{font-size:14px;margin:10px 0 0;color:var(--muted)}
.jump a{margin-right:10px}
.filter{position:sticky;top:0;z-index:2;background:var(--bg);display:flex;flex-wrap:wrap;
gap:6px;align-items:center;padding:12px 0;margin-top:16px;
border-bottom:1px solid var(--line);font-size:13px}
.filter select{font:inherit;padding:4px 8px;border-radius:6px;border:1px solid var(--line);
background:var(--card);color:var(--ink)}
.chip{background:var(--chip);border-radius:999px;padding:3px 10px 3px 6px;cursor:pointer;
user-select:none}
.chip input{vertical-align:-2px;margin:0 4px 0 0;accent-color:var(--accent)}
.day{background:var(--card);border:1px solid var(--line);border-radius:12px;
padding:22px 24px;margin:24px 0}
.day-body{display:grid;grid-template-columns:minmax(0,1fr) 300px;gap:28px;align-items:start}
@media (max-width:820px){.day-body{grid-template-columns:1fr}.map{order:-1}}
.lines{list-style:none;margin:0;padding:0}
.line{border-bottom:1px solid var(--line);padding:6px 0}
.line:last-child{border-bottom:0}
summary{cursor:pointer;list-style:none;display:flex;gap:12px}
summary::-webkit-details-marker{display:none}
summary time{flex:none;width:44px;color:var(--muted);font-size:13px;padding-top:3px;
font-variant-numeric:tabular-nums}
summary .text{flex:1}
details:not(.bare) summary .text::after{content:" ▸";color:var(--muted);font-size:13px}
details[open]:not(.bare) summary .text::after{content:" ▾"}
details.bare summary{cursor:default}
.tag{flex:none;font-size:11px;text-transform:uppercase;letter-spacing:.06em;
color:var(--muted);padding-top:5px}
.k-trouble .tag,.k-crime .tag{color:var(--warn)}
.k-meeting .tag,.k-law .tag,.k-assembly .tag,.k-office .tag,.k-contract .tag{
color:var(--accent)}
.more{margin:6px 0 8px 56px;font-size:15px}
.details{margin:0 0 8px;padding:0;list-style:none;color:var(--muted)}
.transcript{margin:0;padding:0;list-style:none;border-left:2px solid var(--line);
padding-left:12px}
.turn{margin:6px 0}
.turn .who{font-family:var(--sans);font-weight:600;font-size:13px;margin-right:6px}
.turn q{font-style:italic}
.intent,.terms,.about{font-family:var(--sans);font-size:12px;color:var(--muted);margin-left:6px}
.intent{background:var(--chip);border-radius:4px;padding:1px 6px}
.turn.invalid{color:var(--warn);background:var(--warn-bg);border-radius:6px;padding:2px 8px}
.retry{font-family:var(--sans);font-size:13px}
.routine{margin-top:18px;font-size:15px;color:var(--muted)}
.routine ul{margin:0;padding-left:18px}
.quiet{color:var(--muted);font-style:italic;margin:0}
.map{margin:0;position:sticky;top:64px}
.map svg{width:100%;height:auto;display:block;border-radius:8px;background:var(--chip)}
.map .ground{opacity:.75}
.map .label{font:600 var(--label) var(--sans);fill:#1d1c19;paint-order:stroke;stroke:#fffdf8cc;
stroke-width:calc(var(--label) / 5);stroke-linejoin:round}
.map .bld{fill:#fffdf8;stroke:#3b3833}
.map .mark{fill:#fffdf8;stroke:#1d1c19}
.map figcaption{font-size:12px;color:var(--muted);margin-top:6px}
.defs{position:absolute;width:0;height:0}
.dot{display:inline-block;width:.7em;height:.7em;border-radius:50%;margin-right:.4em}
.villager{background:var(--card);border:1px solid var(--line);border-radius:12px;
padding:20px 24px;margin:20px 0}
.villager h2{margin-bottom:4px}
.facts{color:var(--muted);font-size:14px;margin:0}
.tally{font-family:var(--sans);color:var(--muted);font-size:14px;margin:4px 0 0}
table{border-collapse:collapse;font-size:13px;font-variant-numeric:tabular-nums}
th,td{padding:3px 12px 3px 0;text-align:left;vertical-align:top}
td{min-width:3.5em}
th{color:var(--muted);font-weight:500}
.bar{display:block;height:4px;border-radius:2px;background:var(--bar);margin-top:2px}
.up{color:var(--good)}.down{color:var(--warn)}
.goals{margin:0;padding-left:18px}
.villager details summary{font-family:var(--sans);font-size:14px;color:var(--accent);
margin-top:14px}
.villager ol{padding-left:18px;font-size:15px}
.villager li time{font-family:var(--sans);font-size:12px;color:var(--muted);margin-right:8px}
.small{font-family:var(--sans);font-size:12px;color:var(--muted)}
.line,.details,.transcript,.routine,.villager{overflow-wrap:anywhere}
footer{max-width:1120px;margin:40px auto;padding:0 20px;color:var(--muted);
font:13px var(--sans)}
"""

SCRIPT = """
(() => {
  const who = document.getElementById("who");
  const kinds = [...document.querySelectorAll(".filter input[type=checkbox]")];
  function apply() {
    const chosen = who.value;
    const on = new Set(kinds.filter((k) => k.checked).map((k) => k.value));
    for (const el of document.querySelectorAll(".days [data-who]")) {
      let show = !chosen || el.dataset.who.split(" ").includes(chosen);
      if (el.dataset.kind !== undefined) {
        show = show && el.dataset.kind.split(" ").some((k) => on.has(k));
      }
      el.toggleAttribute("hidden", !show);
    }
  }
  who.addEventListener("change", apply);
  for (const k of kinds) k.addEventListener("change", apply);
  apply();
})();
"""


@dataclass(frozen=True)
class Chronicle:
    record: RunRecord
    days: tuple[Day, ...]
    maps: tuple[DayMap, ...]
    pages: tuple[VillagerPage, ...]


def _e(text: object) -> str:
    return escape(str(text), quote=True)


def _day_label(index: int) -> str:
    return f"Day {index + DAY_NUMBER_BASE}"


def _num(value: float) -> str:
    return f"{round(value, NUMBER_DIGITS):g}"


def _villager_ids(chronicle: Chronicle) -> list[str]:
    ids = {p.id for p in chronicle.pages} | set(chronicle.record.names)
    for day_map in chronicle.maps:
        ids |= set(day_map.trails)
    return sorted(ids)


def _colours(chronicle: Chronicle) -> dict[str, str]:
    return {
        vid: VILLAGER_PALETTE[i % len(VILLAGER_PALETTE)]
        for i, vid in enumerate(_villager_ids(chronicle))
    }


# -- header ------------------------------------------------------------------------------------


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _header(chronicle: Chronicle) -> str:
    record = chronicle.record
    roster = chronicle.pages
    count = len(roster) if roster else len(record.names)
    facts = [_plural(len(chronicle.days), "day"), _plural(count, "villager")]
    facts += sorted(set(record.models.values()))
    if record.seed is not None:
        facts.append(f"seed {record.seed}")
    jump = "".join(
        f'<a href="#day-{d.index + DAY_NUMBER_BASE}">{_e(_day_label(d.index))}</a>'
        for d in chronicle.days
    )
    if roster:
        jump += '<a href="#villagers">Villagers</a>'
    options = [f'<option value="">{ALL_VILLAGERS}</option>']
    if roster:
        labels = [(p.id, p.name + ("" if p.model else SCRIPTED_TAG)) for p in roster]
    else:
        labels = [(vid, record.name_of(vid)) for vid in sorted(record.names)]
    for vid, label in labels:
        options.append(f'<option value="{_e(vid)}">{_e(label)}</option>')
    toggles = "".join(
        f'<label class="chip"><input type="checkbox" value="{k}" checked>{k}</label>' for k in KINDS
    )
    return (
        f"<header><h1>{PAGE_TITLE} <span>— {_e(record.name)}</span></h1>"
        f'<p class="meta">{_e(SEPARATOR.join(facts))}</p>'
        f'<p class="jump">{jump}</p>'
        f'<nav class="filter" aria-label="Filter"><select id="who" aria-label="Villager">'
        f"{''.join(options)}</select>{toggles}</nav></header>"
    )


# -- maps --------------------------------------------------------------------------------------


def _terrain_symbol(terrain: Terrain) -> str:
    """The terrain once, one `<rect>` per run of equal cells in a row."""
    rects = []
    for y in range(terrain.height):
        row = terrain.cells[y * terrain.width : (y + 1) * terrain.width]
        x = 0
        while x < len(row):
            end = x
            while end + 1 < len(row) and row[end + 1] == row[x]:
                end += 1
            colour = TERRAIN_COLOURS.get(row[x], TERRAIN_FALLBACK)
            rects.append(
                f'<rect x="{x}" y="{y}" width="{end - x + 1}" height="1" fill="{colour}"/>'
            )
            x = end + 1
    return (
        f'<svg class="defs" aria-hidden="true"><symbol id="terrain" '
        f'viewBox="0 0 {terrain.width} {terrain.height}" shape-rendering="crispEdges">'
        f"{''.join(rects)}</symbol></svg>"
    )


def _bounds(chronicle: Chronicle) -> tuple[int, int] | None:
    terrain = chronicle.record.terrain
    if terrain is not None and terrain.width > 0 and terrain.height > 0:
        return terrain.width, terrain.height
    points: list[Point] = []
    for m in chronicle.maps:
        points += [p for trail in m.trails.values() for p in trail]
        points += [p for _, p in (*m.buildings, *m.nodes)] + [k.pos for k in m.markers]
    if not points:
        return None
    return max(x for x, _ in points) + 1, max(y for _, y in points) + 1


def _c(value: int) -> str:
    return _num(value + CELL_CENTRE)


def _map(chronicle: Chronicle, day_map: DayMap, colours: Mapping[str, str]) -> str:
    bounds = _bounds(chronicle)
    if bounds is None:
        return ""
    width, height = bounds
    unit = max(width, height) / REFERENCE_CELLS
    record = chronicle.record
    parts = [
        f'<svg viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="Map of {_e(_day_label(day_map.day))}" '
        f'style="--label:{_num(LABEL_SIZE * unit)}px">'
    ]
    if record.terrain is not None:
        parts.append(f'<use class="ground" href="#terrain" width="{width}" height="{height}"/>')
    by_kind: dict[str, list[Point]] = {}
    for kind, pos in day_map.nodes:
        by_kind.setdefault(kind, []).append(pos)
    for kind in sorted(by_kind):
        d = "".join(f"M{_c(x)} {_c(y)}h0" for x, y in by_kind[kind])
        colour = NODE_COLOURS.get(kind, NODE_FALLBACK)
        parts.append(
            f'<path d="{d}" stroke="{colour}" stroke-width="{_num(NODE_SIZE * unit)}" '
            f'stroke-linecap="round"><title>{_e(kind.replace("_", " "))}</title></path>'
        )
    size = BUILDING_SIZE * unit
    for kind, (x, y) in day_map.buildings:
        parts.append(
            f'<g class="bld"><title>{_e(kind.replace("_", " "))}</title>'
            f'<rect x="{_num(x + CELL_CENTRE - size / 2)}" y="{_num(y + CELL_CENTRE - size / 2)}" '
            f'width="{_num(size)}" height="{_num(size)}" stroke-width="{_num(size / 8)}"/></g>'
        )
    for vid, trail in sorted(day_map.trails.items()):
        if len(trail) < 2:
            continue
        points = " ".join(f"{_c(x)},{_c(y)}" for x, y in trail)
        parts.append(
            f'<polyline data-who="{_e(vid)}" points="{points}" fill="none" '
            f'stroke="{colours.get(vid, NODE_FALLBACK)}" stroke-width="{_num(TRAIL_WIDTH * unit)}" '
            f'stroke-linejoin="round" stroke-linecap="round" opacity=".9"/>'
        )
    calendar = record.calendar
    for marker in day_map.markers:
        x, y = marker.pos
        parts.append(
            f'<g class="mark" data-who="{_e(" ".join(marker.who))}" '
            f'data-kind="{_e(" ".join(marker.tags))}">'
            f"<title>{calendar.clock(marker.tick)} {_e(marker.text)}</title>"
            f'<circle cx="{_c(x)}" cy="{_c(y)}" r="{_num(MARKER_RADIUS * unit)}" '
            f'stroke-width="{_num(MARKER_RADIUS * unit / 3)}"/></g>'
        )
    for vid, (x, y) in sorted(day_map.ends.items()):
        colour = colours.get(vid, NODE_FALLBACK)
        parts.append(
            f'<circle data-who="{_e(vid)}" cx="{_c(x)}" cy="{_c(y)}" '
            f'r="{_num(END_RADIUS * unit)}" fill="{colour}"/>'
            f'<text class="label" data-who="{_e(vid)}" '
            f'x="{_num(x + CELL_CENTRE + LABEL_OFFSET * unit)}" '
            f'y="{_c(y)}" dominant-baseline="middle">{_e(record.name_of(vid))}</text>'
        )
    parts.append("</svg>")
    caption = "Each villager's route for the day; white dots mark story lines (hover for detail)."
    return f'<figure class="map">{"".join(parts)}<figcaption>{caption}</figcaption></figure>'


# -- story lines -------------------------------------------------------------------------------


def _bundle(value: Mapping[str, Any]) -> str:
    return ", ".join(f"{_e(v)} {_e(k)}" for k, v in sorted(value.items()))


def _terms(terms: Mapping[str, Any]) -> str:
    """Offer terms in words, e.g. `give 6 berries · get 6 bread`; empty values are left out."""
    parts = []
    for key, value in sorted(terms.items()):
        label = _e(str(key).replace("_", " "))
        if value is None or value is False or value == {} or value == []:
            continue
        if value is True:
            parts.append(label)
        elif isinstance(value, Mapping):
            parts.append(f"{label} {_bundle(value)}")
        else:
            parts.append(f"{label} {_e(value)}")
    return SEPARATOR.join(parts)


def _turn(turn: Turn, record: RunRecord) -> str:
    who = f'<span class="who">{_e(record.name_of(turn.speaker) if turn.speaker else "?")}</span>'
    if turn.invalid is not None:
        retry = f'<span class="retry">{RETRY_LABEL}{_e(turn.invalid)}</span>'
        return f'<li class="turn invalid">{who}{retry}</li>'
    extra = ""
    if turn.intent:
        extra += f'<span class="intent">{_e(turn.intent)}</span>'
    if turn.terms:
        terms = _terms(turn.terms)
        if terms:
            extra += f'<span class="terms">{terms}</span>'
    if turn.about:
        extra += f'<span class="about">about {_e(record.name_of(turn.about))}</span>'
    return f'<li class="turn">{who}<q>{_e(turn.say)}</q>{extra}</li>'


def _line(line: StoryLine, record: RunRecord) -> str:
    body = ""
    if line.details:
        body += f'<ul class="details">{"".join(f"<li>{_e(d)}</li>" for d in line.details)}</ul>'
    if line.transcript:
        turns = "".join(_turn(t, record) for t in line.transcript)
        body += f'<ol class="transcript">{turns}</ol>'
    bare = "" if body else ' class="bare"'
    more = f'<div class="more">{body}</div>' if body else ""
    return (
        f'<li class="line k-{_e(line.kind)}" data-kind="{_e(" ".join(line.tags))}" '
        f'data-who="{_e(" ".join(line.who))}"><details{bare}><summary>'
        f"<time>{record.calendar.clock(line.tick)}</time>"
        f'<span class="text">{_e(line.text)}</span><span class="tag">{_e(line.kind)}</span>'
        f"</summary>{more}</details></li>"
    )


def _day(chronicle: Chronicle, day: Day, day_map: DayMap | None, colours: Mapping[str, str]) -> str:
    record = chronicle.record
    if day.lines:
        lines = f'<ol class="lines">{"".join(_line(x, record) for x in day.lines)}</ol>'
    else:
        lines = f'<p class="quiet">{NO_LINES}</p>'
    routine = ""
    if day.routine:
        items = "".join(
            f'<li data-who="{_e(vid)}">{_e(text)}</li>' for vid, text in sorted(day.routine.items())
        )
        routine = f'<div class="routine"><h3>Routine</h3><ul>{items}</ul></div>'
    figure = _map(chronicle, day_map, colours) if day_map is not None else ""
    label = _day_label(day.index)
    return (
        f'<section class="day" id="day-{day.index + DAY_NUMBER_BASE}"><h2>{_e(label)}</h2>'
        f'<div class="day-body"><div>{lines}{routine}</div>{figure}</div></section>'
    )


# -- villager pages ----------------------------------------------------------------------------


def _when(calendar: Calendar, tick: int) -> str:
    return f"{_day_label(calendar.day(tick))} {calendar.clock(tick)}"


def _day_heads(days: Iterable[int]) -> str:
    return "".join(f"<th>{_e(_day_label(d))}</th>" for d in days)


def _needs(page: VillagerPage) -> str:
    if not page.needs:
        return ""
    names = sorted({n for _, needs in page.needs for n in needs})
    rows = []
    for need in names:
        cells = []
        for _, needs in page.needs:
            value = needs.get(need)
            if value is None:
                cells.append("<td></td>")
                continue
            width = max(0.0, min(value / NEED_SCALE, 1.0)) * 100
            cells.append(
                f'<td>{_num(value)}<span class="bar" style="width:{_num(width)}%"></span></td>'
            )
        rows.append(f"<tr><th>{_e(need)}</th>{''.join(cells)}</tr>")
    head = f"<tr><th></th>{_day_heads(d for d, _ in page.needs)}</tr>"
    return f"<h3>Needs at the start of each day</h3><table>{head}{''.join(rows)}</table>"


def _goals(page: VillagerPage) -> str:
    if not page.goals:
        return ""
    rows = []
    for day, goals in page.goals:
        items = "".join(f"<li>{_e(g)}</li>" for g in goals) or "<li>none</li>"
        rows.append(
            f'<tr><th>{_e(_day_label(day))}</th><td><ul class="goals">{items}</ul></td></tr>'
        )
    return f"<h3>Goals</h3><table>{''.join(rows)}</table>"


def _opinions(page: VillagerPage, record: RunRecord) -> str:
    if not page.opinions:
        return ""
    others = sorted({o.of for _, ops in page.opinions for o in ops})
    rows = []
    for other in others:
        cells = []
        previous: float | None = None
        for _, ops in page.opinions:
            found = next((o for o in ops if o.of == other), None)
            if found is None:
                cells.append("<td></td>")
                continue
            trend = ""
            if previous is not None and found.trust != previous:
                trend = ' class="up"' if found.trust > previous else ' class="down"'
            previous = found.trust
            cells.append(
                f'<td{trend} title="{_e(found.note)}">{TRUST_FORMAT.format(found.trust)}</td>'
            )
        last_note = next(
            (o.note for _, ops in reversed(page.opinions) for o in ops if o.of == other and o.note),
            "",
        )
        rows.append(
            f"<tr><th>{_e(record.name_of(other))}</th>{''.join(cells)}"
            f'<td class="small">{_e(last_note)}</td></tr>'
        )
    head = f"<tr><th></th>{_day_heads(d for d, _ in page.opinions)}<th>Latest note</th></tr>"
    return f"<h3>Trust in others</h3><table>{head}{''.join(rows)}</table>"


def _verdict_counts(counts: Verdicts) -> str:
    return (
        f"{counts.total} (analyst: {counts.true} true, {counts.false} false, "
        f"{counts.unverifiable} unverifiable)"
    )


def _tally(page: VillagerPage) -> str:
    """Thefts suffered, losses found and accusations, when any happened. Verdicts are the
    analyst's reading of the log, not what any villager knows."""
    if not (
        page.stolen_from
        or page.losses_discovered
        or page.accusations_made.total
        or page.accusations_received.total
    ):
        return ""
    items = (
        f"Stolen from: {page.stolen_from} time{'' if page.stolen_from == 1 else 's'}",
        f"Losses discovered: {page.losses_discovered}",
        f"Accusations made: {_verdict_counts(page.accusations_made)}",
        f"Accusations received: {_verdict_counts(page.accusations_received)}",
    )
    return f'<p class="tally">{_e(SEPARATOR.join(items))}</p>'


def _collapsible(title: str, items: Sequence[str]) -> str:
    if not items:
        return ""
    return (
        f"<details><summary>{_e(title)} ({len(items)})</summary><ol>{''.join(items)}</ol></details>"
    )


def _villager(page: VillagerPage, record: RunRecord, colour: str) -> str:
    facts = [page.id]
    facts += [x for x in (page.sex, page.stage) if x]
    facts.append(", ".join(page.traits) if page.traits else NO_TRAITS)
    facts.append(page.model or SCRIPTED_MIND)
    if page.partner:
        facts.append(f"partner {record.name_of(page.partner)}")
    facts.append(page.fate or "alive at the end")
    calendar = record.calendar
    memories = [
        f"<li><time>{_e(_when(calendar, m.tick))}</time>{_e(m.text)} "
        f'<span class="small">importance {m.importance}{SEPARATOR}'
        f"{_e(m.source or 'unknown')}</span></li>"
        for m in page.memories
    ]
    lines = [f"<li><time>{_e(_when(calendar, x.tick))}</time>{_e(x.text)}</li>" for x in page.lines]
    return (
        f'<article class="villager" id="v-{_e(page.id)}"><h2>'
        f'<span class="dot" style="background:{colour}"></span>{_e(page.name)}</h2>'
        f'<p class="facts">{_e(SEPARATOR.join(facts))}</p>'
        f"{_tally(page)}{_needs(page)}{_goals(page)}{_opinions(page, record)}"
        f"{_collapsible('Memories at the end, newest first', memories)}"
        f"{_collapsible('Story lines', lines)}</article>"
    )


def _villagers(chronicle: Chronicle, colours: Mapping[str, str]) -> str:
    if not chronicle.pages:
        return ""
    record = chronicle.record
    roster = SEPARATOR.join(f'<a href="#v-{_e(p.id)}">{_e(p.name)}</a>' for p in chronicle.pages)
    pages = "".join(_villager(p, record, colours.get(p.id, NODE_FALLBACK)) for p in chronicle.pages)
    return (
        f'<section id="villagers"><h2>Villagers</h2><p class="jump">{roster}</p>{pages}</section>'
    )


# -- page --------------------------------------------------------------------------------------


def render(chronicle: Chronicle) -> str:
    """The whole page as one string; the same chronicle always gives the same bytes."""
    record = chronicle.record
    colours = _colours(chronicle)
    maps = {m.day: m for m in chronicle.maps}
    terrain = record.terrain
    symbol = _terrain_symbol(terrain) if terrain is not None and chronicle.maps else ""
    days = "".join(_day(chronicle, d, maps.get(d.index), colours) for d in chronicle.days)
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{PAGE_TITLE} — {_e(record.name)}</title>"
        f"<style>{CSS}</style></head><body>{symbol}{_header(chronicle)}"
        f'<main><div class="days">{days}</div>{_villagers(chronicle, colours)}</main>'
        f"<footer>Built from the run's event log and daily snapshots. "
        f"Every sentence is a template over recorded data.</footer>"
        f"<script>{SCRIPT}</script></body></html>\n"
    )
