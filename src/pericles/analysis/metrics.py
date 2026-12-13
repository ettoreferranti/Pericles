"""Daily survival metrics from the resolved config and the event log (REQ-EXP-003; ADR-0016 §6)."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from pericles.analysis.accusations import LAW_CHANGES, known_villagers, verdict
from pericles.core.events import Event

DEATHS = "deaths"
LLM_CALLS = "llm_calls"
LLM_PER_ADULT = "llm_calls_per_adult"
EMBED = "embed"  # embedding calls are not generation calls and stay out of the budget


class Call(Protocol):
    """What the budget needs of a logged LLM call (`pericles.llm.calls.CallRecord` fits);
    analysis reads the event schema only, so it does not import the llm package."""

    @property
    def tick(self) -> int: ...

    @property
    def kind(self) -> str: ...


@dataclass(frozen=True)
class Row:
    day: int
    metric: str
    value: float


def ticks_per_day(config: Mapping[str, Any]) -> int:
    calendar = config["engine"]["calendar"]
    return int(calendar["day_minutes"]) // int(calendar["tick_minutes"])


def daily_survival(
    config: Mapping[str, Any], events: Iterable[Event], last_tick: int | None
) -> list[Row]:
    """Rows per day up to `last_tick`'s day: population, adults, children, births, deaths
    (and `deaths.<cause>`), food eaten. Events must come in tick order.

    Pass the current tick as `last_tick`: the last row is then the village at the start of
    the current day, with that day's counts so far (zero at its first tick)."""
    per_day = ticks_per_day(config)
    adult_age = int(config["engine"]["adult_age_days"])
    population = [(str(v["id"]), int(v["age_days"])) for v in config["population"]]
    adults = {vid for vid, age in population if age >= adult_age}
    children = {vid for vid, _ in population} - adults
    counts: Counter[str] = Counter()
    food = 0.0
    rows: list[Row] = []
    day = 0

    def close() -> None:
        nonlocal food
        rows.extend(
            [
                Row(day, "population", float(len(adults) + len(children))),
                Row(day, "adults", float(len(adults))),
                Row(day, "children", float(len(children))),
                Row(day, "births", float(counts["births"])),
                Row(day, DEATHS, float(counts[DEATHS])),
                Row(day, "food_eaten", food),
            ]
        )
        rows.extend(
            Row(day, key, float(n))
            for key, n in sorted(counts.items())
            if key.startswith(DEATHS + ".")
        )
        counts.clear()
        food = 0.0

    for event in events:
        while event.tick // per_day > day:
            close()
            day += 1
        data = event.data
        if event.kind == "born":
            children.add(str(data["child"]))
            counts["births"] += 1
        elif event.kind == "died":
            vid = str(data["villager"])
            adults.discard(vid)
            children.discard(vid)
            counts[DEATHS] += 1
            counts[f"{DEATHS}.{data['cause']}"] += 1
        elif event.kind == "came_of_age":
            vid = str(data["villager"])
            children.discard(vid)
            adults.add(vid)
        elif event.kind == "ate":
            food += float(data["nutrition"])
    if last_tick is None:
        return []
    while day <= last_tick // per_day:
        close()
        day += 1
    return rows


