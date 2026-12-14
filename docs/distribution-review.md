# 配布前の調査と照合手順（D29・A32）

調査日は 2026年12月14日 UTC（日本時間12月15日）。対象は Vicugna Inspector v0.4、Python 配布名と CLI は `vicugna-inspector`。名称の一次調査と配布物の機械照合を分けて記録する。**商標・特許の調査が未完了のため、D29 と A32 は保留**。この記録から公開の承認や権利上の結論は出せない。

## 名称と既存ソフトウェア

[GitHub のリポジトリ検索 API](https://docs.github.com/en/rest/search/search#search-repositories) の `GET /search/repositories` に以下の文字列を `q` として指定した。いずれも応答の `incomplete_results` は false。説明文・名称の検索であり、ソース全文や配布バイナリの名称調査は含まない。

| 検索式 | 観測した結果 |
|---|---|
| `"Vicugna Inspector" in:name,description`、`vicugna-inspector in:name` | 各1件。このプロジェクトの [TakuMatsumura/Vicugna-inspector](https://github.com/TakuMatsumura/Vicugna-inspector) |
| `vicugnainspector in:name` | 0件 |
| `"Vicuna Inspector" in:name,description`、`"Vicuña Inspector" in:name,description`、`"ビクーニャ インスペクター" in:name,description` | 各0件 |
| `vicugna in:name is:public` | 33件。Vicugna シリーズのほか [BGI-Alpacas/vicugna](https://github.com/BGI-Alpacas/vicugna)、[ZenXir/Vicugna](https://github.com/ZenXir/Vicugna) などに同じ語を含む |

公開パッケージの検査では、各 API の末尾の名前を表の候補に置換して GET を実行した。

| 対象と照会先 | 候補と結果 |
|---|---|
| [PyPI](https://pypi.org/pypi/vicugna-inspector/json) | `vicugna-inspector`、`vicugna_inspector`、`vicugnainspector`、`vicugna`、`vicuna-inspector` は HTTP 404。[vicuna](https://pypi.org/pypi/vicuna/json) は HTTP 200、チャットボットの説明がある |
| [npm](https://registry.npmjs.org/vicugna-inspector) | `vicugna-inspector`、`vicugna`、`vicuna-inspector` はいずれも HTTP 404 |
| [crates.io](https://crates.io/api/v1/crates/vicugna-inspector) | `vicugna-inspector`、`vicugna`、`vicuna-inspector` はいずれも HTTP 404 |

404 は照会時点に対象のメタデータが返らなかったことを示す。予約名、過去の配布、別名 CLI、各 OS のコマンド衝突、商標登録の有無は分からない。公開前に登録先の命名条件と類似名を再確認する。製品の案内にはシリーズ名と機能名の両方を記載する。

## 商標・特許の未確認事項

下記の公開サービスへの HTTPS 接続はいずれもこのクラウド環境でトンネル確立時に HTTP 403 となった。検索結果は取得できていない。権利調査の記録は検索時の画面または公報番号、検索日、対象国・地域、検索式、判断者とともに別途残す。

| 種別 | 接続を試みた公開サービス | 今回の範囲 |
|---|---|---|
| 商標・特許 | [J-PlatPat](https://www.j-platpat.inpit.go.jp/) | 入口に接続できず |
| 商標 | [WIPO Global Brand Database](https://branddb.wipo.int/)、[USPTO Trademark Search](https://tmsearch.uspto.gov/)、[TMview](https://www.tmdn.org/tmview/) | 入口に接続できず |
| 特許 | [WIPO PATENTSCOPE](https://patentscope.wipo.int/search/en/search.jsf)、[USPTO Patent Public Search](https://ppubs.uspto.gov/pubwebapp/) | 入口に接続できず |
| 特許 | [Google Patents](https://patents.google.com/) | 検索 URL の `q` に `"software testing" "test evidence" "commit"` を指定。結果未取得 |
| 特許 | [Espacenet](https://worldwide.espacenet.com/patent/search) | 検索 URL の `q` に `"test evidence" AND "software version"` を指定。結果未取得 |

引き続き、公開対象地域で `Vicugna Inspector`、`Vicugna`、`Vicuna`、`Vicuña`、ビクーニャなどの文字・称呼の類似性と、ソフトウェアや検査サービスに関する指定商品・役務を調べる。特許は「ソフトウェア試験」「証跡」「対象版」「再試行」「差分検査」と英語の同義語を組み合わせる。候補公報があれば、有効地域、法的状態、請求項と実装の関係を公開責任者が専門家と確認する。

## ライセンスと配布範囲

ルートの [LICENSE](../LICENSE) は Copyright (c) 2026 TakuMatsumura。[GitHub の MIT テンプレート](https://api.github.com/licenses/mit) の年と著作権者を置換した本文と、末尾の空白を除き一致した。改行を LF に統一したファイルの SHA-256 は `7d6e4769e242648f8219127a70c01ab721426d7bb19dbb032a046c1fc7523f67`。

PyPI の各版の JSON メタデータと、手元の実行時依存パッケージの LICENSE を確認した。[NOTICE.md](../NOTICE.md) の該当節と全文が一致した。改行と各行末の空白は比較時に正規化した。

| 実行時依存物と参照先 | ライセンス | 再配布時の確認点 |
|---|---|---|
| [PyYAML 6.0.4](https://pypi.org/pypi/PyYAML/6.0.4/json) | MIT | 著作権表示と許諾文を保持する。ネイティブライブラリも配る場合は別途確認する |
| [defusedxml 0.7.1](https://pypi.org/pypi/defusedxml/0.7.1/json) | PSF License 2 | ライセンスと著作権表示を保持し、改変した場合は変更内容を明記する |
| [pypdf 6.21.4](https://pypi.org/pypi/pypdf/6.21.4/json) | BSD-3-Clause | 著作権・条件・免責の保持、著者名を用いた推奨表示の制限を確認する |

依存物は別途インストールする。今回の確認範囲は本体の wheel と sdist。Python 本体、Git、GitHub CLI、開発ツールを含む配布や、依存物をまとめた実行形式は対象外。依存物の版変更時は当該版の条件と表示を再確認する。

## 公開例の点検

`946a18d` 時点の [画面例](screenshots/) 10枚を画像として確認した。単独手順書、予約の初回・再検査、稟議の3段階、モノレポ、Node.js、差分、Actions の内容は合成例と対応している。画像中に個人名、実組織の試験・決裁情報、認証情報や実作業ディレクトリの絶対パスは見当たらなかった。予約の XML 3件、Node.js のイベント、Actions と稟議の生成元も合成データであることを照合した。画像・例を差し替えた場合は再点検する。利用者試験の記入済み観察記録は配布対象に含めない。

## 成果物の再検査

配布候補と同一のソース、上記の実行時依存物を用意し、リポジトリ直下で実行する。

```sh
python tools/verify_distribution.py dist
```

`pyproject.toml` の版に対応する wheel と sdist の2ファイルだけを調べる。個別の場所は `--wheel` と `--sdist` で指定できる。ファイルをメモリ上に展開し、パス、構成、ソースとの差異、製品名、CLI 登録、依存宣言、MIT 全文、第三者表示、wheel の RECORD を照合する。成功時は各ファイルの SHA-256 と収録件数を返す。異なる版の出力や、インストール後の挙動はこのコマンドでは確認しない。

秘密鍵や認証情報の代表的な文字列、ローカル絶対パス、非公開向けのファイル名も検出対象に含める。この検査だけで記録の由来、任意の機微情報や画像中の文字は判別できない。公開例、スクリーンショット、収録ファイルの由来は公開前に目視でも照合し、別環境で導入結果を記録する。`tests/test_distribution.py` の正常・異常系は合成アーカイブでの検査器の試験に限る。
