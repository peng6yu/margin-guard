#!/usr/bin/env python3
"""把一条网络的电压改掉：读全部导线几何 -> 删旧组 -> 按原几何用新名重画。

## 为什么不是改个名字

`sch_SourcePrimitiveWire` 只有 add / remove / removePinWires，没有改名的接口。
网络名在绘制时写死在导线组上，所以「改名」在 API 层面就是「删掉旧的、按原样重画」。
这不是绕路，是这个数据模型的事实。

## 为什么读几何而不是记坐标

之前的小板子把坐标写死在脚本里，板子一改就失效。这里从
`sch_PrimitiveWire.getAll()` 读出每根线的 `line` 与 `primitiveId`，原样重画，
所以不论板子多大、布局怎么变，修复都成立。

## 同名合并的顺序陷阱

同名的多段导线必须在**连续 add 之间**完成；中间插了别的网络，已落定的组不会
再并进来。本脚本先删完全部旧线，再原样重画，天然满足这个顺序。

用法：

    python3 -I tools/retarget_net.py <sessionId> <旧网络名> <新网络名>
"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap


def invoke(session: str, code: str, timeout: int = 180000) -> dict:
    proc = subprocess.run(
        ["lceda-pro", "invoke", "--session", session, "--code", code,
         "--timeout", str(timeout)],
        capture_output=True, text=True,
    )
    line = (proc.stdout or "").split("\n")[0].strip()
    if not line:
        raise RuntimeError(f"invoke 无输出: {proc.stderr[:400]}")
    out = json.loads(line)
    if not out.get("ok"):
        raise RuntimeError(f"invoke 失败: {out.get('error')}")
    return out["value"]


FIX_JS = textwrap.dedent("""
    const OLD = %(old)s, NEW = %(new)s;
    const out = { found: 0, removed: 0, redrawn: 0, before: [], after: [] };

    const boards = await eda.dmt_Board.getAllBoardsInfo();
    if (!boards || !boards.length) throw new Error("没有 Board");
    const board = boards[0];
    const sch = board.schematic, page = sch.page[0], pid = board.parentProjectUuid;
    const id = { projectId: pid, schematicName: sch.name, pageName: page.name };

    const tab = await eda.dmt_EditorControl.openDocument(page.uuid);
    await eda.dmt_EditorControl.waitForDocumentReady(tab);
    await eda.sch_Document.waitForAllDocsConsistent({ timeout: 30000 });

    const all = await eda.sch_PrimitiveWire.getAll();
    const hits = all.filter(w => w.net === OLD);
    out.found = hits.length;
    out.before = hits.map(w => w.line);

    for (const w of hits) {
      const r = await eda.sch_SourcePrimitiveWire.remove(
        Object.assign({}, id, { primitiveId: w.primitiveId }));
      if (r.ok) out.removed++;
      await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });
    }

    // 原样重画，只换网络名。保持顺序连续，确保同名组并进同一个网络。
    for (const w of hits) {
      const r = await eda.sch_SourcePrimitiveWire.add(Object.assign({}, id, {
        line: w.line, net: NEW }));
      if (r.ok) out.redrawn++;
      else out.before.push(["ADD_FAIL", JSON.stringify(r.error), w.line]);
      await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });
    }

    await eda.sch_Document.waitForAllDocsConsistent({ timeout: 30000 });
    const nl = JSON.parse(await eda.sch_Netlist.getNetlist("JLCEDA"));
    for (const c of Object.values(nl.components || {})) {
      const p = c.props || {};
      for (const [pn, info] of Object.entries(c.pinInfoMap || {})) {
        if (info.net) out.after.push(p.Designator + "." + pn + " -> " + info.net);
      }
    }
    return out;
""")


def main(argv: list[str]) -> int:
    if len(argv) < 4:
        print(__doc__)
        return 2
    r = invoke(argv[1], FIX_JS % {"old": json.dumps(argv[2]),
                                  "new": json.dumps(argv[3])})
    print(f"找到 {r['found']} 段导线属于 {argv[2]}")
    for line in r["before"]:
        print(f"  {line}")
    print(f"删除 {r['removed']} 段 / 重画 {r['redrawn']} 段 -> {argv[3]}")
    print("\n修改后的连接:")
    for x in r["after"]:
        print(f"  {x}")
    return 0 if r["removed"] == r["redrawn"] == r["found"] else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
