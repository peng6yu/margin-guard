"""器件数据查询：封装 ``lceda-pro invoke`` 调编辑器 API。

## 为什么不能用普通 HTTP

器件数据（型号、封装、电气属性、符号、封装几何）在**编辑器 API**（`eda.*`）里，
只能通过 `lceda-pro invoke` 在客户端沙箱里执行 JS 取得。
价格不同——价格走普通 HTTP（见 `price_client.py`）。

## 设计

* 每次查询开一个 headless 会话，查完关掉。慢，但不用管理长连接。
* 返回的字段整理成结构化 dict，把 ``otherProperty`` 里的电气参数单独提出来。
* **不落盘缓存**：器件数据可以随时从官方库拉，本地存就是造影子副本。

## 重要限制

* 需要客户端在运行且 ``lceda-pro doctor`` 返回 ``connected: true``。
* 执行环境里没有 ``window`` / ``location`` / ``fetch``。
* 系统库 UUID 要用 ``getSystemLibraryUuid()`` 取，不要硬编码。
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

CLI = "lceda-pro"

# 一次 invoke 里查多个器件，减少往返
_QUERY_JS = """
const sys = await eda.lib_LibrariesList.getSystemLibraryUuid();
const codes = __CLI__.args.codes;
const out = [];
for (const c of codes) {
  try {
    const d = await eda.lib_Device.getByLcscIds(c, sys);
    if (!d) { out.push({code:c, found:false}); continue; }
    out.push({
      code: c, found: true,
      name: d.name,
      // 顶层没有 footprintName；封装名在 otherProperty 里
      footprint: (d.otherProperty||{})["Supplier Footprint"] || (d.footprint||{}).name || "",
      model3d: d.model3DName || "",
      description: d.description || "",
      manufacturer: (d.otherProperty||{})["Manufacturer"] || "",
      manufacturer_part: (d.otherProperty||{})["Manufacturer Part"] || "",
      supplier_part: (d.otherProperty||{})["Supplier Part"] || c,
      datasheet: (d.otherProperty||{})["Datasheet"] || "",
      properties: d.otherProperty || {}
    });
  } catch (e) {
    out.push({code:c, found:false, error:String(e.message||e)});
  }
}
return JSON.stringify(out);
"""


class DeviceError(RuntimeError):
    """器件查询失败（客户端没开、会话出错等）。"""


@dataclass
class Device:
    code: str
    found: bool
    name: str = ""
    footprint: str = ""
    model3d: str = ""
    description: str = ""
    manufacturer: str = ""
    manufacturer_part: str = ""
    supplier_part: str = ""
    datasheet: str = ""
    properties: dict = field(default_factory=dict)

    def spec(self, key: str) -> str | None:
        """按名称取库属性，如 "Output Voltage"。"""
        return self.properties.get(key)


def _run(cli_args: list[str], timeout: int) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cli_args, capture_output=True, text=True,
                              timeout=timeout, check=False)
    except FileNotFoundError as exc:
        raise DeviceError(f"找不到 {CLI}，请确认已安装并在 PATH 里") from exc
    except subprocess.TimeoutExpired as exc:
        raise DeviceError(f"命令超时：{' '.join(cli_args[:3])}") from exc


def _unwrap(stdout: str) -> object:
    """lceda-pro 返回 {"ok":true,"value":...}；取出 value。"""
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise DeviceError(f"CLI 返回不是 JSON: {stdout[:200]}") from exc
    if not payload.get("ok"):
        err = payload.get("error") or {}
        raise DeviceError(f"CLI 报错: {err.get('code')} {err.get('message','')[:150]}")
    return payload.get("value")


class DeviceClient:
    """器件查询，每次查询用一次性的 headless 会话。"""

    def __init__(self, cli: str = CLI, timeout: int = 60) -> None:
        self.cli = cli
        self.timeout = timeout

    def connected(self) -> bool:
        proc = _run([self.cli, "doctor"], timeout=20)
        if proc.returncode != 0:
            return False
        try:
            payload = json.loads(proc.stdout)
        except json.JSONDecodeError:
            return False
        return bool((payload.get("value") or {}).get("connected"))

    def query(self, codes: list[str]) -> dict[str, Device]:
        """按立创编号批量查器件。失败的编号会带 found=False 返回。"""
        if not codes:
            return {}
        if not self.connected():
            raise DeviceError("客户端未连接：请先打开嘉立创EDA 专业版客户端")

        opened = _run([self.cli, "open", "--headless", "true"], timeout=30)
        sid = (_unwrap(opened.stdout) or {}).get("sessionId")
        if not sid:
            raise DeviceError("打开会话失败")

        try:
            proc = _run([
                self.cli, "invoke", "--session", sid,
                "--code", _QUERY_JS,
                "--args", json.dumps({"codes": codes}, ensure_ascii=False),
            ], timeout=self.timeout)
            raw = _unwrap(proc.stdout)
        finally:
            _run([self.cli, "session", "close", "--session", sid], timeout=20)

        if not isinstance(raw, str):
            raise DeviceError(f"返回格式异常: {type(raw)}")

        rows = json.loads(raw)
        out: dict[str, Device] = {}
        for r in rows:
            out[r["code"]] = Device(
                code=r["code"], found=bool(r.get("found")),
                name=r.get("name", ""), footprint=r.get("footprint", ""),
                model3d=r.get("model3d", ""), description=r.get("description", ""),
                manufacturer=r.get("manufacturer", ""),
                manufacturer_part=r.get("manufacturer_part", ""),
                supplier_part=r.get("supplier_part", ""),
                datasheet=r.get("datasheet", ""),
                properties=r.get("properties") or {},
            )
        return out

    def get(self, code: str) -> Device | None:
        return self.query([code]).get(code)


def load_part_codes(root: Path) -> list[str]:
    """从 data/parts/ 读出所有编号，用作文档/报告。"""
    return sorted(p.stem for p in (root / "data" / "parts").glob("*.json"))
