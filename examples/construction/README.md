# 工事稟議 K-014 の再検査

インストール後にリポジトリのルートで実行する。出力先は毎回新しいフォルダを指定する。

```sh
python examples/construction.py ./construction-output
```

デモは架空の修繕工事について、稟議書（DOCX）と見積書（XLSX）、技術レビュー記録、外部の決裁待ち記録を生成する。Office のインストールや外部サービスへの接続は不要。[計画](plan.yaml)は同じ5条件で固定し、[手計算の期待値](../../docs/fixtures.md)と照合する。

| 開くファイル | 充足 | 確認する点 |
|---|---|---|
| `initial/report.html` | 3/5 | 案件番号、工期の順序、担当部署が充足。申請額と見積額の差は200万円。技術レビューは旧版のみ |
| `corrected/report.html` | 4/5 | 起案者が申請額を3,200万円に訂正して新版を固定。C04 が解消し、C05 は新版の技術レビュー待ち |
| `final/report.html` | 5/5 | 技術担当が新版一式を確認。旧版の記録は除外理由とともに残り、出所未検証・決裁待ち |

各フォルダに同じ内容の `report.json` がある。検査対象は `versions/initial/target` と `versions/corrected/target` にある。稟議書の表の9行目と、見積書「集計」の F18 を照合する。案件、工期、通貨、税区分、工事範囲が同じで、初回は申請額3,000万円、見積額3,200万円。どちらを訂正するかは起案者が原本から判断する。

## 技術レビューと決裁を分けて確かめる

旧版（`versions/prior`）では両額とも2,900万円。これに対する `tech-01` は初回版にも訂正版にも使えない。訂正版の稟議書と見積書を対象にした `tech-02` を追加して再検査する。デモを作成した直後に次のコマンドで最終段階だけを再現できる。

```sh
cd construction-output
vicugna-inspector check versions/corrected/plan.lock.json --review versions/prior/review.json --review versions/corrected/review.json --approval versions/corrected/decision.json --previous corrected/report.json --out replay
```

`--approval` を省くと5/5のまま決裁状態が不明になる。技術レビューの採用から決裁済みとは推定しない。

```sh
vicugna-inspector check versions/corrected/plan.lock.json --review versions/corrected/review.json --out no-decision
```