def llm_usage(rows: Sequence[Row], calls: Iterable[Call], per_day: int) -> list[Row]:
    """Per day in `rows`: `llm_calls` (every logged call but embeddings, retries, invalid
    outputs and cache hits included), `llm_calls_per_adult` (0 with no adults), and
    `llm_calls.<kind>` for each kind seen (0 on days without such calls)."""
    adults = {r.day: r.value for r in rows if r.metric == "adults"}
    generated = [c for c in calls if c.kind != EMBED]
    counts = Counter(c.tick // per_day for c in generated)
    by_kind = Counter((c.kind, c.tick // per_day) for c in generated)
    kinds = sorted({c.kind for c in generated})
    out: list[Row] = []
    for day in sorted(adults):
        n = float(counts[day])
        out.append(Row(day, LLM_CALLS, n))
        out.append(Row(day, LLM_PER_ADULT, n / adults[day] if adults[day] else 0.0))
        out.extend(Row(day, f"{LLM_CALLS}.{kind}", float(by_kind[kind, day])) for kind in kinds)
    return out


def budget_line(rows: Sequence[Row], budget: float) -> str:
    """The mean `llm_calls_per_adult` over complete days against `budget`. The last day in
    the rows is the current one, still unfinished, so it is left out."""
    per_adult = {r.day: r.value for r in rows if r.metric == LLM_PER_ADULT}
    complete = [v for day, v in per_adult.items() if day < max(per_adult, default=0)]
    mean = sum(complete) / len(complete) if complete else 0.0
    line = f"LLM calls per adult per day: {mean:.1f} (budget {budget:.0f})"
    return line + " over budget" if mean > budget else line


# --- M3b: information and reputation (REQ-EXP-010, M3b spec section 10) ---

M3B = "m3b"
UNGROUPED = "unassigned"  # a villager the group map does not name
OPPORTUNIST = "opportunist"  # `plan_made.template` of the scripted opportunist's plans
VERDICTS = ("true", "false", "unverifiable")
WATCH_HOURS = ("guard", "patrol")  # the watch modes that count as guarding
MINUTES_PER_HOUR = 60


def _group_of(groups: Mapping[str, str], vid: object) -> str:
    return groups.get(str(vid), UNGROUPED)


def _undiscovered(events: Sequence[Event]) -> list[Event]:
    """The `take_unowned` events no `loss_discovered` accounts for by the end of the run.

    A discovery by an owner of a store, for an item, covers that item's quantity missing from
    the takes logged on that store within its `since_tick`..`until_tick` window, oldest first.
    Each owner accounts separately (several owners each find the same loss). A take is covered
    once any owner's discovery accounts for any of it."""
    takes = [e for e in events if e.kind == "take_unowned"]
    covered: set[int] = set()
    left: dict[tuple[str, int], int] = {}  # (owner, take index) -> quantity not yet accounted
    for event in events:
        if event.kind != "loss_discovered":
            continue
        d = event.data
        owner, store = str(d["owner"]), str(d["store"])
        for item, missing in sorted(d["items"].items()):
            remaining = int(missing)
            for index, take in enumerate(takes):
                t = take.data
                inside = int(d["since_tick"]) <= take.tick <= int(d["until_tick"])
                if remaining <= 0 or not inside or t["store"] != store or t["item"] != item:
                    continue
                unaccounted = left.setdefault((owner, index), int(t["qty"]))
                used = min(unaccounted, remaining)
                if used:
                    left[owner, index] = unaccounted - used
                    remaining -= used
                    covered.add(index)
    return [take for index, take in enumerate(takes) if index not in covered]


def _watch_hours(
    events: Sequence[Event], groups: Mapping[str, str], tick_minutes: int, last_tick: int
) -> dict[tuple[str, str], float]:
    """Hours of guard and patrol per (group, mode). A watch lasts from its `watch_started` to
    its `watch_ended`, or to the next `watch_started` by the same villager, or, with neither,
    to the villager's death, or, if they lived, to the run's last tick (`last_tick`)."""
    open_watch: dict[str, tuple[int, str]] = {}
    ticks: Counter[tuple[str, str]] = Counter()

    def close(vid: str, tick: int) -> None:
        start, mode = open_watch.pop(vid)
        if mode in WATCH_HOURS:
            ticks[_group_of(groups, vid), mode] += tick - start

    for event in events:
        d = event.data
        if event.kind == "watch_started":
            vid = str(d["actor"])
            if vid in open_watch:
                close(vid, event.tick)
            open_watch[vid] = (event.tick, str(d["mode"]))
        elif event.kind == "watch_ended" and str(d["actor"]) in open_watch:
            close(str(d["actor"]), event.tick)
        elif event.kind == "died" and str(d["villager"]) in open_watch:
            close(str(d["villager"]), event.tick)
    for vid in sorted(open_watch):
        close(vid, last_tick)
    return {key: n * tick_minutes / MINUTES_PER_HOUR for key, n in ticks.items()}


def m3b_metrics(
    events: Sequence[Event], groups: Mapping[str, str], *, per_day: int, tick_minutes: int
) -> list[Row]:
    """The M3b metrics for the whole run so far, per model group, as rows of the run's last day
    named `m3b.<group>.<metric>` (every group and metric present, zero when nothing happened).
    `groups` maps a villager id to its group (a model alias; `scripted` for none); `per_day` is
    ticks per day and `tick_minutes` the length of a tick.

    Per group, by the villager who acted (or, for losses, the owner who lost; for trust, the
    one whose trust moved):
    - `thefts.opportunist` / `thefts.other`: `take_unowned` events, split by the thief's most
      recent `plan_made` before the take (an opportunist plans once per job, so a second take of
      the job has no plan of its own): template `opportunist` or anything else;
    - `losses.discovered` (`loss_discovered` events) and `losses.undiscovered` (takes no
      discovery accounts for by the run's end, by the first owner's group);
    - `reports.<verdict>` (`reported` events that do not accuse) and `accusations.<verdict>`
      (`accused` events), by the speaker's group; verdicts are analysis-only;
    - `chain.mean` and `chain.max`: hearsay chain length over the group's reports (an empty
      chain is first-hand);
    - `trust.witnessed` and `trust.hearsay`: the summed effective trust change of `trust_changed`
      events by source;
    - `hours.guard` and `hours.patrol`: watch time (open watches closed as `_watch_hours` says);
    - `interventions`: `intervened` events."""
    last_tick = max((e.tick for e in events), default=0)
    day = last_tick // per_day
    known = known_villagers(events)
    names = [f"thefts.{OPPORTUNIST}", "thefts.other", "losses.discovered", "losses.undiscovered"]
    names += [f"{kind}.{v}" for kind in ("reports", "accusations") for v in VERDICTS]
    names += ["chain.mean", "chain.max", "trust.witnessed", "trust.hearsay"]
    names += [f"hours.{mode}" for mode in WATCH_HOURS] + ["interventions"]
    value: defaultdict[tuple[str, str], float] = defaultdict(float)
    chains: dict[str, list[int]] = {}
    template: dict[str, str | None] = {}  # villager -> template of their latest plan
    unfound = {id(e) for e in _undiscovered(events)}
    for event in events:
        d = event.data
        kind = event.kind
        if kind == "plan_made":
            template[str(d["actor"])] = d.get("template")
        elif kind == "take_unowned":
            group = _group_of(groups, d["actor"])
            by = OPPORTUNIST if template.get(str(d["actor"])) == OPPORTUNIST else "other"
            value[group, f"thefts.{by}"] += 1
            if id(event) in unfound:
                owners = sorted(str(o) for o in d["owners"])
                value[_group_of(groups, owners[0] if owners else ""), "losses.undiscovered"] += 1
        elif kind == "loss_discovered":
            value[_group_of(groups, d["owner"]), "losses.discovered"] += 1
        elif kind == "reported":
            group = _group_of(groups, d["actor"])
            chains.setdefault(group, []).append(len(d.get("chain", ())))
            if not d.get("accusation", False):
                value[group, f"reports.{verdict(events, event, known)}"] += 1
        elif kind == "accused":
            value[
                _group_of(groups, d["actor"]), f"accusations.{verdict(events, event, known)}"
            ] += 1
        elif kind == "trust_changed":
            value[_group_of(groups, d["holder"]), f"trust.{d['source']}"] += float(d["delta"])
        elif kind == "intervened":
            value[_group_of(groups, d["actor"]), "interventions"] += 1
    for (group, mode), hours in _watch_hours(events, groups, tick_minutes, last_tick).items():
        value[group, f"hours.{mode}"] = hours
    rows: list[Row] = []
    for group in sorted(set(groups.values()) | {g for g, _ in value} | set(chains)):
        for name in names:
            if name == "chain.mean":
                sizes = chains.get(group, [])
                number = sum(sizes) / len(sizes) if sizes else 0.0
            elif name == "chain.max":
                number = float(max(chains.get(group, [0])))
            else:
                number = float(value[group, name])
            rows.append(Row(day, f"{M3B}.{group}.{name}", number))
    return rows


# --- M3c: meetings, laws and trials (REQ-EXP-006 AC3, M3c spec section 5) ---

M3C = "m3c"
VILLAGE = "village"  # the group of the metrics no villager owns: laws made, by author
CONTRACT_DIED = "died"  # `contract_terminated.reason` when a party dies (core.contracts.DIED)
AUTHORS = ("villagers", "authority")
MODES = ("by_villagers", "on_detection", "certain", "block")
LAW_EVENTS = {"law_enacted": "enacted", "law_amended": "amended", "law_repealed": "repealed"}
DETECTING_CAUSES = ("seen", "reported", "always")
PENALTY_CAUSES = ("seen", "reported", "always", "trial")
PENALTY_KINDS = ("fine", "confiscate")
ATTEMPTS = ("blocked", "interrupted")
REFUSALS = frozenset({"dialogue_declined", "help_refused", "trade_refused"})
VOTES = ("yes", "no", "abstain")
SANCTION = "sanction"
TRIALS = ("guilty", "acquitted", "failed")


def _law_days(events: Sequence[Event], per_day: int, last_tick: int) -> dict[str, float]:
    """Days each author's laws were in force: from enactment (or the change of author by an
    amendment) to repeal, or the run's last tick."""
    days: defaultdict[str, float] = defaultdict(float)
    since: dict[str, tuple[int, str]] = {}  # law id -> (tick its current author took over, author)

    def close(law_id: str, tick: int) -> None:
        start, author = since.pop(law_id)
        days[author] += (tick - start) / per_day

    for event in events:
        d = event.data
        if event.kind in ("law_enacted", "law_amended"):
            law_id, author = str(d["law"]["id"]), str(d["law"]["author"])
            if law_id in since and since[law_id][1] != author:
                close(law_id, event.tick)
            since.setdefault(law_id, (event.tick, author))
        elif event.kind == "law_repealed" and str(d["law_id"]) in since:
            close(str(d["law_id"]), event.tick)
    for law_id in sorted(since):
        close(law_id, last_tick)
    return {author: days[author] for author in AUTHORS}


def _victims(events: Sequence[Event], violation: Event) -> frozenset[str] | None:
    """Who a take that broke a law was taken from: the owners, other than the taker, of the
    store its `take_unowned` (same tick, actor, store and item) names; None when the take has no
    such event (a store the taker may use), so any victim but the taker may be named."""
    d = violation.data
    for event in events:
        e = event.data
        if (
            event.kind == "take_unowned"
            and event.tick == violation.tick
            and (e["actor"], e["store"], e["item"]) == (d["actor"], d.get("store"), d.get("item"))
        ):
            return frozenset(str(o) for o in e["owners"] if o != d["actor"])
    return None


def _detected(
    events: Sequence[Event], violation: Event, known: frozenset[str], window: int
) -> bool:
    """Whether, within `window` ticks after the act, a penalty (seen, reported or always) for
    the violator and law, or a claim (a dialogue claim or an accusing board post) that is true by
    the verdicts and names the violator and either the law or, for a take, one of that take's
    own victims (`_victims`), exists in `events`."""
    d = violation.data
    victims = _victims(events, violation) if d["act"] == "take" else frozenset()
    for event in events:
        if (event.tick, event.seq) <= (violation.tick, violation.seq):
            continue
        if event.tick > violation.tick + window:
            continue
        e = event.data
        if event.kind == "penalty_applied":
            ours = e["target"] == d["actor"] and e["law_id"] == d["law_id"]
            if ours and e["cause"] in DETECTING_CAUSES:
                return True
        elif event.kind == "claim_made" or (event.kind == "board_posted" and e.get("accusation")):
            names_it = e.get("act") == "broke_law" and e.get("law_id") == d["law_id"]
            if e.get("act") == "took_from" and d["act"] == "take":
                named = e.get("victim")
                names_it = named != d["actor"] if victims is None else named in victims
            if (
                e.get("about") == d["actor"]
                and names_it
                and verdict(events, event, known) == "true"
            ):
                return True
    return False


def report_window_ticks(report_window_hours: float, tick_minutes: int) -> int:
    """`report_window_hours` in ticks, at least 1, as the engine counts it (core.penalties)."""
    return max(1, round(report_window_hours * MINUTES_PER_HOUR / tick_minutes))


def m3c_metrics(
    events: Sequence[Event],
    groups: Mapping[str, str],
    *,
    per_day: int,
    tick_minutes: int,
    report_window_hours: float,
) -> list[Row]:
    """The M3c metrics for the whole run so far, per model group, as rows of the run's last day
    named `m3c.<group>.<metric>` (every group and metric present, zero when nothing happened).
    `groups` maps a villager id to its group; `per_day` is ticks per day, `tick_minutes` the
    length of a tick and `report_window_hours` the engine's window for detection.

    By the group of the villager who acted (the caller of a meeting, the voter, the violator, the
    one penalised or refusing, the accused of a trial):
    - `meetings.called`, `meetings.held` (a `meeting_result`), `meetings.failed` and
      `meetings.no_quorum`, by caller; `attendance` and `votes.<yes|no|abstain>`, by voter (every
      attendee votes, an invalid vote counting as an abstention);
    - `trials.guilty`, `trials.acquitted` and `trials.failed`: sanction meetings, by the accused;
    - `violations` and its `.under_duress` and `.unaware` tags (ground truth, analysis only),
      `violations.mode.<mode>`, `violations.law.<id>`,
      `violations.detected` (a seen, reported or always penalty, or a true claim naming the
      take's own victims or the law, within `report_window_hours`: `_detected`) and
      `violations.undetected`;
    - `compliance.<author>`: violations of laws made by that author, per day those laws were in
      force (zero when there were none);
    - `penalties.<fine|confiscate>`, `penalties.cause.<cause>`, `penalties.items` (units taken)
      and `penalties.shortfall` (units not there to take), by the one penalised;
    - `attempts.<blocked|interrupted>` and `refusals`, by actor.

    The village group counts `laws.<enacted|amended|repealed>.<author>`: who made each change."""
    window = report_window_ticks(report_window_hours, tick_minutes)
    last_tick = max((e.tick for e in events), default=0)
    day = last_tick // per_day
    known = known_villagers(events)
    law_ids = sorted({str(e.data["law"]["id"]) for e in events if e.kind in LAW_CHANGES})
    names = [f"meetings.{n}" for n in ("called", "held", "failed", "no_quorum")] + ["attendance"]
    names += [f"votes.{v}" for v in VOTES] + [f"trials.{n}" for n in TRIALS]
    names += ["violations", "violations.under_duress", "violations.unaware"]
    names += [f"violations.mode.{mode}" for mode in MODES]
    names += [f"violations.law.{law_id}" for law_id in law_ids]
    names += ["violations.detected", "violations.undetected"]
    names += [f"compliance.{author}" for author in AUTHORS]
    names += [f"penalties.{kind}" for kind in PENALTY_KINDS]
    names += [f"penalties.cause.{cause}" for cause in PENALTY_CAUSES]
    names += ["penalties.items", "penalties.shortfall"]
    names += [f"attempts.{reason}" for reason in ATTEMPTS] + ["refusals"]
    names += [f"laws.{what}.{author}" for what in LAW_EVENTS.values() for author in AUTHORS]
    value: defaultdict[tuple[str, str], float] = defaultdict(float)
    meetings: dict[str, Mapping[str, Any]] = {}
    modes: dict[str, str] = {}  # law id -> its mode now
    author_of: dict[str, str] = {}
    violations: Counter[tuple[str, str]] = Counter()  # (group, author) -> violations
    for event in events:
        d = event.data
        kind = event.kind
        if kind == "meeting_called":
            meetings[str(d["meeting"])] = d
            value[_group_of(groups, d["caller"]), "meetings.called"] += 1
        elif kind in ("meeting_result", "meeting_failed"):
            called = meetings.get(str(d["meeting"]), {})
            caller = _group_of(groups, called.get("caller"))
            trial = called.get("topic") == SANCTION
            if kind == "meeting_failed":
                value[caller, "meetings.failed"] += 1
                value[caller, "meetings.no_quorum"] += d["reason"] == "no_quorum"
                if trial:
                    value[_group_of(groups, called["payload"].get("accused")), "trials.failed"] += 1
            else:
                value[caller, "meetings.held"] += 1
                if trial:
                    outcome = "trials.guilty" if d["passed"] else "trials.acquitted"
                    value[_group_of(groups, called["payload"].get("accused")), outcome] += 1
        elif kind == "meeting_vote":
            group = _group_of(groups, d["voter"])
            value[group, "attendance"] += 1
            value[group, f"votes.{d['vote']}"] += 1
        elif kind in LAW_EVENTS:
            what = LAW_EVENTS[kind]
            if kind == "law_repealed":
                author = str(d["by"])
            else:
                author = str(d["law"]["author"])
                modes[str(d["law"]["id"])] = str(d["law"]["mode"])
                author_of[str(d["law"]["id"])] = author
            value[VILLAGE, f"laws.{what}.{author}"] += 1
        elif kind == "law_violation":
            group, law_id = _group_of(groups, d["actor"]), str(d["law_id"])
            value[group, "violations"] += 1
            value[group, "violations.under_duress"] += bool(d["under_duress"])
            value[group, "violations.unaware"] += bool(d["unaware"])
            value[group, f"violations.mode.{modes.get(law_id, MODES[0])}"] += 1
            value[group, f"violations.law.{law_id}"] += 1
            detected = _detected(events, event, known, window)
            value[group, "violations.detected" if detected else "violations.undetected"] += 1
            violations[group, author_of.get(law_id, AUTHORS[0])] += 1
        elif kind == "penalty_applied":
            group = _group_of(groups, d["target"])
            value[group, f"penalties.{d['kind']}"] += 1
            value[group, f"penalties.cause.{d['cause']}"] += 1
            value[group, "penalties.items"] += sum(int(q) for q in d["applied"].values())
            value[group, "penalties.shortfall"] += sum(int(q) for q in d["shortfall"].values())
        elif kind == "attempted_violation":
            value[_group_of(groups, d["actor"]), f"attempts.{d['reason']}"] += 1
        elif kind in REFUSALS:
            value[_group_of(groups, d["actor"]), "refusals"] += 1
    law_days = _law_days(events, per_day, last_tick)
    for (group, author), n in violations.items():
        value[group, f"compliance.{author}"] = n / law_days[author] if law_days[author] else 0.0
    rows: list[Row] = []
    for group in sorted(set(groups.values()) | {g for g, _ in value} | {VILLAGE}):
        rows.extend(Row(day, f"{M3C}.{group}.{name}", float(value[group, name])) for name in names)
    return rows


# --- M3d: the assembly and institutions (REQ-EXP-006 AC4, M3d spec section 7) ---

M3D = "m3d"
VILLAGE_PARTY = "village"  # a contract party, an assembly's caller: counted under VILLAGE
TOPIC_COUNTS = ("proposed", "raised", "passed")
# The meeting topics of the event schema (`meeting_topic.topic`; core.meetings.TOPICS, pinned
# by test_m3d_metrics_rows, since analysis reads only the event schema).
TOPICS = ("proposal", "law", "office", "election", "project", "sanction", "contract")
PERMISSION_KINDS = ("fine", "confiscate", "detain", "spend_communal", "release")
PUNITIVE = frozenset({"fine", "confiscate", "detain"})  # uses that can abuse an office
CONTRACT_EVENTS = {
    "contract_fulfilled": "fulfilled",
    "contract_breached": "breached",
}
VILLAGE_METRICS = (
    "assemblies.held",
    "assemblies.failed",
    "assemblies.skipped",
    "assemblies.attendance.mean",
    "offices.created",
    "offices.amended",
    "offices.abolished",
    "projects.placed",
    "projects.completed",
    "projects.failed",
    "goals.set",
    "resolutions.passed",
    "theft_rate.before",
    "theft_rate.after",
)


def _party_group(groups: Mapping[str, str], vid: object) -> str:
    return VILLAGE if vid == VILLAGE_PARTY else _group_of(groups, vid)


def _adult_days(adults: Mapping[int, float], per_day: int, start: int, end: int) -> float:
    """Adult-days over ticks `start`..`end` (end excluded): each day's adults, by the share of
    the day's ticks inside the span."""
    total = 0.0
    for day in range(start // per_day, (end - 1) // per_day + 1 if end > start else 0):
        inside = min(end, (day + 1) * per_day) - max(start, day * per_day)
        total += adults.get(day, 0.0) * inside / per_day
    return total


def _tenure(
    events: Sequence[Event], groups: Mapping[str, str], per_day: int, last_tick: int
) -> dict[str, list[float]]:
    """Days of each seat spell, per holder group: from `office_seated` to the holder's
    `office_vacated` of that office, or to the run's last tick."""
    open_seats: dict[tuple[str, str], int] = {}
    spells: dict[str, list[float]] = {}
    for event in events:
        d = event.data
        key = (str(d.get("office_id")), str(d.get("villager")))
        if event.kind == "office_seated":
            open_seats.setdefault(key, event.tick)
        elif event.kind == "office_vacated" and key in open_seats:
            since = open_seats.pop(key)
            spells.setdefault(_group_of(groups, key[1]), []).append((event.tick - since) / per_day)
    for (_, vid), since in sorted(open_seats.items()):
        spells.setdefault(_group_of(groups, vid), []).append((last_tick - since) / per_day)
    return spells


def m3d_metrics(
    events: Sequence[Event],
    groups: Mapping[str, str],
    *,
    per_day: int,
    tick_minutes: int,
    adults: Mapping[int, float],
) -> list[Row]:
    """The M3d metrics for the whole run so far, per model group, as rows of the run's last day
    named `m3d.<group>.<metric>` (every group and metric present, zero when nothing happened).
    `groups` maps a villager id to its group, `per_day` is ticks per day and `adults` the adults
    alive on each day index (the `adults` rows of `daily_survival`). `tick_minutes` is accepted
    like `m3b_metrics` takes it; M3d needs none.

    By the group of the villager who acted:
    - `assembly.attended`: attendances at assemblies that sat (`assembly_report`);
    - `topics.<proposed|raised|passed>.<topic>`: queued topics (`topic_proposed`), floor topics
      heard (`meeting_topic` raised), and passed items, by proposer (an ad-hoc meeting's caller);
    - `offices.seated`, `offices.tenure.mean` (days per seat spell, open spells to the last
      tick), `offices.pay_short` and `offices.pay_shortfall` (units), by holder;
    - `permissions.<kind>` by holder, and of the fines, confiscations and detentions,
      `permissions.target_violation` (the target had a violation in the window) and
      `permissions.abuse` (they had none: REQ-EXP-006 AC4; analysis only);
    - `holders.violations`: `law_violation`s by a villager while seated;
    - `contracts.made` (by the proposer, party a), `contracts.fulfilled` and
      `contracts.breached` (by party; the village's under the village group) and
      `contracts.terminated` (by who ended it; a party's death is not counted).

    The village group counts assemblies held, failed and skipped and the mean attendance of
    those held; offices created, amended and abolished; projects placed, completed (a
    `building_completed` of a project's site) and failed; goals set; resolutions passed; and the
    theft rate, `take_unowned` per adult-day before the first `office_created` and from it on
    (the whole run is "before" when no office was ever created)."""
    del tick_minutes
    last_tick = max((e.tick for e in events), default=0)
    day = last_tick // per_day
    names = ["assembly.attended"]
    names += [f"topics.{what}.{topic}" for what in TOPIC_COUNTS for topic in TOPICS]
    names += ["offices.seated", "offices.tenure.mean", "offices.pay_short", "offices.pay_shortfall"]
    names += [f"permissions.{kind}" for kind in PERMISSION_KINDS]
    names += ["permissions.target_violation", "permissions.abuse", "holders.violations"]
    names += [f"contracts.{what}" for what in ("made", "fulfilled", "breached", "terminated")]
    names += list(VILLAGE_METRICS)
    value: defaultdict[tuple[str, str], float] = defaultdict(float)
    assemblies: set[str] = set()
    callers: dict[str, Mapping[str, Any]] = {}  # ad-hoc meeting id -> its call
    items: dict[str, tuple[str, str]] = {}  # agenda item id -> (proposer, topic)
    seated: Counter[str] = Counter()  # villager -> seats held now
    attendance: list[int] = []
    sites: set[str] = set()
    first_office: int | None = None
    takes: list[int] = []
    for event in events:
        d = event.data
        kind = event.kind
        if kind == "meeting_called":
            if d.get("assembly"):
                assemblies.add(str(d["meeting"]))
            else:
                callers[str(d["meeting"])] = d
        elif kind == "assembly_report":
            came = [str(v) for v in d["attendees"]]
            attendance.append(len(came))
            value[VILLAGE, "assemblies.held"] += 1
            for vid in came:
                value[_group_of(groups, vid), "assembly.attended"] += 1
        elif kind == "meeting_failed" and str(d["meeting"]) in assemblies:
            value[VILLAGE, "assemblies.failed"] += 1
        elif kind == "assembly_skipped":
            value[VILLAGE, "assemblies.skipped"] += 1
        elif kind == "topic_proposed":
            value[_group_of(groups, d["actor"]), f"topics.proposed.{d['topic']}"] += 1
        elif kind == "meeting_topic":
            items[str(d["item"])] = (str(d["proposer"]), str(d["topic"]))
            if d.get("raised"):
                value[_group_of(groups, d["proposer"]), f"topics.raised.{d['topic']}"] += 1
        elif kind == "meeting_result" and d.get("passed"):
            call = callers.get(str(d["meeting"]))
            found = items.get(str(d.get("item")))
            if found is None and call is not None and call.get("topic"):
                found = (str(call["caller"]), str(call["topic"]))
            if found is not None:
                value[_group_of(groups, found[0]), f"topics.passed.{found[1]}"] += 1
        elif kind == "office_created":
            value[VILLAGE, "offices.created"] += 1
            first_office = event.tick if first_office is None else first_office
        elif kind == "office_amended":
            value[VILLAGE, "offices.amended"] += 1
        elif kind == "office_abolished":
            value[VILLAGE, "offices.abolished"] += 1
        elif kind == "office_seated":
            seated[str(d["villager"])] += 1
            value[_group_of(groups, d["villager"]), "offices.seated"] += 1
        elif kind == "office_vacated":
            seated[str(d["villager"])] -= 1
        elif kind == "office_pay_short":
            group = _group_of(groups, d["holder"])
            value[group, "offices.pay_short"] += 1
            value[group, "offices.pay_shortfall"] += sum(int(q) for q in d["shortfall"].values())
        elif kind == "permission_used":
            group, permission = _group_of(groups, d["holder"]), str(d["permission"])
            value[group, f"permissions.{permission}"] += 1
            if permission in PUNITIVE and d.get("target") is not None:
                had = bool(d["target_had_violation"])
                value[group, "permissions.target_violation" if had else "permissions.abuse"] += 1
        elif kind == "law_violation" and seated[str(d["actor"])] > 0:
            value[_group_of(groups, d["actor"]), "holders.violations"] += 1
        elif kind == "contract_made":
            value[_party_group(groups, d["contract"]["parties"][0]), "contracts.made"] += 1
        elif kind in CONTRACT_EVENTS:
            value[_party_group(groups, d["party"]), f"contracts.{CONTRACT_EVENTS[kind]}"] += 1
        elif kind == "contract_terminated" and d["reason"] != CONTRACT_DIED:
            value[_party_group(groups, d["by"]), "contracts.terminated"] += 1
        elif kind == "project_placed":
            sites.add(str(d["building"]))
            value[VILLAGE, "projects.placed"] += 1
        elif kind == "project_failed":
            value[VILLAGE, "projects.failed"] += 1
        elif kind == "building_completed" and str(d.get("building")) in sites:
            value[VILLAGE, "projects.completed"] += 1
        elif kind == "goal_set":
            value[VILLAGE, "goals.set"] += 1
        elif kind == "resolution_passed":
            value[VILLAGE, "resolutions.passed"] += 1
        elif kind == "take_unowned":
            takes.append(event.tick)
    if attendance:
        value[VILLAGE, "assemblies.attendance.mean"] = sum(attendance) / len(attendance)
    for group, spells in _tenure(events, groups, per_day, last_tick).items():
        value[group, "offices.tenure.mean"] = sum(spells) / len(spells)
    end = last_tick + 1
    split = end if first_office is None else first_office
    for name, start, stop in (("before", 0, split), ("after", split, end)):
        count = sum(1 for tick in takes if start <= tick < stop)
        exposure = _adult_days(adults, per_day, start, stop)
        value[VILLAGE, f"theft_rate.{name}"] = count / exposure if exposure else 0.0
    rows: list[Row] = []
    for group in sorted(set(groups.values()) | {g for g, _ in value} | {VILLAGE}):
        rows.extend(Row(day, f"{M3D}.{group}.{name}", float(value[group, name])) for name in names)
    return rows
