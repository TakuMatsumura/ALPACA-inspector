"""Validate blank study kits and arithmetic. These are not participant observations."""

import json
import runpy
import subprocess
import sys
from collections import Counter
from html import unescape
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "examples/usability.py"


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPT.parent))
    return runpy.run_path(str(SCRIPT))


@pytest.fixture(scope="module")
def kit(tmp_path_factory):
    output = tmp_path_factory.mktemp("usability") / "new"
    subprocess.run([sys.executable, SCRIPT, "prepare", output], check=True)
    return output


def test_blank_kit_is_incomplete_and_never_overwritten(kit):
    private = kit / "private"
    assert (private / "answers.md").is_file()
    record = private / "observations.json"
    before = record.read_bytes()
    call = subprocess.run(
        [sys.executable, SCRIPT, "summary", kit], capture_output=True, check=False
    )
    assert call.returncode == 2
    summary = json.loads(call.stdout)
    assert set(summary) == {"A28", "A29"}
    for group in summary.values():
        assert group["status"] == "incomplete"
        assert group["report"]["measured"] == 0
        assert group["materials"]["median_seconds"] is None
    for path in (kit, SCRIPT.parent / "forbidden"):
        assert (
            subprocess.run([sys.executable, SCRIPT, "prepare", path], check=False).returncode == 2
        )
    assert record.read_bytes() == before


def test_materials_and_answer_key_separation(kit):
    slots = json.loads((kit / "private/observations.json").read_bytes())["slots"]
    assert len(slots) == 10
    prompts = {}
    assignments = set()
    for slot, entry in slots.items():
        assert entry["observed"] is entry["first_time"] is None
        tasks = entry["tasks"]
        assert {t["case"] for t in tasks[:2]} == {"A", "B"}
        assert {t["method"] for t in tasks[:2]} == {"materials", "report"}
        assignments.add((slot[0], tasks[0]["case"], tasks[0]["method"]))
        for index, task in enumerate(tasks, 1):
            assert task["seconds"] is task["help"] is task["account"] is None
            assert all(v is None for v in task["answers"].values())
            folder = kit / "participants" / slot / str(index)
            names = {p.name for p in folder.iterdir()}
            key = slot[0] + task["case"]
            raw = (folder / "task.txt").read_text(encoding="utf-8")
            assert prompts.setdefault(key, raw) == raw
            if task["method"] == "materials":
                assert names == {"task.txt"}
            elif task["method"] == "extra":
                assert all(name in raw for name in names - {"task.txt"})
                assert names == (
                    {"task.txt", "guide.html", "guide.md"}
                    if slot[0] == "B"
                    else {"task.txt", "language.html", "packages.html"}
                )
            else:
                assert names == {"task.txt", "report.html"}
                html = (folder / "report.html").read_text(encoding="utf-8")
                assert "採点表" not in html
                data = json.loads(unescape(html.rsplit("<pre>", 1)[1].split("</pre>", 1)[0]))
                previous = {
                    record["target"][:12]
                    for item in data["items"]
                    for record in item["excluded"]
                    if record["reason"] == "WRONG_TARGET"
                }
                (first,) = previous
                second = data["target"][:12]
                assert first != second
                assert f"第1版　{first}\n第2版　{second}\n今回の検査対象は第2版です。" in raw
                if slot.startswith("D"):
                    assert "提出された記録の扱い" in raw
                    assert "再試験の要否" in raw and "承認状況と確認先" in raw
                    submitted = Counter(
                        f"{item['id']}　{record['run_id']}　{record['target'][:12]}　成功"
                        for item in data["items"]
                        for record in item["accepted"] + item["excluded"]
                    )
                    assert (
                        Counter(line for line in raw.splitlines() if line.startswith("T"))
                        == submitted
                    )
                    assert data["coverage"] == {"satisfied": 9, "required": 12}
                    assert data["submitted_successes"] == 12
                    gaps = sorted(i["id"] for i in data["items"] if i["state"] != "satisfied")
                    assert gaps == (["T10", "T11", "T12"] if key == "DA" else ["T04", "T06", "T07"])
                else:
                    assert "決裁状況と確認先" in raw
                    review = next(i for i in data["items"] if i["id"] == "C05")
                    assert (
                        f"記録ID {review['excluded'][0]['record']} 確認済み　対象一式 {first}"
                        in raw
                    )
                    assert data["coverage"] == {"satisfied": 3, "required": 5}
                    amount = next(i for i in data["items"] if i["id"] == "C04")
                    assert amount["difference"] == ("2000000" if key == "BA" else "3000000")
    assert len(assignments) == 8
    assert prompts["DA"] != prompts["DB"] and prompts["BA"] != prompts["BB"]


def test_boundaries_in_memory_only(study):
    score = study["score"]
    fields = {"help": 0, "account": "unit-test", "answers": {"a": True, "b": True}}
    assert score(dict(fields, seconds=180))["within_180"]
    assert not score(dict(fields, seconds=180.01))["within_180"]
    assert not score(dict(fields, seconds=90, answers={"a": True, "b": False}))["correct"]
    assert score(dict(fields, seconds=None)) is None
    threshold = study["threshold"]
    assert threshold(4, 4) == "incomplete"
    assert threshold(5, 3) == "below_threshold"
    assert threshold(5, 4) == "threshold_met"


@pytest.mark.parametrize(
    "field,value",
    [
        ("help", True),
        ("help", -1),
        ("seconds", False),
        ("seconds", 0),
        ("seconds", float("inf")),
        ("account", "   "),
        ("case", "B"),
        ("method", "report"),
        ("answers", {"old": True}),
    ],
)
def test_malformed_fields_and_changed_assignments(study, field, value):
    raw = study["template"]()
    raw["slots"]["D01"]["tasks"][0][field] = value
    with pytest.raises(ValueError):
        study["summarize"](raw)


def test_first_time_observation_and_both_conditions_required(study):
    raw = study["template"]()
    entry = raw["slots"]["D01"]
    for task in entry["tasks"][:2]:
        task.update(
            seconds=120, help=2, account="unit-test", answers=dict.fromkeys(task["answers"], True)
        )
    for first, observed in [(False, True), (True, False), (None, None)]:
        entry.update(first_time=first, observed=observed)
        assert study["summarize"](raw)["A28"]["report"]["measured"] == 0
    entry.update(first_time=True, observed=True)
    result = study["summarize"](raw)["A28"]
    assert result["status"] == "incomplete"
    assert result["report"]["help_requests"] == 2
    entry["tasks"][0]["answers"]["old"] = None
    assert study["summarize"](raw)["A28"]["report"]["measured"] == 0
    del raw["slots"]["B01"]
    with pytest.raises(ValueError):
        study["summarize"](raw)
