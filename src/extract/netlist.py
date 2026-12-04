"""L1 网表：把编辑器算出的网表转成「网络 -> 引脚」索引。

为什么不自己从走线几何推连接：导线只是路过引脚不等于连接（官方文档明确指出）。
网表由编辑器画布计算得出，是唯一权威来源。

数据来源是 ``SCH_Netlist.getNetlist('JLCEDA')`` 返回的 JSON，形状为::

    {"components": {"gge1": {"props": {"Designator": "U1", ...},
                             "pinInfoMap": {"8": {"name": "VCC", "number": "8",
                                                  "net": "VCC_24V"}}}}}

即「器件 -> 引脚 -> 网络」。规则层需要的是反过来的索引，所以这里做一次反转。
顶层**没有** ``nets`` 字段，网上的一些说法是错的。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field


class NetlistFormatError(ValueError):
    """网表 JSON 不符合预期结构。"""


@dataclass(frozen=True)
class NetPin:
    """网表里的一个连接点。"""

    designator: str
    pin_number: str
    pin_name: str = ""
    # 器件在网表里的键（形如 gge1），与工程文件里的图元 id 不是一回事
    component_key: str = ""


@dataclass
class Netlist:
    """一块板的连接关系。"""

    # 网络名 -> 该网络上的引脚；未连接（net 为空）的引脚不进入这里
    nets: dict[str, list[NetPin]] = field(default_factory=dict)
    # 未连接的引脚，单独留着——规则层要区分「没接」和「接了但没名字」
    floating: list[NetPin] = field(default_factory=list)
    # 位号 -> 器件在网表里的键，用于回查属性
    component_keys: dict[str, str] = field(default_factory=dict)
    diagnostics: list[str] = field(default_factory=list)

    @property
    def net_names(self) -> list[str]:
        return sorted(self.nets)

    def pins_on(self, net: str) -> list[NetPin]:
        return self.nets.get(net, [])


def parse_netlist_json(text: str) -> Netlist:
    """解析 JLCEDA 格式的网表 JSON。

    空字符串（编辑器在文档未激活时会返回它）视为「没有网表」，明确报错而不是
    静默返回空表——否则上层会误以为这块板没有连接。
    """
    if not text or not text.strip():
        raise NetlistFormatError(
            "网表为空。常见原因：图页没有被 openDocument 打开并激活，"
            "或没有等待 waitForAllDocsConsistent 完成。"
        )
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise NetlistFormatError(f"网表不是合法 JSON: {e}") from e
    if not isinstance(data, dict):
        raise NetlistFormatError("网表顶层应为对象")
    comps = data.get("components")
    if not isinstance(comps, dict):
        raise NetlistFormatError("网表缺少 components 字段")

    nl = Netlist()
    for comp_key, comp in comps.items():
        if not isinstance(comp, dict):
            continue
        props = comp.get("props") if isinstance(comp.get("props"), dict) else {}
        designator = props.get("Designator") or comp_key
        designator = str(designator)
        nl.component_keys.setdefault(designator, str(comp_key))

        pin_map = comp.get("pinInfoMap")
        if not isinstance(pin_map, dict):
            continue
        for pin in pin_map.values():
            if not isinstance(pin, dict):
                continue
            pin_no = str(pin.get("number", ""))
            if not pin_no:
                continue
            np = NetPin(
                designator=designator,
                pin_number=pin_no,
                pin_name=str(pin.get("name", "")),
                component_key=str(comp_key),
            )
            net = pin.get("net")
            if isinstance(net, str) and net.strip():
                nl.nets.setdefault(net, []).append(np)
            else:
                nl.floating.append(np)

    if not nl.nets and not nl.floating:
        nl.diagnostics.append(
            "网表里没有任何引脚：可能图页是空的，或器件未被正确放置。"
        )
    return nl
