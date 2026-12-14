"""Static, offline views of a single report/v1 object."""

import base64
import hashlib
import json
from collections import Counter
from collections.abc import Iterator
from decimal import Decimal
from html import escape
from importlib.resources import files

STATUS = {
    "no_plan": "計画なし",
    "no_items": "対象なし",
    "on_hold": "判定保留",
    "evaluated": "照合済み",
    "stale": "対象版変更・再固定が必要",
}
STATES = {
    "satisfied": "充足",
    "mismatch": "不一致",
    "missing_evidence": "根拠不足",
    "indeterminate": "判定不能",
    "review": "要確認",
}
FILES = {
    "parsed": "解析済み",
    "partial": "部分解析",
    "unsupported": "形式未対応",
    "unreadable": "読取失敗",
    "excluded": "除外",
    "missing": "未発見",
}
LIMITS = {
    "SCAN_LIMIT": "探索件数の上限",
    "BYTE_LIMIT": "読取総量の上限",
    "DOCUMENT_LIMIT": "ファイル容量の上限",
    "ANALYSIS_LIMIT": "本文解析の上限",
    "TIME_LIMIT": "処理時間の上限",
    "MEMORY_LIMIT": "メモリの上限",
    "EXPANSION_LIMIT": "展開量の上限",
}
CHANGES = {
    "removed": "対象外",
    "retired": "対象外のまま未解決",
    "previous_unresolved": "旧計画の未解決",
    "resolved": "解消",
    "ongoing": "継続",
    "new": "新規",
    "reconfirm": "再確認が必要",
}
IMPACT = {
    "added": "追加",
    "modified": "変更",
    "deleted": "削除",
    "moved": "移動",
    "affected": "影響範囲",
    "packages": "影響を受けたパッケージ",
    "reused": "再利用",
    "rechecked": "今回照合した項目",
}
IMPACT_REASONS = {
    "NO_BASELINE": "初回検査",
    "INVALID_BASELINE": "前回の検査結果を利用できません",
    "RULESET_CHANGED": "規則版の変更",
    "READER_CHANGED": "読取方式の変更",
    "PLAN_CHANGED": "計画・対応表の変更",
    "SCOPE_CHANGED": "対象範囲の変更",
    "UNKNOWN_DEPENDENCY": "依存範囲を特定できません",
    "INCREMENTAL": "変更と参照元を追跡",
    "FULL_REQUESTED": "全件検査を指定",
}
REASONS = {
    "DUPLICATE": "重複",
    "WRONG_TARGET": "対象版違い",
    "WRONG_PLAN": "計画違い",
    "WRONG_ENVIRONMENT": "環境違い",
    "WRONG_PARAMETERS": "引数違い",
    "WRONG_SCOPE": "対象範囲違い",
    "NO_RECORD": "記録なし",
    "SKIPPED": "スキップ",
    "FAILURE": "失敗",
    "ERROR": "エラー",
    "CONFLICT": "相反する記録",
    "UNVERIFIED": "出所未検証",
    "OTHER_RUN": "別実行",
    "SUPERSEDED": "旧試行",
    "MISSING_FILE": "ファイルなし",
    "UNREADABLE": "読取不能",
    "READ_ERROR": "読取エラー",
    "CHANGED_DURING_READ": "読取中に変更",
    "INVALID_PATH": "解釈できないパス",
    "ACTIVE_CONTENT": "埋込み処理を含むため解析を保留",
    "INVALID_DATA": "解析できない形式",
    "INVALID_UTF8": "UTF-8 以外の本文",
    "UNKNOWN_FORMAT": "未対応の形式",
    **LIMITS,
    "OUT_OF_SCOPE": "範囲外",
    "AMBIGUOUS": "複数候補",
    "EMPTY": "空欄",
    "VALUE_MISMATCH": "値の不一致",
    "MISSING_FIELD": "項目なし",
    "MISSING_HEADING": "見出しなし",
    "MISSING_REFERENCE": "参照なし",
    "MISSING_TEXT": "語句なし",
    "MISSING_KEY": "キーなし",
    "DUPLICATE_ID": "ID重複",
    "INVALID_ID": "不正なID",
    "TYPE_MISMATCH": "型の不一致",
    "TAX_UNKNOWN": "税区分不明",
    "CONTEXT_UNKNOWN": "比較条件不明",
    "CONTEXT_MISMATCH": "比較条件の不一致",
    "INVALID_AMOUNT": "金額の形式が不明",
    "INVALID_DATE": "日付の形式が不明",
    "MOVED": "位置の移動",
    "FORMULA": "数式・計算根拠未確認",
    "EXTERNAL_REFERENCE": "外部参照・未確認",
    "CELL_ERROR": "セルのエラー",
    "UNSUPPORTED_CELL": "未対応のセル形式",
    "UNCERTAIN_LOCATIONS": "未確認箇所あり",
    "TRACKED_CHANGE": "変更履歴",
    "COMPLEX_LAYOUT": "複雑な配置",
    "IMAGE_PAGE": "画像ページ",
    "NO_TEXT": "テキストなし",
    "AMBIGUOUS_ORDER": "読み順不明",
    "WRONG_ROLE": "確認者の役割違い",
    "WRONG_FILES": "対象ファイルの組み合わせ違い",
    "WRONG_CONTENT": "ファイルの内容ハッシュ違い",
    "REJECTED": "レビューでの指摘",
    "WRONG_FORMAT": "結果形式違い",
    "WRONG_LANGUAGE": "試験言語違い",
    "UNKNOWN_RESULT": "未知の結果",
    "PACKAGE_UNAVAILABLE": "パッケージ内の対象ファイルなし",
    "CI_REQUIRED": "CI 由来の個別記録が必要",
    "WRONG_JOB": "試験ジョブ名違い",
    "CI_NO_RESULTS": "個別結果なし",
    "CI_WRONG_SHA": "試験対象コミットの相違",
    "CI_WRONG_ATTEMPT": "試行番号の相違",
    "CI_WRONG_RUN": "実行IDの相違",
    "CI_WRONG_REPOSITORY": "リポジトリの相違",
    "CI_WRONG_REF": "イベント・参照の相違",
    "CI_DIRTY": "未コミット変更",
    "CI_NO_GIT": "Git版不明",
    "CI_SKIPPED": "スキップ",
    "CI_CANCELLED": "キャンセル",
    "CI_INCOMPLETE": "ジョブ・ステップ未完了",
    "CI_FAILED": "ジョブ・ステップ失敗",
    "CI_MISSING_STEP": "試験ステップなし",
}
ACTIONS = {
    "none": "追加作業なし",
    "rerun": "対象版で再試験する",
    "collect": "まず記録を回収し、見つからなければ実行する",
    "rerun_suite": "試験一式を一括実行する",
    "review": "根拠と判定条件を確認する",
    "verify": "出所を独立に検証する",
    "revise": "修正して再確認する",
    "inspect_source": "原本と読取範囲を確認する",
    "confirm_tax": "税区分を確認する",
    "confirm_context": "案件・期間・単位などの比較条件を確認する",
    "choose_location": "候補位置から対応先を指定する",
    "request_review": "対象版のレビューを依頼する",
    "review_amount": "見積条件と原本を確認し、訂正先を決める",
}


