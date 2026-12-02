# 第三阶段·宏观数据覆盖审计（2号）

用于确定正式历史回测的**可用数据范围**：宏观指标覆盖、发布日期可得性（防未来）、与 ETF 收益率矩阵的可比起点测算。**只读审计**，不修改宏观数据、战略层接口与任何核心代码，不调用任何 API。

## 目录内容

| 文件 | 说明 |
|---|---|
| `宏观数据覆盖检查报告.md` | 正式报告 V1.1（含研究局限、统一比较口径待确认事项） |
| `指标覆盖与缺失统计.xlsx` | 5 子表统计表：指标覆盖统计 / 缺失与缺口明细 / 发布规则分布 / 逐日状态与防未来 / 建议回测区间 |
| `macro_coverage_audit.py` | 只读审计脚本，复用 `macro_strategic` 自身加载链，产出 `coverage_audit.json` |
| `build_coverage_workbook.py` | 由 `coverage_audit.json` 生成上述 xlsx |
| `coverage_audit.json` | 报告中全部数字的机器可读来源 |

## 复现

```bash
# 仓库根目录
python3 audit/macro_coverage/macro_coverage_audit.py --repo . --out audit/macro_coverage
python3 audit/macro_coverage/build_coverage_workbook.py
python3 tests/test_macro_strategic.py      # 38/38
```

`build_coverage_workbook.py` 默认按"本目录位于 `<repo>/audit/macro_coverage`"推断仓库根，若目录位置不同用 `MACRO_REPO=<repo 路径>` 覆盖。

审计为确定性输出：在本仓库 `main@8040ce6` 上重跑，`coverage_audit.json` 与工作簿内容逐格一致。

## 核心结论

- 宏观全区间 **0 未来泄露**：3236 个交易日 / 39,931 条证据，`available_date ≤ as_of` 与 `observation_date ≤ available_date` 全部满足。
- 核心指标（PMI / CPI / M2 / LPR）0 缺失；全部缺口集中在 optional（工业、社零 1–2 月合并发布；社融与 FDR007 起步晚或断更）。
- 最早可行起点由市场历史长度决定（信号日 index ≥ 500 且 D 组归因基准日需 250 条协方差样本），宏观不构成额外推迟。
- **建议正式实验区间：信号 2015-08-31 ~ 2026-10-30，成交 2015-09-01 ~ 2026-11-02，净值评估至 2026-11-20，共 135 次月度调仓。**

## 待办与边界

- 三种传统基准策略的统一比较口径（净值重归一化 vs 统一起点重新回测）由 **3 号**确认，本目录不代为拍板。
- 局限须在论文披露：① 冻结快照不能证明历史数据未被后期修订；② 2025-12 之前发布日为官方窗口上界保守近似，未逐期核实。
