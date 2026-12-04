"""规则 A：绝对最大额定越限。

判定逻辑：对每个网络的每个引脚，比较「网络标称电压」与「该引脚的绝对最大额定」。

三种结果，缺一不可：

* ``ERROR``      —— 超过绝对最大额定，器件会损坏
* ``WARNING``    —— 超出推荐范围但未超绝对最大，可能工作异常
* ``UNDETERMINED`` —— 网络电压推不出、或规格库没有这个引脚的数据

第三种最重要：**不知道必须说不知道**。把它当成"通过"会让报告撒谎；
当成错误又会产生误报。单独一个等级，让使用者自己决定要不要深究。
"""

from __future__ import annotations

from ..extract.netlist import Netlist
from ..knowledge.library import Library
from .base import Severity, Violation, margin_pct
from .netvoltage import describe_source, voltage_from_net_name

RULE_ID = "A.abs_max"


def check_absolute_max(
    netlist: Netlist,
    library: Library,
    *,
    designator_to_part: dict[str, str],
    net_voltages: dict[str, float] | None = None,
) -> list[Violation]:
    """检查所有网络上的引脚是否超过绝对最大额定。

    Args:
        netlist: L1 产出的连接关系。
        library: L2 器件规格库。
        designator_to_part: 位号 -> 立创编号。L1 的文件解析能直接给，
            网表里的 props 里也有 ``Supplier Part``。
        net_voltages: 显式指定的网络电压，优先级高于按名字推断。
            给不出推断依据的网络走这里。
    """
    provided = net_voltages or {}
    out: list[Violation] = []

    for net_name in netlist.net_names:
        pins = netlist.pins_on(net_name)

        # 1) 确定这个网络的电压
        if net_name in provided:
            net_v = provided[net_name]
            net_detail = f"由调用方指定为 {net_v}V"
        else:
            net_v = voltage_from_net_name(net_name)
            net_detail = describe_source(net_name)

        # 2) 每个引脚都检查
        for pin in pins:
            part = designator_to_part.get(pin.designator)
            if not part:
                out.append(Violation(
                    rule=RULE_ID, severity=Severity.UNDETERMINED,
                    message=f"{pin.designator} 不知道对应的立创编号，无法查规格",
                    designator=pin.designator, pin=pin.pin_number,
                    net=net_name, detail=net_detail,
                ))
                continue

            # 引脚在规格库里用名字索引（VCC / GND / OUT ...）
            pin_key = pin.pin_name or pin.pin_number
            abs_max = library.spec(part, pin_key, "vin_abs_max")

            # 电容这类无源器件没有「引脚绝对最大」，但整个器件有额定电压。
            # 退一步用器件级的 voltage_rating，这是同一件事的另一种写法。
            if abs_max is None:
                abs_max = library.parameter(part, "voltage_rating")

            if abs_max is None:
                out.append(Violation(
                    rule=RULE_ID, severity=Severity.UNDETERMINED,
                    message=(f"{pin.designator}.{pin_key} 在规格库里没有绝对最大额定"
                             f"（{part}），无法判定"),
                    designator=pin.designator, pin=pin.pin_number,
                    net=net_name, detail=f"规格库缺少 {part}/{pin_key}/vin_abs_max",
                ))
                continue

            # 3) 网络电压未知，同样无法判定
            abs_num = abs_max.upper_limit()
            if net_v is None:
                out.append(Violation(
                    rule=RULE_ID, severity=Severity.UNDETERMINED,
                    message=f"网络 {net_name} 的电压无法确定，无法判定 {pin.designator}",
                    designator=pin.designator, pin=pin.pin_number,
                    net=net_name, limit=abs_num, unit=abs_max.unit,
                    source=_source_dict(abs_max), detail=net_detail,
                ))
                continue

            # curve 形态没有单一上限，不能当阈值用
            if abs_num is None:
                out.append(Violation(
                    rule=RULE_ID, severity=Severity.UNDETERMINED,
                    message=(f"{pin.designator}.{pin_key} 的绝对最大额定是曲线形态，"
                             f"规则 A 不适用（{part}）"),
                    designator=pin.designator, pin=pin.pin_number,
                    net=net_name, unit=abs_max.unit,
                    source=_source_dict(abs_max), detail=net_detail,
                ))
                continue

            # 限值本身依赖别的参数时，静态值不能直接套用
            if abs_max.depends_on:
                out.append(Violation(
                    rule=RULE_ID, severity=Severity.UNDETERMINED,
                    message=(f"{pin.designator}.{pin_key} 的绝对最大额定依赖 "
                             f"{abs_max.depends_on}，当前规则不支持条件式限值，无法判定"),
                    designator=pin.designator, pin=pin.pin_number,
                    net=net_name, limit=abs_num, unit=abs_max.unit,
                    source=_source_dict(abs_max),
                    detail=f"{net_detail}；限值随 {abs_max.depends_on} 变化",
                ))
                continue

            # 4) 比较
            m = margin_pct(net_v, abs_num)
            if net_v > abs_num:
                out.append(Violation(
                    rule=RULE_ID, severity=Severity.ERROR,
                    message=(f"{pin.designator}.{pin_key} 绝对最大额定 {abs_num}V，"
                             f"所在网络 {net_name} 为 {net_v}V，超出 {net_v - abs_num:.1f}V"),
                    designator=pin.designator, pin=pin.pin_number, net=net_name,
                    measured=net_v, limit=abs_num, unit=abs_max.unit,
                    margin_pct=m, source=_source_dict(abs_max), detail=net_detail,
                ))
                continue

            rec_max = library.spec(part, pin_key, "vin_rec_max")
            rec_num = rec_max.upper_limit() if rec_max is not None else None
            if rec_num is not None and net_v > rec_num:
                out.append(Violation(
                    rule=RULE_ID, severity=Severity.WARNING,
                    message=(f"{pin.designator}.{pin_key} 超出推荐工作上限 "
                             f"{rec_num}V（未超绝对最大 {abs_num}V），"
                             f"网络 {net_name} 为 {net_v}V"),
                    designator=pin.designator, pin=pin.pin_number, net=net_name,
                    measured=net_v, limit=rec_num, unit=rec_max.unit,
                    margin_pct=margin_pct(net_v, rec_num),
                    source=_source_dict(rec_max), detail=net_detail,
                ))

    return out


def _source_dict(spec) -> dict:
    return {
        "doc": spec.source.doc,
        "page": spec.source.page,
        "table": spec.source.table,
        "excerpt": spec.source.excerpt,
    }