def _counts(data, keys):
    return {k: data[k] for k in keys if type(data.get(k)) is int and data[k] >= 0}


def _codes(item):
    codes = list(item.get("reasons", []))
    codes.extend(r["reason"] for r in item.get("excluded", []) if r.get("reason"))
    return list(dict.fromkeys(codes))


def _impact_counts(report):
    data = report.get("impact")
    if not data:
        return {}
    if data.get("reason") == "NO_BASELINE" and not (
        data.get("packages") or data.get("dependencies") or report.get("ci_jobs")
    ):
        return {}
    return {k: len(data.get(k, [])) for k in IMPACT}


def _job_count(jobs):
    keys = ("repository", "run_id", "attempt", "job_id")
    return len({tuple(job[k] for k in keys) for job in jobs})


def _limits(manifest):
    return Counter(f["reason"] for f in manifest.get("files", []) if f.get("reason") in LIMITS)


def redact(report: dict) -> dict:
    """Construct an allowlisted projection. Never pass through arbitrary nested data."""
    manifest = report["manifest"]
    result = {
        "schema": "vicugna-inspector.report/v1",
        "shared": True,
        "status": report["status"] if report["status"] in STATUS else "on_hold",
        "provenance": "unverified",
        "approval": {"state": "pending" if report["approval"]["state"] == "pending" else "unknown"},
        "manifest": {"counts": _counts(manifest["counts"], FILES)},
        "finding_count": len(manifest.get("findings", [])),
        "exception_count": len(report.get("exceptions", [])),
        "unmapped_count": len(report.get("unmapped", [])),
        "items": [],
        **_counts(report, ["submitted_successes"]),
    }
    if limits := _limits(manifest):
        result["manifest"]["limit_counts"] = dict(limits)
    if report["approval"].get("kind") == "decision":
        result["approval"]["kind"] = "decision"
    for field in ("coverage", "optional_coverage"):
        result[field] = _counts(report.get(field) or {}, ["required", "satisfied"]) or None
    if counts := _impact_counts(report):
        result["impact_counts"] = counts
    if jobs := report.get("ci_jobs"):
        result["ci_job_count"] = _job_count(jobs)
    if changes := report.get("changes"):
        result["changes"] = {key: len(changes.get(key, [])) for key in CHANGES}
    for n, item in enumerate(report.get("items", []), 1):
        action = item.get("next", {}).get("action")
        result["items"].append(
            {
                "id": f"#{n}",
                "required": item.get("required", True) is True,
                "state": item["state"] if item["state"] in STATES else "indeterminate",
                "reasons": [code for code in _codes(item) if code in REASONS],
                "next": {"action": action if action in ACTIONS else "review"},
                "accepted_count": len(item.get("accepted", [])),
                "excluded_count": len(item.get("excluded", [])),
            }
        )
    return result


