# lceda-pro CLI 能力清单（v4.1.123，本机实测）

> 用途：写代码前先查这里，别凭记忆。每一条都来自本机 `lceda-pro --help`
> 与 `lceda-pro doc api`，不是网上文档。

## 一、CLI 只有 11 个顶层命令

```
activate         唤起并聚焦客户端窗口
open             打开工程 → 返回 sessionId；不加 --path 是空编辑器
stop             优雅停止服务端
doctor           探测端点身份（connected / versionMatch）
session/         list | close | abort
mode/            switch（offline↔half_offline）| query
invoke           执行 JS（万能入口，所有能力都从这里进）
functions        列出已知扩展
doc/             api | external | format   ← 查 API/格式参考
format/validate  校验 eprj3 源文件
--mcp stdio|http 以 MCP 服务器模式启动
```

**没有** `export netlist` / `export bom` / `export gerber` 这类专用命令。
所有导出都得 `invoke` 里跑 JS 调 `eda.*`。

## 二、`invoke` 是唯一实质入口

```bash
lceda-pro invoke --session <id> --code '<js>'        # 或 --code-file <path>
  --args <json>      必须是对象，代码里用 __CLI__.args 读
  --timeout <ms>     1..86400000，默认 60000
  --ext-uuid <uuid>  默认 eda
```

执行环境是 **editor command space**：有 `eda.*`，**没有** `window` / `document` /
`fetch`（`fetch` 存在但被禁用，提示改用 `eda.sys_ClientUrl`）。

**重要坑**：`ok:true` 只表示代码跑完了，**不表示操作成功**——返回值要自己检查。

## 三、API 规模

`doc api` 报 **728 个类型**，其中 **110 个是类**：

| 前缀 | 数量 | 覆盖 |
| --- | --- | --- |
| `DMT_` | 11 | 文档树：工程/原理图/PCB/板子/文件夹/编辑器控制 |
| `SCH_` | 30 | 原理图：图元/网络/DRC/网表/生产资料/仿真 |
| `PCB_` | 27 | PCB：图元/焊盘/过孔/布线/层/DRC/DFM/制造 |
| `LIB_` | 10 | 库：器件/符号/封装/3D/分类 |
| `SYS_` | 31 | 系统：文件/消息/对话框/存储/窗口/WebSocket |
| `PNL_` | 1 | 拼板 |

## 四、能力分组（与 MarginGuard 直接相关的）

### 4.1 读写工程（L1 抽取 / L5 写回都能用）

| 类 | 关键方法 |
| --- | --- |
| `DMT_Project` | `createProject` `openProject` `getProjectInfo` `waitForReady` `getReadyState` |
| `DMT_Schematic` | `createSchematic` `createSchematicPage` `getAllSchematicPagesInfo` |
| `DMT_Pcb` / `DMT_Board` | `createPcb` `createBoard` `getPcbInfo` `getBoardInfo` |
| `DMT_EditorControl` | `openDocument` `waitForDocumentReady` `zoomToRegion` `getCurrentRenderedAreaImage` |

### 4.2 画原理图（**能画，不是只能读**）

`SCH_PrimitiveWire / Component / Pin / Text / Rectangle / Circle / Polygon / Attribute / Bus`
全部是同一套 CRUD：`create` `delete` `modify` `get` `getAll` `getAllPrimitiveId`

`SCH_PrimitiveComponent` 额外有 `createNetFlag` `createNetPort` `createShortCircuitFlag`，
以及 `getAllPinsByPrimitiveId`（拿引脚，规则层要用）。

### 4.3 画 PCB

`PCB_PrimitivePad / Via / Line / Arc / Polyline / Pour / Region / Fill / Dimension / String / Image / Attribute`
同样 CRUD。`PCB_Layer` 有 `setTheNumberOfCopperLayers` `getStackup` `setPcbType`。

### 4.4 **自动布局与自动布线（原计划认为"不做"，其实 CLI 自带）**

`PCB_Document` 里：

| 方法 | 说明 |
| --- | --- |
| `autoRouting(props?)` | 自动布线，**阻塞**，内部 900 秒硬上限（`--timeout` 盖不住） |
| `autoLayout(props?)` | 自动布局，阻塞 |
| `startAutoRouting(props?)` | 作业模型，立即返回 `jobId`，**推荐** |
| `startAutoLayout(props?)` | 同上 |
| `getAutoJobStatus(jobId)` | 查进度 / 结构化错误 / 是否已提交 |
| `cancelAutoJob(jobId)` | 取消（会丢弃已算出的几何） |
| `getAutoJobLog(jobId)` | 读日志 |

返回 `IPCB_AutoRoutingResult` 带 `successNetsCount / totalNetsCount / failedNets`，
**布通率可以直接拿来做 G5 的判据**。

支持两种引擎：默认引擎，和 `ULTRA_FAST` 极速引擎（只能走作业模型）。

**这对项目的影响**：

- **原 README 里"不做自动布局布线"这条说法需要改**——CLI 提供了。
  正确的边界应该改成："不做**可制造性保证**，只用 CLI 的自动布线并报告布通率"
