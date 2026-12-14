"""D07/D10 against real UTF-8 documents and explicit, external bindings."""

import pytest

from vicugna_inspector import rules, sources


def inspect(root, rule, complete=True, **fields):
    check = {"id": "C", "rule": rule, **fields}
    rules.validate(check)
    return rules.evaluate(check, *sources.discover(root), complete)


def test_spec_guide_after_lock(tmp_path):
    (tmp_path / "guide.md").write_text(
        "# 必要書類\n[別紙](appendix-1.pdf)\n担当者： TBD \n", encoding="utf-8"
    )
    (tmp_path / "appendix-1.pdf").write_bytes(b"synthetic")
    guide = {"path": "guide.md"}
    exists = inspect(tmp_path, "file.exists", path="appendix-1.pdf")
    filled = inspect(
        tmp_path, "field.filled", source={**guide, "label": "担当者"}, reject=["TBD", "未定"]
    )
    assert exists["state"] == "satisfied"
    assert filled["state"] == "mismatch"
    assert filled["reasons"] == ["VALUE_MISMATCH"]
    assert filled["source"]["line"] == 3
    assert filled["next"]["role"] == "author"
    assert filled["accepted"] == []
    for rule, source, expected_line in [
        ("heading.exists", {**guide, "heading": "必要書類"}, 1),
        ("link.exists", {**guide, "reference": "appendix-1.pdf"}, 2),
    ]:
        item = inspect(tmp_path, rule, source=source)
        assert item["state"] == "satisfied"
        assert item["source"]["line"] == expected_line
        assert item["source"]["sha256"] == filled["source"]["sha256"]


@pytest.mark.parametrize(
    "text,state",
    [
        ("Owner: M\n", "satisfied"),
        ("担当者：　\n", "mismatch"),
        ("", "mismatch"),
        ("担当者： N\nOwner: M\n", "review"),
    ],
)
def test_field_aliases(tmp_path, text, state):
    (tmp_path / "doc.txt").write_text(text, encoding="utf-8")
    source = {"path": "doc.txt", "label": "担当者", "aliases": ["Owner"]}
    assert inspect(tmp_path, "field.filled", source=source)["state"] == state


def test_incomplete_link_and_file(tmp_path):
    path = tmp_path / "doc.md"
    path.write_text("[1](missing.txt)", encoding="utf-8")
    source = {"path": "doc.md", "reference": "missing.txt"}
    assert inspect(tmp_path, "link.exists", source=source)["state"] == "mismatch"
    assert inspect(path, "link.exists", source=source)["state"] == "indeterminate"
    assert inspect(tmp_path, "file.exists", path="missing.txt")["state"] == "mismatch"
    assert inspect(tmp_path, "file.exists", False, path="missing.txt")["state"] == "indeterminate"
    excluded = sources.discover(tmp_path, exclude=["secret"])
    check = {"rule": "file.exists", "id": "C", "path": "secret/doc.md"}
    assert rules.evaluate(check, *excluded, True)["reasons"] == ["OUT_OF_SCOPE"]


def test_json_pointer_types_and_no_coercion(tmp_path):
    (tmp_path / "data.json").write_text('{"a/b": [{"~":true}], "limit":2}', encoding="utf-8")
    nested = {"path": "data.json", "pointer": "/a~1b/0/~0"}
    assert (
        inspect(tmp_path, "value.check", source=nested, type="boolean", equals=True)["state"]
        == "satisfied"
    )
    assert inspect(tmp_path, "value.check", source=nested, enum=[1])["reasons"] == [
        "VALUE_MISMATCH"
    ]
    assert inspect(tmp_path, "value.check", source=nested, type="number")["reasons"] == [
        "TYPE_MISMATCH"
    ]
    missing = {**nested, "pointer": "/a~1b/1"}
    assert inspect(tmp_path, "value.check", source=missing)["reasons"] == ["MISSING_KEY"]
    source = {"path": "data.json", "key": "limit"}
    assert (
        inspect(tmp_path, "value.check", source=source, enum=[1, 2], type="integer")["state"]
        == "satisfied"
    )


