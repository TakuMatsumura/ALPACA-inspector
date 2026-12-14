# v0.2 受入基準（実装前）

[原本](../00_input/Vicugna-Inspector-Backlog.md) の D12 の結果を前提とする。D13 と D14 の読取を先に定義し、D15 と D16 で比較・レビューを分離する。D17 の候補提示を経て D18 で全体を再検査する。

| ID | 期待値 |
|---|---|
| A14 | CSV の列・行、XLSX のシート・セルを特定。キャッシュ付き数式も外部参照も再計算・取得せず判定保留 |
| A15 | テキスト PDF と画像ページ、DOCX の本文と変更履歴を区別。読み順や変更採否が不明な位置を保留 |
| A16 | 片側の税区分が欠けた金額は、差額の不一致にせず税区分の確認を求める |
| A17 | 同名ファイルの内容変更後は旧版レビューを履歴に残し、現行版の技術レビューを要求 |
| A18 | 移動と同名見出し追加で2候補を示し、人の再指定を求める |
| A19 | K-014 は C01 案件一致、C02 工期順、C03 担当部署記入が充足。C04 税別3,000万円対3,200万円の差200万円、C05 旧版のみ。3/5 |
| A20 | 起案者が申請額を3,200万円へ訂正して再固定・全件再評価で4/5。技術担当の新版レビューで5/5。旧版を保持し外部記録は決裁待ち |

期待値は [M0 の手計算](fixtures.md) と examples/expected.json に従う。全件充足でも出所未検証、決裁状態は外部記録に従う。

## 検証結果

対象は [a6fc739](https://github.com/TakuMatsumura/Vicugna-inspector/commit/a6fc739c26e08d25466296a0e70ed35cd196bb09)。本表の期待値は実装前の [1cf4d5c](https://github.com/TakuMatsumura/Vicugna-inspector/commit/1cf4d5cb029dffabfdf28ea17068d7cbbf25adfe) で固定した。

- D13〜D18 は6件完了。前回と合わせて開発 **18/30 完了、12件残り**。A14〜A20 は7件合格、累計 **20/32 合格、12件未実施**。公開βの判断は別途 D30 で行う。
- GitHub のリネーム後もリポジトリ ID は 1496782444。origin を TakuMatsumura/Vicugna-inspector に変更し、既存 HEAD の参照、新規ブランチの push、commit ID の読み戻しに成功した。[PR #1](https://github.com/TakuMatsumura/Vicugna-inspector/pull/1) を基点に [PR #2](https://github.com/TakuMatsumura/Vicugna-inspector/pull/2) を作成。原本およびルート LICENSE に変更なし。

| 作業 | 依存 | 受入 | 結果と再現先 |
|---|---|---|---|
| D13 | D12 | A14 合格 | CSV の行・列と XLSX の B4 を照合。保存値付き F18 と外部参照 G18 は判定不能。外部接続なし。[試験](../tests/test_tables.py) |
| D14 | D12 | A15 合格 | テキスト行の位置を取得。画像ページ、変更履歴、ページ外の行頭、段落をまたぐ保存値を保留。[試験](../tests/test_prose.py) |
| D15 | D13・D14 | A16 合格 | 税区分の空欄・未知値で TAX_UNKNOWN。差額を計算せず確認を要求。異なる単位・時期・工事範囲も保留。[試験](../tests/test_business.py) |
| D16 | D14 | A17 合格 | 同名ファイル変更後に旧レビューのみなら WRONG_TARGET。新版の確認を求め、追加後も旧履歴を保持。[試験](../tests/test_reviews.py) |
| D17 | D15・D16 | A18 合格 | 移動した段落を再照合しても確定しない。同名見出し2候補から現行ハッシュと位置で再指定し、再改版で再確認。[試験](../tests/test_business.py) |
| D18 | D15・D16・D17 | A19 合格 | 3/5。稟議書の表1・9行2列と見積書の集計 F18 で差額2,000,000円。技術レビューは旧版。[初回画面](screenshots/repairs-initial.png) |
| D18 | 同上 | A20 合格 | [金額訂正で4/5](screenshots/repairs-corrected.png)、[新版のレビューで5/5](screenshots/repairs-final.png)。決裁待ちを保持。決裁記録なしなら不明。[試験](../tests/test_construction.py) |

### 実行環境と確認内容

- Linux、Python 3.12.14、PyYAML 6.0.4、defusedxml 0.7.1、pypdf 6.21.4。pytest 9.2.0 で `python -m pytest -q --junitxml=results.xml` を実行し236件合格、失敗・エラー・スキップ各0。Ruff の check と format --check は src、tests、examples の35ファイルで成功。
- Windows の CI 初回試験で失敗。詳細ログ取得先への接続が制限されていた。Windows の区切り文字で ZIP 生成時に試験用パスが正規化される問題を再現し、試験入力バイトを統一。再実行は [Push](https://github.com/TakuMatsumura/Vicugna-inspector/actions/runs/49377895453)・[PR](https://github.com/TakuMatsumura/Vicugna-inspector/actions/runs/49377909975) とも Ubuntu 3.11・Windows 3.12・macOS 3.13 が成功。
- wheel と sdist で MIT 全文、第三者表示、CSS、CLI 登録を確認。新規仮想環境へ wheel を導入し pip check が成功。Git を PATH から外して手順書、予約9/12→12/12、工事3/5→4/5→5/5 を再現。最終段階の再実行で HTML・JSON のバイト列がそれぞれ一致。
- 6画面をオフライン Chromium に読み込み、幅1280px と360pxで表示、絞り込み、位置、履歴、JSON 一致を確認。ページから外部リクエストなし。[デモの再現方法](../examples/construction/README.md)
- [表の制約](tables.md)・[文書の制約](prose.md)・[比較の制約](business.md)・[レビュー記録の条件](reviews.md) を参照。外部サービスの本人性確認や正式決裁の発行は行わない。

## 次の段階

D19 と D20 でモノレポの名前空間と共通試験記録を整え、D21・D22 で差分の逆参照と GitHub Actions 読取を実装する。D23 で全件検査との一致と既存 CI 設定の不変性を検証する。
