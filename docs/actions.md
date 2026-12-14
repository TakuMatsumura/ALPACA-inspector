# GitHub Actions の実行記録（D22・A24）

## まずローカルで確認する

```sh
python examples/actions.py actions-output
```

Git とインストール済みの Vicugna Inspector を使用する。新しい出力先の中だけに架空の変更と2親のマージコミットを作る。通信、プッシュ、認証、既存ワークフローの変更は行わない。GitHub から取得した情報に相当する合成データを使用する。

- `metadata/report.html` はジョブ一覧だけで 0/5。どの項目にも個別試験の成功を加算しない。
- `checked/report.html` と `checked/report.json` は個別結果も照合して 1/5。T1 は実際のマージ候補と一致する。T2 は PR 元の試験、T3 はスキップしたジョブ、T4 は旧試行を理由に除外する。T5 は今回のジョブが成功していても個別結果が欠けている。

## あらかじめ計画を固定する

```yaml
schema: vicugna-inspector.plan/v1
id: example-pr
root: ./target
ci: {repository: example/test, ref: merge}
checks:
  - id: T
    rule: test
    format: generic
    language: javascript
    test: booking
    ci_job: tests
```

`ci` を使う計画では試験ごとに `format: generic` とジョブの表示名 `ci_job` を指定する。マトリクス展開後の名前を完全一致で照合する。実行記録は `check --actions` で指定し、`--evidence` や `--results` のみで CI 条件を満たすことはできない。

| 事前指定の ref | イベント | 対象版の条件 |
|---|---|---|
| `head` | `pull_request` | 実際の試験コミット、PR 元の SHA、対象版のコミットが一致 |
| `merge` | `pull_request` | 実際の試験コミット、記録したマージ候補、対象版のコミットが一致。候補は2親のマージで第2親が PR 元の SHA |
| `commit` | `push`、`workflow_dispatch`、`schedule` | 実際の試験コミット、実行の head SHA、対象版のコミットが一致 |

対象は未コミットの変更がない Git 作業ツリーとし、origin は GitHub.com の HTTPS または標準的な SSH 形式を使う。計画のリポジトリ名の大小文字は origin に合わせる。ファイルのハッシュ・版・固定計画の照合は通常の検査と同じ。

## オプションの取得コマンド

次は架空のリポジトリ、実行 ID、試行番号を使用した例。利用先の値に置き換え、出力は対象外に保存する。

```sh
vicugna-inspector actions example/test 7 --attempt 2 --out snapshot.json
```

このコマンドだけが GitHub CLI の `gh api` を呼ぶ。作業ディレクトリ外に導入した `gh` と、対象リポジトリの Actions 読取権限を持つ `GH_TOKEN` または `GITHUB_TOKEN` が必要。値は環境のシークレット管理から注入し、計画やコマンド引数に保存しない。別ホストやエイリアスを引き継がないよう、空の一時設定で実行する。

GitHub.com の REST API から [実行試行](https://docs.github.com/en/rest/actions/workflow-runs#get-a-workflow-run-attempt) と [同じ試行のジョブ一覧](https://docs.github.com/en/rest/actions/workflow-jobs#list-jobs-for-a-workflow-run-attempt) を GET で読み、実行元、ID、試行、SHA、状態、ジョブ名、ステップ番号と結果を保存する。上限は1,000ジョブ。ログ、ユーザー情報、任意の URL や成果物は取得対象に含めない。再実行、書き込み、マージ条件の変更は行わない。

## オフラインで照合する

実際の試験を開始した作業ツリーで `git rev-parse HEAD` を取得して `tested_sha` に記録する。PR の場合はその試行でのマージ候補を `merge_sha` に残す。どちらも小文字40桁。ジョブ名、実行トリガー、現在のブランチから試験版を推定しない。試験実行時点で確定した [個別結果](results.md) に、同じ実行 ID を文字列、試行番号を整数として記録しておく。

取得した `snapshot.json` と `result.json` を同じディレクトリに保存し、次の形式の `capture.json` で結び付ける。例の SHA は合成値。ジョブ ID と表示名は両方とも一致する必要があり、`step` は個別試験を実行したステップ番号。PR 以外では `merge_sha` を省略する。

```json
{
  "schema": "vicugna-inspector.actions/v1",
  "metadata": "snapshot.json",
  "captures": [
    {
      "job_id": 10,
      "ci_job": "tests",
      "step": 3,
      "tested_sha": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      "merge_sha": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      "results": "result.json"
    }
  ]
}
```

```sh
vicugna-inspector check plan.lock.json --actions capture.json --out report
```

同じディレクトリの通常ファイルを参照する。パスの移動、シンボリックリンク、対象内の記録は拒否する。取得結果の空の `captures` に直接記録を入れることも、`results` に JSON オブジェクトを埋め込むこともできる。`check` はネットワークを使用しない。

- `--actions` は繰り返し指定できる。同一実行の提出済み試行のうち、最大の試行番号を照合対象とする。これにより旧試行の成功で最新の不足を埋めない。同じ試行で内容が矛盾するメタデータ、同じ個別結果を別ジョブに割り当てた入力は検査未完了とする。
- 実行・ジョブ・指定ステップがすべて完了し成功していても、個別結果がなければ充足しない。スキップ、中止、未完了、実行版や試行の相違も加算しない。失敗したジョブの成功記録は除外する。一方、版や実行条件の合う個別の失敗・エラーは失敗として保持し、別の成功との矛盾を見落とさない。対象と実行条件を確認できた未知の結果も判定不能として残す。
- 実行情報は出所未検証。ローカルの照合では、別の試行が未提出かどうか、マージ候補が GitHub で生成されたこと、指定ステップで申告どおりのコードを実行したこと、記録者の本人性は証明できない。最新試行や実行時の原記録は別途確認する。正式承認は発行しない。
