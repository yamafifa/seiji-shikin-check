#!/usr/bin/env bash
# 検査を全部動かす。Python と画面の検査を同時に動かし、どれかが落ちたら失敗で終わる
set -euo pipefail
cd "$(dirname "$0")"
# Windows から wsl.exe で直接動かすと、uv と node の場所が PATH に入っていない
PATH="$HOME/.local/bin:$HOME/.local/share/mise/shims:$PATH"

python_code() {
  uv run --locked ruff format --check . &&
    uv run --locked ruff check . &&
    uv run --locked mypy
}
# ファイルごとに分けて、4つずつ同時に動かす
python_tests() {
  find tests -name 'test_*.py' -print0 |
    xargs -0 -n 1 -P 4 uv run --locked pytest -q --tb=short -p no:cacheprovider
}
screen() {
  cd web || return 1
  # 入れたときの package-lock.json と違うときだけ、部品を入れ直す
  local installed=node_modules/.installed-lock.json
  cmp -s package-lock.json "$installed" ||
    { npm ci && cp package-lock.json "$installed"; } || return 1
  npm run --silent check
}

logs=$(mktemp -d)
trap 'rm -rf "$logs"' EXIT
jobs=(python_code python_tests screen)
ids=()
for job in "${jobs[@]}"; do
  "$job" >"$logs/$job" 2>&1 &
  ids+=($!)
done
failed=0
for i in "${!jobs[@]}"; do
  result=成功
  wait "${ids[$i]}" || { result=失敗; failed=1; }
  echo "== ${jobs[$i]}：$result"
  cat "$logs/${jobs[$i]}"
done
uv run --locked python -m seiji_shikin.guard || failed=1
[ "$failed" = 0 ] && echo "検査は全部成功" || echo "失敗した検査がある"
exit "$failed"
