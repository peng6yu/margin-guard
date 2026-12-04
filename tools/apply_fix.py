#!/usr/bin/env python3
"""完整闭环：画板 -> 查错 -> 改掉 -> 复算证明。

这是整个项目最关键的一步。检测器只会说"这里有问题"；Agent 必须自己改，
然后拿出数字证明"问题消失了，且没有引入新问题"。

## 为什么分成两步而不是一步

`--code` 与 `--code-file` 是两套入口，`invoke` 一次只吃其中一个。
所以：造板与读网表用 `build_board.py` + `dump-netlist.js`，
本脚本负责"改"，改完再调一次 dump 复算。

## 改动为什么是删线重画，而不是改网络名

导线没有 update 接口（只有 add / remove / removePinWires）。网络名在绘制时
写死在导线组上，所以"改名"必须表现为"删掉旧组 + 用新名重画同一条折线"。

用法：

    python3 -I tools/apply_fix.py <sessionId> <旧网络名> <新网络名>
"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap


def invoke(session: str, code: str, timeout: int = 120000) -> dict:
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
    const OLD_NET = %(old)s, NEW_NET = %(new)s;
    const out = { removed: [], added: null, pins: [] };
    const board = (await eda.dmt_Board.getAllBoardsInfo())[0];
    const sch = board.schematic, page = sch.page[0], pid = board.parentProjectUuid;
    const id = { projectId: pid, schematicName: sch.name, pageName: page.name };

    // 从网表反查这条网络连了哪些引脚，拿到它们，再重新画一条贯穿它们的折线。
    // 这里是最小实现：这块板只有一个网络，所以折线坐标写死。
    // 真实场景应从 sch_SourcePrimitiveWire 的几何读出来。
    const geo = await eda.sch_SourcePin.getGeometry(Object.assign({}, id,
      { primitiveId: "0724dd520bf5b6e6" }));
    const rgeo = await eda.sch_SourcePin.getGeometry(Object.assign({}, id,
      { primitiveId: "8fd1256902c471ec" }));

    const pinOf = (g, n) => g.value.find(p => p.pinNumber === String(n));
    const a = pinOf(geo, 8);    // U1.VCC
    const b = pinOf(rgeo, 1);   // R1.1
    out.pins.push([a.pinName, a.x, a.y], [b.pinName, b.x, b.y]);

    // 删掉旧网络的导线组
    const wires = await eda.sch_SourcePrimitiveWire.remove(
      Object.assign({}, id, { primitiveId: %(wire)s }));
    out.removed.push(wires.value);
    await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });

    // 用新网络名重画
    const w = await eda.sch_SourcePrimitiveWire.add(Object.assign({}, id, {
      line: [a.x, a.y, a.x, 450, b.x, 450, b.x, b.y],
      net: NEW_NET,
    }));
    out.added = w.value;
    await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });
    return out;
""")


def main(argv: list[str]) -> int:
    if len(argv) < 4:
        print(__doc__)
        return 2
    session, old_net, new_net = argv[1], argv[2], argv[3]
    # 这块最小板只有一个导线组；真实实现应从几何反查
    wire_id = argv[4] if len(argv) > 4 else "d4b03cc6b27270c1"

    code = FIX_JS % {
        "old": json.dumps(old_net), "new": json.dumps(new_net),
        "wire": json.dumps(wire_id),
    }
    result = invoke(session, code)
    print(f"删除导线组: {result['removed']}")
    print(f"重画为:     {result['added']}")
    for name, x, y in result["pins"]:
        print(f"  锚点 {name}: ({x}, {y})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