def _text(value):
    return escape(str(value))


_COMPACT = json.JSONEncoder(
    ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
)


def _parts(data):
    """Use the C encoder for batches, splitting long histories even inside one item."""
    if isinstance(data, dict):
        yield "{"
        for i, key in enumerate(sorted(data)):
            if i:
                yield ","
            yield _COMPACT.encode(key) + ":"
            yield from _parts(data[key])
        yield "}"
    elif isinstance(data, list):
        yield "["
        for start in range(0, len(data), 128):
            batch = data[start : start + 128]
            if start:
                yield ","
            if any(
                isinstance(r, dict)
                and any(
                    isinstance(r.get(k), list) and len(r[k]) > 128 for k in ("accepted", "excluded")
                )
                for r in batch
            ):
                for index, row in enumerate(batch):
                    if index:
                        yield ","
                    yield from _parts(row)
            else:
                yield _COMPACT.encode(batch)[1:-1]
        yield "]"
    else:
        yield _COMPACT.encode(data)


def json_chunks(report: dict) -> Iterator[str]:
    """Write report/v1 in canonical key order, omitting trailing whitespace."""
    pending = []
    size = 0
    for part in _parts(report):
        pending.append(part)
        size += len(part)
        if size >= 16384:
            yield "".join(pending)
            pending.clear()
            size = 0
    if pending:
        yield "".join(pending)


def _json(value):
    return (
        "<pre>" + _text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)) + "</pre>"
    )


def _details(label, value):
    return f"<details><summary>{_text(label)}</summary>{_json(value)}</details>"


def _summary(report):
    status = STATUS[report["status"]]
    coverage = report.get("coverage")
    approval = report["approval"]
    approval_label = "決裁" if approval.get("kind") == "decision" else "正式承認"
    approval_state = approval_label + "待ち" if approval["state"] == "pending" else "不明"
    info = "共有版 · 識別情報を非表示" if report.get("shared") else "ローカル版"
    mode = "探索" if report["status"] == "no_plan" else "検査"
    meta = ""
    subject = ""
    if not report.get("shared"):
        context = []
        if report.get("plan_id"):
            context.append(f"計画 {_text(report['plan_id'])}")
        scopes = list(dict.fromkeys(i.get("scope", ".") for i in report["items"]))
        if any(scope != "." for scope in scopes):
            names = "・".join(_text(scope) for scope in scopes[:3])
            if len(scopes) > 3:
                names += f" ほか{len(scopes) - 3}件"
            context.append(f"範囲 {names}")
        if context:
            subject = f"<small>{'　／　'.join(context)}</small>"
        for key, label in (("target", "対象版"), ("plan_hash", "固定計画")):
            if key in report and (key != "plan_hash" or report[key]):
                code = report[key] or "未確定"
                meta += (
                    f'<span>{label} <code title="{_text(code)}">{_text(code[:12])}</code></span>'
                )
    if coverage and coverage["required"]:
        done, total = _text(coverage["satisfied"]), _text(coverage["required"])
        score = (
            f'<strong class="score">{done}/{total}</strong>'
            f'<progress value="{done}" max="{total}" aria-label="必須条件の充足"></progress>'
        )
    else:
        score = f"<strong>{status}</strong>"
    if optional := report.get("optional_coverage"):
        score += (
            f"<small>任意項目 {_text(optional['satisfied'])}/{_text(optional['required'])}</small>"
        )
    records = ""
    if report.get("submitted_successes") or any(i.get("rule") == "test" for i in report["items"]):
        records = f"<small>提出成功記録 {_text(report['submitted_successes'])}件</small>"
    if reviews := [i for i in report["items"] if i.get("rule") == "review"]:
        ids = {
            (r.get("source"), r["record"])
            for i in reviews
            for field in ("accepted", "excluded")
            for r in i.get(field, [])
        }
        records += f"<small>レビュー記録 {len(ids)}件</small>"
    source = (
        _text(approval.get("source", approval_label + "記録なし"))
        if not report.get("shared")
        else ""
    )
    if records:
        records += "<small>管理者に記録の対象版と日時を照会してください。</small>"
    decision = ""
    if approval.get("kind") == "decision":
        decision = (
            "<small>レビューと決裁は別の手続きです。決裁システムで状況を確認してください。</small>"
        )
    elif coverage and coverage["required"]:
        decision = "<small>必須条件の充足と正式な受入は別です。承認記録を確認してください。</small>"
    return f"""
<header><div><b>Vicugna Inspector</b><span>{info}</span></div></header>
<main><div class="title"><h1>{mode}レポート{subject}</h1>{meta}</div>
<div class="summary">
  <div><span>必須条件の充足</span>{score}</div>
  <div><span>証跡の出所</span><strong>出所未検証</strong>{records}</div>
  <div><span>{approval_label}</span><strong>{approval_state}</strong><small>{source}</small>{decision}</div>
</div>"""


