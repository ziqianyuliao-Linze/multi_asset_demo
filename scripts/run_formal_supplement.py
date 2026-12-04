"""第五阶段正式绩效补充分析入口：权重分化与事件敏感性。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from performance import formal_supplement  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="3 号正式绩效补充分析")
    parser.add_argument("--daily", required=True, help="统一逐日表 daily_portfolio_all.csv")
    parser.add_argument("--rebalance", required=True, help="统一调仓风险表")
    parser.add_argument("--out", required=True, help="补充分析输出目录")
    args = parser.parse_args()

    summary = formal_supplement.run_supplement(args.daily, args.rebalance, args.out)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
