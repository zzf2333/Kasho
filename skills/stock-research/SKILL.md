---
name: stock-research
version: 0.0.2
description: >-
  个股研报生成 — 基于 Finviz/yfinance 行情数据 + Web 搜索生成买方视角研报。
  支持 focus（7模块精华版）和 deep（16模块完整研究，默认）两档。
  触发：stock-research TSLA、stock-research 特斯拉、stock-research TSLA focus。
  当用户讨论个股分析、股票研究、研报生成、想研究某只股票时使用此 skill。
license: MIT
compatibility: Requires Python 3.10+ and uv
---

# 个股研报生成

基于 Finviz（美股主数据源）+ yfinance/AKShare 行情数据 + Web 搜索，按买方研究框架生成个股研报。

> **路径约定**：下文路径均相对于本 SKILL.md 所在目录。

---

## Step 0 · 输入解析与路由

解析用户输入参数，确定 ticker 和模式：

| 输入示例 | ticker | market | mode |
|----------|--------|--------|------|
| `TSLA` | TSLA | .US | deep（默认） |
| `TSLA focus` | TSLA | .US | focus |
| `0700.HK` | 0700 | .HK | deep |
| `600519.SS focus` | 600519 | .SS | focus |
| `特斯拉` | 需解析 | — | deep |
| `腾讯 focus` | 需解析 | — | focus |

规则：
1. 最后一个参数如果是 `focus` 或 `deep`，则为 mode；否则 mode = deep（默认）
2. 剩余参数作为 ticker 输入
3. 如果输入包含 `.`（如 `TSLA.US`、`0700.HK`），按 `.` 分割为 code + market
4. 如果输入是纯英文大写字母/数字且无 `.`，默认视为美股（脚本自动处理）
5. 如果输入包含中文，进入 Ticker 解析流程

---

## Step 1 · 依赖检查（自动安装）

检查 `uv` 是否已安装：

    which uv

不存在 → 自动安装：

    curl -LsSf https://astral.sh/uv/install.sh | sh

安装完成后刷新 PATH：

    export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"

再次验证安装成功：

    uv --version

---

## Step 2 · Ticker 解析

**已知 ticker**（匹配 `^[A-Z0-9]+(\.[A-Z]{2,3})?$`）：

运行脚本验证 ticker 是否有效：

    uv run scripts/extract.py {SYMBOL} --mode focus 2>&1 | head -5

如果返回错误信息，提示用户检查代码。

**中文/未知输入**：
1. 搜索互联网：`"{输入}" 股票代码 ticker symbol`
2. 从搜索结果中提取 ticker 和市场后缀
3. 如有歧义（如"苹果"可能是 AAPL），列出候选让用户选择

解析完成后确定以下变量：
- `SYMBOL`：完整代码，如 `TSLA`、`0700.HK`、`600519.SS`
- `TICKER`：不含市场后缀的纯代码（用于文件命名），如 `TSLA`、`0700`、`600519`
- `MODE`：`focus` 或 `deep`

---

## Step 3 · 数据采集

### 3A · 行情数据采集

创建 data 目录并运行采集脚本：

    mkdir -p data && uv run scripts/extract.py {SYMBOL} --mode {MODE} > data/{TICKER}_data.json

脚本自动路由数据源：
- **美股**：Finviz 为主（单页采集 70+ 指标 / 机构持仓 / 内部人交易 / 评级 / 新闻 / 异动原因），deep 模式追加 yfinance 完整财务报表
- **非美股**：yfinance 为主 + AKShare A 股资金流

输出 JSON 中 `_source` 字段标识数据来源（`"finviz"` 或 `"yfinance"`），字段结构因数据源不同而异。
字段含义参见 `scripts/extract.py` 头部 docstring。某项数据不可用时对应字段值为 `"__unavailable__"`。

**数据覆盖提示**：
- 美股数据最完整：Finviz 单页包含 snapshot（82 项指标）、机构/基金持仓、内部人交易、分析师评级、新闻、异动原因、同行/ETF
- 港股数据较完整（yfinance，分析师数据较少）
- A 股数据有限（yfinance + AKShare，分析师共识/机构持仓几乎不可用，资金流可用）
- 数据不可用的模块标注「数据暂不可用」，不编造

### 3B · Web 搜索

读取 `references/web_search.md` 了解搜索指令和输出格式。

使用代理的网络搜索能力，按 MODE 搜索互联网：

**Focus 模式（3 条搜索）**：
1. 搜索：`"{COMPANY}" market position competitive landscape 2025 2026`
2. 搜索：`"{COMPANY}" growth drivers catalyst upcoming 2025 2026`
3. 搜索：`"{COMPANY}" bull case bear case analyst outlook`

