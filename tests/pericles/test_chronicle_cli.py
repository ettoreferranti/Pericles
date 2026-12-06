"""The `pericles chronicle` command (REQ-EXP-009)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from chronicle_fixtures import make_run, villager_snapshot

from pericles.analysis.chronicle import write_chronicle
from pericles.experiment.cli import EXIT_ERROR, main

CONFIG = {"run": {"days": 1}}


def a_run(tmp_path: Path) -> Path:
    people = [
        {"id": "ada", "name": "Ada Quill", "pos": [0, 0]},
        {"id": "bo", "name": "Bo Marsh", "pos": [1, 1]},
    ]
    events: list[tuple[int, str, dict[str, Any]]] = [
        (1, "moved", {"actor": "ada", "to": [1, 0]}),
        (2, "building_completed", {"building": "b1", "kind": "mill", "destroyed": {}}),
    ]
    return make_run(tmp_path, events, {0: villager_snapshot(0, people)}, config=CONFIG)


@pytest.mark.req("REQ-EXP-009")
def test_cli_writes_the_chronicle(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """AC1: the command writes chronicle.html in the run, prints its path, names the villagers."""
    run = a_run(tmp_path)
    assert main(["chronicle", str(run)]) == 0
    target = run / "chronicle.html"
    assert capsys.readouterr().out.strip() == str(target)
    page = target.read_text(encoding="utf-8")
    assert "Ada Quill" in page and "Bo Marsh" in page


@pytest.mark.req("REQ-EXP-009")
def test_cli_out_option_and_bad_directory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC1, AC5: --out is respected; a directory that is no run exits 2 naming it."""
    run = a_run(tmp_path)
    out = tmp_path / "elsewhere.html"
    assert main(["chronicle", str(run), "--out", str(out)]) == 0
    assert out.exists() and not (run / "chronicle.html").exists()
    empty = tmp_path / "empty"
    empty.mkdir()
    capsys.readouterr()
    assert main(["chronicle", str(empty)]) == EXIT_ERROR
    err = capsys.readouterr().err
    assert err.startswith("pericles: ") and str(empty) in err


@pytest.mark.req("REQ-EXP-009")
def test_chronicle_is_deterministic(tmp_path: Path) -> None:
    """AC1: the same run gives identical bytes."""
    run = a_run(tmp_path)
    first = write_chronicle(run, tmp_path / "one.html")
    second = write_chronicle(run, tmp_path / "two.html")
    assert first.read_bytes() == second.read_bytes()


@pytest.mark.req("REQ-EXP-009")
def test_chronicle_of_a_minimal_old_run(tmp_path: Path) -> None:
    """AC5: a run with few event kinds and a snapshot without agents still renders."""
    events: list[tuple[int, str, dict[str, Any]]] = [
        (1, "moved", {"actor": "ada", "to": [1, 0]}),
        (2, "plan_made", {"actor": "ada"}),
        (3, "building_completed", {"building": "b1", "kind": "windmill", "destroyed": {}}),
    ]
    snap = villager_snapshot(0, [{"id": "ada", "name": "Ada", "pos": [0, 0]}])
    del snap["agents"]
    page = write_chronicle(make_run(tmp_path, events, {0: snap}), tmp_path / "o.html")
    assert "windmill" in page.read_text(encoding="utf-8")


@pytest.mark.req("REQ-EXP-009")
def test_chronicle_file_is_utf8(tmp_path: Path) -> None:
    """AC1: the page is written as UTF-8 whatever the platform's default encoding."""
    people = [{"id": "zoe", "name": "Zoë Ørsted", "pos": [0, 0]}]
    run = make_run(tmp_path, [], {0: villager_snapshot(0, people)}, config=CONFIG)
    page = write_chronicle(run).read_bytes()
    assert "Zoë Ørsted".encode() in page
    page.decode("utf-8")  # the whole file, not only the name


@pytest.mark.req("REQ-EXP-009")
def test_cli_write_error_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """AC5: a file system error writing the page is reported as 'pericles: ...' with exit 2."""
    run = a_run(tmp_path)
    out = tmp_path / "missing" / "page.html"
    assert main(["chronicle", str(run), "--out", str(out)]) == EXIT_ERROR
    err = capsys.readouterr().err
    assert err.startswith("pericles: ") and str(out) in err


@pytest.mark.req("REQ-EXP-009")
def test_m3a_run_still_renders(tmp_path: Path) -> None:
    """AC5: a run with only M3a event kinds (a report with no act or chain, an accusation with
    no `via`) renders, with no crime lines and no analyst verdicts."""
    people = [
        {"id": "ada", "name": "Ada", "pos": [0, 0]},
        {"id": "bo", "name": "Bo", "pos": [1, 1]},
    ]
    events: list[tuple[int, str, dict[str, Any]]] = [
        (1, "moved", {"actor": "ada", "to": [1, 0]}),
        (2, "reported", {"actor": "ada", "listener": "bo", "about": "cora", "say": "Hm.",
                         "accusation": False}),
        (3, "accused", {"actor": "bo", "listener": "ada", "about": "cora", "say": "No."}),
        (4, "building_completed", {"building": "b1", "kind": "mill", "destroyed": {}}),
    ]  # fmt: skip
    page = write_chronicle(make_run(tmp_path, events, {0: villager_snapshot(0, people)}))
    html = page.read_text(encoding="utf-8")
    assert "Ada told Bo about cora." in html and "Bo accused cora to Ada." in html
    assert "k-crime" not in html.replace(".k-crime", "")  # no crime line (the CSS rule aside)
    assert "analyst:" not in html.split('<section id="villagers">')[0]  # no verdict in the story


@pytest.mark.req("REQ-EXP-009")
def test_chronicle_names_starting_buildings_from_the_first_snapshot(tmp_path: Path) -> None:
    """AC2: a starting building the log never places is told by the kind and owners of the
    earliest snapshot, not as 'the house'."""
    snap = villager_snapshot(0, [{"id": "ada", "name": "Ada", "pos": [0, 0]}])
    snap["world"]["buildings"] = [
        {"id": "b0", "kind": "board", "ownership": {"kind": "communal", "owners": []}}
    ]
    events: list[tuple[int, str, dict[str, Any]]] = [
        (5, "watch_started", {"actor": "ada", "mode": "guard", "target": "b0"}),
        (11, "watch_ended", {"actor": "ada", "mode": "guard", "target": "b0", "reason": "done"}),
    ]
    page = write_chronicle(make_run(tmp_path, events, {0: snap}), tmp_path / "o.html")
    text = page.read_text(encoding="utf-8")
    assert "guarded the board" in text and "guarded the house" not in text
