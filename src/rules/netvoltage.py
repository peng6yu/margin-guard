"""从网络名推断标称电压。

这是整个规则 A 里最不确定的一环，所以单独成模块、单独测试。

**为什么不能猜**：网络电压是规则 A 的分母。猜错了，判定就全错。
例如把 ``VCC_24V`` 猜成 2.4V，一块本该报错的板子会被判为安全。

**策略**：只认明确的命名约定，认不出就返回 None，由规则层报「无法判定」。

支持的形态（顺序即优先级）：

    24V / 24V0 / 12V      -> 12.0
    3V3 / 3V3_0           -> 3.3
    5V / VCC5 / VCC_5V    -> 5.0
    1V8                   -> 1.8

明确**不猜**的形态：

    VCC / VDD / VBAT      -> 无数字，返回 None
    VIN / VBUS            -> 无数字，返回 None
    3V3_AUX 之外的歧义    -> 只看第一段数字
"""

from __future__ import annotations

import re

# 形如 24V / 3V3 / 1V8 / 5V0
_RE_SHORT = re.compile(r"(?<![A-Za-z0-9])(\d+)V(\d)?(?![A-Za-z0-9])", re.IGNORECASE)
# 形如 VCC24 / VCC_24V / +24V
_RE_PREFIXED = re.compile(r"(?:\+|VCC|VDD|VSYS|VIN)[_-]?(\d+)V?", re.IGNORECASE)


def voltage_from_net_name(name: str) -> float | None:
    """从网络名推断电压（伏特）。推断不出返回 None。

    宁可返回 None 也不返回猜测值——上层会据此报「无法判定」。
    """
    if not isinstance(name, str) or not name.strip():
        return None
    s = name.strip()

    # 先试 3V3 / 24V 这类短形态
    m = _RE_SHORT.search(s)
    if m:
        whole = int(m.group(1))
        frac = m.group(2)
        if frac is not None:
            return float(f"{whole}.{frac}")
        # 单个数字后面直接跟 V：24V -> 24.0
        return float(whole)

    # 再试 VCC24 / VCC_5V 这类
    m = _RE_PREFIXED.search(s)
    if m:
        return float(int(m.group(1)))

    return None


def describe_source(name: str) -> str:
    """说明这个电压是怎么推断出来的，用于报告的可核验性。"""
    v = voltage_from_net_name(name)
    if v is None:
        return f"网络名 {name!r} 不含可识别的电压，无法推断"
    return f"由网络名 {name!r} 推断为 {v}V"
