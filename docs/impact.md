# パッケージと変更の波及（D19・D21）

[受入条件](v03-acceptance.md) A21・A23・A25 の実行例は
[モノレポの計画](../examples/monorepo/packages.yaml) と
[オフラインデモ](../examples/monorepo.py) を参照する。

## 同名の試験を分ける

```yaml
packages:
  - {id: web, root: apps/web, depends_on: [shared/guide.md]}
  - {id: api, root: apps/api, depends_on: [shared/guide.md]}
checks:
  - {id: T01, rule: test, scope: web, test: "test_booking::reserve"}
  - {id: T01, rule: test, scope: api, test: "test_booking::reserve"}
```

- `packages` を使う場合、すべての試験にパッケージ ID を `scope` として記載する。
  実行記録にも同じ ID が必要。上例で web だけが成功すれば 1/2。api では
  `WRONG_SCOPE` として扱い、同じ試験名を別パッケージの成功に振り替えない。
  宣言したルート配下に検査対象ファイルが一つもない場合は
  `PACKAGE_UNAVAILABLE` で該当パッケージの試験を判定不能にする。
  全体の文書条件は `scope` 省略または `.` を使える。
- パッケージのディレクトリは重ねない。OS の大文字小文字の解釈による
  混同を避け、大小だけが違う重複も拒否する。ファイル位置、`root`、`depends_on`
  はすべて計画の検査対象ルートからの相対パス。`/` で区切り、
  `..`、絶対パスは使わない。パッケージ指定がない既存計画の `scope` は従来どおり。
- `depends_on` には対象内の共有ファイルを列挙する。共有ファイルがない場合は
  `[]` を明示する。依存関係の宣言を省略した場合は影響範囲が不明として全件を検査する。
  ディレクトリやワイルドカードの展開、コードからの依存関係の推測は行わない。

## 前回のローカル結果と比較する

対象や規則が変わった場合は新しいロックを作る。例では前回のローカル結果を
`previous/report.json`、新しい固定計画を `next.lock.json` とする。

```sh
vicugna-inspector check next.lock.json --previous previous/report.json --incremental --out delta
vicugna-inspector check next.lock.json --previous previous/report.json --out full
```

両方に同じ今回の実行・確認記録を渡す。比較時は対象版・充足数に加えて、
各項目の状態、採用・除外理由、次の作業も照合する。

1. 前回と今回の対象一覧を、相対パスと内容ハッシュ、読取状態で照合する。
   期待パスだけが残っているファイルは削除に含める。`added`、`deleted` の中で
   同じハッシュの対応が 1 対 1 の場合に限り、`moved` に移動候補を併記する。
   移動先と移動元の両方を影響範囲に残す。
2. 旧版と新版の両方から対象内への参照を集めて逆向きにたどる。
   たとえば `web → 共通手順書 → 別紙` の別紙を削除すると、変更していない
   手順書と web の参照元も `affected` に入る。循環した参照は同じパスを二度たどらない。
   手順書を `depends_on` に含む api も `packages` に残す。
   `dependencies` には各パッケージの明示した依存先を列挙する。
3. `--incremental` を指定しても、全ファイルの版を確認し、証跡や承認を再照合する。
   前回のファイル一覧から対象ハッシュを再計算し、入力ハッシュ、読取処理の版、計画・規則を確認する。
   再利用できるのは、影響範囲外の `file.exists`、`heading.exists`、`link.exists` で
   ファイルの存在、一意の見出し、参照先の存在を今回の一覧から独立に裏付けられる位置情報。
   一覧にある見出しと参照は一括で索引化し、以前の行番号や SHA-256 と一致した場合に個別の文書検索を省く。
   位置不明、曖昧、欠落の場合やその他の条件は改めて検査する。過去の成功・理由・次の作業は流用しない。
   `reused` と `rechecked` にはそれぞれ抽出を再利用した項目と再確認した項目を記録する。
   読み取り自体や実行記録の照合を省略する最適化は含まない。

## 全件検査に戻す理由

| コード | 条件 |
|---|---|
| NO_BASELINE / FULL_REQUESTED | 初回、または全件検査を選択 |
| INVALID_BASELINE | 前回の対象一覧、ハッシュ、参照の整合性が不明 |
| RULESET_CHANGED / READER_CHANGED | 判定規則版または読取処理の版が違う |
| PLAN_CHANGED | 計画条件・規則設定・対応表などのハッシュが違う |
| SCOPE_CHANGED | 対象範囲、除外、Git リポジトリまたは検査位置が違う |
| UNKNOWN_DEPENDENCY | 共有資料や依存宣言の不足、外部・範囲外参照、解析の不確実性、未対応形式の変更、所属を追跡できない変更 |

依存先の消失により全件検査に戻る場合も、依存宣言と削除パスを保存する。
差分が使えないことで、計画の分母や CI の設定を変更しない。

## v0.4 の比較用索引

`check` の実行時に `--save-baseline` を加えると、比較可能なローカル判定結果について `report.html` と `report.json` に加えて `baseline.json` も保存できる。初回の計画案は `plan.json`、更新後の計画案は `next.json` とし、原本の入れ替えや変更の前後で別々に固定する。

```sh
vicugna-inspector lock plan.json --out first.lock.json
vicugna-inspector check first.lock.json --results first-run.json --out first --save-baseline
# 対象を更新し、新版を固定してから今回の試験結果を取得する
vicugna-inspector lock next.json --out next.lock.json
vicugna-inspector check next.lock.json --results next-run.json --previous first/baseline.json --incremental --out next --save-baseline
```

- 索引の形式は `vicugna-inspector.baseline/v1`。対象一覧、計画ハッシュ、規則版、全条件の識別子・状態・理由・位置、対象外の未解決項目を保持する。移動候補の再確認を引き継ぐ。採用・除外した個別の試験履歴は完全版にだけ保存する。
- `--previous` は従来の `report.json` にも対応する。どちらを渡しても今回の対象と記録の照合は省略しない。索引が破損していたら処理を止めるので、保存済みの完全版で再試行する。チェックサムは破損検出用であり、出所の検証は行わない。
- ローカル版は索引を含めて同じ機密性で扱う。共有版での生成と、共有版からの再検査はできない。出力先には新しいディレクトリを用いる。
