# market_state（3号·战术层）

第三阶段第一步：把战术层市场状态做成可直接联调的 `state_context` 证据。只做规则化计算，不做判断、不接大模型。

## 一、接口约定

```
{"as_of_date": "...",
 "strategic": {"status": "missing", "evidence": []},
 "tactical": {"status": "ok|partial|missing", "evidence": [...]}}
```

- `tactical` 只含 `status` 与 `evidence`，**不含 `state`**；
- 六类 `market_state` 标签只写在本模块回测记录，避免与大模型最终输出的四类标签混淆；
- `strategic` 由2号负责，此处占位 `missing`。

## 二、五项证据

| name | 口径 | 载体 |
| --- | --- | --- |
| `mom_60d` | 60 个交易日累计收益率 | 510300 |
| `ma_gap_120d` | 净值相对 120 日均线偏离 | 510300 |
| `vol_20d_ann` | 20 日日收益率标准差（ddof=1）× √250 | 510300 |
| `corr_60d_stock_bond` | 60 日 Pearson 相关系数 | 510300 / 511010 |
| `corr_60d_stock_gold` | 60 日 Pearson 相关系数 | 510300 / 518880 |

- `unit` 统一 `ratio`，百分比按小数传递（28% 记 0.28）；
- `source` 格式为「数据文件路径 + sha256 前 12 位」，如 `data/unified_returns.xlsx#sha256:c8ae2dad3039`，便于复核同一份矩阵。

## 三、日期口径

月末收盘价 15:00 即确定，日收益率当日可算，因此：

- `observation_date` = `available_date` = 月末信号日（如 `2026-10-30`）；
- 下一交易日（`2026-11-02`）只是调仓执行日，不写入 `available_date`；
- 若上游改为 T+1 入库，须把 `available_date` 改到下一共同交易日并同步改测试。

## 四、非有限值处理

- 某项证据算出 NaN/Inf（如零方差使相关系数无定义）时，**该证据不写入** `evidence`；
- 有证据被剔除时 `status` 置 `partial`；
- 全部证据无效时 `status` 置 `missing` 且 `evidence` 为空列表；
- 输出统一走 `dumps_context`，内部以 `allow_nan=False` 序列化，保证 JSON 合法。

## 五、使用

```bash
# 默认取最后一个完整月末信号日
py -3.14 -m baseline_strategies.market_state.state_indicators --as-of 2026-10-30 --next-trading-day

# 单元测试（7 个用例，含零方差回归）
py -3.14 -m pytest tests/test_market_state.py -q
```

样例：`baseline_strategies/market_state/examples/tactical_2026-10-30.json`。

## 六、本步未做

1. 六类标签与分位判档（`state_classifier.py`）未实现，待1号确认是否需要输出；
2. 未接入回测引擎、未修改 `baseline_strategies` 现有策略代码；
3. 由1号在含 `data_processing.data_interface` 的集成分支上完成接入。
