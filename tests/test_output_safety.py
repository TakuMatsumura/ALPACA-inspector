"""A27. Run this file directly for the additional offline Chromium check."""

import base64
import hashlib
import json
import re
import shutil
import socket
import sys
import tempfile
from html import unescape
from html.parser import HTMLParser
from pathlib import Path

import pytest

from vicugna_inspector import cli, core, reports

CANARY = "fixture-private-42"
MARKUP = (
    CANARY
    + "</style></pre><script>window.inspectorProbe=1</script>"
    + '<img src="https://example.invalid/image" onerror="window.inspectorProbe=2">'
)


class Surface(HTMLParser):
    """Report links may target only the document's own generated item anchors."""

    def handle_starttag(self, tag, attrs):
        assert tag not in (
            "script",
            "object",
            "embed",
            "iframe",
            "form",
            "link",
            "img",
            "base",
            "svg",
        )
        for key, value in attrs:
            assert not key.startswith("on") and key not in ("src", "style", "ping")
            if key == "href":
                assert tag == "a" and re.fullmatch(r"#item[0-9]+", value)


def _hashes(target):
    return {
        p.name: (p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
        for p in target.iterdir()
    }


def _exercise(folder):
    target = folder / "target"
    target.mkdir()
    (target / "guide.md").write_text(
        f"# {CANARY}\n[external](https://example.invalid/{CANARY})\n"
        f"[member](../{CANARY}.txt)\nbody-hidden-from-all-reports\n",
        encoding="utf-8",
    )
    (target / "embedded.md").write_text(MARKUP, encoding="utf-8")
    (target / "limit.txt").write_text("x" * 8193, encoding="utf-8")
    marker = folder / "unexpected"
    (target / "extra.py").write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).touch()", encoding="utf-8"
    )
    before = _hashes(target)
    plan, lock, results = [folder / name for name in ("plan.json", "lock.json", "results.json")]
    plan.write_text(
        json.dumps(
            {
                "schema": "vicugna-inspector.plan/v1",
                "id": CANARY,
                "root": "target",
                "checks": [
                    {
                        "id": MARKUP,
                        "role": MARKUP,
                        "rule": "test",
                        "test": "case",
                        "format": "generic",
                    },
                    {
                        "id": "missing",
                        "role": "QA",
                        "rule": "test",
                        "test": "other",
                        "format": "generic",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    assert cli.main(["lock", str(plan), "--out", str(lock)]) == 0
    bound = json.loads(lock.read_text(encoding="utf-8"))
    results.write_text(
        json.dumps(
            {
                "schema": "vicugna-inspector.results/v1",
                "target": bound["target"],
                "plan_hash": bound["plan_hash"],
                "source": CANARY,
                "run_id": CANARY,
                "language": CANARY,
                "attempt": 1,
                "timestamp": "2026-12-15T10:00:00Z",
                "results": [{"test": "case", "result": MARKUP}],
            }
        ),
        encoding="utf-8",
    )
    pages = {}
    for mode, options in [("local", []), ("shared", ["--shared"])]:
        path = folder / mode
        assert (
            cli.main(["check", str(lock), "--results", str(results), "--out", str(path), *options])
            == 2
        )
        html = (path / "report.html").read_text(encoding="utf-8")
        data = (path / "report.json").read_text(encoding="utf-8")
        assert "body-hidden-from-all-reports" not in data + html
        assert "未処理範囲" in html and "本文解析の上限" in html
        assert MARKUP not in html
        Surface().feed(html)
        assert json.loads(unescape(html.rsplit("<pre>", 1)[1].split("</pre>")[0])) == json.loads(
            data
        )
        content = html.split("<style>", 1)[1].split("</style>")[0]
        digest = base64.b64encode(hashlib.sha256(content.encode()).digest()).decode()
        assert f"style-src 'sha256-{digest}'" in html
        assert "default-src 'none'" in html and "unsafe-inline" not in html
        if mode == "shared":
            assert json.loads(data)["manifest"]["limit_counts"] == {"ANALYSIS_LIMIT": 1}
            for secret in (
                CANARY,
                "limit.txt",
                "example.invalid",
                bound["target"],
                bound["plan_hash"],
            ):
                assert secret not in html + data
        else:
            assert "limit.txt" in html and "example.invalid" in data
            assert json.loads(data)["items"][0]["excluded"][0]["result"] == MARKUP
        pages[mode] = html
    assert _hashes(target) == before and not marker.exists()
    return pages


def test_a27_offline_cli_safety_and_redaction(tmp_path, monkeypatch, capsys):
    def offline(*args, **kwargs):
        pytest.fail("Unexpected network access")

    monkeypatch.setattr(socket, "getaddrinfo", offline)
    monkeypatch.setattr(socket.socket, "connect", offline)
    _exercise(tmp_path)
    captured = capsys.readouterr()
    assert CANARY not in captured.out + captured.err


@pytest.mark.parametrize("code", list(reports.LIMITS))
def test_limit_path_and_private_summary(code):
    manifest = {
        "target": None,
        "counts": {"unreadable": 1},
        "files": [{"path": CANARY, "status": "unreadable", "reason": code}],
    }
    report = core.scan(manifest)
    local = reports.render(report)
    shared = reports.redact(report)
    assert reports.LIMITS[code] in local and CANARY in local
    assert shared["manifest"]["limit_counts"] == {code: 1}
    assert CANARY not in reports.render(shared)


def test_large_histories_stream_without_losing_records_or_markup_safety():
    report = core.scan({"target": "test", "files": [], "counts": {}})
    rows = [{"record": str(i), "result": MARKUP, "reason": "UNKNOWN_RESULT"} for i in range(5001)]
    report["items"] = [
        {
            "id": "日本語",
            "state": "indeterminate",
            "next": {"action": "inspect_source"},
            "excluded": rows,
        }
    ]
    expected = json.dumps(
        report, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )
    blocks = list(reports.json_chunks(report))
    assert len(blocks) > 1 and "".join(blocks) == expected
    page = "".join(reports.chunks(report))
    assert "全履歴" in page and MARKUP not in page
    assert unescape(page.rsplit("<pre>", 1)[1].split("</pre>")[0]) == expected


def _check_demos(browser, directories):
    """Only pass trusted, locally generated demo directories."""
    for directory in directories:
        files = sorted(Path(directory).rglob("report.html"))
        if not files:
            raise ValueError(f"No demo output in {directory}")
        for file in files:
            # Isolate style hashes. Replacing HTML in one document accumulates CSPs.
            page = browser.new_page(locale="ja-JP", offline=True, service_workers="block")
            requests = []
            page.on("request", lambda req, seen=requests: seen.append(req.url))
            page.set_content(file.read_text(encoding="utf-8"))
            assert page.evaluate("document.styleSheets.length") == 1, file
            expected = json.loads(file.with_suffix(".json").read_text(encoding="utf-8"))
            assert json.loads(page.locator("pre").last.text_content()) == expected, file
            if (coverage := expected["coverage"]) is not None:
                assert page.locator(".score").inner_text() == (
                    f"{coverage['satisfied']}/{coverage['required']}"
                ), file
            page.evaluate("document.querySelectorAll('details').forEach(e=>e.open=true)")
            for width in (320, 360, 375, 768, 1280):
                page.set_viewport_size({"width": width, "height": 1080})
                assert page.evaluate("document.documentElement.scrollWidth") == width, (file, width)
            assert not requests, file
            page.close()
        print(f"{directory}: {len(files)} HTML/JSON pairs, 5 widths, no page requests")


def _browser():
    """Optional developer check with installed Playwright and Chromium. Never downloads a browser."""
    from playwright.sync_api import sync_playwright

    with tempfile.TemporaryDirectory() as folder, sync_playwright() as pw:
        pages = _exercise(Path(folder))
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        for mode, html in pages.items():
            context = browser.new_context(offline=True, service_workers="block")
            requests = []
            context.on("request", lambda req, seen=requests: seen.append(req.url))
            page = context.new_page()
            page.set_content(html)
            assert page.locator("script,img,iframe,object,embed,link,svg,form").count() == 0
            assert (
                page.locator(".summary").evaluate("node=>getComputedStyle(node).display") == "grid"
            )
            page.locator(".tasks select").last.select_option(label="未知の結果")
            assert page.locator(".tasks li:visible").count() == 1
            page.locator(".tasks a:visible").first.click()
            assert page.url.endswith("#item0")
            page.locator("summary:visible").first.click()
            page.evaluate("document.querySelectorAll('details').forEach(e=>e.open=true)")
            page.wait_for_load_state("networkidle")
            assert not page.evaluate("Boolean(window.inspectorProbe)")
            assert not requests and len(context.pages) == 1
            if mode == "shared":
                assert CANARY not in page.content()
            print(f"{mode}: 0 page requests, no embedded script executed")
            context.close()
        _check_demos(browser, sys.argv[1:])
        browser.close()


if __name__ == "__main__":
    _browser()
