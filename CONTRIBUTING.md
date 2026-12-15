# 開発に参加する

Python 3.11 以上でリポジトリのルートから開始します。Windows PowerShell の有効化コマンドは `.venv\Scripts\Activate.ps1` です。

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
python -m pytest -q
ruff check src tests examples tools
ruff format --check src tests examples tools
python examples/demo.py demo-output
python -m build
python tools/verify_distribution.py dist
```

テストは合成例を一時ディレクトリに展開します。失敗・エラー・スキップの例は子プロセスで実際に作り、親の試験が採否を検証します。Git の有無やリンク作成権限によるスキップは結果に記載してください。デモ出力を使い回す場合は対象版の変更に注意してください。Git のコミットが変わるとリポジトリ内の対象には再固定が必要です。

## 変更を提案する

1. [バックログ](00_input/Vicugna-Inspector-Backlog.md) と [判定契約](docs/architecture.md) を確認し、担当 ID と期待動作、正常・異常・境界条件を明記します。新しい入力は合成データで用意してください。
2. 入力処理、規則、判定、出力を分けます。未知の状態や構文を成功に変換しません。理由コードや版付き契約を変更する場合、互換性と再固定の要否を説明します。
3. 作業ブランチで最小限の差分を作ります。原本、生成物、個人名、実際の試験・承認記録はコミットしません。依存追加時にはライセンス、配布条件、必要な表示を確認します。
4. PR に実行環境、検証コマンド、実測値、未実施と既知の制約を記載します。CI はインストール後に Linux・Windows・macOS で試験とデモ、Linux で静的検査と配布物のビルドを行います。

## 配布確認

`dist` 内の wheel と sdist を展開し、LICENSE と NOTICE.md の全文、CLI 登録、CSS を確認します。新しい仮想環境に wheel を入れ、別のディレクトリから `vicugna-inspector --version` とデモを再実行します。リリースの判断は [進捗表](docs/validation.md) で作業・受入結果と分けて管理します。

v0.2 では `python examples/construction.py construction-output` も確認します。合成文書の検証には [工事稟議の期待値](docs/v02-acceptance.md) を使います。出力先は毎回新規に指定してください。

v0.3 では `python examples/monorepo.py monorepo-output` と `python examples/actions.py actions-output` を実行し、[A21〜A25 の期待値](docs/v03-acceptance.md) と照合します。前者の再生に Node.js は不要です。後者には Git が必要です。どちらも GitHub の認証やワークフローの変更を必要としません。

v0.4 は [検証計画と結果](docs/v04-acceptance.md) を参照してください。`python examples/extensions.py extension-demo` で版付きデータを照合し、[ブラウザでの安全性確認](docs/output-safety.md)、[正解との照合](docs/reproducibility.md)、[性能測定](docs/performance.md)、[別環境への導入確認](docs/distribution-review.md) を分けて実施します。初見利用の観察記録はチェックアウトと配布物の外に置いてください。
