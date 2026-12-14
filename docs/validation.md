# M0・v0.1 検証記録

基準は [設計書](../00_input/Vicugna-Inspector-Spec.md) と [作業・受入一覧](../00_input/Vicugna-Inspector-Backlog.md)。00_input 内の全5ファイルを確認し、原本の進捗表は更新していない。設計、PDF 第1〜16章、Excel のロードマップ・バックログ・受入ケースを照合した。作業30件と受入32件を別集計し、対象外の ID・依存関係・合格条件は原本のまま引き継ぐ。

- 実装・試験の対象は [8082ef1](https://github.com/TakuMatsumura/Vicugna-inspector/commit/8082ef152371d9f2d591a3cf1bb82e309b12d5eb)。Linux、Python 3.12.14、pytest 9.2.0、PyYAML 6.0.4、defusedxml 0.7.1。
- 作業は **12/30 完了**。D13〜D30 は残り18件。受入は **13/32 合格**。A14〜A32 は未実施19件。公開βと正式承認は未判定。
- フェーズ0の GitHub Rename は連携権限のエラー（HTTP 403）。既存リポジトリのままブランチを push し [PR #1](https://github.com/TakuMatsumura/Vicugna-inspector/pull/1) を作成。当時の残件は [v0.2 開始時](v02-acceptance.md) に解消し、変更後の読み書きを確認済み。これは原本の D01〜D12 の外の残件。

## 作業と成果物

| 作業 | 依存 | 確認した成果物 |
|---|---|---|
| D01 | なし | [対象版の定義](scope.md)と Git・非 Git の比較 |
| D02 | なし | [読取制限と原本保護](scope.md)、[第三者表示](../NOTICE.md) |
| D03 | D01・D02 | [判定表](architecture.md)、[実行記録の採否](evidence.md) |
| D04 | D01・D02 | [手計算と業務側の合意](fixtures.md)、[固定した期待値](../examples/expected.json) |
| D05 | D03・D04 | sources.py の対象一覧、除外、内容ハッシュと lock への保存 |
| D06 | D03・D04 | readers.py の文書探索、参照と仮記入、計画なし |
| D07 | D05 | [計画・固定・比較](plans.md)、[JSON・YAML と外部対応](rules.md) |
| D08 | D06 | evidence.py の pytest XML・実行記録照合 |
| D09 | D07・D08 | trials.py、core.py の項目判定、重複排除、再試行 |
| D10 | D07・D08 | rules.py の対応表、見出し・実装・試験の追跡 |
| D11 | D09・D10 | reports.py と CSS の静的出力、JSON 一致・共有用制限 |
| D12 | D11 | [合成デモ](../examples/README.md)、以下の実測結果 |

## 受入ケース別の結果

各行とも合格。テストの関数名に対応する小文字 ID を含めている。たとえば `python -m pytest -q -k a05` で縮小時の両試験を再実行できる。

| ID | 作業 | 実測と判断 | 記録 |
|---|---|---|---|
| A01 | D03 | 計画なし、必須0、適用不明で順に no_plan、no_items、on_hold。全て coverage は null | [CLI](../tests/test_cli.py) |
| A02 | D04 | 別担当の手計算と照合。予約9/12、稟議3/5、差額200万円。除外と次の作業に業務側合意済み | [手計算](fixtures.md)・[照合](../tests/test_cli.py) |
| A03 | D05 | 同じコミットで作業中の文書を変更。旧 lock では stale、再固定後も旧成功を WRONG_TARGET で除外 | [CLI](../tests/test_cli.py)・[探索](../tests/test_sources.py) |
| A04 | D06 | Git なし、12行目の別紙は範囲外、18行目は仮記入、比率なし | [デモ](../tests/test_demo.py) |
| A05 | D07 | 3件削除。旧実績は0/9、新計画で実行後は9/9。T10〜12は対象外・旧未解決、解消0件。再比較でも保持 | [デモ](../tests/test_demo.py)・[CLI](../tests/test_cli.py) |
| A06 | D08 | 実際の pytest 出力で1/5。失敗、エラー、スキップ、未記録を区別し、未記録には回収を推奨 | [試験記録](../tests/test_evidence.py) |
| A07 | D09 | 同名4条件のうち環境・引数・範囲が一致する1条件のみ採用。同一成果物の矛盾した再提出も拒否 | [試験記録](../tests/test_evidence.py) |
| A08 | D09 | 失敗後に成功、既定は要確認。両履歴を残し加算0件 | [試験記録](../tests/test_evidence.py) |
| A09 | D10 | R02 → D02 → booking/service.py → T10・T11 → WRONG_TARGET。R03 は未対応 | [デモ](../tests/test_demo.py)・[文書](../tests/test_rules.py) |
| A10 | D11 | 予約アプリ実行結果12/12、出所未検証、承認記録なしなら不明。別記録ありなら待ち | [デモ](../tests/test_demo.py)・[出力](../tests/test_reports.py) |
| A11 | D12 | 成功12件から重複1・旧版2を除外して9/12。T09は再試験不要、T10・11再試験、T12回収優先 | [初回画面](screenshots/initial.png)・[デモ](../tests/test_demo.py) |
| A12 | D12 | 成功を3件追加して12/12。重複と旧版の履歴を維持、正式承認待ち | [再照合画面](screenshots/final.png)・[デモ](../tests/test_demo.py) |
| A13 | D12 | 一括指定で不足3件を表示。別実行分の追加後も9/12、一式での実行を案内 | [デモ](../tests/test_demo.py)・[試験記録](../tests/test_evidence.py) |

## 検証方法と制約

- `python -m pytest -q --junitxml=results.xml` は130件合格、失敗・エラー・スキップ各0。Ruff の check と format --check を src、tests、examples に対して実行。予約アプリ単体も実際に12件合格。公開用の合成 XML と実測を区別した。
- [GitHub Actions 初回](https://github.com/TakuMatsumura/Vicugna-inspector/actions/runs/49373790243) は ff1ae40 の Ubuntu 3.11・Windows 3.12・macOS 3.13 の全ジョブ成功。詳細ログ取得先はアクセス制限のため OS 別の試験数は推定しない。更新後の状況は PR の Checks を参照。
- `python -m build` で wheel と sdist を作成し、LICENSE・NOTICE.md・CSS の同梱と内容、MIT 識別子と CLI 登録を照合。新規 venv に wheel を入れて pip check、Git を PATH から外してデモと手順書の init・lock・check を実行。手順書の担当者欄だけを必須にした例は0/1、別紙の存在も含めた設計書第9章の例は1/2。
- 静的 HTML をオフライン Chromium に読み込み、幅1280px・360pxで3画面の横幅、JSON 全文の一致、理由絞り込み、項目リンクを確認。外部リクエスト0件。ローカルファイル URL への直接遷移は実行環境の制限があるため、同じ HTML をブラウザに直接渡した。
- 確認中に見つかった固定計画の内部不整合、同一実行への矛盾した環境指定、数値丸め、コメント内の誤検出、縮小後の再比較で旧不足が消える問題、出力先の親参照による不要なディレクトリ作成は修正・再試験済み。
- 出所の独立検証、任意の Markdown 方言、外部リンクの有効性、実装の意味やテストの十分性は保証しない。履歴の比較にはローカルの前回結果が必要。汎用の性能・安全性、利用者試験、公開β配布の正式評価は D24〜D30 で扱う。

## 次の実装順

D12 を起点に D13（CSV・XLSX）と D14（DOCX・テキスト PDF）を並行。その後 D15 で金額・単位・範囲を照合、D16 でレビュー対象版を検証し、D17 の位置再指定を経て D18 で稟議3/5 → 4/5 → 5/5 を確認する。v0.3 は D19〜D23 の差分・モノレポ・外部結果連携、v0.4 は D24〜D30 の互換性・安全性・利用検証・性能・配布判断へ進む。
