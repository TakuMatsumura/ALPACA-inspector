# D20　汎用試験結果の取り込み

別言語のテストランナーから、実行時に記録した版と個別の結果を次の共通 JSON に変換する。
Inspector は対象のコードや変換スクリプトを実行しない。ファイルごとに `check` の `--results` を指定する。
pytest の XML を使う場合は従来どおり [実行記録](evidence.md) を `--evidence` に渡す。

## 固定前に計画に指定する条件

```yaml
checks:
  - id: T01
    rule: test
    format: generic
    language: javascript
    scope: web
    test: reserve
```

`format` の既定値は `pytest`。同じ試験名でも形式や範囲が違えば流用しない。
汎用形式は `classname::name` 以外の名前も扱える。文字列は大文字小文字を含め完全一致で照合する。
異なる言語に同じ試験名がある場合には `language` を明示する。指定がなく複数言語の候補が残る場合は判定不能とする。

## 変換後の JSON 契約

```json
{
  "schema": "vicugna-inspector.results/v1",
  "target": "<実行した対象版>",
  "plan_hash": "<実行時の固定計画ハッシュ>",
  "source": "node:test",
  "run_id": "run-23",
  "attempt": 1,
  "timestamp": "2026-12-15T09:00:00Z",
  "scope": "web",
  "environment": "default",
  "parameters": {},
  "language": "javascript",
  "results": [
    {"test": "reserve", "result": "success"},
    {"test": "cancel", "result": "failure"},
    {"test": "retry", "result": "inconclusive"}
  ]
}
```

- 山括弧の値は小文字 64 桁の SHA-256 に置き換える。試行番号は 1 以上の整数。タイムゾーン付きの ISO 8601 時刻と、出所・実行 ID・言語を記録する。
- 省略できるのは `scope`（既定値 `.`）、`environment`（既定値 `default`）、`parameters`（既定値 `{}`）。異なる範囲や条件は記録を分ける。計画と同じ型を使い、真偽値と数値を区別する。
- 各要素は空でない試験名と状態の対。既知の状態は `success`、`failure`、`error`、`skipped`。これ以外の状態は元の文字列を残し UNKNOWN_RESULT で判定不能とする。勝手に成功へ変換しない。空の配列は個別結果 0 件。未知の項目、異なるスキーマ、不正な型は入力エラー。
- 各記録の `sha256` はオブジェクトをキー順に並べ、空白なし・非 ASCII 文字をエスケープした JSON の SHA-256。単なる再整形による差を除き、元の共通 JSON に戻れるようにする。出所の認証は行わない。
- 判定は [D03 の採否表](evidence.md) を使う。旧版や他の条件は除外し、事前に指定された再試行規則を適用する。残る候補に未知の状態があれば、成功が同時に存在しても加算しない。
- `ci_job` を指定した条件は、CI から取り込んだ当該ジョブの記録だけが対象。ローカルの JSON に CI の属性を追加しても受け付けない。

A22 の期待値は上記 3 件をすべて同じ条件で必須にすると 1/3。`reserve` は充足、`cancel` は不一致、`retry` は判定不能となる。処理終了コードは 2。
