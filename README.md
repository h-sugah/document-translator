# Document Translator

英語などで書かれた PDF・Markdown・EPUB・テキストの文書を、**自分の PC の中だけで**日本語に翻訳するツールです。ブラウザーで操作します。

翻訳には、株式会社 Preferred Networks（PFN）の翻訳専用の AI モデル **PLaMo 3 Translate** を使います。モデルは自分の PC で動かすので、文書をインターネット上のサービスに送りません。社外に出せない資料や、手元の論文・電子書籍も、安心して訳せます。

**Built with PLaMo**

## できること

- **文書をまるごと翻訳**：PDF・Markdown・EPUB・テキストのファイルを画面にドロップするだけで訳せます。文章を貼り付けて訳すこともできます。
- **原文と訳文を並べて読める**：訳し終わった部分から、すぐに読み始められます。
- **訳文を直せる**：気になる部分だけを訳し直したり、手で直したりできます。
- **表記をそろえる**：文体（だ・である調／です・ます調）をそろえます。人名や専門用語の訳し方を指定することもできます。
- **長い文書も途中で止めて、あとで再開できる**：ツールや PC を終了しても、続きから訳せます。
- **好きな形式で保存**：Markdown・テキスト・HTML と、それぞれの対訳（原文と訳文を並べたもの）でダウンロードできます。

## 動く環境