def _item_link(index, item):
    name = _text(item["id"])
    if item.get("scope", ".") != ".":
        name += f" / {_text(item['scope'])}"
    return f'<a href="#item{index}">{name}</a>'


def _exclusions(indexed):
    """An excluded record can match more than one condition. List conditions, not totals."""
    groups = {}
    for n, item in indexed:
        records = item.get("excluded", [])
        for reason in dict.fromkeys(r["reason"] for r in records if r.get("result") == "success"):
            key = (reason, item["state"] == "satisfied" and reason == "DUPLICATE")
            link = _item_link(n, item)
            if reason == "WRONG_SCOPE":
                scopes = dict.fromkeys(
                    r["scope"]
                    for r in records
                    if r.get("reason") == reason and r.get("result") == "success" and r.get("scope")
                )
                if scopes:
                    example = "例　" if len(scopes) > 1 else ""
                    source = _text(next(iter(scopes)))
                    link += f"（{example}{source} の成功記録を {_text(item.get('scope', '.'))} では除外）"
            groups.setdefault(key, []).append(link)
    if not groups:
        return ""
    chips = []
    for (reason, covered_duplicate), items in groups.items():
        links = " ".join(items[:4])
        if len(items) > 4:
            links += f" ほか{len(items) - 4}件"
        note = "（重複分の再試験は不要）" if covered_duplicate else ""
        chips.append(f"<span>{_text(REASONS.get(reason, reason))}　{links}{note}</span>")
    return f"<aside><b>成功記録を除外した項目</b>{''.join(chips)}</aside>"


LOCATION_FIELDS = {
    "sheet": "シート",
    "cell": "セル",
    "page": "ページ",
    "table": "表",
    "row": "行",
    "column": "列",
    "heading": "見出し",
    "paragraph": "段落",
    "line": "行",
    "x": "X",
    "y": "Y",
    "label": "項目",
}


def _location(location):
    fields = []
    if field := location.get("field"):
        labels = {
            "left": "左",
            "right": "右",
            "project": "案件",
            "period": "期間",
            "scope": "対象範囲",
            "unit": "単位",
            "tax": "税区分",
            "source": "対象",
        }
        fields.append(" / ".join(_text(labels.get(part, part)) for part in field.split(".")))
    if "path" in location:
        fields.append(f"<code>{_text(location['path'])}</code>")
    for key, label in LOCATION_FIELDS.items():
        if key in location:
            fields.append(f"{label} {_text(location[key])}")
    if reason := location.get("reason"):
        fields.append(_text(REASONS.get(reason, reason)))
    if "has_cache" in location:
        fields.append("保存値あり" if location["has_cache"] else "保存値なし")
    return " ・ ".join(fields)


def _positions(item):
    parts = []
    for key, label in (("sources", "照合位置"), ("candidates", "候補位置")):
        if entries := item.get(key):
            rows = "".join(f"<li>{_location(entry)}</li>" for entry in entries)
            parts.append(f'<div class="positions"><b>{label}</b><ul>{rows}</ul></div>')
    return "".join(parts)


def _difference(item):
    if item.get("difference") is None:
        return ""
    unit = "円" if item["unit"] == "JPY" else _text(item["unit"])
    amount = format(Decimal(item["difference"]), ",f")
    return f'　<span class="difference">差額 {amount} {unit}</span>'