@pytest.mark.parametrize(
    "data,reason",
    [
        ("- id: aa\n- id: bb", None),
        ("- id: aa\n- id: aa", "DUPLICATE_ID"),
        ("- id: aa\n- name: aa", "INVALID_ID"),
        ("[]", "EMPTY"),
        ("- id: aa\n  id: bb", "UNREADABLE"),
    ],
)
def test_yaml_ids(tmp_path, data, reason):
    (tmp_path / "items.yaml").write_text(data, encoding="utf-8")
    item = inspect(tmp_path, "ids.unique", source={"path": "items.yaml", "pointer": ""})
    if reason is None:
        assert item["state"] == "satisfied"
    else:
        assert item["reasons"] == [reason]
        assert item["state"] == ("indeterminate" if reason == "UNREADABLE" else "mismatch")


@pytest.mark.parametrize(
    "rule,fields",
    [
        ("file.exists", {"path": "../x"}),
        ("file.exists", {"path": "C:/temp/doc"}),
        ("field.filled", {"source": {"path": "a", "label": "L"}, "reject": "TBD"}),
        ("heading.exists", {"source": {"path": "a"}, "title": "H"}),
        ("value.check", {"source": {"path": "a", "pointer": "/~2"}}),
        ("value.check", {"source": {"path": "a", "key": "x"}, "type": "int"}),
        ("value.check", {"source": {"path": "a", "key": "x"}, "enum": []}),
        ("unknown", {}),
    ],
)
def test_reject_malformed(rule, fields):
    with pytest.raises(ValueError):
        rules.validate({"id": "C", "rule": rule, **fields})


def test_a09_explicit_heading_binding(tmp_path):
    (tmp_path / "src.py").write_text("raise Exception()\n", encoding="utf-8")
    design = tmp_path / "design.md"
    design.write_text("intro\n## 予約\n", encoding="utf-8")
    binding = {
        "id": "R02",
        "design": "D02",
        "source": {"path": "design.md", "heading": "予約"},
        "implementation": [{"path": "src.py", "line": 1}],
        "tests": ["T10", "T11"],
        "status": "confirmed",
    }
    checks = [{"id": identity, "rule": "test"} for identity in ["T10", "T11"]]

    def trace(*bindings):
        mapping = {"schema": "vicugna-inspector.mapping/v1", "bindings": list(bindings)}
        return rules.trace(mapping, ["R02", "R03"], checks, *sources.discover(tmp_path))

    (entry,) = trace(binding)
    assert entry["status"] == "confirmed"
    assert entry["links"] == ["R02", "D02", "src.py"]
    assert entry["source"]["line"] == 2
    assert entry["source"]["sha256"]
    assert "line" not in binding["source"]  # the external table is immutable
    assert trace({**binding, "status": "candidate"})[0]["status"] == "candidate"
    assert trace({**binding, "tests": ["T99"]})[0]["status"] == "unresolved"
    assert trace({**binding, "implementation": ["missing.py"]})[0]["status"] == "unresolved"
    with pytest.raises(ValueError):
        trace(binding, binding)
    design.write_text("# 予約\n## 予約", encoding="utf-8")
    (entry,) = trace(binding)
    assert entry["status"] == "unresolved"
    assert entry["reasons"] == ["AMBIGUOUS"]


def test_markdown_examples_cannot_confirm_actual_fields(tmp_path):
    path = tmp_path / "example.md"
    path.write_text("~~~\nOwner: sample\n~~~\nRequired\n", encoding="utf-8")
    source = {"path": path.name}
    assert inspect(path, "field.filled", source={**source, "label": "Owner"})["reasons"] == [
        "MISSING_FIELD"
    ]
    assert inspect(path, "text.contains", source=source, text="sample")["reasons"] == [
        "MISSING_TEXT"
    ]
    assert inspect(path, "text.contains", source=source, text="Required")["source"]["line"] == 4
