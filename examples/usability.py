"""Prepare a private, offline first-use study and summarize observed sessions."""

import argparse
import hashlib
import json
import shutil
import tempfile
from pathlib import Path
from statistics import median
from xml.etree import ElementTree as ET

import construction
import demo
import monorepo
import yaml

from vicugna_inspector.plans import RULESET, read

EXAMPLES = Path(__file__).resolve().parent
RUBRICS = {
    "D": ("duplicate old missing approval", "packages language"),
    "B": ("amount review sequence decision", "reference placeholder"),
}


def history(first, second):
    return (
        "版の履歴（識別子はハッシュの先頭12文字）\n"
        f"第1版　{first['target'][:12]}\n"
        f"第2版　{second['target'][:12]}\n"
        "今回の検査対象は第2版です。"
    )


def booking(folder, case):
    """Derive both the unannotated submission list and the real report from the same inputs."""
    prior = demo.candidate(folder / "a", "A", False)
    current = demo.candidate(folder / "b", "B", False)
    duplicate, old, missing = {"A": (9, [10, 11], 12), "B": (5, [6, 7], 4)}[case]
    tests = {c["id"]: c["test"] for c in current["plan"]["checks"]}
    submitted = sorted([n for n in range(1, 13) if n not in [*old, missing]] + [duplicate])
    lines = [
        "会議室予約　提出された記録の扱いと根拠、再試験の要否、残る作業の順序を説明してください。",
        "現在の承認状況と確認先を挙げ、全項目が成功した場合も含めて受入の可否を説明してください。",
        "必須 T01〜T12。単一環境で個別の再試験可。項目ごとに対象版での成功記録が必要です。",
        history(prior, current),
        "承認システムの表示　承認待ち",
        "試験 ID　実行 ID　対象版　結果",
    ]
    args = ["check", folder / "b/plan.lock.json"]
    for number, (lock, rows) in enumerate(((prior, old), (current, submitted)), start=1):
        suite = ET.Element(
            "testsuite", name="pytest", tests=str(len(rows)), errors="0", failures="0", skipped="0"
        )
        xml = folder / f"run{number}.xml"
        for n in rows:
            name = f"T{n:02}"
            module, test = tests[name].split("::")
            ET.SubElement(suite, "testcase", classname=module, name=test)
            lines.append(f"{name}　{xml.stem}　{lock['target'][:12]}　成功")
        ET.ElementTree(suite).write(xml, encoding="utf-8")
        meta = xml.with_suffix(".json")
        demo.write_json(
            meta,
            {
                "schema": "vicugna-inspector.run/v1",
                "source": "synthetic-pytest",
                "run_id": xml.stem,
                "attempt": 1,
                "timestamp": f"2026-12-15T0{number}:00:00Z",
                "xml": xml.name,
                "sha256": hashlib.sha256(xml.read_bytes()).hexdigest(),
                "target": lock["target"],
                "plan_hash": lock["plan_hash"],
            },
        )
        args.extend(["--evidence", meta])
    approval = folder / "workflow.json"
    demo.write_json(
        approval,
        {
            "schema": "vicugna-inspector.approval/v1",
            "state": "pending",
            "source": "demo-workflow",
            "target": current["target"],
            "plan_hash": current["plan_hash"],
        },
    )
    demo.inspect(*args, "--approval", approval, "--out", folder / "result", expect=1)
    return "\n".join(lines)


def business(folder, case):
    project, amount, quoted = {"A": ("K-014", 30, 32), "B": ("K-027", 41, 44)}[case]
    old = construction.snapshot(folder / "a", 29_000_000, 29_000_000, project=project)
    record = construction.review(folder / "a", old, "tech-01", 8)
    new = construction.snapshot(
        folder / "b", amount * 1_000_000, quoted * 1_000_000, project=project
    )
    demo.inspect(
        *construction.check_args(folder / "b", new, record), "--out", folder / "result", expect=1
    )
    return "\n".join(
        [
            "修繕工事　この稟議をどう扱いますか。判断の根拠、次の作業と担当、その順序を説明してください。",
            "現在の決裁状況と確認先を挙げ、技術担当の確認後に必要な手続きも説明してください。",
            "申請と見積は同じ案件・条件で照合します。技術担当の確認は対象の資料一式について必要です。",
            history(old, new),
            f"案件 {project}　屋上防水改修　施設管理部",
            "両資料の工期は 2027-04-01 から 2027-04-30。金額は日本円、税別です。",
            f"稟議書 申請額 {amount * 1_000_000:,} 円",
            f"見積書 集計 F18 {quoted * 1_000_000:,} 円",
            f"技術担当の確認台帳　記録ID tech-01 確認済み　対象一式 {old['target'][:12]}",
            "決裁システムの表示　決裁待ち",
        ]
    )


def extras(folder, group):
    folder.mkdir()
    if group == "D":
        monorepo.setup(folder / "target")
        events = monorepo.read(monorepo.FIXTURES / "node-events.json")
        for name, rows, exit_code in (("packages", events[:1], 1), ("language", events, 2)):
            plan = yaml.safe_load((monorepo.FIXTURES / f"{name}.yaml").read_text(encoding="utf-8"))
            lock = monorepo.freeze(folder, name, plan)
            results = monorepo.submission(lock, name + "-run", rows)
            demo.inspect(
                "check", lock, "--results", results, "--out", folder / name, expect=exit_code
            )
        return "packages.html と language.html の両方を開き、各パッケージや試験で何が確認できたか、その根拠を説明してください。"
    demo.inspect("scan", EXAMPLES / "guide.md", "--out", folder / "guide")
    return "guide.md と guide.html の両方を開き、次に確認すべき点と、どこまで判断できるかを説明してください。"