def _scope(manifest, has_tests):
    counts = manifest["counts"]
    chips = "".join(
        f"<span>{label} <b>{_text(counts.get(k, 0))}</b></span>" for k, label in FILES.items()
    )
    listing = ""
    unsupported = []
    for entry in manifest.get("files", []):
        if entry["status"] == "unsupported":
            unsupported.append(entry["path"])
        state = FILES[entry["status"]]
        reason = entry.get("reason") or ""
        reason = REASONS.get(reason, reason)
        count = f"　読取位置 {_text(entry['locations'])}件" if "locations" in entry else ""
        notes = ""
        if issues := entry.get("issues"):
            positions = "".join(f"<li>{_location(issue)}</li>" for issue in issues)
            notes = f'<ul class="issues">{positions}</ul>'
        if sample := entry.get("sample"):
            positions = "".join(f"<li>{_location(row)}</li>" for row in sample)
            notes += f"<details><summary>読取位置の例</summary><ul>{positions}</ul></details>"
        listing += (
            f"<li><code>{_text(entry['path'])}</code>　{state}　{_text(reason)}{count}{notes}</li>"
        )
    details = (
        f"<details><summary>一覧と理由</summary><ul>{listing}</ul></details>" if listing else ""
    )
    limits = manifest.get("limit_counts") or _limits(manifest)
    warning = ""
    if limits or counts.get("unreadable") or counts.get("partial"):
        labels = "、".join(f"{LIMITS[k]} {_text(limits[k])}件" for k in LIMITS if k in limits)
        hint = (
            "一覧で位置と理由を確認してください。"
            if listing
            else "位置はローカル版で確認してください。"
        )
        warning = f'<p class="warning"><b>未処理範囲あり</b>　{labels}　{hint}</p>'
    if unsupported:
        names = "、".join(f"<code>{_text(path)}</code>" for path in unsupported[:2])
        if len(unsupported) > 2:
            names += f" ほか{len(unsupported) - 2}件"
        note = "試験結果の照合ではソースの内容を確認できません。" if has_tests else ""
        warning += f"<p>本文の解析対象外　{names}　{note}</p>"
    return f'<section class="scope"><h2>読取範囲</h2><div>{chips}</div>{warning}{details}</section>'


def _impact(report):
    counts = report.get("impact_counts") or _impact_counts(report)
    if not counts:
        return ""
    data = report.get("impact", {})
    labels = dict(IMPACT)
    if data.get("mode") != "incremental":
        labels["packages"] = "検査対象パッケージ"
    chips = "".join(
        f"<span>{label} <b>{_text(counts[k])}</b></span>" for k, label in labels.items()
    )
    heading = "検査の影響範囲"
    details = ""
    if data:
        mode = "差分検査" if data["mode"] == "incremental" else "全件検査"
        reason = data["reason"]
        heading = f"{mode}　<small>{_text(IMPACT_REASONS.get(reason, reason))}</small>"
        entries = []
        for key, label in labels.items():
            if not (items := data.get(key)):
                continue
            if key == "moved":
                items = [f"{pair['from']} → {pair['to']}" for pair in items]
            entries.append(f"<dt>{label}</dt><dd>{'、'.join(map(_text, items))}</dd>")
        if dependencies := data.get("dependencies"):
            for package, paths in dependencies.items():
                items = "、".join(map(_text, paths)) or "指定なし"
                entries.append(f"<dt>共通資料　{_text(package)}</dt><dd>{items}</dd>")
        if entries:
            details = (
                f"<details><summary>対象と依存関係</summary><dl>{''.join(entries)}</dl></details>"
            )
    return f'<section class="scope impact"><h2>{heading}</h2><div>{chips}</div>{details}</section>'


def _ci(report):
    jobs = report.get("ci_jobs", [])
    count = report.get("ci_job_count") or _job_count(jobs)
    if not count:
        return ""
    details = []
    for job in jobs:
        head = "PR元" if job["event"] == "pull_request" else "実行元"
        fields = (
            ("repository", "リポジトリ"),
            ("event", "イベント"),
            ("run_id", "実行ID"),
            ("job_id", "ジョブID"),
            ("step", "ステップ"),
            ("status", "状態"),
            ("conclusion", "結果"),
            ("head_sha", head),
            ("merge_sha", "マージ候補"),
            ("tested_sha", "試験対象"),
        )
        metadata = "".join(
            f"<dt>{label}</dt><dd>{_text(job[key])}</dd>" for key, label in fields if key in job
        )
        reason = job.get("reason", "")
        step = f"　ステップ {_text(job['step'])}" if "step" in job else ""
        details.append(
            f"<details><summary><b>{_text(job['ci_job'])}</b>　試行 {_text(job['attempt'])}"
            f"{step}　個別結果 {_text(job['records'])}件　{_text(REASONS.get(reason, reason))}</summary>"
            f"<dl>{metadata}</dl></details>"
        )
    return (
        f'<section class="jobs"><h2>GitHub Actions　{_text(count)}ジョブ</h2>'
        f"<p>試験対象と個別結果を照合します。ジョブの成功だけでは加算しません。</p>{''.join(details)}</section>"
    )


