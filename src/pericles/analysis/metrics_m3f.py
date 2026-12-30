"""M3f metrics per run: tax and quota laws, what tax collected, work on the village project and
who sat at each meeting (REQ-SOC-008, REQ-EXP-006)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from pericles.analysis.metrics import Row
from pericles.core.events import Event

M3F = "m3f"
TAX, QUOTA = "tax", "quota"
FIXED = (
    "tax_laws_proposed",
    "tax_laws_enacted",
    "tax_laws_repealed",
    "tax_laws_collecting",
    "tax_shortfall",
    "quota_laws_enacted",
    "quota_violations",
    "project_complete",
)


def _hook(law: Any) -> str:
    """The hook of a law's rule (or of a proposed law's), '' when it has none."""
    rule = law.get("rule") if isinstance(law, Mapping) else None
    hook = rule.get("hook") if isinstance(rule, Mapping) else None
    return hook if isinstance(hook, str) else ""


def _proposed_hook(data: Mapping[str, Any]) -> str:
    payload = data.get("payload")
    if (
        data.get("topic") != "law"
        or not isinstance(payload, Mapping)
        or payload.get("op") != "enact"
    ):
        return ""
    return _hook(payload.get("law"))


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _attended(event: Event) -> int | None:
    """Adults who sat, as an event of a meeting tells it (None: it says nothing of attendance)."""
    came = event.data.get("attendees")
    if event.kind == "meeting_result":
        return _count(came)
    if event.kind in ("assembly_report", "meeting_failed") and isinstance(came, list):
        return len(came)
    return None


def m3f_metrics(events: Sequence[Event], *, per_day: int, sites: Collection[str]) -> list[Row]:
    """The M3f metrics for the whole run so far, as rows of the run's last day named
    `m3f.<metric>`; the fixed ones are always present (zero when nothing happened):
    - `tax_laws_proposed`, `tax_laws_enacted`, `tax_laws_repealed`, `quota_laws_enacted`: by the
      hook of the law's rule; a repeal counts for the law's hook when it was enacted;
    - `tax_collected.<law_id>.<item>`: goods received in tax (qty), a row for every pair that
      was taxed, even of nothing; `tax_laws_collecting`: enacted tax laws that collected at
      least one item; `tax_shortfall`: the tax that was due but found no place;
    - `quota_violations`: `law_violation` of a quota law;
    - `project_contributions.<villager>`: items delivered to the village project's sites, which
      are `sites` (building ids the caller knows, e.g. the scenario's starting site) and every
      site a meeting placed (`project_placed`); `project_complete`: 1 once one was completed;
    - `assembly_attendance.<meeting>`: adults who sat, per meeting that tells it (a result,
      an assembly report or a no-quorum failure), 0 for a meeting nobody held."""
    day = max((e.tick for e in events), default=0) // per_day
    value: defaultdict[str, float] = defaultdict(float)
    for name in FIXED:
        value[name] = 0.0
    hooks: dict[str, str] = {}  # law id -> the hook of its rule
    project = set(sites)
    collected: set[str] = set()
    for event in events:
        d, kind = event.data, event.kind
        if kind == "topic_proposed":
            value["tax_laws_proposed"] += _proposed_hook(d) == TAX
        elif kind == "law_enacted":
            law = d.get("law")
            ident = str(law.get("id")) if isinstance(law, Mapping) else ""
            hooks[ident] = _hook(law)
            value["tax_laws_enacted"] += hooks[ident] == TAX
            value["quota_laws_enacted"] += hooks[ident] == QUOTA
        elif kind == "law_repealed":
            value["tax_laws_repealed"] += hooks.get(str(d.get("law_id"))) == TAX
        elif kind == "tax_collected":
            qty = _count(d.get("qty"))
            value[f"tax_collected.{d.get('law_id')}.{d.get('item')}"] += qty
            value["tax_shortfall"] += _count(d.get("shortfall"))
            if qty > 0:
                collected.add(str(d.get("law_id")))
        elif kind == "law_violation":
            value["quota_violations"] += hooks.get(str(d.get("law_id"))) == QUOTA
        elif kind == "project_placed":
            project.add(str(d.get("building")))
        elif kind == "delivered" and str(d.get("building")) in project:
            value[f"project_contributions.{d.get('actor')}"] += _count(d.get("qty"))
        elif kind == "building_completed" and str(d.get("building")) in project:
            value["project_complete"] = 1.0
        attended = _attended(event)
        if attended is not None:
            key = f"assembly_attendance.{d.get('meeting')}"
            value[key] = max(value.get(key, 0.0), float(attended))
    value["tax_laws_collecting"] = sum(1 for i in collected if hooks.get(i) == TAX)
    return [Row(day, f"{M3F}.{name}", float(v)) for name, v in sorted(value.items())]
