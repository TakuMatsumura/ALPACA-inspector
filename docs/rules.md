# 文書検査と要件の対応付け（D07・D10）

検査条件は計画の `checks` で指定する。以下の例は設計書第9章の手順書を拡張したもの。パスは対象ルートからの相対パスで、区切りは `/`。大文字小文字を区別する。行番号は1始まり。

```yaml
checks:
  - id: GUIDE-01
    rule: file.exists
    path: appendix-1.pdf
  - id: GUIDE-02
    rule: field.filled
    source: {path: guide.md, label: 担当者, aliases: [Owner]}
    reject: [TBD, 未定]
  - id: GUIDE-03
    rule: heading.exists
    source: {path: guide.md, heading: 必要書類}
  - id: GUIDE-04
    rule: link.exists
    source: {path: guide.md, reference: appendix-1.pdf}
  - id: GUIDE-05
    rule: text.contains
    source: {path: guide.md}
    text: 入居
  - id: CONFIG-01
    rule: value.check
    source: {path: config.yaml, pointer: /booking/mode}
    type: string
    enum: [manual, automatic]
  - id: CONFIG-02
    rule: value.check
    source: {path: config.yaml, key: active}
    equals: true
  - id: CONFIG-03
    rule: ids.unique
    source: {path: requests.json, pointer: /requests}
    member: id
```

## 判定の境界

- `file.exists` は範囲内のファイルの存在を確認する。未対応形式でも一覧とハッシュがあれば存在を確認できる。本文の評価は行わない。ファイルの不在は `scope_complete: true` の範囲で不一致、範囲が未確定なら判定不能とする。除外・読取失敗も判定不能とする。
- Markdown と TXT は、行頭のラベルと区切り文字（半角または全角コロン）、値の順で照合する。前後の空白を取り除き、空値と `reject` の各語に一致する値を不一致とする。別名を含め複数の欄が一致した場合は要確認。見出しは Markdown の読み取り結果で一致を確認する。指定語句は同一行の部分文字列として検索する。Markdown のフェンスで囲んだコード例は本文の検査から除く。
- `link.exists` は明示した参照があり、一覧内に参照先があるかを確認する。ファイルの存在だけを評価し、フラグメントの実在は確認しない。範囲外や外部 URL の検査は保留する。通信・リンク追跡は行わない。
- JSON・YAML はトップレベルのキー名 `key`、または JSON Pointer（RFC 6901）の `pointer` のいずれかで位置を指定する。空のポインターは文書全体を指す。`value.check` は指定位置が存在するかを検査し、併記した `type`、`enum`、`equals` はすべて満たす必要がある。型名は string、number、integer、boolean、object、array、"null"。真偽値は数に変換しない。`ids.unique` は空でない配列の各オブジェクトに、空白のみでない一意の文字列 ID を求める。項目名の既定値は `id`。重複キーなどで読み取りに失敗した文書は判定不能とする。
- 位置は相対パスと内容の SHA-256、該当行またはキー・ポインターで特定する。局所的な理由コードと次の作業を返し、値の原文はレポートに転記しない。未対応ルールや未知の引数は固定前に拒否する。

## 要件から試験までたどる

計画には `requirements: [R02, R03]` と `mapping: mapping.yaml` を設定し、外部ファイルに次のように記録する。JSON でも同じ構造を使う。

```yaml
schema: vicugna-inspector.mapping/v1
bindings:
  - id: R02
    source: {path: design.md, heading: 予約競合}
    design: D02
    implementation: [booking/service.py]
    tests: [T10, T11]
    status: confirmed
```

`source` は文書のパスと任意の見出しまたは行番号、実装はパスまたは `{path: booking/service.py, line: 10}`。設計 ID が原文にない場合も外部表で `design` を付与できる。`tests` は計画の試験項目 ID。試験の環境や引数が複数なら対応する全条件の判定を参照する。

`candidate` は担当者が確認するまで候補に留める。`confirmed` でも参照先が欠けた場合や見出しが複数一致する場合は `unresolved` として残す。未対応の要件には試験の成功を自動で結び付けない。対応が確認できても要件の妥当性や試験の網羅性は別途レビューを要する。

モノレポで複数のパッケージが同じ試験項目 ID を持つ場合は、対応表の `tests` と同じ階層に `scope: web` のようにパッケージ ID を指定する。未指定で複数範囲に該当すれば `AMBIGUOUS`、対象範囲に該当する試験がなければ `MISSING_REFERENCE` とし、他のパッケージに関連付けない。