def _changes(report):
    changes = report.get("changes")
    if not changes:
        return ""
    heading = "計画の縮小あり" if changes.get("removed") else "前回からの変更"
    rows = []
    for k, label in CHANGES.items():
        if k == "reconfirm" and not changes.get(k):
            continue
        value = changes.get(k, [])
        if isinstance(value, list):
            value = "、".join(map(str, value)) or "なし"
        rows.append(f"<li>{label}　{_text(value)}</li>")
    return (
        f"<section><h2>{heading}</h2><p>{_text(changes.get('reason', ''))}</p>"
        f"<ul>{''.join(rows)}</ul></section>"
    )


def _findings(report):
    rows = []
    status = {
        "out_of_scope": "確認範囲外。参照先の有無は未確認です",
        "present": "範囲内に存在",
        "external": "外部参照・未確認",
        "missing": "範囲内で未発見",
    }
    for finding in report["manifest"].get("findings", []):
        if finding["kind"] == "reference":
            label = f"参照先　{_text(finding.get('reference', ''))}"
            note = status.get(finding.get("status"), "参照範囲を確認")
        else:
            label, note = "仮記入候補", "記入内容を確認"
        rows.append(
            f"<li><code>{_text(finding['path'])}　{_text(finding['line'])}行目</code>"
            f"<b>{label}</b><span>{note}</span></li>"
        )
    n = report.get("finding_count", len(rows))
    if not n and report["status"] != "no_plan":
        return ""
    return (
        f"<section><h2>参照と仮記入候補　{_text(n)}件</h2>"
        "<p>候補の箇所を確認し、必要に応じて参照先を検査範囲に含めてください。</p>"
        f'<ul class="rows">{"".join(rows)}</ul></section>'
    )


def _work_locations(item):
    # Show the principal locations before the detail disclosure. Keep context in the detail.
    entries = [s for s in item.get("sources", []) if "." not in s.get("field", "")]
    if not entries:
        return ""
    return f'<small class="sources">{"<br>".join(_location(s) for s in entries[:2])}</small>'


def _comparison(item):
    """Contrast one example of each mismatch without inferring version chronology."""
    notes = []
    for reason, field, label in (
        ("WRONG_SCOPE", "scope", "必要な範囲"),
        ("WRONG_TARGET", "target", "今回の版"),
    ):
        expected = item.get("scope", ".") if field == "scope" else item["next"].get("target")
        if not expected:
            continue
        actual = next(
            (
                r[field]
                for r in item.get("excluded", [])
                if r.get("reason") == reason and r.get(field)
            ),
            None,
        )
        if actual and actual != expected:
            if field == "target":
                if actual[:12] == expected[:12]:
                    continue
                expected, actual = expected[:12], actual[:12]
            if field == "scope":
                notes.append(
                    f"<b>{_text(expected)}</b> 用の条件では <code>{_text(actual)}</code> の記録を除外"
                )
            else:
                notes.append(
                    f"{label} <b>{_text(expected)}</b> ／ 除外例 <code>{_text(actual)}</code>"
                )
    if item["next"]["action"] == "request_review" and item.get("reviewer_role"):
        origin = item["next"].get("role")
        requester = f"<b>依頼元　{_text(origin)}</b>　→　" if origin else ""
        notes.append(f"{requester}依頼先（確認者の役割）　{_text(item['reviewer_role'])}")
    return f'<small class="sources">{"<br>".join(notes)}</small>' if notes else ""


