"""What villagers remember and think of each other (ADR-0019)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from pericles.agents.config import AgentConfig, day_and_year, witness_range
from pericles.agents.memories import (
    Embed,
    MemoryItem,
    MemoryStore,
    bundle,
    claim_text,
    contract_memories,
    discovered,
    notable,
    outcome_text,
    report_text,
    store_name,
    witnessed,
)
from pericles.agents.opinions import MAX_TRUST, Opinions
from pericles.core.board import POSTED, on_square
from pericles.core.calendar import Calendar
from pericles.core.context import Context
from pericles.core.events import Event
from pericles.core.geometry import Coord
from pericles.core.life import sleeping
from pericles.core.state import WorldState
from pericles.llm.backend import BackendError
from pericles.llm.types import EmbedRequest, Vector

WITNESSED = "witnessed"
NOTICE = "notice"  # a public notice the engine published (REQ-SOC-015 AC3)
LAW_NOTICE, MEETING_RESULT = "law_notice", "meeting_result"
MEETING_TOPIC, ASSEMBLY_REPORT = "meeting_topic", "assembly_report"
ASSEMBLY_REPORT_TEXT = "Assembly report: "  # how an attendee's memory of a report reads
SPEECH, VOTE = "meeting_speech", "meeting_vote"  # event kinds; SPEECH also names an importance
HEARSAY = "hearsay"
REPORTED = "reported"
# Remembered only by the villager named by the key: the penalised or refused party, the one
# seated or unseated, the holder paid short, the detainee
ONLY_BY = {
    "penalty_applied": "target",
    "trade_refused": "target",
    "office_seated": "villager",
    "office_vacated": "villager",
    "office_pay_short": "holder",
    "detained": "target",
}
ACCUSED = "accused"
TRUST_CHANGED = "trust_changed"  # log-only: why trust moved (witnessed or hearsay), for analysis
BUILDING_COMPLETED = "building_completed"

# Opinion rules: event kind -> (who holds the opinion, whom it is about, whether the other
# holds one back, the note). A party is an event key, or "key/i" for item i of a list;
# a note may use {day} and {year}, the day of the event.
OPINION_RULES: dict[str, tuple[str, str, bool, str]] = {
    "couple_formed": (
        "villagers/0",
        "villagers/1",
        True,
        "partners since day {day} of year {year}",
    ),
    "couple_proposal_expired": ("actor", "target", False, "ignored my proposal"),
    "promise_kept": ("promisee", "promisor", False, "kept a promise"),
    "promise_broken": ("promisee", "promisor", False, "broke a promise"),
}


# What a claim is, whoever tells it: (about, act, victim, law_id).
ClaimKey = tuple[str, str, str | None, str | None]


def _you(vid: str, listener: str, names: Mapping[str, str]) -> str:
    return "you" if vid == listener else names.get(vid, vid)


def _said(
    about: str,
    act: str,
    victim: str | None,
    listener: str,
    names: Mapping[str, str],
    law_id: str | None = None,
) -> str:
    """ "Hugo took something from Cora": a claim as the listener hears it."""
    who = None if victim is None else _you(victim, listener, names)
    return f"{_you(about, listener, names)} {claim_text(act, who, law_id)}"


def _accuses(event: Event) -> bool:
    """Whether `event` is a board post that accuses someone of something."""
    d = event.data
    return (
        event.kind == POSTED
        and bool(d["accusation"])
        and d["about"] is not None
        and d["act"] is not None
    )


def _board_accusation(data: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "actor": data["actor"],
        "listener": None,
        "about": data["about"],
        "act": data["act"],
        "victim": data["victim"],
        "via": "board",
    }


def _party(event: Event, key: str) -> str:
    name, _, index = key.partition("/")
    value = event.data[name]
    return str(value[int(index)] if index else value)


def _opt(value: Any) -> str | None:
    return None if value is None else str(value)


@dataclass(frozen=True)
class Post:
    """A notice on the town-square board; the claim fields are set for an accusation."""

    post_id: str
    tick: int
    actor: str
    text: str
    accusation: bool
    about: str | None
    act: str | None
    victim: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "post_id": self.post_id,
            "tick": self.tick,
            "actor": self.actor,
            "text": self.text,
            "accusation": self.accusation,
            "about": self.about,
            "act": self.act,
            "victim": self.victim,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Post:
        def opt(key: str) -> str | None:
            return None if data.get(key) is None else str(data[key])

        return cls(
            str(data["post_id"]),
            int(data["tick"]),
            str(data["actor"]),
            str(data["text"]),
            bool(data.get("accusation", False)),
            opt("about"),
            opt("act"),
            opt("victim"),
        )


class Social:
    def __init__(self) -> None:
        self.memories = MemoryStore()
        self.opinions = Opinions()
        self.goals: dict[str, tuple[str, ...]] = {}
        self.positions: dict[str, Coord] = {}
        self.partners: dict[str, str] = {}  # last-known links, which death clears in the world
        self.board: list[Post] = []  # every post made, oldest first
        self.square_visits: dict[str, int] = {}  # villager -> last tick spent on the square
        # (reader, post_id) pairs already turned into hearsay (REQ-SOC-012)
        self.read_posts: set[tuple[str, str]] = set()
        # (holder, claim key) pairs whose trust effect has been spent: a claim, however many
        # memories carry it, moves a holder's trust once (REQ-SOC-013)
        self.claims_weighed: set[tuple[str, ClaimKey]] = set()
        self._events: list[tuple[str, dict[str, Any]]] = []  # agent events for the controller
        # By text: memories and recall queries alike; rebuilt on resume, never saved.
        self.vectors: dict[str, Vector] = {}

    def see(self, state: WorldState) -> None:
        """Record where every living villager is and who their partner is."""
        self.positions = {vid: v.pos for vid, v in state.villagers.items()}
        self.partners = {vid: v.partner for vid, v in state.villagers.items() if v.partner}

    def take_events(self) -> list[tuple[str, dict[str, Any]]]:
        """The agent events formed since the last call (`accused` for a post made)."""
        out, self._events = self._events, []
        return out

    def visit_square(
        self,
        state: WorldState,
        ctx: Context,
        config: AgentConfig | None = None,
        embed: Embed | None = None,
        *,
        calendar: Calendar | None = None,
    ) -> None:
        """Note each adult within `square_radius` of a complete board as a visitor this tick.
        With a `config`, a visitor reads the posts they see: each accusation post not read
        before becomes one hearsay memory, the poster as source (REQ-SOC-012); with a `calendar`, it
        also moves the reader's trust in the accused (REQ-SOC-013)."""
        visitors = [
            vid
            for vid, v in sorted(state.villagers.items())
            if v.adult and on_square(ctx, state, v.pos)
        ]
        for vid in visitors:
            self.square_visits[vid] = state.tick
        if config is None:
            return
        names = {vid: v.name for vid, v in state.villagers.items()}
        names.update((vid, d.name) for vid, d in state.dead.items())
        latest = [p for p in reversed(self.board) if p.tick <= state.tick]
        shown = list(reversed(latest[: config.board_visible_posts]))  # oldest first
        added: list[tuple[str, MemoryItem]] = []
        for vid in visitors:
            for post in shown:
                claimed = post.accusation and post.about is not None and post.act is not None
                if not claimed or post.actor == vid or (vid, post.post_id) in self.read_posts:
                    continue
                self.read_posts.add((vid, post.post_id))
                added.append((vid, self._post_hearsay(post, vid, names, config)))
        self.ensure_vectors((item.text for _, item in added), state.tick, embed)
        for vid, item in added:
            self.memories.add(vid, item, config.memory_max)
            if calendar is not None:
                self._trust_hearsay(vid, item, config, names, calendar)

    @staticmethod
    def _post_hearsay(
        post: Post, reader: str, names: Mapping[str, str], config: AgentConfig
    ) -> MemoryItem:
        assert post.about is not None and post.act is not None
        what = _said(post.about, post.act, post.victim, reader, names)
        text = (
            f"{names.get(post.actor, post.actor)} posted on the town-square board that "
            f"{what}: '{post.text}'"
        )
        return MemoryItem(
            post.tick,
            text,
            config.hearsay_importance,
            (post.about,),
            HEARSAY,
            (post.actor,)[: config.hearsay_chain_max],
            (post.act, post.victim),
        )

    def observe(
        self,
        state: WorldState,
        events: Sequence[Event],
        config: AgentConfig,
        embed: Embed | None = None,
        *,
        calendar: Calendar,
    ) -> list[tuple[str, MemoryItem]]:
        """Form this tick's memories and apply the opinion rules; returns the memories added.

        New texts are embedded in one call before anything is stored, so an embedder that
        raises (wait mode) leaves the store untouched; a live failure stores them unembedded.
        """
        names = {vid: d.name for vid, d in state.dead.items()}
        names.update((vid, v.name) for vid, v in state.villagers.items())
        added: list[tuple[str, MemoryItem]] = []
        for event in events:
            found = notable(event, names, calendar=calendar)
            importance = config.memory_importance.get(event.kind)
            if found is None or importance is None:
                continue
            text, about = found
            item = MemoryItem(event.tick, text, importance, about, WITNESSED)
            for vid in self._witnesses(state, event, about, config.perception_radius):
                added.append((vid, item))
        for event in events:
            seen = witnessed(event, names, state)
            importance = config.witness_importance.get(event.kind)
            if seen is None or importance is None:
                continue
            text, actor = seen
            item = MemoryItem(event.tick, text, importance, (actor,), WITNESSED)
            added.extend((vid, item) for vid in self._onlookers(state, actor, config))
        for event in events:
            lost = discovered(event, state, calendar)
            importance = config.memory_importance.get(event.kind)
            if lost is not None and importance is not None and lost[0] in state.villagers:
                # only the owner finds out, and the memory is about no one
                added.append((lost[0], MemoryItem(event.tick, lost[1], importance, (), WITNESSED)))
        for event in events:
            if event.kind == REPORTED and str(event.data["listener"]) in state.villagers:
                heard = self._hearsay(event, names, config)
                if heard is not None:
                    added.append((str(event.data["listener"]), heard))
        added.extend(self._notices(state, events, names, config))
        added.extend(self._meetings(events, names, config))
        added.extend(self._contracts(state, events, names, config, calendar))
        self.ensure_vectors((item.text for _, item in added), state.tick, embed)
        for vid, item in added:
            self.memories.add(vid, item, config.memory_max)
        self._apply_opinion_rules(events, config, calendar)
        for vid, item in added:
            self._trust_hearsay(vid, item, config, names, calendar)
        for event in events:
            self._trust_witnessed(state, event, config, names, calendar)
        self._events.extend((ACCUSED, _board_accusation(e.data)) for e in events if _accuses(e))
        self.board.extend(
            Post(
                str(e.data["post_id"]),
                e.tick,
                str(e.data["actor"]),
                str(e.data["text"]),
                bool(e.data["accusation"]),
                None if e.data["about"] is None else str(e.data["about"]),
                None if e.data["act"] is None else str(e.data["act"]),
                None if e.data["victim"] is None else str(e.data["victim"]),
            )
            for e in events
            if e.kind == POSTED
        )
        for vid in [v for v in self.square_visits if v not in state.villagers]:
            del self.square_visits[vid]
        self.read_posts = {(v, p) for v, p in self.read_posts if v in state.villagers}
        self.claims_weighed = {(v, c) for v, c in self.claims_weighed if v in state.villagers}
        self.memories.prune(state.villagers)
        self.opinions.prune(state.villagers)
        for vid in [v for v in self.goals if v not in state.villagers]:
            del self.goals[vid]
        return added

    @staticmethod
    def _notices(
        state: WorldState, events: Sequence[Event], names: Mapping[str, str], config: AgentConfig
    ) -> list[tuple[str, MemoryItem]]:
        """The public notice of a `certain` law (REQ-SOC-015 AC3): every living adult remembers
        who broke which law and the penalty, as the engine published it, and nothing more."""
        importance = config.memory_importance.get(LAW_NOTICE)
        if importance is None:
            return []
        added: list[tuple[str, MemoryItem]] = []
        for event in events:
            if event.kind != LAW_NOTICE:
                continue
            d = event.data
            actor, law_id, penalty = str(d["actor"]), str(d["law_id"]), d["penalty"]
            law = state.laws.get(law_id)
            quoted = "" if law is None else f" ('{law.text}')"
            cost = (
                ""
                if penalty is None
                else f"; penalty: {penalty['kind']} {bundle(penalty['items'])}"
                f", to {penalty['beneficiary']}"
            )
            text = (
                f"{names.get(actor, actor)} broke the law {law_id}{quoted}, "
                f"by the act '{d['act']}'{cost}."
            )
            item = MemoryItem(event.tick, text, importance, (actor,), NOTICE)
            added.extend((vid, item) for vid, v in sorted(state.villagers.items()) if v.adult)
        return added

    @staticmethod
    def _contracts(
        state: WorldState,
        events: Sequence[Event],
        names: Mapping[str, str],
        config: AgentConfig,
        calendar: Calendar,
    ) -> list[tuple[str, MemoryItem]]:
        """What each living villager party remembers of their contracts (REQ-SOC-019)."""
        added: list[tuple[str, MemoryItem]] = []
        for event in events:
            importance = config.memory_importance.get(event.kind)
            if importance is None:
                continue
            for vid, text, about in contract_memories(event, names, calendar):
                if vid in state.villagers:
                    added.append((vid, MemoryItem(event.tick, text, importance, about, WITNESSED)))
        return added

    @staticmethod
    def _meetings(
        events: Sequence[Event], names: Mapping[str, str], config: AgentConfig
    ) -> list[tuple[str, MemoryItem]]:
        """What each attendee of a held meeting heard: every speech of each item, who said it,
        and the item's result with the votes (naming the item at an assembly); an assembly's
        report; and the goals set and sites placed. The attendees are the ones whose votes
        were counted, and at an assembly those its report names."""
        added: list[tuple[str, MemoryItem]] = []
        reports = [e for e in events if e.kind == ASSEMBLY_REPORT]
        attended = {str(e.data["meeting"]): {str(v) for v in e.data["attendees"]} for e in reports}
        for result in (e for e in events if e.kind == MEETING_RESULT):
            meeting, item_id = str(result.data["meeting"]), result.data.get("item")
            of = [
                e
                for e in events
                if e.data.get("meeting") == meeting and e.data.get("item") == item_id
            ]
            voters = [(str(e.data["voter"]), str(e.data["vote"])) for e in of if e.kind == VOTE]
            attended.setdefault(meeting, set()).update(vid for vid, _ in voters)
            made: list[MemoryItem] = []
            speech_importance = config.memory_importance.get(SPEECH)
            for e in of:
                if e.kind == SPEECH and speech_importance is not None:
                    speaker, text = str(e.data["speaker"]), e.data["text"]
                    said = f"At the meeting {meeting}, {names.get(speaker, speaker)} said: '{text}'"
                    made.append(MemoryItem(e.tick, said, speech_importance, (speaker,), WITNESSED))
            d = result.data
            outcome = "passed" if d["passed"] else "did not pass"
            votes = ", ".join(f"{names.get(v, v)} {vote}" for v, vote in voters)
            counts = (
                f"{d['yes']} yes, {d['no']} no, {d['abstain']} abstained ({d['attendees']} "
                f"present). Votes: {votes}."
            )
            heard = next((e.data for e in of if e.kind == MEETING_TOPIC), None)
            if heard is None:
                text = f"The meeting {meeting} {outcome}: {counts}"
            else:
                who = names.get(str(heard["proposer"]), str(heard["proposer"]))
                text = (
                    f"The assembly {meeting} heard {item_id} ({heard['topic']}, proposed by {who}: "
                    f"'{heard['text']}') and it {outcome}: {counts}"
                )
            importance = config.memory_importance.get(MEETING_RESULT)
            if importance is not None:
                made.append(MemoryItem(result.tick, text, importance, (), WITNESSED))
            added.extend((vid, memory) for vid, _ in voters for memory in made)
        heard_report = config.memory_importance.get(ASSEMBLY_REPORT)
        for e in reports:
            if heard_report is None:
                break
            text = f"{ASSEMBLY_REPORT_TEXT}{report_text(e.data, names)}"
            item = MemoryItem(e.tick, text, heard_report, (), WITNESSED, kind=ASSEMBLY_REPORT)
            added.extend((vid, item) for vid in sorted(str(v) for v in e.data["attendees"]))
        assemblies = {str(e.data["meeting"]) for e in reports}
        for e in events:
            importance = config.memory_importance.get(e.kind)
            found = outcome_text(e, assemblies)
            if found is None or importance is None:
                continue
            meeting, text = found
            item = MemoryItem(e.tick, text, importance, (), WITNESSED)
            added.extend((vid, item) for vid in sorted(attended.get(meeting, ())))
        return added

    @staticmethod
    def _hearsay(event: Event, names: Mapping[str, str], config: AgentConfig) -> MemoryItem | None:
        """What the listener of a `reported` event now holds: the claim, with the speaker added
        in front of the chain the speaker had it by (REQ-SOC-012)."""
        d = event.data
        speaker, listener, about, act = (str(d[k]) for k in ("actor", "listener", "about", "act"))
        victim = None if d["victim"] is None else str(d["victim"])
        chain = (speaker, *(str(c) for c in d["chain"]))[: config.hearsay_chain_max]
        law_id = d.get("law_id")
        what = _said(about, act, victim, listener, names, None if law_id is None else str(law_id))
        text = f"{names.get(speaker, speaker)} told you that {what}: '{d['say']}'"
        item = MemoryItem(event.tick, text, config.hearsay_importance, (about,), HEARSAY)
        return replace(
            item, chain=chain, claim=(act, victim), law_id=None if law_id is None else str(law_id)
        )

    def _apply_opinion_rules(
        self, events: Sequence[Event], config: AgentConfig, calendar: Calendar
    ) -> None:
        for event in events:
            delta = config.opinion_rules.get(event.kind)
            rule = OPINION_RULES.get(event.kind)
            if delta is None or rule is None:
                continue
            holder_key, other_key, mutual, note = rule
            day, year = day_and_year(calendar, event.tick)
            note = note.format(day=day, year=year)
            holder, other = _party(event, holder_key), _party(event, other_key)
            self.opinions.adjust(holder, other, delta, note, config)
            if mutual:
                self.opinions.adjust(other, holder, delta, note, config)

    def _trust_witnessed(
        self,
        state: WorldState,
        event: Event,
        config: AgentConfig,
        names: Mapping[str, str],
        calendar: Calendar,
    ) -> None:
        """Move each witness's trust by the weight of the act they saw (REQ-SOC-013 AC1). A theft
        weighs `victim_factor` times as much to its victim. The one acted on, if any, learns
        nothing here; a lost store names no one."""
        rep = config.reputation
        d = event.data
        if event.kind == "take_unowned":
            actor, owners, store = str(d["actor"]), {str(o) for o in d["owners"]}, str(d["store"])
        elif event.kind == "intervened" and d["store"] is not None:
            building = state.buildings.get(str(d["store"]))
            if building is None:
                return
            actor, owners, store = str(d["actor"]), set(building.ownership.owners), str(d["store"])
        elif event.kind == "gift":
            actor, owners, store = str(d["giver"]), set(), ""
        else:
            return
        weight = rep.witnessed.get(event.kind, 0.0)
        building = state.buildings.get(store)
        where = "" if building is None else store_name(building, names)
        who = names.get(actor, actor)
        day, _ = day_and_year(calendar, event.tick)
        notes = {
            "take_unowned": f"saw {who} take from {where}, day {day}",
            "intervened": f"saw {who} stop a take from {where}, day {day}",
            "gift": f"saw {who} give a gift, day {day}",
        }
        for vid in self._onlookers(state, actor, config):
            if event.kind == "intervened" and vid not in owners:
                continue
            victim = event.kind == "take_unowned" and vid in owners
            delta = weight * (rep.victim_factor if victim else 1.0)
            moved = self.opinions.adjust(vid, actor, delta, notes[event.kind], config)
            self._log_trust(vid, actor, WITNESSED, event.kind, moved)

    def _trust_hearsay(
        self,
        listener: str,
        item: MemoryItem,
        config: AgentConfig,
        names: Mapping[str, str],
        calendar: Calendar,
    ) -> None:
        """Move the listener's trust in the one accused by what they were told: the claim's
        weight times credence in the teller, `(trust + 1) / 2`. Nothing moves when the teller is
        fully distrusted, the claim weighs nothing, the listener is the accused, or the listener
        was already in the chain (it is their own word coming back). A claim the listener has
        already weighed, from any memory, moves nothing more."""
        if item.source != HEARSAY or item.claim is None or not item.chain or not item.about:
            return
        act, victim = item.claim
        about, source = item.about[0], item.chain[0]
        if about == listener or source == listener or listener in item.chain:
            return
        key = (listener, (about, act, victim, item.law_id))
        if key in self.claims_weighed:
            return
        known = self.opinions.get(listener, source)
        trust = known.trust if known else 0.0
        credence = (trust + MAX_TRUST) / (MAX_TRUST + MAX_TRUST)
        delta = config.reputation.hearsay.get(act, 0.0) * credence
        if delta == 0:
            return
        self.claims_weighed.add(key)
        day, _ = day_and_year(calendar, item.tick)
        what = _said(about, act, victim, listener, names, item.law_id)
        note = f"heard from {names.get(source, source)} that {what}, day {day}"
        moved = self.opinions.adjust(listener, about, delta, note, config)
        self._log_trust(listener, about, HEARSAY, act, moved)

    def _log_trust(self, holder: str, other: str, source: str, act: str, moved: float) -> None:
        """Note a trust change for the event log (analysis only: never perceived or remembered)."""
        if moved != 0:
            data = {"holder": holder, "other": other, "source": source, "act": act, "delta": moved}
            self._events.append((TRUST_CHANGED, data))

    def ensure_vectors(self, texts: Iterable[str], tick: int, embed: Embed | None) -> None:
        """Embed the texts we hold no vector for, in one call.

        A `BackendError` (the live failure mode) leaves those vectors absent, so their
        relevance is 0; anything else, such as `BackendUnavailable` in wait mode, propagates.
        """
        if embed is None:
            return
        missing = sorted({t for t in texts if t not in self.vectors})
        if not missing:
            return
        requests = [EmbedRequest("", tick, text) for text in missing]
        try:
            vectors = embed(requests)
        except BackendError:
            return
        self.vectors.update(zip(missing, vectors, strict=True))

    def _witnesses(
        self, state: WorldState, event: Event, about: tuple[str, ...], radius: int
    ) -> list[str]:
        if event.kind in ("need_critical", "tool_broken"):
            return [vid for vid in about if vid in state.villagers]
        if event.kind == "tax_collected":  # the payer, and the holder who received
            return [
                vid for vid in (*about, *self._tax_holder(state, event)) if vid in state.villagers
            ]
        if event.kind in ONLY_BY:  # only the villager concerned remembers
            target = str(event.data[ONLY_BY[event.kind]])
            return [target] if target in state.villagers else []
        centres = [self._where(state, vid) for vid in about]
        if event.kind == BUILDING_COMPLETED:
            building = state.buildings.get(str(event.data["building"]))
            centres = [building.origin] if building is not None else []
        points = [c for c in centres if c is not None]
        return [
            vid
            for vid in sorted(state.villagers)
            if vid in about
            or any(self._kin(state, vid, other) for other in about)
            or any(state.villagers[vid].pos.manhattan(p) <= radius for p in points)
        ]

    @staticmethod
    def _tax_holder(state: WorldState, event: Event) -> tuple[str, ...]:
        """The office holder a tax went to: `to` is their id, or their home store's (whose owner
        is then the holder)."""
        to = event.data["to"]
        if event.data["beneficiary"] != "office" or to is None:
            return ()
        if str(to) in state.villagers:
            return (str(to),)
        store = state.buildings.get(str(to))
        return () if store is None else tuple(store.ownership.owners)

    def _onlookers(self, state: WorldState, actor: str, config: AgentConfig) -> list[str]:
        """Awake adults other than `actor` within their witness range of them, by id."""
        where = self._where(state, actor)
        if where is None:
            return []
        return [
            vid
            for vid, v in sorted(state.villagers.items())
            if vid != actor
            and v.adult
            and not sleeping(v)
            and v.pos.manhattan(where) <= witness_range(config, v)
        ]

    def _where(self, state: WorldState, vid: str) -> Coord | None:
        villager = state.villagers.get(vid)
        return villager.pos if villager is not None else self.positions.get(vid)

    def _kin(self, state: WorldState, vid: str, other: str) -> bool:
        """True if `vid` is `other`'s partner, parent or child (the dead are looked up too)."""
        if self.partners.get(vid) == other or self.partners.get(other) == vid:
            return True
        return vid in self._parents(state, other) or other in self._parents(state, vid)

    @staticmethod
    def _parents(state: WorldState, vid: str) -> tuple[str, ...]:
        if vid in state.villagers:
            return state.villagers[vid].parents
        dead = state.dead.get(vid)
        return dead.parents if dead is not None else ()

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "memories": self.memories.to_dict(),
            "opinions": self.opinions.to_dict(),
            "goals": {vid: list(g) for vid, g in sorted(self.goals.items())},
            "positions": {vid: list(p) for vid, p in sorted(self.positions.items())},
            "partners": dict(sorted(self.partners.items())),
            "board": [p.to_dict() for p in self.board],
            "square_visits": dict(sorted(self.square_visits.items())),
        }
        if self.read_posts:
            out["read_posts"] = [list(pair) for pair in sorted(self.read_posts)]
        if self.claims_weighed:
            rows = [[holder, *claim] for holder, claim in self.claims_weighed]
            # a claim's victim or law id may be None: sort those before any string
            out["claims_weighed"] = sorted(
                rows, key=lambda row: [(x is not None, x or "") for x in row]
            )
        return out

    def replace_with(self, other: Social) -> None:
        """Take on `other`'s state in place, so everyone holding this object sees it."""
        self.memories, self.opinions, self.goals = other.memories, other.opinions, other.goals
        self.positions, self.partners, self.vectors = other.positions, other.partners, other.vectors
        self.board, self.square_visits = other.board, other.square_visits
        self.read_posts, self.claims_weighed = other.read_posts, other.claims_weighed

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Social:
        social = cls()
        social.memories = MemoryStore.from_dict(data.get("memories", {}))
        social.opinions = Opinions.from_dict(data.get("opinions", {}))
        social.goals = {str(v): tuple(str(x) for x in g) for v, g in data.get("goals", {}).items()}
        social.positions = {
            str(v): Coord(int(p[0]), int(p[1])) for v, p in data.get("positions", {}).items()
        }
        social.partners = {str(v): str(p) for v, p in data.get("partners", {}).items()}
        social.board = [Post.from_dict(p) for p in data.get("board", [])]
        social.square_visits = {str(v): int(t) for v, t in data.get("square_visits", {}).items()}
        social.read_posts = {(str(v), str(p)) for v, p in data.get("read_posts", [])}
        social.claims_weighed = {
            (str(h), (str(a), str(act), _opt(v), _opt(law)))
            for h, a, act, v, law in data.get("claims_weighed", [])
        }
        return social
