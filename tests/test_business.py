"""Cross-format comparisons and revision handling, A14–A16 and A18."""

import csv
import hashlib
import json
from zipfile import ZipFile

import pytest

from vicugna_inspector import business, cli, reports, sources


def run_check(folder, check, name="result", previous=None, expected=0):
    plan = folder / (name + ".json")
    plan.write_text(
        json.dumps(
            {
                "schema": "vicugna-inspector.plan/v1",
                "id": "comparison",
                "root": "docs",
                "scope_complete": True,
                "checks": [check],
            }
        ),
        encoding="utf-8",
    )
    lock = folder / (name + ".lock.json")
    assert cli.main(["lock", str(plan), "--out", str(lock)]) == 0
    args = ["check", str(lock), "--out", str(folder / name)]
    if previous:
        args.extend(["--previous", str(folder / previous / "report.json")])
    assert cli.main(args) == expected
    return json.loads((folder / name / "report.json").read_text(encoding="utf-8"))


def csv_review(tmp_path, **overrides):
    docs = tmp_path / "docs"
    docs.mkdir(exist_ok=True)
    values = {
        "project": "K-014",
        "period": "2027-04-01/2027-04-30",
        "unit": "JPY",
        "tax": "税別",
        "scope": "屋上",
        "amount": "30,000,000",
    }
    for side in ("left", "right"):
        with (docs / f"{side}.csv").open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(values))
            writer.writeheader()
            writer.writerow(
                values if side == "left" else {**values, "amount": "32000000", **overrides}
            )

    def pair(column):
        return {s: {"path": f"{s}.csv", "row": 2, "column": column} for s in ("left", "right")}

    return {
        "id": "C04",
        "rule": "business.amount",
        **pair("amount"),
        "context": {k: pair(k) for k in business.CONTEXT},
    }


@pytest.mark.parametrize("tax", ["", "不明", "unknown", "?", "未定"])
def test_a16_no_tax_no_amount_verdict(tmp_path, tax):
    result = run_check(tmp_path, csv_review(tmp_path, tax=tax), expected=2)
    assert result["coverage"] == {"required": 1, "satisfied": 0}
    item = result["items"][0]
    assert item["state"] == "indeterminate"
    assert item["reasons"] == ["TAX_UNKNOWN"]
    assert item["next"]["action"] == "confirm_tax"
    assert "difference" not in item
    assert "税区分を確認" in (tmp_path / "result/report.html").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("tax", "税込"),
        ("period", "2028-04"),
        ("scope", "壁"),
        ("project", "K-040"),
        ("unit", "万円"),
    ],
)
def test_context_must_match_even_when_numbers_match(tmp_path, key, value):
    result = run_check(
        tmp_path, csv_review(tmp_path, amount="30000000", **{key: value}), expected=2
    )
    assert result["items"][0]["reasons"] == ["CONTEXT_MISMATCH"]
    assert "difference" not in result["items"][0]


@pytest.mark.parametrize(
    ("amount", "code", "difference"),
    [
        ("30000000.0000", 0, "0"),
        ("30000000.0001", 1, "0.0001"),
        ("32,000,000", 1, "2000000"),
        ("1e6", 2, None),
        ("3,00,00", 2, None),
        ("=30000000", 2, None),
    ],
)
def test_a14_decimal_csv_cells_and_privacy(tmp_path, amount, code, difference):
    report = run_check(tmp_path, csv_review(tmp_path, amount=amount), expected=code)
    item = report["items"][0]
    assert item.get("difference") == difference
    assert item["sources"][0]["row"] == 2 and item["sources"][0]["column"] == "amount"
    assert "K-014" not in json.dumps(report)
    assert "left.csv" not in reports.render(reports.redact(report))


def test_a14_formula_at_matched_position_holds_comparison(tmp_path):
    source = {"path": "quote.xlsx", "sheet": "集計", "cell": "F18"}
    check = {"id": "X", "rule": "business.filled", "source": source}
    manifest = {
        "target": "v",
        "files": [{"path": "quote.xlsx", "sha256": "hash", "status": "partial"}],
    }
    docs = {
        "quote.xlsx": [
            {"sheet": "集計", "cell": "F18", "value": "", "reason": "FORMULA", "has_cache": True}
        ]
    }
    item = business.evaluate(check, manifest, docs, True)
    assert item["state"] == "indeterminate"
    assert item["reasons"] == ["FORMULA"] and not item["accepted"]


