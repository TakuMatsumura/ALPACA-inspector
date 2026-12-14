"""D11 / A10. Match the visible findings, JSON and the restricted projection."""

import json
from html.parser import HTMLParser

from vicugna_inspector import reports
from vicugna_inspector.core import scan

PRIVATE = 'private</style><script src="https://example.invalid"></script>'


def sample():
    report = scan(
        {
            "target": PRIVATE,
            "counts": {"parsed": 1, PRIVATE: 999},
            "files": [{"path": PRIVATE, "status": "parsed", "reason": PRIVATE}],
            "findings": [{"kind": "reference", "reference": PRIVATE, "path": PRIVATE, "line": 8}],
        }
    )
    report.update(
        status="evaluated",
        plan_hash=PRIVATE,
        changes={"removed": [PRIVATE], "previous_unresolved": [PRIVATE], "reason": PRIVATE},
        coverage={"satisfied": 0, "required": 2, "extra": PRIVATE},
        approval={"state": "pending", "source": PRIVATE},
        submitted_successes=1,
        unmapped=[PRIVATE],
        traces=[{"id": PRIVATE, "links": [PRIVATE], "status": "confirmed", "tests": ["T2"]}],
        items=[
            {
                "id": PRIVATE,
                "state": "missing_evidence",
                "reasons": ["WRONG_TARGET", PRIVATE],
                "next": {"action": "rerun", "target": PRIVATE, "role": PRIVATE},
                "excluded": [{"record": PRIVATE, "reason": "WRONG_TARGET"}],
            },
            {
                "id": "T2",
                "state": "review",
                "reasons": ["CONFLICT"],
                "next": {"action": "review", "target": PRIVATE, "role": "QA"},
            },
        ],
    )
    return report


class Audit(HTMLParser):
    """Detect active elements and capture the machine-readable copy."""

    def handle_starttag(self, tag, attrs):
        assert tag not in ("script", "object", "iframe", "img", "link")
        for key, value in attrs:
            assert not key.startswith("on")
            if key in ("href", "src"):
                assert value.startswith("#item")
        if tag == "pre":
            self.payload = ""

    def handle_data(self, data):
        if hasattr(self, "payload"):
            self.payload += data

    def handle_endtag(self, tag):
        if tag == "pre":
            self.snapshot = json.loads(self.payload)
            del self.payload


def test_static_json_parity_and_safe_content():
    report = sample()
    html = reports.render(report)
    audit = Audit()
    audit.feed(html)
    assert audit.snapshot == report
    assert "0/2" in html and "出所未検証" in html and "正式承認待ち" in html
    assert "計画の縮小" in html and "旧計画の未解決" in html
    assert "提出成功記録 1件" in html and "対象版で再試験する" in html
    assert html.count("<select>") == 2
    assert "Content-Security-Policy" in html and PRIVATE not in html


def test_allowlisted_sharing_with_nested_private_data():
    report = sample()
    shared = reports.redact(report)
    html = reports.render(shared)
    assert "private" not in html and "private" not in json.dumps(shared)
    assert PRIVATE in report["items"][0]["reasons"]  # original is unchanged
    assert shared["changes"]["previous_unresolved"] == 1
    assert shared["items"][0]["reasons"] == ["WRONG_TARGET"]
    assert shared["items"][0]["excluded_count"] == 1
    assert shared["coverage"] == {"satisfied": 0, "required": 2}
    audit = Audit()
    audit.feed(html)
    assert audit.snapshot == shared


def test_no_plan_and_no_implicit_approval():
    guide = scan(sample()["manifest"])
    rendered = reports.render(guide)
    assert "計画なし" in rendered and "<progress" not in rendered
    assert "正式承認待ち" not in rendered and "8行目" in rendered
    assert "private" not in reports.render(reports.redact(guide))


