# オフラインで再現する

インストール後、リポジトリのルートで実行する。出力は毎回新しいフォルダを指定する。

```sh
python examples/demo.py ./demo-output
```

1. `demo-output/guide/report.html` を開く。手順書だけを一時フォルダにコピーして探索する。12行目の参照先、18行目の仮記入候補を確認する。必須件数は未定義。
2. `demo-output/initial/report.html` を開く。成功記録は12件、充足は9/12。T09 は同じ実行の再提出。T10 と T11 は R02 の二重予約防止に関わるが旧版。候補Bで再試験する。T12 は記録の所在を先に調べる。
3. `demo-output/final/report.html` で候補Bの3件を追加した結果を確認する。12/12 でも出所は未検証、正式承認待ち。各 HTML と同じディレクトリの `report.json` に機械可読の内訳がある。

[期待値と根拠](../docs/fixtures.md)は実装前の手計算表にまとめた。

## 証跡を自分で追加する

デモは[予約アプリ](booking-demo/target/)、[外部対応表](booking-demo/mapping.yaml)、[計画](booking-demo/plan.yaml)を出力先にコピーし、対象に含むリリース名が異なる候補AとBを別々に固定する。入力の [JUnit XML](booking-demo/submissions/) は公開用の合成記録。例を再現するため実行記録と承認待ちの記録を生成している。実際の試験では必ず[試験時点の情報](../docs/evidence.md)を記録する。

個別コマンドを試すにはデモ実行後、次の手順で別フォルダに再出力する。最初の `check` は未充足のため終了コード1、次は0を返す。

```sh
cd demo-output
vicugna-inspector check plan.lock.json --approval approval.json --evidence prior.json --evidence current.json --out before
vicugna-inspector check plan.lock.json --approval approval.json --evidence prior.json --evidence current.json --evidence additional.json --previous before/report.json --out after
```

`--approval approval.json` を省略すると承認状態は不明になる。別の新しい出力先に対し、リポジトリのルートから `python examples/demo.py ./suite-output --suite` で一括実行の計画も試せる。同じ3件を別実行で追加しても9/12のまま。再実行の単位は試験一式となる。

## 予約アプリ自体を試験する

Inspector は検査対象のコードを実行しない。サンプルアプリの動作も確認したい場合は、開発用依存関係の導入後、リポジトリのルートから次を実行する。実際の出力には実行ホスト名などが入り得るため公開サンプルに追加しない。

```sh
cd examples/booking-demo/target
python -B -m pytest --rootdir=. -p no:cacheprovider -q test_booking.py
```
