#!/usr/bin/env python3
"""生成一块三电压域的教学板：24V -> 5V -> 3V3，并故意埋入真实违规。

## 这块板子长什么样

    24V 输入
      ├── U1 NE555DR      VCC 接 24V    ✗ 绝对最大 18V，超 6V
      ├── C1 100nF/50V    接 24V        ✓ 余量 26V
      └── U2 AMS1117-3.3  VIN 接 24V    ✗ 绝对最大 15V，超 9V
            └── 3V3 输出
                  ├── U3 LM393DR2G  VCC 接 3V3    ✓
                  └── C2 10uF/25V   接 3V3        ✓

两个真错误，两颗真合格的件。这样报告里既有「报对了」也有「没误报」，
比只有错误的板子更能说明问题。

## 为什么这样设计

- **两个不同器件超限**：证明规则不是只对 NE555 特判
- **两个合格件**：证明没有乱报（误报率也是指标）
- **跨电压域**：3V3 域和 24V 域同时存在，为规则 A 的扩展留基础

## 布局

按 cols 网格摆放，行距 200，列距 200。器件锚点不等于外框中心，
所以连线全部走 `sch_SourcePin.getGeometry` 读真实引脚坐标，不自己算。

用法：

    python3 -I tools/build_multirail.py <sessionId>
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


BUILD_JS = textwrap.dedent("""
    const out = { placed: [], nets: {}, errors: [], pins: [] };

    // 刚 open 的工程，文档树还没加载完；getAllBoardsInfo() 会返回 undefined。
    // 等一会再重试，否则后面读 page[0] 直接 TypeError。
    let boards = null;
    for (let i = 0; i < 40; i++) {
      boards = await eda.dmt_Board.getAllBoardsInfo();
      if (boards && boards.length) break;
      await new Promise(r => setTimeout(r, 300));
      await eda.dmt_Project.waitForReady();
    }
    if (!boards || !boards.length) throw new Error("工程没有 Board，等待 12 秒后仍为空");

    const board = boards[0];
    const sch = board.schematic, page = sch.page[0], pid = board.parentProjectUuid;
    const id = { projectId: pid, schematicName: sch.name, pageName: page.name };

    // 位号 -> {c: 立创编号, x, y}
    const PLAN = [
      { d: "U1", c: "C7593",    x: 300, y: 300 },   // NE555
      { d: "C1", c: "C14663",   x: 600, y: 300 },   // 100nF 50V
      { d: "U2", c: "C6186",    x: 300, y: 600 },   // AMS1117-3.3
      { d: "U3", c: "C7955",    x: 300, y: 900 },   // LM393
      { d: "C2", c: "C15850",   x: 600, y: 900 },   // 10uF 25V
    ];

    // 从网上反查：网络名 -> 应连的 (位号, 引脚号) 列表
    const NET_PLAN = {
      "VCC_24V": [["U1", "8"], ["C1", "1"], ["U2", "3"]],
      "VCC_3V3": [["U3", "8"], ["C2", "1"], ["U2", "2"]],
    };

    const pinsOf = {};
    for (const p of PLAN) {
      const dev = await eda.lib_Device.getByLcscIds(p.c);
      if (!dev) { out.errors.push("找不到器件 " + p.c); continue; }
      const r = await eda.sch_SourcePrimitiveComponent.add(Object.assign({}, id,
        { libraryUuid: dev.libraryUuid, name: dev.name, x: p.x, y: p.y,
          designator: p.d || "U?" }));
      if (!r.ok) { out.errors.push(p.d + ": " + JSON.stringify(r.error)); continue; }
      out.placed.push({ des: r.value.designator, c: p.c, prim: r.value.primitiveId });
      await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });

      const g = await eda.sch_SourcePin.getGeometry(Object.assign({}, id,
        { primitiveId: r.value.primitiveId }));
      if (g.ok) {
        pinsOf[p.d] = {};
        for (const pin of g.value) pinsOf[p.d][pin.pinNumber] = pin;
      }
    }

    // 连接策略（踩坑得来，见 docs/L5-执行层.md）：
    //   1. T 型连接不能把支线端点落在主干中段——电气上不连通，网表会给出 $1Nx。
    //      正确做法：主干在每个分支点拆段，段与支线都带同一个网络名。
    //   2. 同名的多段必须在**连续 add 之间**完成，中间插别的网络会导致不合并（实测）。
    //   3. **不同网络的主干必须错开 x**。若两条主干重合，删除时会互相牵连，
    //      实测导致另一条网络整体消失——这是最隐蔽的回归，必须靠前后对比才能发现。
    //      做法：第一个网络主干在左（引脚向左引出），其余在右（向右引出）。
    const netNames = Object.keys(NET_PLAN);
    for (let ni = 0; ni < netNames.length; ni++) {
      const net = netNames[ni];
      const members = NET_PLAN[net];
      const pts = [];
      for (const [des, num] of members) {
        const pin = (pinsOf[des] || {})[num];
        if (!pin) { out.errors.push("缺引脚 " + des + "." + num); continue; }
        pts.push({ des, num, x: pin.x, y: pin.y });
      }
      if (pts.length < 2) continue;

      const xs = pts.map(p => p.x), ys = pts.map(p => p.y);
      // 第一个网络走左侧走廊，其余走右侧，避免任何两条竖线共线
      const leftSide = ni === 0;
      const trunkX = leftSide ? Math.min(...xs) - 60 : Math.max(...xs) + 60;
      const sortedY = [...new Set(ys)].sort((a, b) => a - b);
      const top = sortedY[0] - 30, bot = sortedY[sortedY.length - 1] + 30;
      const stops = [top, ...sortedY, bot];

      out.nets[net] = { side: leftSide ? "left" : "right", trunkX, segments: [], pins: [] };

      for (let i = 0; i + 1 < stops.length; i++) {
        const w = await eda.sch_SourcePrimitiveWire.add(Object.assign({}, id, {
          line: [trunkX, stops[i], trunkX, stops[i + 1]], net: net }));
        if (!w.ok) out.errors.push(net + " 主干段 " + i + ": " + JSON.stringify(w.error));
        else out.nets[net].segments.push(w.value.primitiveId);
        await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });
      }

      for (const p of pts) {
        const w = await eda.sch_SourcePrimitiveWire.add(Object.assign({}, id, {
          line: [p.x, p.y, trunkX, p.y], net: net }));
        if (!w.ok) out.errors.push(net + " " + p.des + "." + p.num + ": " + JSON.stringify(w.error));
        await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });
        out.nets[net].pins.push(p.des + "." + p.num);
      }
    }

    const tab = await eda.dmt_EditorControl.openDocument(page.uuid);
    await eda.dmt_EditorControl.waitForDocumentReady(tab);
    await eda.sch_Document.waitForAllDocsConsistent({ timeout: 30000 });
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
    r = invoke(argv[1], BUILD_JS)

    print(f"放置 {len(r['placed'])} 颗器件:")
    for p in r["placed"]:
        print(f"  {p['des']:4} {p['c']:10} {p['prim']}")
    if r["errors"]:
        print(f"\n{len(r['errors'])} 个错误:")
        for e in r["errors"]:
            print(f"  ! {e}")
    print()

    by_net: dict[str, list[str]] = {}
    floating: list[str] = []
    for pin in r["pins"]:
        label = f"{pin['des']}.{pin['pin']}({pin['name']})"
        if pin["net"]:
            by_net.setdefault(pin["net"], []).append(label)
        else:
            floating.append(label)

    print(f"网络 {len(by_net)} 个:")
    for net, pins in sorted(by_net.items()):
        print(f"  {net:12} {', '.join(pins)}")
    if floating:
        print(f"\n未连接 {len(floating)} 个: {', '.join(floating[:12])}"
              + (" ..." if len(floating) > 12 else ""))
    return 0 if not r["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
