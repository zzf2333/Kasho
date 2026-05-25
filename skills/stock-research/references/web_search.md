# Web Intelligence 搜索指令

搜索互联网并将结果提取为结构化 Markdown，仅保留投资研究所需的核心事实和数据。

---

## 输入参数

- **COMPANY**: 公司英文名（如 Tesla Inc）
- **SYMBOL**: 股票代码（如 TSLA、0700.HK）
- **TICKER**: 不含市场后缀的纯代码（如 TSLA），用于文件命名
- **MODE**: focus 或 deep

---

## 执行方式

使用代理的网络搜索能力，按 MODE 执行搜索查询。
将搜索结果整理为结构化 Markdown，保存到 `data/{TICKER}_web_intel.md`。

---

## 搜索查询

### Focus 模式（3 条搜索）

1. 搜索：`"{COMPANY}" market position competitive landscape industry 2025 2026`
2. 搜索：`"{COMPANY}" growth drivers catalyst upcoming 2025 2026`
3. 搜索：`"{COMPANY}" bull case bear case analyst outlook`

### Deep 模式（7 条 = Focus 3 + 追加 4）

4. 搜索：`"{COMPANY}" TAM total addressable market size industry`
5. 搜索：`"{COMPANY}" short interest institutional ownership 13F`
6. 搜索：`"{COMPANY}" industry cycle capex trend supply demand`
7. 搜索：`"{COMPANY}" design win backlog ramp production 2025 2026`

---

## 提取规则

### 保留

- 量化数据：市场份额、TAM、增速、渗透率、持仓比例、做空比例
- 具名事实：具体事件、日期、产品发布、合同签约、财报数据
- 有归属的观点：分析师/机构名 + 观点（如 "Morgan Stanley 上调目标价至 $200"）
- 竞争对手对比数据
- 范式信号硬数据：有具名客户、具体金额、明确时间表的 design win / backlog / 量产计划

### 丢弃

- 广告、推广内容
- 泛泛的行业描述（无具体数据支撑）
- 无来源的范式信号模糊表述（"有望合作""可能获得订单"等无法追溯的说法）
- 18 个月前的旧数据（除非是重要历史对比基准）
- 跨搜索的重复信息（只在最相关的 WEB 节保留一次）
- 无来源的模糊表述（"据报道"、"业内人士称" 等无法追溯的说法）

### 尺寸约束

- 每个 WEB 节 ≤ 1000 字节
- 总输出 ≤ 8KB
- 优先保留量化数据，其次保留具名观点，最后保留定性描述

---

## 输出格式

严格按以下 schema 输出。数据不可用时在对应节写 `数据暂不可用`。

```markdown
# Web Intelligence: {COMPANY} ({SYMBOL})

## WEB-1: 竞争格局与产业地位

### 关键事实
- [事实, 来源]

### 市场份额
| 玩家 | 份额 | 趋势 |
|------|------|------|

### 产业链位置
- 定价权主体: ...
- 公司相对位置: ...

---

## WEB-2: 增长驱动与催化剂

### 近期催化剂 (0-12M)
- [催化剂, 时间窗口, 来源]

### 中期驱动 (1-3Y)
- [驱动因素, 支撑证据]

### 关键数据
- [量化数据点, 来源]

---

## WEB-3: 多空观点

### Bull 论点
- [论点, 证据, 来源]

### Bear 论点
- [论点, 证据, 来源]

### 分析师共识
- 目标价区间: $xxx - $xxx
- 评级分布: Buy x / Hold x / Sell x
- 近期调整: [机构 + 动作]

---

## WEB-4: TAM 与市场规模 (Deep only)

### 市场规模
- TAM: $xxxB (来源, 年份)
- CAGR: x% (预测区间)
- 当前渗透率: x%

### 利润池分布
| 价值链环节 | 估算利润率 | 规模 | 迁移方向 |
|-----------|-----------|------|---------|

---

## WEB-5: 机构持仓与做空数据 (Deep only)

### 持仓结构
- 机构持仓: x%
- Top 持仓变动: [机构 + 增减]
- 内部人交易: [近期动向]

### 做空数据
- Short Interest: x% of float
- Days to Cover: x
- 趋势: 增加/减少/持平

---

## WEB-6: 行业周期与 Capex (Deep only)

### 周期信号
- 库存周期: [阶段, 证据]
- Capex 周期: [阶段, 客户资本开支计划]
- 供需平衡: [评估]

### 关键数据
- [行业数据点, 来源]

---

## WEB-7: 范式迁移信号 (Deep only)

### Design Win / Backlog
- [客户名 + 产品 + 阶段（送样/导入/量产）, 来源]
- backlog 变化: [金额/增幅, 来源]

### 量产时间表
- [产品 + 目标量产时间 + 产能规划, 来源]

### 大客户背书
- [NVIDIA/hyperscaler/Tier-1 OEM 的明确合作或认证, 来源]

### 营收加速信号
- [环比加速数据 / 指引上调 / 订单管道, 来源]
```

---

## 质量检查

输出前自检：
1. 每个 WEB 节是否都有至少 2 条带来源的事实？
2. 是否有跨节重复信息？
3. 总输出是否 ≤ 8KB？
4. Focus 模式是否只输出了 WEB-1 至 WEB-3？Deep 模式是否包含 WEB-7？
5. 是否已保存到 `data/{TICKER}_web_intel.md`？