def _actions(indexed):
    """Group by work unit. Only generated numeric selectors enter the stylesheet."""
    groups = {}
    for index, item in indexed:
        if item["state"] == "satisfied":
            continue
        task = item["next"]
        key = (task.get("role"), task.get("action"))
        groups.setdefault(key, []).append((index, item))
    if not groups:
        return "", ""

    roles = {role: i for i, role in enumerate(dict.fromkeys(role for role, _ in groups if role))}
    reasons = {
        code: n
        for n, code in enumerate(
            dict.fromkeys(
                code for group in groups.values() for _, item in group for code in _codes(item)
            )
        )
    }
    filters, css, cards = [], [], []
    for prefix, label, options in (("role", "担当", roles), ("why", "理由", reasons)):
        if len(options) < 2:
            continue
        controls = ['<option value="">すべて</option>']
        for value, n in options.items():
            token = f"{prefix}{n}"
            name = REASONS.get(value, value) if prefix == "why" else value
            controls.append(f'<option value="{token}">{_text(name)}</option>')
            match = f'.tasks:has(option[value="{token}"]:checked)'
            css.append(
                f"{match} article:not(:has(.{token})),{match} li:not(.{token}){{display:none}}"
            )
        filters.append(f"<label>{label} <select>{''.join(controls)}</select></label>")

    for (role, action), group in groups.items():
        rows = []
        for n, item in group:
            codes = _codes(item)
            tags = " ".join(f"why{reasons[c]}" for c in codes)
            reasons_text = "・".join(REASONS.get(c, c) for c in codes)
            unknown = dict.fromkeys(
                r["result"] for r in item.get("excluded", []) if r.get("reason") == "UNKNOWN_RESULT"
            )
            if unknown:
                reasons_text += f"（{'、'.join(unknown)}）"
            state = STATES[item["state"]]
            rows.append(
                f'<li class="role{roles.get(role, "")} {tags}"><div><a href="#item{n}">'
                f"{_text(item['id'])}</a>{_context(item)}</div><b>{state}{_difference(item)}</b>"
                f"<span>{_text(reasons_text)}</span>{_comparison(item)}{_work_locations(item)}</li>"
            )
        name = _text(ACTIONS.get(action, action))
        if action == "request_review" and role:
            role = f"依頼元　{role}"
        cards.append(
            f"<article><h3><span>{_text(role or '担当')}</span>{name}</h3>"
            f'<ul class="rows">{"".join(rows)}</ul></article>'
        )
    count = sum(map(len, groups.values()))
    steps = ""
    actions = {action for _, action in groups}
    if {"review_amount", "request_review"} <= actions:
        steps = (
            '<p class="workflow"><b>訂正とレビューの順序</b>　金額の根拠を調べて訂正先を決めます。訂正した場合は、'
            "導入担当が訂正後の資料一式を新しい版として固定し、金額を再照合します。"
            "続いて確認者がその版をレビューし、導入担当が確認記録を再照合します。</p>"
        )
    return (
        "@media screen {" + "".join(css) + "}",
        (
            '<section class="tasks"><div class="title">'
            f"<h2>次の作業　対象 {count}件</h2>{''.join(filters)}</div>{steps}{''.join(cards)}</section>"
        ),
    )


def _traces(report, indexed):
    anchors = {}
    for n, item in indexed:
        if item.get("rule", "test") == "test":
            for scope in (None, item.get("scope", ".")):
                anchors.setdefault((item["id"], scope), []).append(_item_link(n, item))
    rows = []
    for trace in report.get("traces", []):
        links = " → ".join(map(_text, trace.get("links") or [trace["id"]]))
        tests = []
        scope = trace.get("scope")
        for test in trace.get("tests", []):
            tests.extend(anchors.get((test, scope), [_text(test)]))
        label = "確定" if trace["status"] == "confirmed" else "未確定"
        if scope:
            label += f"　範囲 {_text(scope)}"
        rows.append(f"<li>{label}　{links}　{' ・ '.join(tests)}{_details('対応位置', trace)}</li>")
    unmapped = report.get("unmapped", [])
    count = report.get("unmapped_count", len(unmapped))
    if not rows and not count:
        return ""
    return (
        f"<section><h2>要件から試験まで</h2><ul>{''.join(rows)}</ul>"
        f"<p>対応先が未確定の要件 {_text(count)}件　{'、'.join(map(_text, unmapped))}</p></section>"
    )


def _records(item):
    captions = {"success": "成功", "failure": "失敗", "error": "エラー", "skipped": "スキップ"}
    rows = []
    for field, label in (("accepted", "採用"), ("excluded", "除外")):
        for record in item.get(field, []):
            name = record["record"]
            if "decision" in record:
                name = f"記録ID {name}"
                decision = {"accepted": "確認済み", "rejected": "指摘あり"}[record["decision"]]
                reviewer = _text(record["reviewer"])
                role = _text(record["reviewer_role"])
                stamp = _text(record["timestamp"])
                version = _text(record["target"][:12])
                result = f"{decision}　{role} / {reviewer}　{stamp}　対象版 {version}"
            else:
                raw = record.get("result", "")
                result = _text(captions.get(raw, raw))
                if record.get("format") == "generic":
                    result += f"　{_context(record)}　試行 {_text(record['attempt'])}"
            reason = record.get("reason", "")
            message = REASONS.get(reason, reason)
            rows.append(f"<li>{label}　<code>{_text(name)}</code>　{result}　{_text(message)}</li>")
    return f"<ul>{''.join(rows)}</ul>" if rows else ""


def _context(item):
    rules = {
        "business.equal": "値の照合",
        "business.order": "日付の順序",
        "business.filled": "記入確認",
        "business.amount": "金額照合",
        "review": "レビュー",
    }
    parts = []
    if rule := rules.get(item.get("rule")):
        parts.append(rule)
    if item.get("format") == "generic":
        parts.append(f"汎用JSON　{_text(item['test'])}")
    if language := item.get("language"):
        parts.append(_text(language))
    if job := item.get("ci_job"):
        parts.append(f"ジョブ {_text(job)}")
    if item.get("environment", "default") != "default":
        parts.append(f"環境 {_text(item['environment'])}")
    if item.get("scope", ".") != ".":
        parts.insert(0, f"<b>範囲 {_text(item['scope'])}</b>")
    if item.get("parameters"):
        params = json.dumps(item["parameters"], ensure_ascii=False, sort_keys=True)
        parts.append(f"引数 {_text(params)}")
    return f" <small>{' ・ '.join(parts)}</small>" if parts else ""


