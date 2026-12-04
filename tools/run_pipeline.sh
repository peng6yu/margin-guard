#!/usr/bin/env bash
# 最小闭环一键跑通：真实工程 -> 网表 -> 规则 A -> 报告
#
# 用法: tools/run_pipeline.sh <工程>.eprj3
#
# 前置：lceda-pro 客户端在运行（doctor 返回 connected:true）。
set -euo pipefail

PROJECT="${1:-}"
if [[ -z "$PROJECT" ]]; then
  echo "用法: $0 <工程>.eprj3" >&2
  exit 2
fi
if [[ ! -e "$PROJECT" ]]; then
  echo "工程不存在: $PROJECT" >&2
  exit 2
fi

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${TMPDIR:-/tmp}/margin-guard"
mkdir -p "$OUT_DIR"
NETLIST="$OUT_DIR/netlist.json"

echo "== 1/3 打开工程 =="
SESSION=$(lceda-pro open --path "$PROJECT" --headless true \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["value"]["sessionId"])')
echo "   session: $SESSION"

cleanup() {
  lceda-pro session close --session "$SESSION" --destroy true >/dev/null 2>&1 || true
}
trap cleanup EXIT

echo "== 2/3 导出网表 =="
lceda-pro invoke --session "$SESSION" --code-file "$HERE/dump-netlist.js" --timeout 60000 \
  | python3 -c '
import json, sys
d = json.load(sys.stdin)
if not d.get("ok"):
    print("导出失败:", d.get("error"), file=sys.stderr)
    raise SystemExit(1)
json.dump(d["value"], open(sys.argv[1], "w", encoding="utf-8"), ensure_ascii=False)
print("   网表已写入", sys.argv[1])
' "$NETLIST"

echo "== 3/3 跑规则 A =="
python3 -I "$HERE/run_rule_a.py" "$NETLIST"
