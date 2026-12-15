# Vicugna Inspector の作業規約

- 既存の作業ツリーを使う。利用者が明示しない限り新しい worktree を作成しない。
- 00_input とルートの LICENSE は原本として保全する。設計の正本は 00_input/Vicugna-Inspector-Spec.md。作業 ID、依存順、受入条件は同じディレクトリのバックログに従う。変更の判断と検証結果は docs に記録する。
- 期待結果を先に固定し、合成データだけを公開する。未実施、保留、失敗、合格を区別し、業務上の承認を自動生成しない。
- 新しい入力形式は readers またはアダプター、検査条件は rules、集計は core と trials、表示は reports に分離する。判定層に通信、外部サービス、ファイル書込を持ち込まない。
- 対象版、条件 ID、範囲、環境、引数、計画・規則を照合する。実績から必須集合を作らない。出所の確認と正式承認は別々に扱う。対象のコード、外部参照、マクロは実行しない。
- 作業前後に git status を確認する。開発環境は CONTRIBUTING.md を参照。変更箇所の試験と python -m pytest -q、ruff check src tests examples tools、ruff format --check src tests examples tools を実行する。出力変更時は新しいフォルダでデモと HTML・JSON の一致を確認する。
