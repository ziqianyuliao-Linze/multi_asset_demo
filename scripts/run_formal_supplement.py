"""第五阶段 3 号正式绩效补充复核入口。

用法（仓库根目录）：
    python scripts/run_formal_supplement.py \
        --daily results/formal_performance/daily_portfolio_all.csv \
        --rebalance results/formal_performance/rebalance_risk_all.csv \
        --out results/formal_performance/supplement --mode formal
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from performance import contract as C, formal_supplement  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Stage5 3 号绩效补充复核")
    parser.add_argument("--daily", required=True, help="统一逐日表 daily_portfolio_all.csv")
    parser.add_argument("--rebalance", default=None, help="统一调仓风险表 rebalance_risk_all.csv")
    parser.add_argument("--out", required=True, help="补充复核输出目录")
    parser.add_argument("--mode", choices=(C.MODE_MOCK, C.MODE_OFFLINE, C.MODE_FORMAL),
                        default=C.MODE_FORMAL)
    args = parser.parse_args()

    summary = formal_supplement.run_supplement(
        daily_csv=args.daily,
        out_dir=args.out,
        rebalance_csv=args.rebalance,
        mode=args.mode,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
