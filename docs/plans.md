# 計画と再照合（v1）

`init` で作成した YAML または JSON は編集用です。ファイル拡張子で形式を指定します。検査対象を読み取り専用で扱い、計画、対応表、固定ファイル、実行記録、結果を対象の外に置いてください。信頼できる計画と固定ファイルを使い、対象範囲を事前に確認してください。

## 計画

```yaml
schema: vicugna-inspector.plan/v1
id: booking-01
root: ./target
scope_complete: true
requirements: [R02, R03]
mapping: mapping.yaml
execution: individual
retry: review
require_verified: false
checks:
  - id: T10
    rule: test
    test: "test_booking::test_concurrent"
    scope: "."
    environment: default
    parameters: {}
    required: true
    applicable: true
    role: QA
  - id: T11
    rule: test
    test: "test_booking::test_overlap"
```

- 必須キーは schema、id、root、checks。root と mapping は案の場所を基準に指定します。include / exclude は対象基準の相対パスの配列です。[範囲の規則](scope.md) と [対応表の形式](rules.md) を参照してください。対応表の候補は人が confirmed にするまで有効にしません。
- scope_complete は既定で false。完全性が未確認ならファイル未発見を断定できません。true でも読取失敗・対象外を正常扱いしません。
- 各条件には id、rule と規則固有の指定が必要です。上の T10 の scope 以下が試験の既定値です。環境等が異なる同一 ID を区別します。実行単位と再試行は [採否表](evidence.md) に従います。require_verified を true にすると、出所を独立検証できない本版ではローカル記録を成功に加算しません。
- required が false の条件は任意集計です。必須条件の applicable が unknown なら分母を確定しません。適用外は固定前に `applicable: false` と `exception: {reason: 対象地域外, owner: QA, expires: "2027-04-30"}` のように明記します。期限は UTC の当日まで有効で、翌日から判定保留です。判定日を as_of に記録します。
- 事前に決定した適用範囲のみ扱います。条件式の実行や自動的な義務の推定は行いません。未対応フィールドと重複条件は固定できません。

## 固定と再照合

1. 試験前に `vicugna-inspector lock plan.yaml --out plan.lock.json` を実行します。案と対応表、規則版の正規化 JSON の SHA-256 が plan_hash、対象一覧から独立に計算した版が target です。両方を試験時の記録に保存してください。ハッシュは改ざんに対する署名ではありません。
2. `vicugna-inspector check plan.lock.json --evidence run.json --out first` で照合します。案・対応表も再読するため、固定ファイルと相対位置を保ちます。変更時は旧版を保存し、別名で再固定してください。対象版が変わると stale になり比率を出しません。試験を自動実行する機能はありません。
3. 履歴は明示的に渡します。前回提出分に加えて `--evidence extra.json` と `--previous first/report.json` を指定します。既定では全件検査し、前回レポートと比較します。過去の成功を自動で証跡に転用しません。候補を足し合わせる個別実行と、同じ実行に限る一括実行を区別します。
4. 計画を改定するときは新しい計画で change_reason を記録してください。前回レポートの未解決、削除、継続、解消、新規を分けます。対象外となった不足を retired_items に残し、前回結果を渡し続ける限り次回以降も追跡します。変更理由がない場合は「未記録」と表示します。共有版や保留中の結果は比較元に使えません。

## 正式承認と共有

`--approval` は次の構造の外部記録だけを受け付けます。山括弧の部分は対応するハッシュです。版や計画が一致しない記録は入力エラーです。

```json
{"schema":"vicugna-inspector.approval/v1","target":"<target>","plan_hash":"<plan_hash>","state":"pending","source":"demo-workflow"}
```

未指定なら unknown です。外部記録の真正性や承認完了を保証しません。共有用 `--shared` は件数、項目の連番、定義済み状態・理由と作業などに限定します。集計そのものが機密でないかは共有前に確認してください。通常版にはパス、見出し、参照先、環境、引数、証跡情報が含まれます。出力と入力の保管期限は組織の規則に従ってください。

## v0.2 の追加契約

`--review` で[技術レビュー](reviews.md)を複数指定できます。`--approval` の承認待ち記録に `"kind": "decision"` を加えると「決裁待ち」と表示します。既定は従来の「正式承認待ち」です。未指定時は不明です。記録の署名や本人性は検証しません。

判定規則版 0.2.0 はファイル形式の読取範囲を拡大しました。v0.1 の固定計画をそのまま使うことはできません。元の計画案から別名で固定し直し、現行計画で必要な証跡を取得してください。版の異なる試験やレビューを再利用するために既存のハッシュを書き換えてはいけません。

## v0.3 の追加契約

- 規則版 0.3.0 で再固定が必要。前回の固定ファイルと試験記録は保存し、新しい版の計画に対して実施した結果を渡す。読取処理の版が変わった場合も再固定する。
- [パッケージと差分](impact.md) に `packages`、`--previous` と `--incremental` の条件を示す。比較結果の `changes.reconfirm` は今回の必須項目で要確認または判定不能の項目。継続・新規と重なることがある。
- [汎用 JSON](results.md) は `format: generic` と `--results` で使う。[GitHub Actions](actions.md) の `ci` を定義した計画では、すべての試験条件に `ci_job` が必要で、試験記録の入力は `--actions` に限定する。
