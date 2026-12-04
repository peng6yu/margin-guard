# MarginGuard 裕量哨兵

给 `.eprj3` 工程做上电前的电气安全裕量检查：找出 ERC/DRC 查不出的语义级隐患，
定位到具体网络与引脚，并给出可追溯的判定依据。

## 现在能做什么

一条竖向切片已打通：**真实工程 → 网表 → 器件规格库 → 规则 A → 报告**。

当前只有一条规则（绝对最大额定越限），但每一层都是真的：读真的工程文件、
查真的 datasheet 数据、给出真的判定。

```
✗ 错误       VCC_24V / U1.8
    U1.VCC 绝对最大额定 18.0V，所在网络 VCC_24V 为 24.0V，超出 6.0V
    余量 -33.3%    实测 24.0 / 限值 18.0 V
    出处 NA555, NE555, SA555, SE555 datasheet 第 4 页 / 5.1 绝对最大额定值
         原文: VCC 电源电压(2) ... 最大值 18 V
```

这类问题 DRC 全绿但板子回来会烧——因为从语法看导线连得完全正常。

## 快速开始

前置：嘉立创EDA 专业版客户端在运行，`lceda-pro doctor` 返回 `connected:true`。

```bash
tools/run_pipeline.sh /path/to/YourBoard/YourBoard.eprj3
```

退出码：`0` 无错误 / `1` 有错误 / `2` 输入有问题。

也可以分步跑：

```bash
# 1. 导出网表（需要客户端）
lceda-pro open --path <工程>.eprj3 --headless true
lceda-pro invoke --session <id> --code-file tools/dump-netlist.js > netlist.json

# 2. 跑规则
python3 -I tools/run_rule_a.py netlist.json
```

## 架构：五层，模型不碰数字

> **任何数值不得由大模型产生。** 模型只负责「选」和「解释」，不负责「算」和「填数」。

| 层 | 职责 | 状态 |
| --- | --- | --- |
| L1 抽取 | `.eprj3` → 器件 / 属性 / 网表 | ✅ |
| L2 知识 | 器件规格库，每个数值带出处 | ✅ 6 颗器件，25 个数值全有出处 |
| L3 规则 | 确定性判定，输出违规列表 | ✅ 规则 A |
| L4 推理 | 模型解释根因、挑选改法 | ⬜ |
| L5 执行 | 画板、写回工程、重跑、前后对比 | ✅ 已打通并实测 |

**L5 已闭环**：代码从零画出一块三电压域板 → 查出 2 个真实违规 → 改动 →
复算归零 → 前后对比确认无回归。详见 [docs/L5-执行层.md](docs/L5-执行层.md)。

### L1 抽取层

文件解析（离线、快）与运行时 API（在线、权威）双通道：

- `src/extract/records.py` —— 记录流解析，处理真实文件的三个坑（末行无 `|`、删除标记 `}|||`、DOCHEAD 无 `id`）
- `src/extract/project.py` —— 器件与属性；库属性真值在 `DEVICE` 段的 `META.attributes`
- `src/extract/netlist.py` —— 网表反转成「网络 → 引脚」

### L2 知识层

`data/parts/*.json`，每个数值四要素缺一不可：文档、页码、表格、原文摘录。
**无出处拒绝入库**，规则层遇到就报「无法判定」而不是猜。厂商 datasheet PDF 不随仓库分发；来源链接见 `data/datasheet-index.json`，条目保留页码、表格与原文以便复核。

值支持三种形态：`scalar`（耐压）、`range`（输入范围）、`curve`（DC-Bias 曲线）。
另外两个字段描述「这个数在什么条件下成立」：

- `condition` —— 测试条件，如 `{"IOUT": "0.8A"}`。dropout 1.3V 只在 0.8A 下成立
- `depends_on` —— 限值依赖的另一参数。LM393 输入上限随 VCC 变化，规则 A 见到即报无法判定

详见 [docs/L2-知识层.md](docs/L2-知识层.md)。

### L3 规则层

纯函数，输入结构化数据，输出 `Violation` 列表。四种判定：

| 级别 | 含义 |
| --- | --- |
| `error` | 超过绝对最大额定，器件会损坏 |
| `warning` | 超出推荐范围但未超绝对最大 |
| `undetermined` | 缺数据，**不能算通过** |

## 测试

```bash
python3 -I tests/test_extract.py          # 35 个：记录流解析
python3 -I tests/test_netlist.py          # 9 个：网表反转
python3 -I tests/test_knowledge.py        # 35 个：出处校验、值形态、条件与依赖
python3 -I tests/test_rules_voltage.py    # 21 个：规则 A
```

共 100 个，全部用标准库 `unittest`，不依赖第三方包。

规格库自带质量报告：

```bash
python3 -I tools/library_report.py                  # 全库概览 + 出处完整性
python3 -I tools/library_report.py netlist.json     # 结合真实工程看覆盖率
```

## 现有限制

**明确不支持**：信号完整性（SI）、电源完整性（PI）的电磁分析、环路稳定性、
EMI、热仿真、SPICE 仿真。CLI 本身不支持 SPICE，嘉立创EDA 不支持 PCB 电磁热仿真，
硬做只能靠编——那是最不能犯的错。

**当前的局限**：

- 规格库只有 6 颗器件，覆盖不到的器件一律报「无法判定」
- 网络电压靠网络名推断（`VCC_24V` → 24V），推不出就报「无法判定」；
  从电源树反推尚未实现
- **规则 B 缺数据**：IC 侧的退耦要求已入库（CH340N 0.1µF、AMS1117 Cout 22µF），
  但电容侧的 DC-Bias 曲线两份官方规格书都没有，官网也是 JS 渲染抓不到。
  按标称容值算会高估实际容值，所以宁可不做
- **条件式限值不支持求解**：LM393 输入上限随供电变化、CH340 VIO=VCC+0.5V，
  目前只能标记为「无法判定」，不能按实际供电电压动态判定
- 只有规则 A，规则 B（去耦降额）与 C（时序/dropout）未开始
- 写回与自证闭环的 API 已验证可用，但尚未接入流程

## 方法论声明

评测集独立于规则开发，**不作为规则输入**。规则只从 datasheet 写，
避免「用预设结果代替真实运行」。

**如实报告低分指标比虚报高分更有价值**——达不到目标就写实测值。