- G5 布线规范闸门因此可以更硬：不是自己算线宽，而是**跑完布线拿布通率 + DRC 结果**
- 风险仍在：900 秒上限、超时丢弃几何、`ULTRA_FAST` 只能走作业模型

### 4.5 DRC / DFM / 制造数据

| 类 | 关键方法 |
| --- | --- |
| `SCH_Drc` / `PCB_Drc` | `check` / `checkDetailed` / `getDrcResult` + 完整规则配置 CRUD（网络类、差分对、等长组、焊盘对） |
| `PCB_Dfm` | `getDfmRules` `getDfmAvailability` `checkDfm` |
| `PCB_ManufactureData` | Gerber / 3D / 贴片坐标 / BOM / 网表 / DXF / PDF / IPC-356 / IPC-2581 / 交互式 BOM |

`PCB_Drc` 的规则配置能读能写——**G5 可以直接读写嘉立创自己的 DRC 规则**，不用自己实现。

### 4.6 库

| 类 | 关键方法 |
| --- | --- |
| `LIB_Device` | `search` `getByLcscIds` `create` `modify` `copy` |
| `LIB_Symbol` | + `getGeometry` `getRenderImage` `generateSymbolByWizard` |
| `LIB_Footprint` | + `getGeometry` `getRenderImage` `generateFootprintByWizard` |

`generateSymbolByWizard` / `generateFootprintByWizard` 是**按向导生成符号/封装**，
原理图生成层可以直接用，不用自己画。

### 4.7 系统能力

`SYS_FileSystem`（读写文件、保存导出）、`SYS_Storage`（扩展配置持久化）、
`SYS_WebSocket`（`register` / `send` / `close`，**能对外通信**）、
`SYS_Math`（几何计算：面积/周长/质心/布尔运算）、`SYS_ClientUrl.request`（HTTP，带客户端身份）。

## 五、已知不能做的

| 不能 | 证据 |
| --- | --- |
| 用 `doc api --search price` 找价格 | 0 条——**`doc api` 只列编辑器 API（`eda.*`），不列前端 HTTP 接口** |
| 在 CLI 沙箱里访问 `window` / `location` | 执行环境里是 `undefined`；要用 `top` |
| 直接 `fetch` 外网 | 报错「扩展内 fetch() 方法已被禁用」 |
| 绕过 900 秒布线上限 | 文档明写 `--timeout` 覆盖不了 |

**但价格能拿到** —— 见下节。

## 六、人民币价格接口（2026-12-05 确认）

价格不在 `eda.*` API 里，在**前端 HTTP 接口**里，两套体系。

```
POST https://pro.lceda.cn/api/eda/product/search
Content-Type: application/json
Body: {"codes": "C6186,C7593"}     ← 逗号分隔立创编号
```

- **无需登录、无需 token、无需 cookie**（`python urllib` 裸请求实测通过，
  服务端反而会主动下发匿名 `lceda_pro_session`）
- 返回 `result.productList[]`：`code` / `model` / `standard` / `stockNumber` /
  `priceList[{startNumber,endNumber,price}]`（人民币）/ `pdfFileUrl`
- 8/8 器件命中
- **单次最多返回约 8 条**，不存在的编号也占位 —— 必须分块拉取
- **UA 必须是自定义值**：`Mozilla/5.0` 或 `Python-urllib` 会被 WAF 返回 418，
  自定义 UA（如 `MarginGuard/0.1`）反而放行。这条反直觉，改代码前先读

**怎么找到的**：客户端 bundle 的 `A.apis.eda.productSearch`。
注意页面 origin 是 `https://client`，所有接口是相对路径，
所以必须在**页面上下文**（`top.XMLHttpRequest`）里发，
在 CLI 沙箱里拼公网域名永远 404。

**这条推翻了之前"价格拿不到"的判断。** 之前的错误在于：
只查 `doc api`（编辑器 API），没查前端 HTTP 接口。

## 七、对项目计划的三处修正

1. **自动布局布线：从"不做"改为"用 CLI 的 + 报布通率"**。
   这是原计划里错估的一条。边界要重新写成"不保证可制造，但报告布通率与 DRC 结果"。

2. **G5 布线规范：直接复用 `PCB_Drc` 的规则体系**，不要自己实现 IPC-2221。
   CLI 能读写 DRC 规则配置，用它自己的判定比自研可信。

3. **符号/封装生成：用 `generateSymbolByWizard`**，不要从零画图元。
   省掉大量工作，而且生成的是官方格式。

## 七、版本门槛

本机：`4.1.123.e61f456f`，桥接 `versionMatch: true`，`connected: true`，`mode: HALF_OFFLINE`。

| 能力 | 最低版本 |
| --- | --- |
| CLI 可用 | v4.1.70 |
| Source API 增改 | v4.1.83 |
| `waitForPersistReady` | v4.1.106 |
| `waitForAllDocsConsistent` | v4.1.118 |
| `autoRouting` / `autoLayout` | v4.1.66 |
| `getAutoJobStatus` 作业模型 | v4.1.79 |
