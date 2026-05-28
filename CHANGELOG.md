# Changelog

## v0.0.2 (2026-05-28)

### 新功能

- **美股数据源切换为 Finviz**：单页采集 82 项指标（估值/增长/利润率/持仓/做空/技术面/表现等），取代 yfinance 作为美股主数据源
- **新增美股独有数据**：机构/基金级持仓、内部人交易明细（含价格和剩余持仓）、分析师评级变动、异动原因摘要、同行公司、ETF 持有人
- 非美股（港股/A 股）仍使用 yfinance + AKShare，不受影响
- deep 模式下美股完整财务报表（IS/BS/CF）通过 yfinance 补充

### 修复

- 修复 `collect()` 大小写 bug — 小写输入 "tsla.us" 因 `.replace(".US", "")` 先于 `.upper()` 导致 .US 后缀未移除
- chart data 正则 `[A-Z]+` 改为 `[A-Z0-9]+`，支持含数字的 ticker
- holders 解析加 `.get()` 防护，避免 Finviz JSON schema 变动时 KeyError

### 文档

- README 数据覆盖表更新，反映 Finviz 字段覆盖
- SKILL.md 数据采集说明更新，区分 Finviz / yfinance 路径
- deep_analysis.md / focus_analysis.md 数据源映射全面更新

---

## v0.0.1 (2026-05-26)

首个公开版本。

- 数据采集：yfinance + AKShare，覆盖美股/港股/A 股
- Web 搜索增强：竞争格局、增长驱动、多空观点、TAM、机构持仓、行业周期、范式信号
- 研报生成：买方研究框架，核心矛盾驱动，Thesis 状态机 + Killer 阈值
- PDF 导出：Playwright 自动渲染，专业排版
- 零配置：依赖全自动安装（uv + Playwright + Chromium），仅需 Python 3.10+