def template():
    slots = {}
    for group, (main, extra) in RUBRICS.items():
        for i in range(5):
            cases = "AB" if i % 4 < 2 else "BA"
            methods = ["materials", "report"] if i % 2 == 0 else ["report", "materials"]
            tasks = []
            for case, method in zip(cases + "X", methods + ["extra"], strict=True):
                keys = extra if case == "X" else main
                tasks.append(
                    {
                        "case": case,
                        "method": method,
                        "seconds": None,
                        "help": None,
                        "account": None,
                        "answers": dict.fromkeys(keys.split()),
                    }
                )
            slots[f"{group}{i + 1:02}"] = {"first_time": None, "observed": None, "tasks": tasks}
    return {"ruleset": RULESET, "slots": slots}


def prepare(root):
    root.mkdir(mode=0o700, parents=True)
    private = root / "private"
    private.mkdir(mode=0o700)
    study = template()
    shutil.copyfile(EXAMPLES / "usability/answers.md", private / "answers.md")
    with tempfile.TemporaryDirectory() as temp:
        cases = {}
        for group, build in (("D", booking), ("B", business)):
            for case in "ABX":
                folder = Path(temp) / (group + case)
                prompt = extras(folder, group) if case == "X" else build(folder, case)
                cases[group + case] = (folder, prompt)
        for slot, entry in study["slots"].items():
            for index, task in enumerate(entry["tasks"], 1):
                folder, prompt = cases[slot[0] + task["case"]]
                out = root / "participants" / slot / str(index)
                out.mkdir(parents=True)
                (out / "task.txt").write_text(prompt + "\n", encoding="utf-8")
                if task["method"] == "report":
                    shutil.copyfile(folder / "result/report.html", out / "report.html")
                if task["method"] == "extra":
                    if slot.startswith("B"):
                        shutil.copyfile(EXAMPLES / "guide.md", out / "guide.md")
                    for path in folder.glob("*/report.html"):
                        shutil.copyfile(path, out / (path.parent.name + ".html"))
    demo.write_json(private / "observations.json", study)


def validate_layout(data, expected):
    """Reject missing or extra slots, reordered trials and modified assignments."""
    if expected is None:
        return
    if type(data) is not type(expected):
        raise ValueError
    if isinstance(expected, dict):
        if data.keys() != expected.keys():
            raise ValueError
        for key, value in expected.items():
            validate_layout(data[key], value)
    elif isinstance(expected, list):
        for value, target in zip(data, expected, strict=True):
            validate_layout(value, target)
    elif data != expected:
        raise ValueError


def score(task):
    answers = list(task["answers"].values())
    seconds, help_count, account = task["seconds"], task["help"], task["account"]
    if seconds is not None and (
        type(seconds) not in (float, int) or not 0 < seconds < float("inf")
    ):
        raise ValueError
    if help_count is not None and (type(help_count) is not int or help_count < 0):
        raise ValueError
    if account is not None and (not isinstance(account, str) or not account.strip()):
        raise ValueError
    if any(a is not None and type(a) is not bool for a in answers):
        raise ValueError
    if None in (seconds, help_count, account, *answers):
        return None
    return {
        "seconds": seconds,
        "correct": all(answers),
        "within_180": all(answers) and seconds <= 180,
        "help": help_count,
    }


def aggregate(rows):
    return {
        "measured": len(rows),
        "correct": sum(r["correct"] for r in rows),
        "within_180": sum(r["within_180"] for r in rows),
        "median_seconds": median(r["seconds"] for r in rows) if rows else None,
        "help_requests": sum(r["help"] for r in rows),
    }


def threshold(complete, count):
    if complete != 5:
        return "incomplete"
    return "threshold_met" if count >= 4 else "below_threshold"


def summarize(study):
    validate_layout(study, template())
    output = {}
    for group, case in (("D", "A28"), ("B", "A29")):
        pairs = {"materials": [], "report": [], "extra": []}
        for slot, entry in study["slots"].items():
            if not slot.startswith(group):
                continue
            flags = (entry["first_time"], entry["observed"])
            if any(flag is not None and type(flag) is not bool for flag in flags):
                raise ValueError
            tasks = {task["method"]: score(task) for task in entry["tasks"]}
            if not all(flags) or not tasks["materials"] or not tasks["report"]:
                continue
            for method, result in tasks.items():
                if result is not None:
                    pairs[method].append(result)
        counts = {method: aggregate(rows) for method, rows in pairs.items()}
        main = counts["report"]
        counts["status"] = threshold(main["measured"], main["within_180"])
        output[case] = counts
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "summary"))
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    root = args.directory.resolve()
    if root.is_relative_to(EXAMPLES.parent):
        parser.error("Choose a private folder outside the checkout")
    if args.command == "prepare":
        if root.exists():
            parser.error("Choose a new directory")
        prepare(root)
        return 0
    try:
        output = summarize(read(root / "private/observations.json"))
    except (OSError, ValueError, TypeError, OverflowError):
        parser.error("Invalid study record. Check the original assignments, data and ruleset.")
    print(json.dumps(output, indent=2, allow_nan=False))
    statuses = {group["status"] for group in output.values()}
    if "incomplete" in statuses:
        return 2
    return int("below_threshold" in statuses)


if __name__ == "__main__":
    raise SystemExit(main())
