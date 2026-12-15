# Vicugna Inspector

**今回の対象版で、何を確認できていて、次に何をすべきか。**
文書1枚からリポジトリまで、手元のファイルと試験記録を読み、静的 HTML と JSON で根拠をたどれる検査 CLI です。Git、CI、ALPACA-FW、LLM は任意です。検査時の外部通信や対象コードの実行は不要です。

Offline document inspection and version-bound test evidence. Python 3.11+ · MIT · v0.4 開発版（公開βの判断は保留中）

## まず手順書を調べる

リポジトリのルートから実行します。配布先への公開はまだ行っていません。

```sh
python -m venv .venv
# Windows PowerShell では .venv\Scripts\Activate.ps1
source .venv/bin/activate
python -m pip install .
vicugna-inspector --version
vicugna-inspector scan examples/guide.md --out guide-report
```

`guide-report/report.html` をブラウザで開きます。12行目の別紙は確認範囲外、18行目の担当者は仮記入候補です。計画がないため充足率は表示しません。[画面例](docs/screenshots/guide.png)

## 同じ試験名を持つパッケージを検査する

```sh
python examples/monorepo.py monorepo-output
python examples/actions.py actions-output
```

毎回、新しい出力先を指定します。どちらも合成データを使い、ネットワーク接続は不要です。2番目のデモだけローカル Git を使います。

| 開くレポート | 確認結果 |
|---|---|
| [monorepo-output/packages/report.html](docs/screenshots/monorepo.png) | 同じ `reserve` でも web の成功は api に使えず1/2。api の記録を先に回収 |
| [monorepo-output/language/report.html](docs/screenshots/node.png) | JavaScript の個別結果は成功1件、失敗1件、未実装の `todo` は判定不能で1/3 |
| [monorepo-output/deleted/report.html](docs/screenshots/incremental.png) | 別紙を削除すると、共通資料とそれを参照する両パッケージに影響。変更のない見出し位置だけ再利用 |
| [actions-output/checked/report.html](docs/screenshots/actions.png) | ジョブ情報だけでは0/5。個別結果を加えると1/5。別のコミット、スキップ、旧試行、記録欠落を区別 |

[差分デモ](examples/monorepo/README.md) の変更後4段階で全件検査と比較します。実際の計画では対象版ごとに新しい固定ファイルを作り、`check` に `--previous 前回のreport.json --incremental` を追加します。依存関係が不明な場合は全件を検査します。試験・レビュー記録は毎回照合します。

実際の CI から取得する場合だけ [GitHub Actions の取得コマンド](docs/actions.md) を使います。取得は読み取り専用です。個別試験の結果や試験時のコミットは、実行時の記録を別途用意してください。ジョブが成功しても、その情報だけでは必須試験の成功を確認できません。

## 工事稟議と見積書を照合する

```sh
python examples/construction.py construction-output
```

[工事稟議デモ](examples/construction/README.md) は実際に開ける合成 DOCX と XLSX を生成します。Office の導入は不要です。各段階の HTML と JSON は `construction-output` 内に保存します。

| レポート | 必須条件 | 確認結果 |
|---|---|---|
| [initial/report.html の画面](docs/screenshots/repairs-initial.png) | 3/5 | 税別3,000万円と3,200万円の差額200万円。技術レビューは旧版のみ |
| [corrected/report.html の画面](docs/screenshots/repairs-corrected.png) | 4/5 | 起案者が申請額を訂正。新版の技術レビューが必要 |
| [final/report.html の画面](docs/screenshots/repairs-final.png) | 5/5 | 新版のレビューを確認。出所未検証、外部記録では決裁待ち |

税区分や単位が不明な場合は金額の照合を保留します。数式の保存値、変更履歴、PDF の画像ページも自動で成功にしません。詳しくは [業務文書の規則](docs/business.md) と [レビュー記録](docs/reviews.md) を参照してください。

**v0.3 以前から更新する場合**　判定規則版が 0.4.0 になりました。既存の固定ファイルと結果を保存し、別名で計画を再固定してください。旧版の記録を新しい計画に付け替えないでください。

## 成功記録が12件あるのに、なぜ9/12なのか

```sh
python examples/demo.py demo-output
```

[予約アプリのデモ](examples/README.md) は全て合成データです。Git を必要としない手順書の探索も含みます。毎回、新しい出力先を指定してください。