def test_a15_held_pages_are_not_evidence():
    manifest = {"target": "v", "files": [{"path": "x.pdf", "sha256": "hash", "status": "partial"}]}
    docs = {
        "x.pdf": [
            {"page": 1, "line": 1, "label": "ID", "value": "K-014", "x": 12, "y": 700},
            {"page": 2, "value": "", "reason": "IMAGE_PAGE"},
        ]
    }

    def at(**locator):
        return business.evaluate(
            {"id": "field", "rule": "business.filled", "source": {"path": "x.pdf", **locator}},
            manifest,
            docs,
            True,
        )

    assert at(label="ID")["state"] == "indeterminate"
    assert at(page=2, line=1)["reasons"] == ["IMAGE_PAGE"]
    assert at(page=1, label="ID")["state"] == "satisfied"
    assert at(page=1, label="ID")["sources"][0]["x"] == 12


def write_headings(path, headings):
    body = "".join(
        f'<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>{h}</w:t></w:r></w:p>'
        for h in headings
    )
    with ZipFile(path, "w") as archive:
        archive.writestr(
            "word/document.xml",
            f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>',
        )


def test_a18_moved_and_duplicate_headings_require_explicit_resolution(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    file = docs / "plan.docx"
    check = {"id": "H", "rule": "business.filled", "source": {"path": file.name, "heading": "工事"}}
    write_headings(file, ["工事"])
    run_check(tmp_path, check, "first")
    write_headings(file, ["概要", "工事"])
    for before, after in [("first", "moved"), ("moved", "repeat")]:
        moved = run_check(tmp_path, check, after, before, 1)["items"][0]
        assert moved["state"] == "review" and moved["reasons"] == ["MOVED"]
        assert moved["candidates"][0]["paragraph"] == 2
    write_headings(file, ["概要", "工事", "工事"])
    check["source"]["paragraph"] = 2
    ambiguous = run_check(tmp_path, check, "ambiguous", "repeat", 1)["items"][0]
    assert ambiguous["reasons"] == ["AMBIGUOUS"]
    assert [c["paragraph"] for c in ambiguous["candidates"]] == [2, 3]
    assert ambiguous["next"]["action"] == "choose_location"
    check["source"]["confirmed_sha256"] = hashlib.sha256(file.read_bytes()).hexdigest()
    final = run_check(tmp_path, check, "confirmed", "ambiguous")["items"][0]
    assert final["state"] == "satisfied" and final["sources"][0]["paragraph"] == 2
    write_headings(file, ["工事", "工事", "工事"])
    run_check(tmp_path, check, "changed", "confirmed", 1)


def test_distinct_selectors_same_actual_position_cannot_confirm_each_other(tmp_path):
    write_headings(tmp_path / "plan.docx", ["工事"])
    left = {"path": "plan.docx", "heading": "工事"}
    check = {
        "id": "H",
        "rule": "business.equal",
        "left": left,
        "right": {"path": "plan.docx", "paragraph": 1},
    }
    business.validate(check)
    manifest, docs = sources.discover(tmp_path)
    assert business.evaluate(check, manifest, docs, True)["state"] == "review"
    with pytest.raises(ValueError):
        business.validate({**check, "right": left})


@pytest.mark.parametrize(("end", "code"), [("2027-03-01", 1), ("2027-04-01", 0), ("2027-04-31", 2)])
def test_date_boundary(tmp_path, end, code):
    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "days.csv").write_text(f"from,to\n2027-04-01,{end}\n", encoding="utf-8")
    source = {"path": "days.csv", "row": 2}
    check = {
        "id": "dates",
        "rule": "business.order",
        "left": {**source, "column": "from"},
        "right": {**source, "column": "to"},
    }
    run_check(tmp_path, check, expected=code)


def test_a14_csv_key_retains_candidates_on_reorder_and_duplicate(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    csv_path = docs / "ref.csv"
    csv_path.write_bytes(b"id,team\nA,Legal\nB,QA\n")
    check = {
        "id": "Q",
        "rule": "business.filled",
        "source": {"path": "ref.csv", "key": {"column": "id", "value": "B"}, "column": "team"},
    }
    first = run_check(tmp_path, check, "first")
    assert first["items"][0]["sources"][0]["row"] == 3
    assert first["manifest"]["files"][0]["sample"][0] == {"row": 2, "column": "id"}
    assert "Legal" not in json.dumps(first)
    csv_path.write_bytes(b"id,team\nB,QA\nA,Legal\n")
    moved = run_check(tmp_path, check, "moved", "first", 1)
    assert moved["items"][0]["candidates"][0]["row"] == 2
    csv_path.write_bytes(b"id,team\nB,QA\nB,Legal\n")
    duplicate = run_check(tmp_path, check, "duplicate", "moved", 1)
    assert duplicate["items"][0]["reasons"] == ["AMBIGUOUS"]
    assert [p["row"] for p in duplicate["items"][0]["candidates"]] == [2, 3]
