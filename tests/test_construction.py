"""A19 and A20 against the M0 hand-count, using only the public demonstration."""

import json
import subprocess
import sys
from html import unescape
from pathlib import Path

import pytest

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
EXPECTED = json.loads((EXAMPLES / "expected.json").read_text(encoding="utf-8"))["construction"]


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    output = tmp_path_factory.mktemp("repairs") / "K-014"
    subprocess.run([sys.executable, EXAMPLES / "construction.py", output], check=True)
    return output


def report(folder):
    return json.loads((folder / "report.json").read_text(encoding="utf-8"))


def by_id(result):
    return {item["id"]: item for item in result["items"]}


def test_a19_first_inspection(demo):
    first = report(demo / "initial")
    assert first["coverage"] == {"satisfied": 3, "required": 5}
    items = by_id(first)
    for state, ids in EXPECTED["initial"].items():
        assert sorted(k for k, item in items.items() if item["state"] == state) == ids
    assert items["C04"]["difference"] == str(EXPECTED["difference_jpy"])
    assert items["C04"]["next"]["action"] == "review_amount"
    assert items["C04"]["next"]["role"] == "起案者"
    assert items["C04"]["unit"] == "JPY"
    sources = {s["field"]: s for s in items["C04"]["sources"]}
    left, right = sources["left"], sources["right"]
    assert (left["path"], left["table"], left["row"], left["column"]) == ("request.docx", 1, 9, 2)
    assert (right["path"], right["sheet"], right["cell"]) == ("quote.xlsx", "集計", "F18")
    assert items["C05"]["next"]["role"] == "技術担当"
    assert items["C05"]["next"]["action"] == "request_review"
    assert items["C05"]["reasons"] == ["WRONG_TARGET"]
    assert items["C05"]["excluded"][0]["record"] == "tech-01"
    html = (demo / "initial/report.html").read_text(encoding="utf-8")
    assert "依頼元　技術担当" in html and "依頼先（確認者の役割）　技術審査員" in html
    for text in ("差額 2,000,000 円", "対象版違い", "対象版のレビューを依頼する"):
        assert text in html


def test_a20_correct_only_the_application_amount(demo):
    first, corrected = report(demo / "initial"), report(demo / "corrected")
    assert first["plan_hash"] == corrected["plan_hash"]
    assert first["target"] != corrected["target"]
    before, after = (demo / "versions" / p / "target" for p in ("initial", "corrected"))
    assert (before / "quote.xlsx").read_bytes() == (after / "quote.xlsx").read_bytes()
    assert (before / "request.docx").read_bytes() != (after / "request.docx").read_bytes()
    assert corrected["changes"]["resolved"] == ["C04"]
    assert corrected["changes"]["ongoing"] == ["C05"]
    review = by_id(corrected)["C05"]
    assert review["state"] == "missing_evidence"
    assert review["excluded"] == by_id(first)["C05"]["excluded"]
    assert review["next"]["target"] == corrected["target"]


def test_a20_review_is_bound_to_current_files(demo):
    corrected, final = report(demo / "corrected"), report(demo / "final")
    assert corrected["target"] == final["target"]
    assert final["changes"]["resolved"] == ["C05"]
    assert not final["changes"]["ongoing"]
    review = by_id(final)["C05"]
    assert review["excluded"] == by_id(corrected)["C05"]["excluded"]
    (accepted,) = review["accepted"]
    assert accepted["record"] == "tech-02"
    assert accepted["reviewer_role"] == "技術審査員"
    assert accepted["target"] == final["target"]
    assert accepted["files"] == {f["path"]: f["sha256"] for f in final["manifest"]["files"]}


@pytest.mark.parametrize(
    "phase, satisfied",
    [
        ("initial", 3),
        ("corrected", EXPECTED["satisfied_after_amount_fix"]),
        ("final", EXPECTED["satisfied_after_review"]),
    ],
)
def test_decision_stays_pending(demo, phase, satisfied):
    result = report(demo / phase)
    assert sorted(by_id(result)) == EXPECTED["required"]
    assert result["coverage"] == {"satisfied": satisfied, "required": 5}
    assert result["approval"]["kind"] == "decision"
    assert result["approval"]["state"] == EXPECTED["approval"]
    assert result["approval"]["source"] == "demo-workflow"
    assert result["provenance"] == "unverified"
    html = (demo / phase / "report.html").read_text(encoding="utf-8")
    embedded = html.rsplit("<pre>", 1)[1].split("</pre>", 1)[0]
    assert json.loads(unescape(embedded)) == result
    for text in (f"{satisfied}/5", "決裁待ち", "出所未検証"):
        assert text in html


def test_review_without_decision_record(demo):
    folder = demo / "versions/corrected"
    output = demo / "no-approval"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "vicugna_inspector",
            "check",
            folder / "plan.lock.json",
            "--review",
            folder / "review.json",
            "--out",
            output,
        ],
        check=True,
    )
    result = report(output)
    assert result["coverage"] == report(demo / "final")["coverage"]
    assert result["approval"]["state"] == "unknown"
    assert "決裁待ち" not in (output / "report.html").read_text(encoding="utf-8")
