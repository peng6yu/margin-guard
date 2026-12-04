#!/usr/bin/env python3
"""从零造一块原理图板子，用代码而非手工。

## 为什么需要它

这条链的第一半是「画图」：一块板子从无到有。它同时解决三件事：

1. **测试集**：自己画的板子，缺陷在哪自己知道，才能算出检出率
2. **回归**：改规则后跑一遍，确认没退化
3. **演示**：一次跑完「画 -> 查 -> 改 -> 验」，不用人点鼠标

## 三条必须遵守的规则（都是踩坑换来的）

1. **建工程用 `open --path`，不要用 `createProject` 的返回值**
   `createProject` 返回 `undefined`，工程确实建了，但必须重新 `open --path` 才能拿到
   已初始化的 Board / Schematic / Page。新建的 bare session 里 `getAllBoardsInfo()`
   返回 undefined。

2. **每次 `add` 之后必须 `waitForPersistReady`**
   接着放下一个器件，否则拿到的 ID 或源数据可能是旧的。

3. **一条网络必须用一条折线一次画完，并带 `net`**
   分多次 `add` 画相连的线，即使端点重合，网表里也会分裂成 `$1N3`
   这类自动网络名，两个引脚不连通。这条最反直觉，实测确认。

## 坐标怎么算

器件放置的 `x/y` 是**锚点**，不是外框中心。引脚绝对坐标 = 锚点 + 符号内相对坐标。
相对坐标用 `lib_Symbol.getGeometry(symbolUuid, libraryUuid)` 拿，放置后可用
`sch_SourcePin.getGeometry(primitiveId)` 复核。

用法：

    # 1. 建一个空工程（只需一次）
    lceda-pro open --headless true
    #    在 session 里跑 createProject，然后关掉

    # 2. 用工程路径打开，拿到 session
    lceda-pro open --path <工程>/<工程>.eprj3 --headless true

    # 3. 造板子
    python3 -I tools/build_board.py <sessionId>
"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap


def invoke(session: str, code: str, timeout: int = 120000) -> dict:
    """在 session 里跑一段 JS，返回解析后的结果。"""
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


# 一块 555 定时器板：U1 的 VCC 接到 24V，这是真违规（绝对最大 18V）
BUILD_JS = textwrap.dedent("""
    const out = { placed: [], nets: {}, pins: [] };
    const board = (await eda.dmt_Board.getAllBoardsInfo())[0];
    const sch = board.schematic, page = sch.page[0], pid = board.parentProjectUuid;
    const id = { projectId: pid, schematicName: sch.name, pageName: page.name };

    const u1 = await eda.lib_Device.getByLcscIds("C7593");
    const r1 = await eda.lib_Device.getByLcscIds("C25804");

    const a = await eda.sch_SourcePrimitiveComponent.add(Object.assign({}, id,
      { libraryUuid: u1.libraryUuid, name: u1.name, x: 400, y: 300, designator: "U1" }));
    out.placed.push(a.value);
    await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });

    const b = await eda.sch_SourcePrimitiveComponent.add(Object.assign({}, id,
      { libraryUuid: r1.libraryUuid, name: r1.name, x: 300, y: 500, designator: "R1" }));
    out.placed.push(b.value);
    await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });

    // U1.VCC 在 (390,350)，R1.1 在 (280,500)。一条折线画完，带网络名。
    const w = await eda.sch_SourcePrimitiveWire.add(Object.assign({}, id, {
      line: [390, 350, 390, 450, 280, 450, 280, 500],
      net: "VCC_24V",
    }));
    out.nets.VCC_24V = w.value;
    await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });

    const tab = await eda.dmt_EditorControl.openDocument(page.uuid);
    await eda.dmt_EditorControl.waitForDocumentReady(tab);
    await eda.sch_Document.waitForAllDocsConsistent({ timeout: 20000 });
    const nl = JSON.parse(await eda.sch_Netlist.getNetlist("JLCEDA"));
    for (const c of Object.values(nl.components || {})) {
      const p = c.props || {};
      for (const [pn, info] of Object.entries(c.pinInfoMap || {})) {
        out.pins.push({ des: p.Designator, pin: pn, name: info.name, net: info.net });
      }
    }
    return out;
""")


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    session = argv[1]

    result = invoke(session, BUILD_JS)
    print(f"放置器件: {len(result['placed'])} 个")
    for p in result["placed"]:
        print(f"  {p['designator']:4} {p['primitiveId']}")
    print()

    by_net: dict[str, list[str]] = {}
    for pin in result["pins"]:
        if pin["net"]:
            by_net.setdefault(pin["net"], []).append(f"{pin['des']}.{pin['pin']}")
    print(f"网络 {len(by_net)} 个:")
    for net, pins in sorted(by_net.items()):
        print(f"  {net:12} {', '.join(pins)}")
    floating = [f"{p['des']}.{p['pin']}" for p in result["pins"] if not p["net"]]
    if floating:
        print(f"  未连接      {', '.join(floating)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
