# GitHubへの公開手順（GitHub Desktop使用）

クローン後、リポジトリ直下で `.\scripts\memocha-python.ps1 -InstallHook` を実行します。インストール済みの Python 3.14.5 が標準の場所と異なる場合は、先に `MEMOCHA_PYTHON` へ実行ファイルの絶対パスを設定します。 `git hook run pre-commit` でコミットせずに動作を確認できます。フック未導入の作業ツリーは公開前検査を通過できません。

フックとシェルスクリプトは、このリポジトリの `.gitattributes` により LF でチェックアウトされます。初めてフックを公開用コミットへ含めるときは `git add --chmod=+x -- .githooks/pre-commit` でステージし、`git ls-files --stage -- .githooks/pre-commit` が `100755` であることを確認します。

公開前に `.\scripts\memocha-python.ps1 security_check.py` を実行し、別の場所に作った成果物は `--artifact <パス>` で追加します。失敗箇所を解消して再実行し、配布対象に出た SKIP は生成・検査を済ませてから公開します。[検査・ひな形・復旧手順](docs/セキュリティと公開範囲.md)

**まずはPrivateで試し、問題がないことを確認した後でPublicへ変更する**ことをおすすめします。

MemoChaは個人利用を主目的とし、GitHubでは就職活動用の技術ポートフォリオとしてソース、テスト、紹介・操作ガイド、ビルド手順を公開します。EXE、配布用ZIP、個人データ、認証情報、運用設定、バックアップは公開用フォルダに入れません。

## 0. 重要：普段使っている開発フォルダとは分ける

- 公開対象を確認し、作業フォルダの隣に `..\memocha-public` などの公開用フォルダを用意します。元の `.git` はコピーしません。
- 普段の開発フォルダには運用設定や開発用キャッシュが入ることがあります。GitHub Desktopには公開用フォルダを指定してください。
- 展開先に `README.md` と `memocha.py` が直接見えることを確認してください。

## 1. GitHub Desktopで新規リポジトリにする

1. GitHub Desktopを開き、**File → Add local repository** を選びます。
2. 用意した `memocha-public` フォルダを指定します。
3. 「This directory does not appear to be a Git repository」と表示されたら **Create a repository here** を選び、Local path が公開用フォルダを指していることを確認します。
4. 変更一覧とコミット対象に、`.env`、`wrangler.jsonc`、個人のSQL/JSON/ZIPなどが並んでいないことを確認します。
5. リポジトリが作成され、ファイルが未コミットで表示された場合はコミットします。コミット例は `Finalize MemoCha v0.7.14 portfolio release` です。

## 2. GitHubへアップロード

1. GitHub Desktopで **Publish repository** を選択します。
2. Repository name：`memocha`
3. Description：同梱の `公開用リポジトリの紹介文.txt` からコピーできます。
4. **Keep this code private / Private** にチェックを入れ、最初は非公開にします。
5. 公開したらGitHubのWeb画面でREADMEの画像、日本語、リンク、機密情報を確認します。

## 3. 最終確認後、Publicへ

- READMEの注意事項を読み、技術内容と動作確認範囲が正しいことを確認してください。
- MemoCha本体へのMIT等のライセンス採用は保留します。同梱する第三者コードや画像の出典、掲載権限、必要なライセンス表示は公開前に確認します。[公開前チェックリスト](docs/公開前チェックリスト.md)
- GitHub Web画面のリポジトリ設定から公開範囲を切り替えます。切り替えるとコード・Issueなどが一般公開されます。公開前に履歴も再確認してください。

## 4. ドキュメントの読み進め方

初めてMemoChaを見る方には、次の順に案内すると特徴が伝わりやすくなります。

1. `README.md`：概要・画面・基本機能
2. `機能紹介.html`：ChatGPT連携とWindows／スマホの利用イメージ
3. `操作ガイド.html`：導入と日常操作
4. `docs/技術解説.md`：実装技術、発生した課題と改善
5. `docs/技術設計と工夫.md`：同期方式や高DPI設計などの詳細

HTMLファイルはGitHub Pagesで閲覧できます。ローカルで見る場合はフォルダ構成を保って展開し、`index.html` をブラウザで開きます。

## 5. 不明なとき

公開手順に迷った場合は、**Privateのまま**GitHub Desktopの画面を確認してください。公開範囲を変更する操作だけ、最後に行えば安全です。

参考：[GitHub公式：新しいリポジトリの作成](https://docs.github.com/ja/repositories/creating-and-managing-repositories/creating-a-new-repository)

## 補足：HTMLページの閲覧

GitHubリポジトリのファイル一覧からHTMLを開くと、ソースコードが表示されます。説明を読む場合はREADMEの「機能紹介」「操作ガイド」からGitHub Pagesへ進むか、リポジトリのZIPを展開してブラウザで `index.html` を開いてください。