**Deep 模式（7 条 = 上述 3 条 + 追加 4 条）**：
4. 搜索：`"{COMPANY}" TAM total addressable market size industry`
5. 搜索：`"{COMPANY}" short interest institutional ownership 13F`
6. 搜索：`"{COMPANY}" industry cycle capex trend supply demand`
7. 搜索：`"{COMPANY}" design win backlog ramp production 2025 2026`

将搜索结果按 `references/web_search.md` 中的 WEB-N 格式整理，保存到 `data/{TICKER}_web_intel.md`。

**如果当前平台不支持网络搜索**，跳过此步，基于行情数据生成报告，并在报告中注明信息来源受限。

### Fallback

- **3A 失败**：检查错误输出。常见原因：ticker 不存在、网络超时。提示用户检查代码或稍后重试。
- **3B 无法执行**：基于 3A 的行情数据生成报告，报告中注明 Web 数据缺失。

---

## Step 4 · 分析与报告生成

### 4.1 读取模板和分析指令

从 CLI 数据中提取公司名（`static.name`）作为 `COMPANY`。

根据 MODE 读取对应文件：

**Focus 模式**：
1. 读取 `references/focus_template.md` — 7 个模块（〇一三九十二十三十五）的输出结构
2. 读取 `references/focus_analysis.md` — 7 模块生成顺序与数据映射规则

**Deep 模式**：
1. 读取 `references/deep_template.md` — 〇-十五完整模块输出结构
2. 读取 `references/deep_analysis.md` — 数据→模块映射规则

### 4.2 生成报告

按分析指令中的模块顺序，逐模块生成内容。

**关键规则**：
- 「十五、投资结论」和「〇、核心矛盾」最后生成（需要全局视角）
- 一句话洞察在十五之后、回填〇之前生成
- 所有数据必须区分事实与假设
- 预期差必须有具体验证时间
- Thesis Killer 必须有具体阈值条件
- 不允许虚假精确（如 "目标价 $217.38"）

### 4.3 保存报告

    mkdir -p reports

- Focus: `reports/{TICKER}_{YYYY-MM-DD}_focus.md`
- Deep: `reports/{TICKER}_{YYYY-MM-DD}_deep.md`

其中 `{TICKER}` 为不含市场后缀的纯代码，`{YYYY-MM-DD}` 为当日日期。

---

## Step 5 · 导出 PDF（必须执行）

> **此步骤为必须步骤，不可跳过。** 报告保存到 MD 后必须立即执行 PDF 导出，再进入 Step 6 验证。

**5.1 检查并安装 Playwright**：

检查 Chromium 是否已就绪：

    uv run --with playwright python -c "from playwright.sync_api import sync_playwright; p = sync_playwright().start(); b = p.chromium.launch(); b.close(); p.stop(); print('OK')" 2>&1

如果输出不是 `OK`，自动安装：

    uv run --with playwright python -m playwright install chromium

**5.2 执行导出**：

    uv run scripts/export.py "reports/{TICKER}_{YYYY-MM-DD}_{MODE}.md"

导出脚本会自动创建 `reports/{TICKER}/` 文件夹，生成：
- `reports/{TICKER}/{TICKER}_{DATE}_{MODE}.md`
- `reports/{TICKER}/{TICKER}_{DATE}_{MODE}.pdf`

如果导出仍然失败（如系统不支持 headless 浏览器），告知用户 Markdown 报告已可用。

---

## Step 6 · 验证

| 检查项 | 验证方式 | 不通过时处理 |
|--------|----------|-------------|
| MD 文件存在且非空 | `ls -la reports/{TICKER}/` | 重新保存 |
| PDF 文件存在且非空 | 同上，确认 `.pdf` 文件 >0 字节 | 重新执行 Step 5 |
| 包含所有目标模块 | Focus: 〇一三九十二十三十五；Deep: 〇-十五 | 补全缺失模块 |
| 关键数据有来源 | 不应出现无出处的具体数字 | 补充来源或标注不可用 |
| 头部信息完整 | 公司名、价格、市值均非空 | 从 data JSON 补全 |

---

## 错误处理

| 场景 | 处理方式 |
|------|----------|
| `uv` 未安装 | 自动安装（curl） |
| Symbol 不存在 | 提示检查代码，尝试搜索互联网建议正确代码 |
| 某字段返回 `__unavailable__` | 在报告中标注「该数据暂不可用」，继续生成其他模块 |
| Web 搜索不可用 | 跳过，基于行情数据生成，注明信息来源受限 |
| 非交易时段 | 正常生成（使用最近收盘数据） |
| Playwright 未安装 | 自动安装 Chromium，失败则保留 Markdown |
| PDF 导出失败 | Markdown 报告仍可用 |

---

## 上下文管理

- `scripts/extract.py` 输出紧凑 JSON（美股 Finviz 路径更小，focus ~8KB, deep ~15KB）
- Web 数据保存到文件，按需读取对应 WEB-N 节，不常驻上下文
- 生成各模块时按需读取 data JSON 中的对应字段