| 開くファイル | 確認すること |
|---|---|
| `demo-output/initial/report.html` | 成功12件のうち、T09 は同一実行の重複。T10・T11 は旧版なので現行版で再試験。T12 は記録を先に探す。充足は9/12 |
| `demo-output/final/report.html` | 追加後は12/12。重複と旧版の履歴を保持し、出所は未検証、外部記録上は正式承認待ち。[画面例](docs/screenshots/final.png) |

![予約アプリの初回結果。9/12、出所未検証、正式承認待ちと次の3件](docs/screenshots/initial.png)

## 自分の条件を固定する

`scan` には単独ファイルかフォルダを指定します。繰り返し照合する場合は、対象の外に計画と成果物を保存します。

```sh
vicugna-inspector init examples/guide.md --profile documents --out plan.yaml
```

案の `checks: []` を、たとえば次のように置き換えます。初期案は意図的に必須項目を空にしています。例では文書の記載どおり、担当者が TBD なので未充足です。

```yaml
checks:
  - id: GUIDE-02
    rule: field.filled
    source: {path: guide.md, label: 担当者}
    reject: [TBD, 未定]
```

```sh
vicugna-inspector lock plan.yaml --out plan.lock.json
vicugna-inspector check plan.lock.json --out result
```

- `scan` と `check` は `--out` を省くと JSON を標準出力へ返します。`--shared` でパス、原文、識別情報を除いた共有用出力を選べます。既存ファイルを上書きしません。
- 必須試験には `--profile tests` を利用できます。試験前に固定し、試験時点の版・計画・環境・実行情報と XML ハッシュを記録します。照合時に `--evidence run.json` を必要数指定します。XML 単体から版や必須数を推測しません。
- 改定や再検査では `--previous result/report.json` を指定します。計画を縮小したときは以前の不足を対象外として引き継ぎます。前回結果の指定がない場合、変更履歴は比較できません。
- `--approval approval.json` で別途受け取った承認待ち記録を照合できます。記録がなければ不明です。Inspector は正式承認を発行しません。

| 終了コード | 意味 |
|---|---|
| 0 | 処理完了。探索完了や対象なしも含み、製品品質は保証しない |
| 1 | 適用必須項目に未充足あり |
| 2 | 版変更、入力不備、適用保留、必須の判定不能などで検査未完了 |
| 3 | 内部異常 |

## v0.4 で追加した使い方

- 別のツールの結果を読み込むには、[拡張用スキーマと変換例](docs/extensions.md) を参照してください。`python examples/extensions.py extension-demo` で合成データの変換から 1/1 の照合まで実行できます。
- 大きなレポートの再検査には [比較用索引](docs/impact.md#v04-の比較用索引) を使えます。初回の `check` に `--save-baseline` を付け、次回は `--previous 前回の出力先/baseline.json --incremental` を指定します。
- 未処理の理由は [読取上限](docs/safety.md) で確認できます。通常版のレポートや索引には検査対象の情報が含まれます。外部に渡す前に [共有版の範囲](docs/output-safety.md) を確認してください。

[受入結果と公開判断](docs/v04-acceptance.md) · [性能測定](docs/performance.md) · [再現性](docs/reproducibility.md) · [初見利用の検証手順](docs/usability.md) · [AI 模擬試験の結果](docs/usability-simulation.md) · [名称・配布の確認](docs/distribution-review.md)

## ドキュメント

[設計判断](docs/architecture.md) · [対象と制限](docs/scope.md) · [計画・比較](docs/plans.md) · [文書規則と対応表](docs/rules.md) · [試験記録の形式](docs/evidence.md) · [合成例の期待値](docs/fixtures.md) · [v0.1 受入記録](docs/validation.md) · [v0.2 の進捗と受入記録](docs/v02-acceptance.md) · [開発参加](CONTRIBUTING.md)

[v0.3 の進捗と受入記録](docs/v03-acceptance.md) · [パッケージと差分検査](docs/impact.md) · [汎用試験結果 JSON](docs/results.md) · [GitHub Actions](docs/actions.md)

日本語・英語の UTF-8 文書を扱います。Markdown、TXT、JSON、YAML と pytest JUnit XML の対応範囲は上記の仕様を参照してください。[CSV・XLSX](docs/tables.md) と [DOCX・テキスト PDF](docs/prose.md) は限定読取に対応します。原本は [00_input](00_input/README.md) に保存しています。

[MIT License](LICENSE) © 2026 TakuMatsumura · [第三者表示](NOTICE.md)
