#!/bin/bash
# Document Translator を macOS で起動する（README.md の「macOS で使う」）。
# Finder でダブルクリックすると「ターミナル」で開く。止めるときは、このウインドウで Ctrl+C を1回押す。
# 注意：このファイルの改行は LF のままにする（CRLF にすると bash が読めない）。

cd "$(dirname "$0")" || exit 1
PORT=8765
URL="http://localhost:$PORT"

fail() {
  echo
  echo "起動できませんでした：$1"
  echo "上のメッセージを確かめてください。Enter キーでこのウインドウを閉じます。"
  read -r _
  exit 1
}

# すでに動いていれば、新しく起動せずにブラウザーだけ開く（同じデータを2つのサーバーで使わないため）
if [ "$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/api/health" 2>/dev/null)" = "200" ]; then
  echo "Document Translator はすでに動いています。ブラウザーを開きます。"
  open "$URL"
  exit 0
fi

# Python 3.12 以上を探す（macOS に最初から入っている python3 は古いことが多い）
find_python() {
  for cmd in python3.14 python3.13 python3.12 python3; do
    if command -v "$cmd" >/dev/null 2>&1 &&
      "$cmd" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
      echo "$cmd"
      return 0
    fi
  done
  return 1
}

PY=backend/.venv/bin/python
if [ ! -x "$PY" ]; then
  echo "[準備] Python の仮想環境を作ります（初回だけ。数分かかります）…"
  SYS_PY=$(find_python) || fail "Python 3.12 以上が見つかりません。https://www.python.org/downloads/ からインストールするか、Homebrew で brew install python@3.13 を実行してください。"
  "$SYS_PY" -m venv backend/.venv || fail "仮想環境を作れませんでした。"
  "$PY" -m pip install --upgrade pip || fail "pip を更新できませんでした。"
  "$PY" -m pip install -r backend/requirements.txt || fail "必要なライブラリをインストールできませんでした。"
fi

# PLaMo 3 Translate の MLX 版を動かす環境（serve.py 用）。MLX 版は LM Studio では読み込めないため、
# ツールがこの環境でモデルに同梱の serve.py を起動する。同期フォルダーに入れないよう、ホームの下に作る
DT_HOME_DIR="${DT_HOME:-$HOME/.document-translator}"
MLX_PY="$DT_HOME_DIR/mlx-venv/bin/python"
MLX_DONE="$DT_HOME_DIR/mlx-venv/.requirements-mlx.txt"  # 入れ終わった版の控え
if [ "${DT_ENGINE:-mlx}" = "mlx" ] && ! "$MLX_PY" -c 'import mlx_lm' >/dev/null 2>&1; then
  echo "[準備] MLX 版のモデルを動かす環境を作ります（初回だけ。数分かかります）…"
  MLX_SYS_PY=$(find_python) || fail "Python 3.12 以上が見つかりません。"
  "$MLX_SYS_PY" -m venv "$DT_HOME_DIR/mlx-venv" || fail "MLX 用の仮想環境を作れませんでした。"
  "$MLX_PY" -m pip install --upgrade pip || fail "pip を更新できませんでした。"
  "$MLX_PY" -m pip install -r backend/requirements-mlx.txt || fail "MLX 用のライブラリをインストールできませんでした。"
  cp backend/requirements-mlx.txt "$MLX_DONE"
elif [ "${DT_ENGINE:-mlx}" = "mlx" ] && ! cmp -s backend/requirements-mlx.txt "$MLX_DONE"; then
  # 前に入れたときからライブラリの版の指定が変わった（脆弱性の修正など）
  echo "[準備] MLX 用のライブラリを新しくします…"
  if "$MLX_PY" -m pip install -r backend/requirements-mlx.txt; then
    cp backend/requirements-mlx.txt "$MLX_DONE"
  else
    echo "[注意] MLX 用のライブラリを新しくできませんでした。前の版のまま起動します（次の起動でやり直します）。"
  fi
fi

# 画面がないか、元ファイルより古ければビルドする（ほかの PC で直した画面が同期で届いたときも。build_ui.py）
"$PY" backend/build_ui.py || fail "画面をビルドできませんでした。"

echo "Document Translator を起動します：$URL"
echo "止めるときは、このウインドウで Ctrl+C を1回押し、数秒待ってください。"
(sleep 3 && open "$URL") &

# --timeout-graceful-shutdown 3：ブラウザーが進み具合を受け取る接続を開いたままにするため。
#   これがないと、Ctrl+C を押してもその接続が閉じるのを待ち続け、止まらない。
# --http app.lingering:LingeringHTTPProtocol：応答を送った直後に接続を閉じると、最後のデータが
#   届かないことがある問題の対策（基本設計書 9.3）。
stopped_by_user=0
trap 'stopped_by_user=1' INT  # Ctrl+C はサーバーにも届き、サーバーが終了の処理をする
"$PY" -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port "$PORT" \
  --timeout-graceful-shutdown 3 --http app.lingering:LingeringHTTPProtocol
status=$?

# Ctrl+C で止めたときは、そのまま終わる。それ以外で止まったとき（ポートが使われている、など）は、
# メッセージを読めるように待つ
if [ "$stopped_by_user" -eq 0 ] && [ "$status" -ne 0 ]; then
  fail "サーバーが止まりました（終了コード $status）。"
fi
echo "Document Translator を終了しました。このウインドウは閉じてかまいません。"