def test_action_links_variants_and_carry_forward():
    report = sample()
    item = report["items"][1]
    item.update(environment="macOS", scope="tools", parameters={"lang": "ja"})
    report["changes"]["retired"] = ["T3"]
    html = reports.render(report)
    assert "対象外のまま未解決　T3" in html
    assert 'href="#item1"' in html and 'id="item1"' in html
    assert "環境 macOS" in html and "範囲 tools" in html and "引数" in html
    assert "QA　根拠と判定条件を確認する" in html
    shared = reports.redact(report)
    assert shared["changes"]["retired"] == 1
    assert "macOS" not in reports.render(shared)


def business_sample():
    report = sample()
    report["approval"]["kind"] = "decision"
    report["items"] = [
        {
            "id": "C04",
            "rule": "business.amount",
            "state": "mismatch",
            "reasons": ["VALUE_MISMATCH"],
            "sources": [
                {"path": "request.docx", "table": 1, "row": 2, "column": 3, "label": PRIVATE},
                {"path": "quote.xlsx", "sheet": "集計", "cell": "F18"},
            ],
            "unit": "JPY",
            "difference": "2000000",
            "next": {"action": "review_amount", "role": "起案者"},
        },
        {
            "id": "C05",
            "rule": "review",
            "state": "missing_evidence",
            "reasons": ["WRONG_TARGET"],
            "excluded": [
                {
                    "record": "tech-old",
                    "reviewer": PRIVATE,
                    "reviewer_role": "技術担当",
                    "timestamp": "2026-12-01T08:00:00Z",
                    "decision": "accepted",
                    "target": PRIVATE,
                    "reason": "WRONG_TARGET",
                }
            ],
            "next": {"action": "request_review", "role": "技術担当"},
        },
    ]
    return report


def test_business_report_distinguishes_review_and_external_decision():
    report = business_sample()
    html = reports.render(report)
    audit = Audit()
    audit.feed(html)
    assert audit.snapshot == report
    assert "決裁待ち" in html and "正式承認待ち" not in html
    assert "差額 2,000,000 円" in html and "集計" in html and "F18" in html
    assert "対象版のレビューを依頼する" in html and "対象版違い" in html
    assert "確認済み" in html and "技術担当" in html
    shared = reports.redact(report)
    assert shared["approval"] == {"state": "pending", "kind": "decision"}
    page = reports.render(shared)
    assert "決裁待ち" in page
    for secret in ("private", "tech-old", "request.docx", "F18", "2000000", "技術担当"):
        assert secret not in page
    report["approval"] = {"state": "unknown", "kind": PRIVATE}
    assert "kind" not in reports.redact(report)["approval"]
    assert "決裁待ち" not in reports.render(report)


def test_ambiguous_fields_and_unknown_tax_prompt_confirmation():
    report = business_sample()
    amount, other = report["items"]
    del amount["difference"]
    amount.update(state="indeterminate", reasons=["TAX_UNKNOWN"], next={"action": "confirm_tax"})
    other.update(
        state="review",
        reasons=["AMBIGUOUS"],
        next={"action": "choose_location"},
        candidates=[{"paragraph": 17, "heading": PRIVATE}, {"paragraph": 41}],
    )
    html = reports.render(report)
    assert "税区分を確認" in html and "差額" not in html
    assert "候補位置" in html and "段落 17" in html and "段落 41" in html
    assert PRIVATE not in html and "private" not in reports.render(reports.redact(report))


def test_scan_locations_and_formula_warning_without_following_links():
    manifest = sample()["manifest"]
    manifest["files"][0].update(
        locations=6,
        issues=[
            {"reason": "FORMULA", "sheet": "集計", "cell": "B3", "has_cache": True},
            {"reason": "EXTERNAL_REFERENCE", "sheet": PRIVATE, "cell": "E2"},
            {"reason": "TRACKED_CHANGE", "paragraph": 7},
            {"reason": "IMAGE_PAGE", "page": 9},
        ],
    )
    html = reports.render(scan(manifest))
    assert "読取位置 6件" in html
    assert "数式" in html and "保存値あり" in html and "外部参照" in html
    assert "変更履歴" in html and "段落 7" in html and "画像ページ" in html and "ページ 9" in html
    assert PRIVATE not in html
    assert "B3" not in reports.render(reports.redact(scan(manifest)))
