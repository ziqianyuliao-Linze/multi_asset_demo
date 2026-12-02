"""Stage4 完整离线联调与七策略净值锚点的可复现核验脚本。

只读本地交付结果，不调用任何外部 API，不修改原始运行目录。默认核验上一轮
交付的三个目录：

    results/stage4_integration_20261203/offline_A-D_20261203
    results/baseline_integration_20261203
    results/performance_reexport_20261203

核验内容
    1. A-D 运行目录：135 期 / 540 条决策、summary.outputs_sha256 与磁盘一致；
    2. 七策略净值锚点：首个评价日 nav == ending_nav / pre_trade_nav，
       evaluation_return == nav - 1；
    3. 评价收益序列：非首日 evaluation_return == net_return，
       prod(1 + evaluation_return) == 全区间末值 nav；
    4. 正式绩效指标：performance_comparison 的 total_return == end_nav - 1，
       且与统一逐日表的累计评价收益一致；
    5. Formal 门禁：拒绝 Offline 结果、短 signals 不抛 IndexError、
       同日期不同批次的 CSV 哈希错配被拒绝。

用法（仓库根目录）
    python scripts/verify_stage4_integration.py
    python scripts/verify_stage4_integration.py --run-dir <dir> \
        --baseline-dir <dir> --performance-dir <dir>
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from performance import contract as C  # noqa: E402
from performance import validation  # noqa: E402
from stage4.batch import _output_inventory  # noqa: E402

DEFAULT_RUN = "results/stage4_integration_20261203/offline_A-D_20261203"
DEFAULT_BASELINE = "results/baseline_integration_20261203"
DEFAULT_PERFORMANCE = "results/performance_reexport_20261203"
TOL = 1e-8


class Report:
    def __init__(self):
        self.failures: list[str] = []
        self.passed = 0

    def check(self, condition, message):
        if condition:
            self.passed += 1
        else:
            self.failures.append(message)

    def close(self, title):
        print(f"\n=== {title} ===")
        print(f"通过 {self.passed} 项，失败 {len(self.failures)} 项")
        for message in self.failures[:20]:
            print(f"  [FAIL] {message}")
        return not self.failures


def _read_json(path: Path) -> dict:
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def _read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def check_run_dir(report: Report, run_dir: Path) -> None:
    summary = _read_json(run_dir / "summary.json")
    state = _read_json(run_dir / "state.json")
    records = [
        _read_json(path)
        for path in sorted((run_dir / "cycles").glob("cycle_*.json"))
    ]
    report.check(summary.get("status") == "completed", "summary.status 不是 completed")
    report.check(
        len(records) == C.EVAL_REBALANCES * len(C.GROUP_STRATEGY),
        f"决策记录 {len(records)} 条，应为 540 条",
    )
    report.check(
        len(state.get("completed") or {}) == 540,
        f"state.completed {len(state.get('completed') or {})} 条，应为 540 条",
    )
    report.check(summary.get("fallback_events") == 0, "存在 fallback 决策")

    outputs = summary.get("outputs_sha256") or {}
    report.check(bool(outputs), "summary 缺少 outputs_sha256 哈希清单")
    for name in ("daily_portfolio.csv", "rebalance_risk.csv"):
        report.check(name in outputs, f"outputs_sha256 未登记 {name}")
    recomputed = _output_inventory(run_dir)
    report.check(
        recomputed == outputs,
        "磁盘文件哈希与 summary.outputs_sha256 不一致（存在文件被替换或跨批次错配）",
    )


def check_unified_table(report: Report, path: Path) -> None:
    rows = _read_csv(path)
    report.check(bool(rows), f"{path.name} 为空")
    report.check("evaluation_return" in (rows[0] if rows else {}),
                 "统一逐日表缺少 evaluation_return 字段")
    grouped: dict[str, list[dict]] = {}
    for row in rows:
        grouped.setdefault(row["strategy"], []).append(row)
    report.check(
        set(grouped) == set(C.STRATEGIES),
        f"统一逐日表策略集合不完整：{sorted(grouped)}",
    )
    for strategy, items in grouped.items():
        items.sort(key=lambda item: item["date"])
        first = items[0]
        report.check(
            first["date"] == C.EVAL_START,
            f"{strategy} 首个评价日 {first['date']} != {C.EVAL_START}",
        )
        pre_trade = float(first["pre_trade_nav"])
        ending = float(first["ending_nav"])
        evaluation = float(first["evaluation_return"])
        nav = float(first["nav"])
        report.check(
            abs(nav - ending / pre_trade) <= TOL * max(1.0, nav),
            f"{strategy} 首日 NAV 未按成交前净值锚定：nav={nav}，ending/pre={ending / pre_trade}",
        )
        report.check(
            abs(evaluation - (nav - 1.0)) <= TOL,
            f"{strategy} 首日 evaluation_return 与锚定 NAV 不一致",
        )
        accumulated = 1.0
        for index, item in enumerate(items):
            value = float(item["evaluation_return"])
            if index > 0:
                report.check(
                    abs(value - float(item["net_return"])) <= TOL,
                    f"{strategy} {item['date']} 非首日 evaluation_return != net_return",
                )
            accumulated *= 1.0 + value
        report.check(
            abs(accumulated - float(items[-1]["nav"])) <= 1e-6 * max(1.0, accumulated),
            f"{strategy} 全区间累计评价收益与归一化 NAV 不一致："
            f"{accumulated} != {items[-1]['nav']}",
        )


def check_metrics(report: Report, performance_dir: Path, baseline_dir: Path,
                  run_dir: Path) -> None:
    comparison = _read_csv(performance_dir / "performance_comparison.csv")
    report.check(len(comparison) == 7, f"绩效对比表 {len(comparison)} 行，应为 7 行")
    by_strategy = {row["strategy"]: row for row in comparison}
    for row in comparison:
        total = float(row["total_return"])
        end_nav = float(row["end_nav"])
        report.check(
            abs(total - (end_nav - 1.0)) <= 1e-9,
            f"{row['strategy']} total_return != end_nav - 1",
        )

    for group, strategy in C.GROUP_STRATEGY.items():
        metrics = _read_json(run_dir / f"metrics_{group}.json")
        stage4_rows = [
            row for row in _read_csv(run_dir / "daily_portfolio.csv")
            if row["group"] == group
        ]
        stage4_rows.sort(key=lambda item: item["date"])
        expected = 1.0
        for item in stage4_rows:
            expected *= 1.0 + float(item["evaluation_return"])
        report.check(
            abs(float(metrics["end_nav"]) - expected) <= 1e-6 * max(1.0, expected),
            f"{strategy} metrics_{group}.json end_nav 与评价收益累计不一致",
        )
        report.check(
            abs(float(metrics["total_return"]) - (expected - 1.0))
            <= 1e-6 * max(1.0, expected),
            f"{strategy} metrics_{group}.json total_return 与评价收益累计不一致",
        )

    for benchmark in C.BENCHMARK_KEYS:
        ledger = _read_csv(baseline_dir / f"nav_{benchmark}.csv")
        report.check(bool(ledger), f"基准 {benchmark} nav 表为空")
        if not ledger:
            continue
        report.check(
            abs(float(ledger[0]["nav"]) - 1.0) <= 1e-12,
            f"基准 {benchmark} 缺少 1.0 锚点行",
        )
        report.check(
            abs(float(ledger[-1]["nav"]) - float(by_strategy[benchmark]["end_nav"]))
            <= 1e-9,
            f"基准 {benchmark} nav 末值与绩效对比表 end_nav 不一致",
        )


def _write_gate_fixture(run_dir: Path, signals, outputs=None) -> None:
    (run_dir / "run_config.json").write_text(json.dumps({
        "mode": "live", "api_called": True, "provider": "deepseek",
        "prompt_version": "2.1",
        "config": {"backtest": {}, "initial_conditions": {}},
        "matrix": {"sha256": "0" * 64},
        "config_hash": "hash", "resolved": {"signals": list(signals)},
    }), encoding="utf-8")
    (run_dir / "state.json").write_text(json.dumps({
        "mode": "live", "provider": "deepseek", "config_hash": "hash",
        "matrix_sha256": "0" * 64, "completed": {},
    }), encoding="utf-8")
    summary = {"status": "completed", "provider": "deepseek"}
    if outputs is not None:
        summary["outputs_sha256"] = outputs
    (run_dir / "summary.json").write_text(json.dumps(summary), encoding="utf-8")


def check_formal_gate(report: Report, run_dir: Path) -> None:
    try:
        validation.validate_formal_run(run_dir, {}, {}, [
            f"signal-{index}" for index in range(C.EVAL_REBALANCES)
        ])
    except ValueError as error:
        report.check("Formal 门禁未通过" in str(error), "Offline 运行未被 Formal 门禁拒绝")
    else:
        report.check(False, "Offline 运行通过了 Formal 门禁")

    with tempfile.TemporaryDirectory() as temporary:
        fixture = Path(temporary)
        _write_gate_fixture(fixture, [])
        cycles = fixture / "cycles"
        cycles.mkdir()
        (cycles / "cycle_001_2015-08-31_A.json").write_text(json.dumps({
            "group": "A", "cycle_index": 1, "signal_date": "2015-08-31",
            "mode": "live", "api_called": True, "run_id": None,
            "decision": {"decision_status": "ok"},
            "trade_date": "2015-09-01",
        }), encoding="utf-8")
        try:
            validation.validate_formal_run(fixture, {}, {}, [])
        except IndexError:
            report.check(False, "短 signals 触发 IndexError")
        except ValueError as error:
            report.check(
                "超出冻结信号日数量" in str(error),
                "短 signals 未给出明确门禁错误",
            )
        else:
            report.check(False, "短 signals 用例未被拒绝")

    with tempfile.TemporaryDirectory() as temporary:
        fixture = Path(temporary)
        daily = fixture / "daily_portfolio.csv"
        daily.write_text("date,strategy\n2015-09-01,A_no_feedback\n", encoding="utf-8")
        rebalance = fixture / "rebalance_risk.csv"
        rebalance.write_text(
            "signal_date,strategy\n2015-08-31,A_no_feedback\n", encoding="utf-8")
        _write_gate_fixture(fixture, [], outputs={
            "daily_portfolio.csv": "0" * 64,
            "rebalance_risk.csv": hashlib.sha256(rebalance.read_bytes()).hexdigest(),
        })
        try:
            validation.validate_formal_run(fixture, {}, {}, [])
        except IndexError:
            report.check(False, "哈希错配用例触发 IndexError")
        except ValueError as error:
            report.check(
                "哈希与运行记录不一致" in str(error),
                "同日期不同批次 CSV 错配未被拒绝",
            )
        else:
            report.check(False, "同日期不同批次 CSV 错配未被拒绝")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", default=DEFAULT_RUN)
    parser.add_argument("--baseline-dir", default=DEFAULT_BASELINE)
    parser.add_argument("--performance-dir", default=DEFAULT_PERFORMANCE)
    args = parser.parse_args(argv)

    run_dir = (ROOT / args.run_dir).resolve() if not Path(args.run_dir).is_absolute() \
        else Path(args.run_dir)
    baseline_dir = (ROOT / args.baseline_dir).resolve() \
        if not Path(args.baseline_dir).is_absolute() else Path(args.baseline_dir)
    performance_dir = (ROOT / args.performance_dir).resolve() \
        if not Path(args.performance_dir).is_absolute() else Path(args.performance_dir)

    report = Report()
    check_run_dir(report, run_dir)
    check_unified_table(report, performance_dir / "daily_portfolio_all.csv")
    check_metrics(report, performance_dir, baseline_dir, run_dir)
    check_formal_gate(report, run_dir)
    ok = report.close("Stage4 完整离线联调核验")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
