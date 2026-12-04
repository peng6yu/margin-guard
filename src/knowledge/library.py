"""L2 知识层：带出处的器件规格库。

核心约束：**每个数值必须能追回到具体文档、页码、表格**。
没有出处的参数一律拒绝入库，规则层遇到它就报「无法判定」而不是猜。

为什么这么严格：一旦某个耐压值是模型编出来的，整份作品的可信度归零。
出处是本项目防幻觉的第一道闸门，不是文档装饰。

数据文件格式（`data/parts/*.json`，每个器件一个文件）::

    {
      "part": "C7593",
      "manufacturer_part": "NE555DR",
      "pins": {
        "VCC": {"vin_abs_max": {"value": 18.0, "unit": "V", "source": {...}}}
      }
    }
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class SpecError(ValueError):
    """规格库数据不合法（多见于缺出处）。"""


# 允许出现在 source 里的字段：全部必填，缺一不可
_SOURCE_FIELDS = ("doc", "page", "table", "excerpt")


def _parse_condition(raw: Any, where: str) -> tuple[tuple[str, str], ...]:
    """测试条件：``{"IOUT": "0.8A", "TA": "25℃"}`` -> 有序元组。

    值统一存字符串而不是解析成数字：「0.8A」「≤36V」「TA=25℃」混在同一张表里，
    强行结构化只会逼人造假。规则层按名字取值，需要数值时自己解析。
    """
    if raw is None:
        return ()
    if not isinstance(raw, dict):
        raise SpecError(f"{where}: condition 必须是对象")
    out: list[tuple[str, str]] = []
    for k, v in raw.items():
        if not isinstance(k, str) or not k.strip():
            raise SpecError(f"{where}: condition 的参数名不能为空")
        if isinstance(v, bool) or not isinstance(v, (str, int, float)):
            raise SpecError(f"{where}: condition.{k} 必须是字符串或数字")
        out.append((k, str(v)))
    return tuple(out)


@dataclass(frozen=True)
class Source:
    """一个数值的出处。"""

    doc: str
    page: int
    table: str
    excerpt: str

    def __post_init__(self) -> None:
        for name in _SOURCE_FIELDS:
            val = getattr(self, name)
            if val is None or (isinstance(val, str) and not val.strip()):
                raise SpecError(f"出处字段 {name} 不能为空")

    @classmethod
    def from_dict(cls, raw: Any) -> Source:
        if not isinstance(raw, dict):
            raise SpecError("source 必须是对象")
        missing = [k for k in _SOURCE_FIELDS if k not in raw]
        if missing:
            raise SpecError(f"source 缺少字段: {', '.join(missing)}")
        page = raw["page"]
        if not isinstance(page, int) or isinstance(page, bool) or page < 1:
            raise SpecError(f"source.page 必须是正整数，实际 {page!r}")
        return cls(
            doc=str(raw["doc"]),
            page=page,
            table=str(raw["table"]),
            excerpt=str(raw["excerpt"]),
        )


@dataclass(frozen=True)
class Value:
    """一个参数值。三种形态，用 kind 区分。

    * ``scalar`` —— 单个数值，如耐压 18V、dropout 1.3V
    * ``range``  —— 区间，如输入范围 4.5~16V
    * ``curve``  —— 曲线，如 DC-Bias 降额（偏压 -> 剩余百分比）

    规则 B/C 需要后两种：电容的降额是曲线，LDO 的 dropout 随电流变化。
    如果只支持 scalar，等写 B/C 时数据文件就得整体重写。

    ``condition`` 和 ``depends_on`` 解决另一类失真：**同一个参数在不同测试
    条件下是不同的数**。dropout 1.3V 是在 IOUT=0.8A、TA=25℃ 下测的；照搬到
    1A 工况就是错的。把条件存成结构化字段，规则才能判断自己拿到的数适不适用，
    而不是从 excerpt 的散文里猜。

    ``depends_on`` 用在条件式限值上：LM393 的输入绝对最大额定在供电低于 36V
    时等于供电电压。这类约束现在**不能自动判定**，但至少能让规则知道「这个数
    不是无条件的」，从而报无法判定而不是盲用。
    """

    kind: str                        # scalar / range / curve
    unit: str
    num: float | None = None         # scalar
    lo: float | None = None          # range
    hi: float | None = None          # range
    points: tuple[tuple[float, float], ...] = ()   # curve: (x, y)
    x_unit: str = ""                 # curve 的 x 轴单位
    source: Source | None = None
    condition: tuple[tuple[str, str], ...] = ()    # 测试条件，如 (("IOUT","0.8A"),)
    depends_on: str = ""             # 限值依赖的另一个参数名

    def __post_init__(self) -> None:
        if self.kind not in ("scalar", "range", "curve"):
            raise SpecError(f"未知的 value.kind: {self.kind!r}")
        if self.kind == "scalar" and self.num is None:
            raise SpecError("scalar 缺少 num")
        if self.kind == "range" and (self.lo is None or self.hi is None):
            raise SpecError("range 缺少 lo/hi")
        if self.kind == "curve" and not self.points:
            raise SpecError("curve 缺少 points")
        if self.kind == "curve":
            xs = [p[0] for p in self.points]
            if xs != sorted(xs):
                raise SpecError("curve 的 points 必须按 x 升序")

    def at(self, x: float) -> float | None:
        """在曲线上取 x 处的值；按线性插值，超出端点取端值。"""
        if self.kind != "curve":
            return None
        pts = self.points
        if x <= pts[0][0]:
            return pts[0][1]
        if x >= pts[-1][0]:
            return pts[-1][1]
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            if x0 <= x <= x1:
                if x1 == x0:
                    return y0
                return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
        return None

    def upper_limit(self) -> float | None:
        """作为「上限」使用时的数值。

        scalar 取 num，range 取 hi；curve 没有单一上限，返回 None。
        规则层拿它做「实测值是否越限」的比较，不用自己分辨形态。
        """
        if self.kind == "scalar":
            return self.num
        if self.kind == "range":
            return self.hi
        return None

    @classmethod
    def from_dict(cls, raw: Any, *, where: str = "") -> Value:
        if not isinstance(raw, dict):
            raise SpecError(f"{where}: 参数必须是对象")
        if "source" not in raw:
            raise SpecError(f"{where}: 缺少 source")
        src = Source.from_dict(raw["source"])
        cond = _parse_condition(raw.get("condition"), where)
        depends = raw.get("depends_on", "")
        if not isinstance(depends, str):
            raise SpecError(f"{where}: depends_on 必须是字符串")

        def make(**kw: Any) -> Value:
            return cls(source=src, condition=cond, depends_on=depends, **kw)

        # 兼容老写法：只有 {"value": 18.0, "unit": "V"} 视为 scalar
        if "kind" not in raw:
            val = raw.get("value")
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise SpecError(f"{where}: scalar 的 value 必须是数字，实际 {val!r}")
            return make(kind="scalar", unit=str(raw.get("unit", "")), num=float(val))

        kind = raw["kind"]
        unit = str(raw.get("unit", ""))
        if kind == "scalar":
            val = raw.get("value")
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise SpecError(f"{where}: scalar 的 value 必须是数字")
            return make(kind="scalar", unit=unit, num=float(val))

        if kind == "range":
            lo, hi = raw.get("min"), raw.get("max")
            for n, v in (("min", lo), ("max", hi)):
                if isinstance(v, bool) or not isinstance(v, (int, float)):
                    raise SpecError(f"{where}: range 的 {n} 必须是数字")
            if float(lo) > float(hi):
                raise SpecError(f"{where}: range 的 min 大于 max")
            return make(kind="range", unit=unit, lo=float(lo), hi=float(hi))

        if kind == "curve":
            pts = raw.get("points")
            if not isinstance(pts, list) or not pts:
                raise SpecError(f"{where}: curve 的 points 必须是非空数组")
            parsed: list[tuple[float, float]] = []
            for p in pts:
                if (not isinstance(p, (list, tuple)) or len(p) != 2
                        or any(isinstance(v, bool) or not isinstance(v, (int, float))
                               for v in p)):
                    raise SpecError(f"{where}: curve 的每个点必须是 [x, y] 数字对")
                parsed.append((float(p[0]), float(p[1])))
            return make(kind="curve", unit=unit, x_unit=str(raw.get("x_unit", "")),
                        points=tuple(parsed))

        raise SpecError(f"{where}: 未知的 kind {kind!r}")


@dataclass
class Part:
    """一个器件的规格集合。"""

    part: str                      # 立创编号，如 C7593
    manufacturer_part: str = ""
    category: str = ""             # capacitor / ldo / logic / resistor ...
    # 器件级参数（不挂在引脚上）：容量、介质、降额曲线等
    parameters: dict[str, Value] = field(default_factory=dict)
    # 引脚名 -> 参数名 -> Value
    pins: dict[str, dict[str, Value]] = field(default_factory=dict)

    def spec(self, pin: str, param: str) -> Value | None:
        return self.pins.get(pin, {}).get(param)

    def parameter(self, name: str) -> Value | None:
        return self.parameters.get(name)


@dataclass
class Library:
    """器件规格库。"""

    parts: dict[str, Part] = field(default_factory=dict)
    diagnostics: list[str] = field(default_factory=list)

    def get(self, part: str) -> Part | None:
        return self.parts.get(part)

    def spec(self, part: str, pin: str, param: str) -> Value | None:
        p = self.parts.get(part)
        return p.spec(pin, param) if p else None

    def parameter(self, part: str, name: str) -> Value | None:
        p = self.parts.get(part)
        return p.parameter(name) if p else None

    def load_dir(self, root: Path | str) -> None:
        """加载目录下所有 .json。单个文件坏掉不影响其它文件，但会记进 diagnostics。"""
        root = Path(root)
        if not root.is_dir():
            self.diagnostics.append(f"规格库目录不存在: {root}")
            return
        for path in sorted(root.glob("*.json")):
            try:
                self.load_file(path)
            except SpecError as e:
                self.diagnostics.append(f"{path.name}: {e}")

    def load_file(self, path: Path | str) -> None:
        path = Path(path)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise SpecError(f"不是合法 JSON: {e}") from e
        self.add(raw, where=path.name)

    def add(self, raw: Any, *, where: str = "") -> None:
        if not isinstance(raw, dict):
            raise SpecError(f"{where}: 顶层必须是对象")
        part_id = raw.get("part")
        if not isinstance(part_id, str) or not part_id.strip():
            raise SpecError(f"{where}: 缺少 part")

        params: dict[str, Value] = {}
        params_raw = raw.get("parameters")
        if params_raw is not None:
            if not isinstance(params_raw, dict):
                raise SpecError(f"{where}: parameters 必须是对象")
            params = {
                str(name): Value.from_dict(val, where=f"{where}:{name}")
                for name, val in params_raw.items()
            }

        pins_raw = raw.get("pins", {})
        if not isinstance(pins_raw, dict):
            raise SpecError(f"{where}: pins 必须是对象")

        pins: dict[str, dict[str, Value]] = {}
        for pin_name, pin_params in pins_raw.items():
            if not isinstance(pin_params, dict):
                raise SpecError(f"{where}: 引脚 {pin_name} 的参数表必须是对象")
            pins[str(pin_name)] = {
                str(pname): Value.from_dict(val, where=f"{where}:{pin_name}.{pname}")
                for pname, val in pin_params.items()
            }

        self.parts[part_id] = Part(
            part=part_id,
            manufacturer_part=str(raw.get("manufacturer_part", "")),
            category=str(raw.get("category", "")),
            parameters=params,
            pins=pins,
        )
