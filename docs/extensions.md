# D24　拡張用データ契約

[入力資料の README](../00_input/README.md) が識別子を指定した計画・対応表・レポートの 3 種に、D20 の汎用試験結果を加えた。識別子はデータの `schema` に指定する。JSON Schema 自体は Draft 2020-12。各ファイル内だけで参照を解決できる。

| 形式識別子 | データの必須項目 |
|---|---|
| [vicugna-inspector.plan/v1](../src/vicugna_inspector/schemas/plan.schema.json) | `schema`, `id`, `root`, `checks`。各条件には `id`, `rule` と規則別の入力が必要。[計画](plans.md)・[文書](rules.md)・[業務条件](business.md)・[レビュー](reviews.md) を参照 |
| [vicugna-inspector.mapping/v1](../src/vicugna_inspector/schemas/mapping.schema.json) | `schema`, `bindings`。各対応に `id`, `status`, `source`, `implementation`, `tests`。候補 `candidate` は確認済み `confirmed` と区別する |
| [vicugna-inspector.report/v1](../src/vicugna_inspector/schemas/report.schema.json) | 共通で `schema`, `status`, `coverage`, `optional_coverage`, `submitted_successes`, `provenance`, `approval`, `manifest`, `items` が必要。ローカル版と共有版で以下の項目が加わる |
| [vicugna-inspector.results/v1](../src/vicugna_inspector/schemas/results.schema.json) | `schema`, `source`, `run_id`, `attempt`, `timestamp`, `target`, `plan_hash`, `language`, `results`。各要素に `test`, `result`。[結果変換](results.md) を参照 |

ローカルレポートには `target`, `plan_hash`, `execution`, `exceptions`, `traces`, `unmapped`, `changes` がある。判定ごとに `condition` で条件を識別し、`state`、`reasons`、`accepted`、`excluded`、`next` を読み取る。要約表示だけで承認を推測しない。共有版は `shared: true` と `finding_count`, `exception_count`, `unmapped_count` を持ち、識別子や原文位置は保持しない。`--previous` に使えるのは比較可能なローカル判定結果だけである。

## 合成データを変換して照合する

開発環境で新規ディレクトリを指定する。

```sh
python examples/extensions.py extension-demo
python -m pytest -q tests/test_schemas.py
```

[変換例](../examples/extensions.py) は同梱の計画と対応表を展開し、合成文書と実装に対して固定計画を作る。サンプルランナーが返す整数を `0 → success`、`1 → failure`、`2 → skipped` に変換する。未知の整数は `unknown:<値>` として残す。合成イベントは成功 1 件で、`extension-demo/report/report.json` に R01 → D01 → booking.js → T01、充足 1/1、出所未検証、正式承認不明が記録される。実運用の変換では試験時に取得した識別子を使い、後から別の対象版へ付け替えない。

wheel には 4 種のスキーマと 3 種の合成入力が入る。ソース配布には変換処理と互換性試験も含める。以下の方法でインストール済みデータをオフラインで読み出せる。

```python
import json
from importlib.resources import files

contracts = files("vicugna_inspector").joinpath("schemas")
plan = json.loads(contracts.joinpath("plan.example.json").read_text("utf-8"))
schema = json.loads(contracts.joinpath("plan.schema.json").read_text("utf-8"))
```

## 互換性の境界

- スキーマは構造、必須項目、既知の制御値を定める。重複キーの拒否、条件の一意性、相対パスの解決、実在する日付、ハッシュ照合、適用・採否は CLI が検証する。JSON Schema 検証だけで記録を採用しない。検証ライブラリ `jsonschema` は開発用のみ。
- 未対応の形式版は下位版として読み替えない。計画と対応表の `lock`、結果入力と前回レポートの `check` で終了コード 2 と理由を確認する。未知の試験結果文字列は構造上取り込めても UNKNOWN_RESULT で判定不能。これを必須とした場合も終了コード 2 となる。
- 互換性を壊す変更は識別子を改版し、旧版と新版の合成入力、意図した採否、拒否理由をテストに加える。固定計画には規則版も入るため、規則版変更後は再固定する。
