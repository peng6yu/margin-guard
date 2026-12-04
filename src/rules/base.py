"""L3 规则层的公共类型。

三条设计约束：

1. **纯函数**：输入结构化数据，输出 Violation 列表，不读文件、不调网络、不碰模型。
   这让规则可以用单测逐条钉死，也是"模型不碰数字"的落地方式。
2. **不确定必须显式表达**：查不到额定值、不知道网络电压，都要产出
   ``UNDETERMINED`` 而不是静默跳过或猜一个值。
3. **每条违规都带出处**：``source`` 指向 L2 里的那条规格，评审时可逐项核验。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Severity(str, Enum):
    """违规严重度。"""

    # 实测值超过绝对最大额定：会损坏器件
    ERROR = "error"
    # 超出推荐范围但未超绝对最大：可能工作异常
    WARNING = "warning"
    # 信息性发现，不构成违规
    INFO = "info"
    # 无法判定：缺数据，必须让人知道，不能算通过
    UNDETERMINED = "undetermined"


@dataclass(frozen=True)
class Violation:
    """一条规则判定结果。"""

    rule: str                      # 规则 id，如 "A.abs_max"
    severity: Severity
    message: str                   # 给人读的一句话
    designator: str = ""           # 涉及的器件
    pin: str = ""                  # 涉及的引脚
    net: str = ""                  # 涉及的网络
    measured: float | None = None  # 实测值
    limit: float | None = None     # 阈值
    unit: str = ""
    margin_pct: float | None = None  # 余量百分比，负数表示超出
    source: dict | None = None     # L2 里那条规格的出处
    detail: str = ""               # 补充说明（如"如何得出的网络电压"）

    @property
    def is_problem(self) -> bool:
        return self.severity in (Severity.ERROR, Severity.WARNING)


def margin_pct(measured: float, limit: float) -> float:
    """余量百分比：(限制 - 实测) / 限制 × 100。

    正数表示还有余量，负数表示已经超了。用相对值而不是绝对值，
    是因为 18V 超 1V 和 5V 超 1V 的严重程度差很多。
    """
    if limit == 0:
        return 0.0
    return (limit - measured) / abs(limit) * 100.0
