"""第五阶段 3 号绩效分析准备入口。

只读离线 / 现有统一逐日表和调仓风险表，输出 Sharpe / 交易效率配对 Bootstrap 检验、
分市场状态表现和对应图表；不调用付费 API，不修改冻结实验参数。

用法（仓库根目录）：
    py -3.14 scripts/run_stage5_performance_prep.py
    py -3.14 scripts/run_stage5_performance_prep.py --daily path/to/daily_portfolio.csv --out results/stage5_prep
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from performance import analysis_prep, contract as C  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="第五阶段 3 号绩效分析准备")
    parser.add_argument(
        "--daily",
        default=str(ROOT / "stage4" / "examples" / "formal_2015_2026" / "daily_portfolio.csv"),
        help="5 号或离线联调交付的统一逐日表 daily_portfolio.csv",
    )
    parser.add_argument(
        "--rebalance",
        default=None,
        help="5 号或离线联调交付的统一调仓风险表 rebalance_risk_all.csv；提供后补充换手 / 成本效率检验",
    )
    parser.add_argument(
        "--out",
        default=str(ROOT / "results" / "stage5_performance_prep"),
        help="分析准备输出目录",
    )
    parser.add_argument(
        "--mode",
        choices=(C.MODE_MOCK, C.MODE_OFFLINE, C.MODE_FORMAL),
        default=C.MODE_OFFLINE,
        help="输入数据模式；准备阶段默认 offline，正式结果接入后再改为 formal",
    )
    parser.add_argument("--horizon", type=int, default=20, help="分状态后续表现交易日窗口")
    args = parser.parse_args()

    summary = analysis_prep.run_preparation(
        daily_csv=args.daily,
        out_dir=args.out,
        horizon=args.horizon,
        mode=args.mode,
        rebalance_csv=args.rebalance,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
