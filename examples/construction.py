"""Generate synthetic Office documents and replay technical reviews offline."""

import argparse
import json
import shutil
from pathlib import Path
from zipfile import ZipFile, ZipInfo

from demo import inspect, write_json

PLAN = Path(__file__).with_name("construction") / "plan.yaml"
NS = "http://schemas.openxmlformats.org"
REL = f"{NS}/officeDocument/2006/relationships"
MIME = "application/vnd.openxmlformats-officedocument."
FIELDS = [
    ("工期", "2027-04-01/2027-04-30"),
    ("通貨", "JPY"),
    ("税区分", "税別"),
    ("工事範囲", "屋上防水改修"),
]


def relationships(kind, targets):
    links = "".join(
        f'<Relationship Id="rId{i}" Type="{REL}/{kind}" Target="{target}"/>'
        for i, target in enumerate(targets, start=1)
    )
    return f'<Relationships xmlns="{NS}/package/2006/relationships">{links}</Relationships>'


def package(path, parts, types):
    """Create minimal, reproducible OPC packages with no external relationships."""
    overrides = "".join(
        f'<Override PartName="/{name}" ContentType="{MIME}{kind}+xml"/>'
        for name, kind in types.items()
    )
    parts["[Content_Types].xml"] = (
        f'<Types xmlns="{NS}/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        f"{overrides}</Types>"
    )
    parts["_rels/.rels"] = relationships("officeDocument", [next(iter(types))])
    with ZipFile(path, "x") as archive:
        for name, content in parts.items():
            # Fixed timestamps ensure the unchanged quotation keeps its digest.
            archive.writestr(ZipInfo(name), content.encode("utf-8"))


def request(path, amount, *, project="K-014"):
    fields = [
        ("案件番号", project),
        *FIELDS,
        ("工期開始", "2027-04-01"),
        ("工期終了", "2027-04-30"),
        ("担当部署", "施設管理部"),
        ("申請額", amount),
    ]
    rows = "".join(
        f"<w:tr><w:tc><w:p><w:r><w:t>{name}</w:t></w:r></w:p></w:tc>"
        f"<w:tc><w:p><w:r><w:t>{value}</w:t></w:r></w:p></w:tc></w:tr>"
        for name, value in fields
    )
    document = (
        f'<w:document xmlns:w="{NS}/wordprocessingml/2006/main"><w:body>'
        "<w:p><w:r><w:t>修繕工事 稟議書</w:t></w:r></w:p>"
        '<w:tbl><w:tblPr><w:tblW w:w="8400" w:type="dxa"/></w:tblPr>'
        '<w:tblGrid><w:gridCol w:w="2500"/><w:gridCol w:w="5900"/></w:tblGrid>'
        f"{rows}</w:tbl></w:body></w:document>"
    )
    package(
        path,
        {"word/document.xml": document},
        {"word/document.xml": "wordprocessingml.document.main"},
    )


def quote(path, amount, *, project="K-014"):
    main = f"{NS}/spreadsheetml/2006/main"
    cover = "".join(
        f'<row r="{i}"><c r="A{i}" t="inlineStr"><is><t>{label}</t></is></c>'
        f'<c r="B{i}" t="inlineStr"><is><t>{value}</t></is></c></row>'
        for i, (label, value) in enumerate([("案件番号", project), *FIELDS], start=4)
    )
    total = (
        '<row r="18"><c r="E18" t="inlineStr"><is><t>見積額</t></is></c>'
        f'<c r="F18"><v>{amount}</v></c></row>'
    )
    sheets = ["worksheets/sheet1.xml", "worksheets/sheet2.xml"]
    parts = {
        "xl/workbook.xml": (
            f'<workbook xmlns="{main}" xmlns:r="{REL}"><sheets>'
            '<sheet name="表紙" sheetId="1" r:id="rId1"/>'
            '<sheet name="集計" sheetId="2" r:id="rId2"/></sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": relationships("worksheet", sheets),
    }
    types = {"xl/workbook.xml": "spreadsheetml.sheet.main"}
    for sheet, data in zip(sheets, (cover, total)):
        parts["xl/" + sheet] = (
            f'<worksheet xmlns="{main}"><cols><col min="1" max="6" width="24" customWidth="1"/>'
            f"</cols><sheetData>{data}</sheetData></worksheet>"
        )
        types["xl/" + sheet] = "spreadsheetml.worksheet"
    package(path, parts, types)


def snapshot(folder, amount, quoted=32_000_000, *, project="K-014"):
    target = folder / "target"
    target.mkdir(parents=True)
    request(target / "request.docx", amount, project=project)
    quote(target / "quote.xlsx", quoted, project=project)
    shutil.copyfile(PLAN, folder / "plan.yaml")
    lock = folder / "plan.lock.json"
    inspect("lock", folder / "plan.yaml", "--out", lock)
    return json.loads(lock.read_text(encoding="utf-8"))


def review(folder, lock, record, hour):
    path = folder / "review.json"
    write_json(
        path,
        {
            "schema": "vicugna-inspector.review/v1",
            "record": record,
            "check_id": "C05",
            "source": "demo-review",
            "reviewer": "reviewer-01",
            "reviewer_role": "technical",
            "decision": "accepted",
            "timestamp": f"2026-12-15T{hour:02}:00:00Z",
            "files": {f["path"]: f["sha256"] for f in lock["manifest"]["files"]},
            "target": lock["target"],
            "plan_hash": lock["plan_hash"],
        },
    )
    return path


def check_args(folder, lock, prior):
    approval = folder / "decision.json"
    write_json(
        approval,
        {
            "schema": "vicugna-inspector.approval/v1",
            "kind": "decision",
            "source": "demo-workflow",
            "state": "pending",
            "target": lock["target"],
            "plan_hash": lock["plan_hash"],
        },
    )
    return ["check", folder / "plan.lock.json", "--approval", approval, "--review", prior]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new output directory")
    output = parser.parse_args().output.resolve()
    if output.exists():
        parser.error("Choose a new directory. Existing outputs are preserved.")
    output.mkdir(parents=True)
    prior = output / "versions/prior"
    initial = output / "versions/initial"
    corrected = output / "versions/corrected"

    old = review(prior, snapshot(prior, 29_000_000, 29_000_000), "tech-01", 8)
    first = check_args(initial, snapshot(initial, 30_000_000), old)
    inspect(*first, "--out", output / "initial", expect=1)

    amended = snapshot(corrected, 32_000_000)
    second = check_args(corrected, amended, old)
    inspect(
        *second,
        "--previous",
        output / "initial/report.json",
        "--out",
        output / "corrected",
        expect=1,
    )
    new = review(corrected, amended, "tech-02", 10)
    inspect(
        *second,
        "--review",
        new,
        "--previous",
        output / "corrected/report.json",
        "--out",
        output / "final",
    )
    for phase in ("initial", "corrected", "final"):
        print(output / phase / "report.html")


if __name__ == "__main__":
    main()
