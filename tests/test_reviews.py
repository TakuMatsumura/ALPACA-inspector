"""Review acceptance and scope isolation (D16, A17)."""

import json

import pytest
import yaml

from vicugna_inspector import cli, reviews

TARGET, PLAN = "a" * 64, "b" * 64
FILES = {"request.txt": "c" * 64, "quote.txt": "d" * 64}
CHECK = {"rule": "review", "id": "C05", "reviewer_role": "technical", "paths": list(FILES)}
INVENTORY = {
    "target": TARGET,
    "files": [{"path": p, "sha256": h, "status": "parsed"} for p, h in FILES.items()],
}


def submission(path, **overrides):
    values = {
        "schema": "vicugna-inspector.review/v1",
        "record": "review-01",
        "check_id": "C05",
        "source": "demo-review",
        "reviewer": "reviewer-01",
        "reviewer_role": "technical",
        "timestamp": "2026-12-15T09:00:00+09:00",
        "decision": "accepted",
        "files": FILES,
        "target": TARGET,
        "plan_hash": PLAN,
        **overrides,
    }
    content = json.dumps(values) if path.suffix == ".json" else yaml.safe_dump(values)
    path.write_text(content, encoding="utf-8")
    return path


def test_a17_review_of_previous_contents_is_excluded_after_relock(tmp_path):
    def freeze(name):
        path = tmp_path / name
        assert cli.main(["lock", str(plan), "--out", str(path)]) == 0
        return json.loads(path.read_text(encoding="utf-8"))

    def review(lock, label):
        return submission(
            tmp_path / f"{label}.yaml",
            record=label,
            target=lock["target"],
            plan_hash=lock["plan_hash"],
            files={f["path"]: f["sha256"] for f in lock["manifest"]["files"]},
        )

    target = tmp_path / "scope"
    target.mkdir()
    request = target / "request.txt"
    request.write_text("30000000", encoding="utf-8")
    (target / "quote.txt").write_text("32000000", encoding="utf-8")
    plan = tmp_path / "plan.json"
    plan.write_text(
        json.dumps(
            {
                "schema": "vicugna-inspector.plan/v1",
                "id": "work",
                "root": "scope",
                "checks": [CHECK],
            }
        ),
        encoding="utf-8",
    )
    old = freeze("old.json")
    old_review = review(old, "old-review")
    request.write_text("32000000", encoding="utf-8")
    new = freeze("new.json")
    assert old["target"] != new["target"]
    assert old["plan_hash"] == new["plan_hash"]
    args = ["check", str(tmp_path / "new.json"), "--review", str(old_review)]
    assert cli.main([*args, "--out", str(tmp_path / "before")]) == 1
    before = json.loads((tmp_path / "before/report.json").read_text(encoding="utf-8"))
    assert before["coverage"] == {"required": 1, "satisfied": 0}
    item = before["items"][0]
    assert item["state"] == "missing_evidence"
    assert item["next"] == {
        "action": "request_review",
        "role": "technical",
        "target": new["target"],
    }
    stale = item["excluded"][0]
    assert stale["reason"] == "WRONG_TARGET"
    assert stale["target"] == old["target"]
    assert stale["reviewer"] == "reviewer-01"

    new_review = review(new, "new-review")
    assert cli.main([*args, "--review", str(new_review), "--out", str(tmp_path / "after")]) == 0
    after = json.loads((tmp_path / "after/report.json").read_text(encoding="utf-8"))
    assert after["coverage"] == {"required": 1, "satisfied": 1}
    assert after["items"][0]["excluded"] == [stale]
    assert after["items"][0]["accepted"][0]["record"] == "new-review"
    assert after["provenance"] == "unverified"
    assert after["approval"]["state"] == "unknown"


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"plan_hash": "f" * 64}, "WRONG_PLAN"),
        ({"scope": "other"}, "WRONG_SCOPE"),
        ({"environment": "mac"}, "WRONG_ENVIRONMENT"),
        ({"parameters": {"id": True}}, "WRONG_PARAMETERS"),
        ({"reviewer_role": "finance"}, "WRONG_ROLE"),
        ({"files": {"request.txt": FILES["request.txt"]}}, "WRONG_FILES"),
        ({"files": {**FILES, "extra.txt": "f" * 64}}, "WRONG_FILES"),
        ({"files": {**FILES, "quote.txt": "f" * 64}}, "WRONG_CONTENT"),
        ({"check_id": "C01"}, "NO_RECORD"),
    ],
)
def test_review_must_match_exact_scope(tmp_path, overrides, reason):
    records = reviews.load([submission(tmp_path / "review.json", **overrides)])
    item = reviews.evaluate(CHECK, records, INVENTORY, PLAN, False)
    assert item["state"] == "missing_evidence"
    assert item["reasons"] == [reason]
    assert item["next"]["action"] == "request_review"


def test_rejection_conflict_duplicate_and_required_provenance(tmp_path):
    yes = submission(tmp_path / "yes.json")
    no = submission(tmp_path / "no.json", decision="rejected", record="second")

    def evaluate(*paths, verified=False):
        return reviews.evaluate(CHECK, reviews.load(paths), INVENTORY, PLAN, verified)

    duplicate = evaluate(yes, yes)
    assert duplicate["state"] == "satisfied"
    assert len(duplicate["accepted"]) == 1
    assert duplicate["excluded"][0]["reason"] == "DUPLICATE"
    assert evaluate(no)["state"] == "mismatch"
    assert evaluate(no)["reasons"] == ["REJECTED"]
    conflict = evaluate(no, yes)
    assert conflict == evaluate(yes, no)
    assert conflict["state"] == "review"
    assert conflict["reasons"] == ["CONFLICT"]
    assert {r["decision"] for r in conflict["excluded"]} == {"accepted", "rejected"}
    blocked = evaluate(yes, verified=True)
    assert blocked["state"] == "indeterminate"
    assert blocked["reasons"] == ["UNVERIFIED"]
    assert blocked["accepted"] == []


def test_missing_file_cannot_be_validated_by_review(tmp_path):
    records = reviews.load([submission(tmp_path / "review.json")])
    incomplete = {**INVENTORY, "files": INVENTORY["files"][:1]}
    item = reviews.evaluate(CHECK, records, incomplete, PLAN, False)
    assert item["state"] == "indeterminate"
    assert item["reasons"] == ["MISSING_FILE"]


def test_reused_review_identifier_cannot_change_conditions(tmp_path):
    first = submission(tmp_path / "first.json")
    other = submission(tmp_path / "second.yaml", environment="other")
    with pytest.raises(ValueError, match="Inconsistent"):
        reviews.load([first, other])


@pytest.mark.parametrize(
    "overrides",
    [
        {"reviewer_role": ""},
        {"paths": []},
        {"paths": ["../outside"]},
        {"paths": ["a", "a"]},
        {"file": "x"},
    ],
)
def test_invalid_review_plan(overrides):
    with pytest.raises(ValueError):
        reviews.validate(CHECK | overrides)


@pytest.mark.parametrize(
    "overrides",
    [
        {"reviewer": ""},
        {"timestamp": "2026-01-01"},
        {"timestamp": "bad"},
        {"files": {"a": "bad hash"}},
        {"files": {}},
        {"decision": "approved"},
        {"schema": "vicugna-inspector.review/v2"},
        {"verified": True},
    ],
)
def test_invalid_review_record(tmp_path, overrides):
    with pytest.raises(ValueError):
        reviews.load([submission(tmp_path / "review.json", **overrides)])
