"""工程级抽取：走完 .eprj3 目录，产出网表 / BOM / 电源树候选。

这一层的原则：**只搬运，不解释**。
每个字段都带上它来自哪个文件、哪一行，便于 L2 与评审逐项核验。
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .records import SOURCE_SUFFIXES, Record, SourceFile, classify, parse_file


@dataclass
class Pin:
    designator: str
    number: str
    name: str | None = None


@dataclass
class Component:
    """原理图里的一个器件实例。"""

    designator: str
    ref_id: str                    # 记录 id，用于交叉引用
    doc_uuid: str
    attributes: dict[str, str] = field(default_factory=dict)
    origin: str = ""               # "<文件>:<行>" 之类，便于溯源
    # SCH_PAGE 里有 key 但 value 为 null 的属性名。
    # 真值从 DEVICE 段 META.attributes 补齐，见 device_uuid。
    unvalued_keys: tuple[str, ...] = ()
    # 关联的 DEVICE 文档 uuid（COMPONENT 的 ATTR `Device` 值）
    device_uuid: str = ""


@dataclass
class Net:
    name: str
    pins: list[Pin] = field(default_factory=list)


@dataclass
class Project:
    root: Path
    name: str
    source_files: dict[str, list[SourceFile]] = field(default_factory=dict)
    components: dict[str, Component] = field(default_factory=dict)
    # DEVICE 文档 uuid -> 库属性表（来自 META.attributes）
    device_library: dict[str, dict[str, str]] = field(default_factory=dict)
    # 没有一个权威的网表来源时，这里为空——绝不从走线几何反推连接关系
    nets: dict[str, Net] = field(default_factory=dict)
    diagnostics: list[str] = field(default_factory=list)

    @property
    def component_count(self) -> int:
        return len(self.components)

    def summary(self) -> dict:
        def rel(sf) -> str:
            try:
                return sf.path.relative_to(self.root).as_posix()
            except ValueError:
                return sf.path.name

        return {
            "name": self.name,
            "root": str(self.root),
            "files": {k: [rel(f) for f in v] for k, v in self.source_files.items()},
            "component_count": self.component_count,
            "net_count": len(self.nets),
            "diagnostics": self.diagnostics,
        }


def find_project_file(root: Path) -> Path | None:
    """在目录里找 <name>.eprj3 索引文件（可能存在也可能不存在）。"""
    cands = sorted(root.glob("*.eprj3"))
    return cands[0] if cands else None


def walk_sources(root: Path, *, strict: bool = False) -> dict[str, list[SourceFile]]:
    """递归找出所有 .esch2/.epcb2/.epan2 并解析。

    同一原理图下多个图页可以同名（真机上 ``sch/Schematic1/P1.esch2`` 与
    ``sch/Schematic2/P1.esch2`` 并存），所以调用方必须按**相对路径**区分，
    不能只看文件名。
    """
    out: dict[str, list[SourceFile]] = defaultdict(list)
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in SOURCE_SUFFIXES:
            continue
        sf = parse_file(p, strict=strict)
        out[classify(sf)].append(sf)
    return dict(out)


# 属性名在不同版本/不同来源里可能是这几种写法，按优先级取。
# 真机（lceda-pro 4.1.123）实测：Designator / Value / Supplier Part 是确切键名，
# 见 接力报告.md 第 2.3 节。
_DESIGNATOR_KEYS = ("Designator", "designator", "Reference", "ReferenceDesignator")
# 参与 BOM 溯源的属性（不做语义解释，只搬运）
_BOM_KEYS = (
    "Designator", "Value", "Manufacturer", "Manufacturer Part",
    "Supplier", "Supplier Part", "LCSC Part Name", "JLCPCB Part Class",
    "DeviceName", "FootprintName",
)
# COMPONENT.attrs 里固定存在的 6 个键，值是**逐键 JSON 字符串**（非真机/夹具差异）
_ATTRS_JSON_KEYS = (
    "DeviceName", "Devices", "SymbolName", "Symbols",
    "FootprintName", "Footprints",
)


def _decode_device_name(raw: object) -> str | None:
    """attrs.DeviceName 是 JSON 字符串 ``{"name":..,"uuid":..,"source":..}``。"""
    if not isinstance(raw, str):
        return None
    try:
        val = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(val, dict):
        return None
    name = val.get("name")
    return name if isinstance(name, str) and name else None


def _scalar_str(v: object) -> str | None:
    """字符串 / 数字转成文本；bool 与 None 不算业务值。"""
    if isinstance(v, bool):
        return None
    if isinstance(v, (str, int, float)):
        return str(v)
    return None


def _attrs_from_record(rec: Record) -> dict[str, str]:
    """从一个 COMPONENT 记录里取出内嵌属性。

    ``attrs`` 里的 6 个固定键值都是 JSON 字符串（见 TMSchComponent）。
    只产出可读的器件名；uuid 类字段留给上层按需解析。
    """
    out: dict[str, str] = {}
    embedded = rec.body.get("attrs")
    if isinstance(embedded, dict):
        for k, v in embedded.items():
            if k in _ATTRS_JSON_KEYS:
                continue
            s = _scalar_str(v)
            if s is not None:
                out[str(k)] = s
        name = _decode_device_name(embedded.get("DeviceName"))
        if name:
            out["DeviceName"] = name
    for key in _BOM_KEYS:
        s = _scalar_str(rec.body.get(key))
        if s is not None:
            out[key] = s
    return out


def extract_components(project: Project, sch_files: list[SourceFile]) -> None:
    """从原理图抽取器件实例与属性。

    ATTR 的 ``parentId`` 指向**随宿主而变**（TSchAttr 官方定义）：
      * 图页器件 -> COMPONENT 行的 id（最常见）
      * 符号页宿主 -> 该符号文档里 PART 行的 id
      * 引脚      -> PIN 行的 id
    所以先按文档收集「所有可能被指向的 id」再挂接，不能只认 COMPONENT。
    """
    for sf in sch_files:
        origin = sf.path.relative_to(project.root).as_posix() if project.root else sf.path.name
        for doc in sf.documents:
            # 同一个 id 在 (type, id) 上唯一；删除标记已由 live_records 过滤
            live = list(doc.live_records())

            # DEVICE 段：器件库属性的权威来源。文档 uuid == 器件的 `Device` 属性值，
            # 属性表在 META.attributes 里（真机实测，见 docs/L1-抽取层.md）。
            if doc.doc_type == "DEVICE":
                meta = next((r for r in live if r.type == "META"), None)
                if meta is not None:
                    attrs = meta.get("attributes")
                    if isinstance(attrs, dict) and doc.uuid:
                        project.device_library[doc.uuid] = {
                            str(k): _scalar_str(v)
                            for k, v in attrs.items() if _scalar_str(v) is not None
                        }
                continue

            attrs_by_parent: dict[str, dict[str, str]] = defaultdict(dict)
            # 有 key 但无 value 的属性：单独记下，不混进 attributes
            unvalued_by_parent: dict[str, set[str]] = defaultdict(set)
            for rec in live:
                if rec.type != "ATTR":
                    continue
                parent = rec.get("parentId")
                key = rec.get("key")
                if not isinstance(parent, str) or not isinstance(key, str):
                    continue
                val = rec.get("value")
                s = _scalar_str(val)
                if s is not None:
                    attrs_by_parent[parent][key] = s
                elif val is None or isinstance(val, bool):
                    unvalued_by_parent[parent].add(key)

            for rec in live:
                if rec.type != "COMPONENT":
                    continue
                # 先取挂在 COMPONENT 自身行 id 上的属性；
                # 再取挂在其 partId 上的（符号页的常规形态，真机如此）
                attrs = dict(attrs_by_parent.get(rec.id, {}))
                unvalued = set(unvalued_by_parent.get(rec.id, ()))
                part_id = rec.get("partId")
                if isinstance(part_id, str) and part_id != rec.id:
                    for k, v in attrs_by_parent.get(part_id, {}).items():
                        attrs.setdefault(k, v)
                    unvalued |= unvalued_by_parent.get(part_id, set())
                attrs.update(_attrs_from_record(rec))

                designator = next(
                    (attrs[k] for k in _DESIGNATOR_KEYS if attrs.get(k)), rec.id
                )
                if designator in project.components:
                    project.diagnostics.append(
                        f"位号重复: {designator}（{origin}/{doc.doc_type}）"
                    )
                    designator = f"{designator}@{rec.id[:6]}"

                project.components[designator] = Component(
                    designator=designator,
                    ref_id=rec.id,
                    doc_uuid=doc.uuid,
                    attributes=attrs,
                    origin=f"{origin}#{doc.doc_type}",
                    unvalued_keys=tuple(sorted(unvalued - attrs.keys())),
                    device_uuid=attrs.get("Device", ""),
                )

    # 用 DEVICE 段的库属性补齐 SCH_PAGE 里留空的键
    for comp in project.components.values():
        lib = project.device_library.get(comp.device_uuid)
        if not lib:
            continue
        for key in comp.unvalued_keys:
            if key in lib:
                comp.attributes[key] = lib[key]
        comp.unvalued_keys = tuple(k for k in comp.unvalued_keys if k not in comp.attributes)

    if not project.components:
        project.diagnostics.append(
            "没有抽到任何器件：可能 COMPONENT 记录字段结构与预期不同，"
            "请用 tools/probe-project.py 查看真实记录样本，不要凭猜测改解析器。"
        )
    else:
        missing = sorted({
            k for c in project.components.values() for k in c.unvalued_keys
        })
        if missing:
            shown = "、".join(missing[:8])
            more = f" 等 {len(missing)} 个" if len(missing) > 8 else ""
            project.diagnostics.append(
                f"{shown}{more}属性既不在 SCH_PAGE 也不在对应 DEVICE 段里（值为 null）。"
                "可能该器件不是从库放置的，或 DEVICE 段被裁剪；需走运行时 API "
                "sch_SourcePrimitiveComponent.get 取值。"
            )


def build_project(root: Path | str, *, name: str | None = None) -> Project:
    root = Path(root)
    if not root.is_dir():
        raise NotADirectoryError(f"不是目录: {root}")
    p = Project(root=root, name=name or root.name)
    p.source_files = walk_sources(root)
    extract_components(p, p.source_files.get("sch", []))
    if not p.source_files:
        p.diagnostics.append(
            "目录里没有找到 .esch2/.epcb2/.epan2。注意 .eprj3 是文件夹工程，"
            "若是压缩包需先解压；若是云端工程需先另存为本地。"
        )
    return p
