# GitHubへの公開手順（GitHub Desktop使用）

**まずはPrivateで試し、問題がないことを確認した後でPublicへ変更する**ことをおすすめします。

## 0. 重要：普段使っている開発フォルダとは分ける

- 本ZIPを例として `C:\Python\memocha-github` に展開します。
- **普段使っている `C:\Python\memocha` をそのまま公開しないでください。** 個人用のWorker設定、開発用キャッシュ、認証関連データが含まれる可能性があります。
- 展開先に `README.md` と `memocha.py` が直接見えることを確認してください。

## 1. GitHub Desktopで新規リポジトリにする

1. GitHub Desktopを開き、**File → Add local repository** を選びます。
2. 展開した `memocha-github` フォルダを指定します。
3. 「This directory does not appear to be a Git repository」と表示されたら **Create a repository here** を選び、Local path が `C:\Python\memocha-github` であることを確認します。
4. 変更一覧とコミット対象に、`.env`、`wrangler.jsonc`、個人のSQL/JSON/ZIPなどが並んでいないことを確認します。
5. リポジトリが作成され、ファイルが未コミットで表示された場合はコミットします。コミット例：`Prepare MemoCha v0.7.12 release candidate`

## 2. GitHubへアップロード

1. GitHub Desktopで **Publish repository** を選択します。
2. Repository name：`memocha`
3. Description：同梱の `公開用リポジトリの紹介文.txt` からコピーできます。
4. **Keep this code private / Private** にチェックを入れ、最初は非公開にします。
5. 公開したらGitHubのWeb画面でREADMEの画像、日本語、リンク、機密情報を確認します。

## 3. 最終確認後、Publicへ

- READMEの注意事項を読み、技術内容と動作確認範囲が正しいことを確認してください。
- LICENSEの選定は未完了です。**第三者の再利用を認めたい場合は、MITなどのライセンス条件を選択し、必要な権利を確認してください。**
- GitHub Web画面のリポジトリ設定から公開範囲を切り替えます。切り替えるとコード・Issueなどが一般公開されます。公開前に履歴も再確認してください。

## 4. ドキュメントの読み進め方

初めてMemoChaを見る方には、次の順に案内すると特徴が伝わりやすくなります。

1. `README.md`：概要・画面・基本機能
2. `機能紹介.html`：ChatGPT連携とWindows／スマホの利用イメージ
3. `操作ガイド.html`：導入と日常操作
4. `docs/技術解説.md`：実装技術、発生した課題と改善
5. `docs/技術設計と工夫.md`：同期方式や高DPI設計などの詳細

HTMLファイルはダウンロードしてブラウザで開きます。

## 5. 不明なとき

公開手順に迷った場合は、**Privateのまま**GitHub Desktopの画面を確認してください。公開範囲を変更する操作だけ、最後に行えば安全です。

参考：[GitHub公式：新しいリポジトリの作成](https://docs.github.com/ja/repositories/creating-and-managing-repositories/creating-a-new-repository)

## 補足：HTMLページの閲覧

GitHubはHTMLを常にWebページとしてプレビューするわけではありません。`機能紹介.html` と `操作ガイド.html` はリポジトリからダウンロードしてブラウザで開けます。GitHubのトップページではREADMEの画像と概要をそのまま確認できます。