| | Windows | Mac |
|---|---|---|
| OS | Windows 11 | macOS（Apple Silicon：M1 以降） |
| AI モデルを動かすソフト | [LM Studio](https://lmstudio.ai)（無料） | このツールが自分で動かします（モデルのダウンロードにだけ LM Studio を使います） |
| モデルの種類 | PLaMo 3 Translate の **GGUF 版** | PLaMo 3 Translate の **MLX 版** |
| 必要なソフト | Python 3.12 以上、Node.js 20 以上 | Python 3.12 以上、Node.js 20 以上 |

モデルには大きさの違う版があります。大きいほど訳の質は上がりますが、多くのメモリが必要です。

| モデル例 | 大きさの目安 | メモリの目安 |
|---|---|---|
| 31B（GGUF Q4_K_M／MLX 4bit） | 約 19GB | Windows は GPU のメモリが多い PC、Mac はメモリ 32GB 以上 |
| 8B（GGUF／MLX 4bit） | 約 6GB | Mac はメモリ 16GB 以上 |

迷ったら、まず小さいモデルから試してみてください。

## PLaMo 3 Translate のライセンス

このツールにモデルは入っていません。モデルは自分でダウンロードしてください。モデルの利用条件は **[PLaMo Community License](https://huggingface.co/pfnet/plamo-3-translate-31b)** に従ってください。

---

## インストール

### 1. 必要なソフトを入れる

**Python 3.12 以上**
- Windows：[python.org](https://www.python.org/downloads/) からインストーラーをダウンロードして入れます。
- Mac：[python.org](https://www.python.org/downloads/) から入れるか、Homebrew で `brew install python@3.13` を実行します。Mac に最初から入っている `python3` は古いことが多いので、新しく入れてください。

**Node.js 20 以上**（最初の起動で画面を作るのに使います）
- [nodejs.org](https://nodejs.org/) から「LTS」版を入れます。Mac では `brew install node` でもかまいません。

**LM Studio**
- [lmstudio.ai](https://lmstudio.ai) からダウンロードして入れます。

### 2. モデルをダウンロードする

LM Studio を起動し、左側の「Discover」（虫めがねのアイコン）で `plamo-3-translate` を検索します。

- **Windows**：GGUF 版を選びます（例：`pfnet/plamo-3-translate-31b-GGUF` の Q4_K_M、または 8B の GGUF 版）。
- **Mac**：**MLX 版**を選びます（例：`pfnet/plamo-3-translate-8b-MLX-4bit`）。

> Mac の MLX 版は、LM Studio では読み込めません（モデルに付いている専用のプログラムが必要なため）。このツールが、そのプログラムを使ってモデルを動かします。LM Studio はダウンロードに使うだけです。

### 3. このツールをダウンロードする

このページの上にある緑の「**Code**」ボタンを押し、「**Download ZIP**」を選びます。ダウンロードした ZIP を展開し、好きな場所に置いてください。

Git を使う人は、`git clone` でもかまいません。

---

## 起動のしかた

### Windows

1. **LM Studio でサーバーを開始します。**
   - LM Studio の「Developer」（開発者）タブを開き、サーバーを開始します（ポート 1234）。
   - モデルは、先に読み込んでおいてもかまいません。設定の「JIT 読み込み」（Just-In-Time）が有効なら、最初の翻訳のときに自動で読み込まれます。
2. ツールのフォルダーにある **`start.bat`** をダブルクリックします。
   - 初回は、必要なライブラリのインストールと画面の作成を行うため、数分かかります。
   - 準備が終わると、ブラウザーで `http://localhost:8765` が開きます。
   - 「Windows によって PC が保護されました」と出たときは、「詳細情報」→「実行」を押してください。

### Mac

1. ツールのフォルダーにある **`start.command`** をダブルクリックします。「ターミナル」が開きます。
   - 初回は、必要なライブラリのインストールと画面の作成を行うため、数分かかります。
   - 準備が終わると、ブラウザーで `http://localhost:8765` が開きます。
   - 最初の翻訳では、モデルの読み込みに数十秒かかります。
2. 開けないときは、次のどちらかを試してください。
   - **「開発元を確認できないため開けません」と出る**：`start.command` を右クリック（または `control` キーを押しながらクリック）して「開く」を選びます。それでも開けないときは、「システム設定」→「プライバシーとセキュリティ」の下のほうにある「このまま開く」を押します。
   - **ダブルクリックしても何も起きない・「アクセス権がありません」と出る**：「ターミナル」を開き、次のように入力します（`cd` のあとに、ツールのフォルダーをターミナルのウインドウにドラッグすると、場所が入ります）。

     ```bash
     cd "ツールのフォルダーの場所"
     chmod +x start.command
     ./start.command
     ```

2回目からは、`start.bat`（Windows）または `start.command`（Mac）をダブルクリックするだけです。すでに動いているときは、新しく起動せずにブラウザーを開くだけです。

---

## 使い方

1. **文書を取り込む**：画面にファイルをドロップするか、「ファイルを選ぶ」で選びます（PDF / Markdown / EPUB / TXT）。文章を直接訳したいときは「テキストを貼り付けて翻訳」を使います。
2. **訳す範囲を選ぶ**：プレビュー画面で、訳す章を選びます。「文書の種類」（論文、小説など）を選ぶと、それに合った訳し方になります。
3. **必要なら、用語と文脈を入れる**（「うまく訳すためのこつ」を参照）。
4. **「翻訳を開始」を押す**：訳し終わった部分から、画面に表示されます。原文と訳文を並べて読むこともできます。
5. **保存する**：右上の「⬇ ダウンロード」から、形式を選んで保存します。

途中で止めたいときは「一時停止」を押します。あとで「再開」を押すと、続きから訳します。

## 終了のしかた

ツールの本体は、起動したときに開いた黒いウインドウ（Windows はコマンドプロンプト、Mac はターミナル）で動いています。**ブラウザーのタブを閉じても、ツールは止まりません**（翻訳も続きます）。

1. その黒いウインドウをクリックして選びます。
2. **`Ctrl` ＋ `C`**（Mac は **`control` ＋ `C`**）を**1回だけ**押し、数秒待ちます。
   - 翻訳中の文書は、自動で「一時停止」になります。次に起動したとき、「再開」で続きから訳せます。
   - 途中で `CancelledError` などのメッセージが出ることがありますが、問題はありません。
3. Windows で `バッチ ジョブを終了しますか (Y/N)?` と聞かれたら、`Y` を押して `Enter` を押します。
4. ウインドウが閉じれば（Mac では「Document Translator を終了しました」と出れば）、終了です。

> ウインドウを「×」で閉じたり、翻訳中に PC の電源を切ったりしても、データは失われません。次に起動したときに、翻訳中だった文書は「一時停止」になっているので、「再開」で続きから訳せます。ただし、ふだんは上の手順で終了してください。

---

## うまく訳すためのこつ

- **人名・製品名・専門用語は「用語」に入れる**：文書全体で訳し方がそろいます。長い文書では、翻訳を始める前に「原文から用語を抽出」を押すと、何度も出てくる語と訳語の案が入ります。案を確かめ、要らないものは × で消してから翻訳を始めてください。
- **「文脈」に分野や登場人物を書く**：例「学術論文。分野：自然言語処理」「小説。主な登場人物：Alice（アリス、少女）」。
- **気になる部分は訳し直す**：その部分だけを、文体や文脈を変えて訳し直せます。手で直した部分は、元に戻すこともできます。
- **英数字と日本語の間の空白**：初期設定では「Pythonで」のように空白を入れません。「Python で」にしたいときは、設定画面で変えてください。

## 設定

画面右上の「設定」から変えられます。

- **モデルを変える**：PLaMo 3 Translate のほかの大きさ（31B・8B など）に切り替えられます。Windows では LM Studio に入っている GGUF 版から、Mac ではダウンロードした MLX 版から選びます。ほかの種類のモデル（PLaMo 2 Translate など）は使えません。
- **大きな文書を速く訳したいとき**
  - Windows：LM Studio でモデルを読み込むときの「コンテキスト長」を増やすと、同時に訳せる数が増えます。目安は「約 4,000〜5,500 × 同時に訳す数」です（例：4件同時なら 16,384 以上）。
  - Mac：設定画面の「1件の上限」と「同時に訳す数」で決まります。メモリが足りずに止まるときは、「同時に訳す数」を減らすか、小さいモデルにしてください。

設定は、ツールのフォルダーの `config/settings.toml` に保存されます（初めて起動したときに作られます）。

## 困ったとき

| 症状 | 対処内容 |
|---|---|
| 「LM Studio に接続できません」と出る（Windows） | LM Studio を起動し、「Developer」タブでサーバーを開始してください。ポートが 1234 でないときは、設定画面の「URL」を合わせます |
| 「モデルが見つかりません」と出る | 設定画面の「モデル」で、ダウンロードしたモデルを選んでください |
| 翻訳中に「通信に失敗しました」と出て一時停止した | LM Studio（Mac では、このツール）を起動し直してから、「再開」を押してください |
| Mac で、翻訳中にモデルが止まる | メモリが足りていない可能性があります。設定画面で「同時に訳す数」を減らすか、小さいモデルにしてください |
| 起動したウインドウに「起動できませんでした」と出る | そのウインドウに出ている理由を確かめてください。Python や Node.js が入っていないことがよくあります |

## データの保存場所

取り込んだ文書・翻訳結果・ログは、ホームフォルダーの `.document-translator` に保存します。

- Windows：`%USERPROFILE%\.document-translator`
- Mac：`~/.document-translator`（Finder で `command` ＋ `shift` ＋ `.` を押すと、隠しフォルダーが見えます）

データベースのバックアップを、その日の最初の起動のときに `backups` フォルダーに作ります（直近の 5 個を残します）。保存場所は、環境変数 `DT_HOME` で変えられます。

---

## 開発者向け

画面は React（Vite）、サーバーは Python（FastAPI）で作っています。翻訳は、LM Studio または mlx-lm のサーバーの `/v1/completions` を呼び出します。

```bash
# サーバー（backend フォルダーで）
.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest -q          # テスト
.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8765 --timeout-graceful-shutdown 3 --http app.lingering:LingeringHTTPProtocol

# 画面（frontend フォルダーで）
npm run dev                                     # http://127.0.0.1:5173（/api はサーバーへ中継）
npm run build

# 画面を使わずに翻訳を試す（backend フォルダーで）
.venv\Scripts\python.exe -m app.cli translate 文書.md

# 翻訳の質の評価（backend フォルダーで。評価に使う文書は、自分で .eval-docs に置く）
.venv\Scripts\python.exe -m eval.run <ラベル> [--cases keeper,q3] [--history 2] [--glossary auto]
.venv\Scripts\python.exe -m eval.compare ..\.eval-results\<結果1> ..\.eval-results\<結果2>
```

Mac では、`.venv\Scripts\python.exe` を `.venv/bin/python` に、パスの `\` を `/` に読み替えてください。

- 使うエンジンは OS で決まります（Windows：LM Studio、Mac：MLX）。環境変数 `DT_ENGINE`（`lmstudio` / `mlx`）で変えられます。
- Mac の MLX 版を動かす環境は、`start.command` が `~/.document-translator/mlx-venv` に作ります（`backend/requirements-mlx.txt`）。

## ライセンス

このツールのプログラムは [MIT License](LICENSE) で公開しています。

翻訳に使う PLaMo 3 Translate のモデルは、このツールに含まれていません。モデルの利用には [PLaMo Community License](https://huggingface.co/pfnet/plamo-3-translate-31b) が適用されます。

このツールは個人が作ったもので、株式会社 Preferred Networks が作ったり、保証したりしているものではありません。