def _evidence(indexed):
    if not indexed:
        return
    total = sum(len(item.get(key, ())) for _, item in indexed for key in ("accepted", "excluded"))
    compact = total > 5000 or len(indexed) > 5000
    yield "<section><h2>項目ごとの判定と証跡</h2>"
    if compact:
        yield "<p>一覧には判定と採否件数を表示します。全履歴は末尾の判定データ全文で確認できます。</p>"
    for n, item in indexed:
        state = STATES[item["state"]]
        kind = "必須" if item.get("required", True) else "任意"
        reasons = "・".join(REASONS.get(c, c) for c in _codes(item))
        accepted = item.get("accepted_count", len(item.get("accepted", [])))
        excluded = item.get("excluded_count", len(item.get("excluded", [])))
        role = item["next"].get("role")
        label = ACTIONS.get(item["next"]["action"], "要確認")
        if reasons and item["state"] == "satisfied" and excluded:
            reasons = f"除外理由　{reasons}"
        if "DUPLICATE" in _codes(item) and item["state"] == "satisfied":
            label = "重複分の再試験は不要です"
        if role:
            prefix = "依頼元　" if item["next"]["action"] == "request_review" else ""
            label = f"{prefix}{_text(role)}　{label}"
        if reviewer := item.get("reviewer_role"):
            label += f"　必要な確認者の役割　{_text(reviewer)}"
        history = "" if compact else _records(item) + _details("位置と実行情報", item)
        yield (
            f'<details id="item{n}"><summary><b>{_text(item["id"])}</b>{_context(item)}　{kind}　'
            f"{state}{_difference(item)}　採用 {_text(accepted)}・除外 {_text(excluded)}　{_text(reasons)}</summary>"
            f"<p>{label}　{' → '.join(map(_text, item.get('links', [])))}</p>"
            f"{_positions(item)}{history}</details>"
        )
    yield "</section>"


def chunks(report: dict, *, data=None) -> Iterator[str]:
    """Serialize the same projection used for report.json without fetching resources."""
    indexed = list(enumerate(report.get("items", [])))
    filters, actions = _actions(indexed)
    css = files(__package__).joinpath("reports.css").read_text(encoding="utf-8")
    css += filters
    style_hash = base64.b64encode(hashlib.sha256(css.encode()).digest()).decode("ascii")
    exceptions = report.get("exceptions", [])
    count = report.get("exception_count", len(exceptions))
    note = ""
    if count:
        note = f"適用外・適用保留 {count}件"
        note = _details(note, exceptions) if exceptions else f"<p>{_text(note)}</p>"
    if unmatched := report.get("unmatched_records"):
        heading = f"計画に対応しない記録 {len(unmatched)}件"
        if len(unmatched) > 5000:
            note += f"<p>{heading}。全件を判定データ全文に収録しています。</p>"
        else:
            note += _details(heading, unmatched)
    if note:
        note = f"<section>{note}</section>"
    hint = ""
    if report["status"] not in ("no_plan", "no_items"):
        hint = (
            "<p><code>check</code> に試験記録は <code>--evidence</code>、共通 JSON は <code>--results</code>、"
            "GitHub Actions は <code>--actions</code>、レビュー記録は <code>--review</code> で指定できます。"
            "原本を変更した場合は <code>lock</code> で対象版を固定し直してください。</p>"
        )
    yield f"""<!doctype html>
<html lang="ja"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'none'; style-src 'sha256-{style_hash}'; base-uri 'none'; form-action 'none'">
<meta name="referrer" content="no-referrer">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Vicugna Inspector · 検査結果</title><style>{css}</style></head>
<body>{_summary(report)}{_exclusions(indexed)}
{_scope(report["manifest"], any(item.get("rule") == "test" for _, item in indexed))}{_impact(report)}{_ci(report)}{_changes(report)}{note}{actions}
{_traces(report, indexed)}"""
    yield from _evidence(indexed)
    yield _findings(report)
    yield f"<section>{hint}<details><summary>判定データ全文 · JSON</summary><pre>"
    for piece in json_chunks(report) if data is None else data:
        yield escape(piece, quote=False)
    yield """</pre></details></section>
<footer>探索や照合の完了は、品質保証や正式承認を意味しません。</footer>
</main></body></html>"""


def render(report: dict) -> str:
    return "".join(chunks(report))
