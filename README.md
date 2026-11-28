# MemoCha（メモチャ）

### ChatGPTに話す。メモが残る。PCでも、スマホでも。

**AIと付箋をつなぐ、Python製Windowsアプリ。** ChatGPT（MCP連携）から付箋の新規作成・一覧取得・本文確認・更新ができ、Cloudflare経由でWindowsとスマホの間でもメモを共有できます。**Windows PCが停止中でもChatGPTからクラウドへ保存できる**のが特徴です（PC側へは次回の受信同期で反映）。

> **最初におすすめ： [機能紹介（Webページ）](https://e-ohtsuka.github.io/memocha/)**  
> 「普通の付箋と何が違う？」「ChatGPTから何ができる？」「技術的な工夫は？」を先に紹介しています。画像付きのWebページとして、そのままブラウザで読める案内です。

**[操作ガイド（Webページ）](https://e-ohtsuka.github.io/memocha/%E6%93%8D%E4%BD%9C%E3%82%AC%E3%82%A4%E3%83%89.html)** · **[技術解説](docs/技術解説.md)** · **[技術設計と工夫](docs/技術設計と工夫.md)**

**3つのポイント：** ① ChatGPTから付箋を操作　② スマホでも閲覧・整理　③ Python GUIとクラウド同期を一体で実装

**Windows単体ならクラウド設定なしで利用可能。** スマホとChatGPT連携は、ご自身のCloudflare環境・GitHub OAuthを設定して利用するオプション機能です。スマホからの本文編集やChatGPTからの削除は、現行版では対応していません。

> **v0.7.12 / ソース公開版** — 高DPI対応とスマホUI改善を反映。第三者のクラウド初期構築・EXE配布は検証中であり、すべての機能をワンクリックで利用できる完成品ではありません。

## まずは画面を見る

| Windowsの付箋 | スマホWeb版（PWA） |
|:---:|:---:|
| ![テストデータのWindows付箋](docs/images/windows付箋_サンプル.png) | <img src="docs/images/スマホ版_サンプル.png" width="240" alt="テストデータのスマホ版画面"> |

※掲載画像は説明用のテストデータです。スマホ版は実際のWorkerに接続した画面ではなく、同じUIのオフラインプレビューです。

## MemoChaでできること

| 領域 | 機能 | 利用シーン |
|---|---|---|
| **Windows** | 色分け・ドラッグ移動・サイズ変更・自動保存・ゴミ箱／復元 | デスクトップに必要な情報を残す |
| **整理** | OFF／ON／TOPの3段階ピン、一覧・検索、起動時の同期確認 | 大切なメモを埋もれさせない |
| **スマホ** | ログイン付きWeb版（PWA）、15秒ごとの自動確認、ピン変更・削除・復元 | 外出先で確認・整理する |
| **クラウド** | 双方向同期、更新番号による競合検出、削除情報の伝達 | 複数端末で状態を揃える |
| **ChatGPT連携** | MCP経由で付箋の新規作成・一覧取得・本文取得・更新 | 「この内容をMemoChaへ」を形にする |
| **配布品質** | Windows高DPI対応、設定画面の階層整理、テストコード | 実際に使うための完成度を高める |

### ChatGPTから操作する例

```text
「今日の重要な予定をMemoChaに保存して」
「この説明を短くまとめてMemoChaに残して」
「MemoChaの開発メモを取得して整理して」
```

Cloudflare上の同期先へ保存できるので、**PCが起動していなくてもChatGPTから新しいメモを登録する設計**です。PCへ表示するには、後でPC側の受信同期が必要です。現時点でリンクのリッチ表示やチェックボックス編集、リマインダーは**未実装**です。

## 技術的な見どころ

- **Python / Tkinterによるデスクトップアプリ**：OSのウィンドウ制御、独自コンテキストメニュー、テーマ、トレイ常駐を実装。
- **高DPI環境への対応**：WindowsのDPI認識をTkの初期化前に設定し、付箋の座標・サイズは従来の論理値を保持。150%表示での文字のぼやけに対処。
- **同期の整合性**：Cloudflare D1に`revision`を保持し、更新時の競合を検出。削除済み付箋の情報（tombstone）を同期し、古いデータによる復活を抑制。
- **操作性と軽量性の両立**：3段階ピンの前後制御はイベント時のみ。無意味な常時監視を避けた構成。
- **認証・権限分離**：GitHub OAuth、所有者のログイン名による制限、同期専用トークン、CSRF検証などを用途別に使い分ける構成。
- **ローカル優先**：クラウドが利用できない場合もWindows側のメモ操作は継続できるよう設計。

詳細：**[設計・実装の解説](docs/技術設計と工夫.md)** ／ **[技術解説](docs/技術解説.md)**

## 3分で試す：Windows版だけで使う

**必要な環境**：Windows、Python 3.10以上（Tkinter付き）。最初にこのリポジトリをZIPで取得・展開するか、クローンしてください。

```powershell
cd <展開したMemoChaフォルダ>
py -m pip install -r requirements.txt
py start_memocha.py
```

付箋のタイトルと本文を編集すると自動保存します。右クリックから管理画面を開けます。データは `%APPDATA%\MemoCha` に保存されます。クラウド連携の設定は不要です。

▶ **[Windows版の詳しい使い方](docs/はじめての使い方.md)**

## スマホ・ChatGPT連携はオプション

```mermaid
flowchart LR
    ChatGPT[ChatGPT / MCP] --> OAuth[GitHub OAuth]
    OAuth --> Worker[Cloudflare Workers]
    Phone[スマホ Web / PWA] <--> Worker
    Worker <--> D1[(Cloudflare D1)]
    Worker <--> KV[(Workers KV)]
    Win[Windows / Python] <--> Worker
    Win <--> Local[(ローカル付箋データ)]
```

外部利用にはご自身のCloudflareアカウント、GitHub OAuth App、D1、KV、Workerの設定が必要です。個人の実環境ID・トークンは同梱していません。**[クラウド構築ガイド（上級者向け）](docs/クラウドとChatGPT連携.md)** を参照してください。

## プロジェクト構成

```text
MemoCha/
├─ memocha.py / memocha_ui.py     # Windows UI・付箋
├─ memocha_dpi.py                 # 高DPI対応
├─ memocha_sync.py                # 同期と競合処理
├─ memocha_cloud.py               # 受信機能
├─ memocha_bridge.py              # ローカル受信機能
├─ start_memocha.py               # 起動入口
├─ build_windows.py               # Windows EXEビルド
├─ memocha-mcp-oauth/
│  ├─ src/                         # Workers / OAuth / MCP / PWA
│  ├─ migrations/                  # D1初期テーブル・ピン拡張
│  └─ wrangler.example.jsonc       # 個人情報を含まない設定例
├─ tests/                         # Python自動テスト
└─ docs/                          # 導入・設計・安全性の説明
```

## テストと現状

```powershell
py -m unittest discover -s tests -v
```

Cloudflare側の型チェックは、クラウド用設定を済ませてから実施します。

```powershell
cd memocha-mcp-oauth
npm ci
npm run type-check
```

この公開候補はソース・説明書・テストを整理したものです。[検証結果の詳細](docs/検証結果.md) も参照してください。**新規PC全機種での動作、第三者のCloudflareへの初回導入、EXE配布は保証できません。** リリース前の項目は[公開前チェックリスト](docs/公開前チェックリスト.md)にまとめています。

## セキュリティとプライバシー

- 認証トークン、実際の付箋、D1バックアップ、個人のWorker設定は公開しません。
- クラウドへの送信は利用者が明示的に設定した場合だけ利用します。
- GitHub OAuthやWorkerを公開するときは、アクセス制御、認証情報の安全な保管、バックアップを利用者自身の環境で確認してください。
- 本ソフトは監査済みの商用セキュリティ製品ではありません。機密情報の保存には十分注意してください。

詳細：[セキュリティと公開範囲](docs/セキュリティと公開範囲.md)

## ライセンス

**未選定です。** GitHub上でソースコードを公開しても、第三者による再利用・改変・再配布の条件は別途定める必要があります。オープンソースライセンスは公開者が選定します。

## 開発の背景

日常的に発生する細かなメモ作業を、手入力や転記を減らしながら扱いやすくするために開発しました。小さなGUIツールから出発し、実際の使用で気づいた課題を検証しながら、クラウド同期・AI連携・スマホ対応・DPI改善まで段階的に拡張しています。

---

関連技術：`Python` `Tkinter` `TypeScript` `Cloudflare Workers` `D1` `OAuth` `MCP` `PWA` `GUI` `Desktop Automation`

**公開を行う場合**：[GitHub Desktopでの公開手順](GitHub公開手順.md) を最初に確認してください。
