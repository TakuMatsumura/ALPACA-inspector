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
