# <img src="memocha-mcp-oauth/src/memocha-192.png" width="32" height="32" alt=""> MemoCha（メモチャ）

### ChatGPTに話す。メモが残る。PCでも、スマホでも。

**AIと付箋をつなぐ、Python製Windowsアプリ。** ChatGPT（MCP連携）から付箋の新規作成・一覧取得・本文確認・更新ができ、Cloudflare経由でWindowsとスマホの間でもメモを共有できます。**Windows PCが停止中でもChatGPTからクラウドへ保存できる**のが特徴です（PC側へは次回の受信同期で反映）。

> **最初におすすめ： [機能紹介（Webページ）](https://e-ohtsuka.github.io/memocha/)**  
> 「普通の付箋と何が違う？」「ChatGPTから何ができる？」「技術的な工夫は？」を先に紹介しています。画像付きのWebページとして、そのままブラウザで読める案内です。

**[操作ガイド（Webページ）](https://e-ohtsuka.github.io/memocha/%E6%93%8D%E4%BD%9C%E3%82%AC%E3%82%A4%E3%83%89.html)** · **[技術解説](docs/技術解説.md)** · **[技術設計と工夫](docs/技術設計と工夫.md)**

**3つのポイント：** ① ChatGPTから付箋を操作　② スマホでも閲覧・整理　③ Python GUIとクラウド同期を一体で実装

**Windows単体ならクラウド設定なしで利用可能。** スマホとChatGPT連携は、ご自身のCloudflare環境・GitHub OAuthを設定して利用するオプション機能です。スマホWeb版の画面では本文を閲覧でき、本文の編集はWindows版またはChatGPT連携から行えます。ChatGPTからの削除は、現行版では対応していません。

> **Windows版 v0.7.14 / ソース公開版** — MemoChaは個人利用のために開発したアプリです。GitHubでは就職活動用の技術ポートフォリオとして、ソース、テスト、ドキュメント、ビルド手順を公開します。EXEと配布用ZIPは公開対象外です。

## まずは画面を見る

| Windowsの付箋 | スマホWeb版（PWA） |
|:---:|:---:|
| ![テストデータのWindows付箋](docs/images/windows付箋_サンプル.png) | <img src="docs/images/スマホ版_サンプル.png" width="240" alt="テストデータのスマホ版画面"> |

※掲載画像は説明用のテストデータです。スマホ版は実際のWorkerに接続した画面ではなく、同じUIのオフラインプレビューです。

## MemoChaでできること

| 領域 | 機能 | 利用シーン |
|---|---|---|
| **Windows** | 本文の列表示・フォント選択・色分け・ドラッグ移動・サイズ変更・自動保存・ゴミ箱／復元 | デスクトップに必要な情報を残す |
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
.\scripts\memocha-python.ps1 -m pip install -r requirements.txt
.\scripts\memocha-python.ps1 start_memocha.py --production
```

付箋のタイトルと本文を編集すると自動保存します。右クリックから管理画面を開けます。Windows単体の利用にクラウド設定は不要です。

### 起動方法と保存先

| 用途 | 起動方法 | 保存先 | ローカル受信 |
|---|---|---|---|
| 通常使用 | `.\scripts\memocha-python.ps1 start_memocha.py --production` または `MemoCha.exe` | `%APPDATA%\MemoCha` | `127.0.0.1:8765` |
| 開発・動作確認 | `.\scripts\memocha-python.ps1 start_memocha.py` | `%LOCALAPPDATA%\MemoCha-dev` | `127.0.0.1:8766` |

通常使用モードは以前のソース版やEXEと同じ保存先を使います。モードの切り替えによる付箋や設定の移動・コピーはありません。既存の付箋を使う場合は通常使用モードを選び、同じ保存先を使うEXEとソース版は一方ずつ起動してください。

開発モードではクラウドの受信・同期とWindows自動起動の設定変更が無効です。開発用の保存先を利用できない場合は、エラーを表示して終了します。受信だけを試す `.\scripts\memocha-python.ps1 memocha_bridge.py` も開発専用で、同じ開発用保存先とポートを使います。単独受信とデスクトップ内蔵の受信は一方ずつ起動してください。

▶ **[Windows版の詳しい使い方](docs/はじめての使い方.md)**

### 予定表や週間天気予報を付箋に表示する

列を実際のタブ文字で区切り、表の1行目に見出しを書きます。複数の表を並べる場合は、表の間に空行を入れます。Windows版は各列の文字幅を計測し、数値の列を見出しとそろえて右寄せします。見出しには太字と下線、数値には太字を使います。内容が付箋の表示範囲を超えた方向にだけスクロールバーが表示されます。

週間天気予報では、最高気温と日曜日を赤系、最低気温と土曜日を青系で表示します。☀・☁などの天気マークも背景に合わせて色分けされます。日付と数値は半角で入力してください。以下の例は実際のタブ文字で区切っており、そのまま付箋に貼り付けられます。

```text
日付	マーク	最高	最低	降水	天気
11/29(日)	☁	14°	7°	30%	曇り
11/30(月)	☀	15°	5°	10%	快晴
12/01(火)	🌤	19°	11°	20%	晴れ時々曇り
```

見出しを省く場合は、各行を「日付、天気マーク、最高気温、最低気温、降水確率、天気」の順にします。日付は `MM/DD` または `YYYY/MM/DD` とし、土日の色分けには例のように曜日を添えます。最高・最低気温には `14°` や `-7°`、降水確率には `30%`、天気には「晴れ時々曇り」などを入力してください。

ChatGPTに作成や更新を頼むときは「日付・マーク・最高・最低・降水・天気の6列を、実際のタブ文字で区切ってMemoChaに保存して。日付と数値は半角で」と指定します。

本文フォントの初期設定は「自動選択（推奨）」です。文章や箇条書きは標準フォントで表示し、コードフェンスで囲んだコードだけを等幅で表示します。手動で変更する場合は、管理画面で対象の付箋を選び、一覧下の「詳細設定」を開きます。どの設定でも、表の列揃えや天気予報の装飾は維持されます。Windowsの等幅表示はBIZ UDゴシックを優先します。設定は付箋ごとにWindows側に保存され、再起動後も維持されます。本文はタブを含むテキストとして編集・コピー・貼り付けができ、スマホWeb版では本文を閲覧できます。スマホから本文を更新する場合は、ChatGPTのMemoCha連携を使います。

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
├─ memocha.ico                    # Windows版の正式アイコン
├─ memocha_rich_text.py            # 本文のタブ整列と装飾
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
.\scripts\memocha-python.ps1 -m unittest discover -s tests -v
```

Workerの型チェックにはNode.jsとnpmの依存パッケージを用意します。Cloudflareの運用設定や認証情報は不要です。

```powershell
cd memocha-mcp-oauth
npm ci
npm run type-check
```

公開前はリポジトリ直下で `.\scripts\memocha-python.ps1 security_check.py` を実行します。開発・ビルド・テストにはインストール済みの Python 3.14.5 を使います。実機設定は Git 管理外の `memocha-secrets` に配置し、場所を変更するときは `MEMOCHA_SECRETS_DIR` に絶対パスを設定します。詳しい手順は [セキュリティと公開範囲](docs/セキュリティと公開範囲.md)、[公開前チェックリスト](docs/公開前チェックリスト.md)、[隔離環境での最終動作確認](docs/最終動作検証手順.md) を参照してください。

## セキュリティとプライバシー

- 認証トークン、実際の付箋、D1バックアップ、個人のWorker設定は公開しません。
- クラウドへの送信は、通常使用モードで利用者が明示的に設定した場合に利用します。
- GitHub OAuthやWorkerを公開するときは、アクセス制御、認証情報の安全な保管、バックアップを利用者自身の環境で確認してください。
- 本ソフトは監査済みの商用セキュリティ製品ではありません。機密情報の保存には十分注意してください。

詳細：[セキュリティと公開範囲](docs/セキュリティと公開範囲.md)

## 公開範囲とライセンス

MemoCha本体へのMIT等のライセンス採用は保留しています。GitHubでの閲覧・フォークにはGitHubの利用規約が適用されます。第三者コードには各提供元のライセンスが適用されます。[外部ライブラリと出典](docs/セキュリティと公開範囲.md#外部ライブラリと出典)

スマホWeb版のPWAアイコンは、図形と「M」の線画で構成したMemoCha専用の画像です。

別PCでのEXE動作と第三者のCloudflare環境での初回構築は未確認です。同梱ライブラリの再配布条件は、将来EXEを一般配布するときに確認します。[検証記録](docs/検証結果.md)

## 開発の背景

日常的に発生する細かなメモ作業を、手入力や転記を減らしながら扱いやすくするために開発しました。小さなGUIツールから出発し、実際の使用で気づいた課題を検証しながら、クラウド同期・AI連携・スマホ対応・DPI改善まで段階的に拡張しています。

---

関連技術：`Python` `Tkinter` `TypeScript` `Cloudflare Workers` `D1` `OAuth` `MCP` `PWA` `GUI` `Desktop Automation`

**公開を行う場合**：[GitHub Desktopでの公開手順](GitHub公開手順.md) を最初に確認してください。
