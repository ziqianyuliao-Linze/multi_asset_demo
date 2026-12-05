"""正式模式的数据完整性校验。

校验原则（对应评审意见 3）：
    - 七种策略必须使用相同起止日期与共同交易日历；
    - 每个策略内部日期不得重复；
    - 必要数值字段不得缺失、不得为 NaN/Inf，缺失不得默认填 0；
    - 净值序列必须与扣费后收益率一致：
      ending_nav ≈ beginning_nav × (1 + net_return)
      pre_trade_nav ≈ beginning_nav × (1 + gross_return)；
    - 校验失败直接抛 ``ValueError``，由调用方决定是否中断，不静默修正。

Mock 模式只校验已提供的数据；正式模式还要求七种策略齐全，缺任一策略即报错，
不允许自动生成模拟曲线补齐。
"""
from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from pathlib import Path

from performance import contract as C

NAV_TOL = 1e-6
WEIGHT_SUM_TOL = 1e-5
UNIFIED_MODES = (C.MODE_MOCK, C.MODE_OFFLINE, C.MODE_FORMAL)


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _check_row(rows: list[dict], strategy: str, errors: list[str]) -> None:
    dates = [str(r.get("date", "")) for r in rows]
    duplicates = [d for d, n in Counter(dates).items() if n > 1]
    if duplicates:
        errors.append(f"{strategy}：日期重复 {duplicates[:3]}")

    prev_ending = None
    for position, row in enumerate(rows):
        date = row.get("date", "<无日期>")
        for field in C.REQUIRED_DAILY_NUMERIC:
            value = row.get(field)
            if value is None:
                errors.append(f"{strategy} {date}：必要字段 {field} 缺失")
            elif not _is_number(value):
                errors.append(f"{strategy} {date}：字段 {field} 不是有限数值：{value!r}")

        beginning = row.get("beginning_nav")
        pre_trade = row.get("pre_trade_nav")
        ending = row.get("ending_nav")
        gross = row.get("gross_return")
        net = row.get("net_return")
        daily = row.get("daily_return")
        if _is_number(net) and _is_number(daily):
            if abs(float(daily) - float(net)) > 1e-12:
                errors.append(
                    f"{strategy} {date}：daily_return 与 net_return 口径不一致，"
                    f"{daily!r} != {net!r}")
        elif daily is not None or net is not None:
            errors.append(f"{strategy} {date}：daily_return / net_return 缺失")
        evaluation = row.get("evaluation_return")
        if not _is_number(evaluation):
            errors.append(f"{strategy} {date}：evaluation_return 缺失或非有限数值")
        elif position == 0:
            if _is_number(ending) and _is_number(pre_trade):
                expected_eval = ending / pre_trade - 1.0
                if abs(evaluation - expected_eval) > 1e-8 * max(1.0, abs(expected_eval)):
                    errors.append(
                        f"{strategy} {date}：首日 evaluation_return 未按成交前净值锚定，"
                        f"{evaluation:.10f} != ending/pre_trade-1 = {expected_eval:.10f}")
        elif _is_number(net) and abs(evaluation - net) > 1e-9:
            errors.append(
                f"{strategy} {date}：非首日 evaluation_return 与 net_return 不一致，"
                f"{evaluation!r} != {net!r}")
        if all(_is_number(x) for x in (beginning, ending, net)):
            expected_ending = beginning * (1.0 + net)
            if abs(ending - expected_ending) > NAV_TOL * max(1.0, abs(beginning)):
                errors.append(
                    f"{strategy} {date}：期末净值与扣费后收益率不一致，"
                    f"ending={ending:.6f}，beginning×(1+net)={expected_ending:.6f}")
        if all(_is_number(x) for x in (beginning, pre_trade, gross)):
            expected_pre = beginning * (1.0 + gross)
            if abs(pre_trade - expected_pre) > NAV_TOL * max(1.0, abs(beginning)):
                errors.append(
                    f"{strategy} {date}：成交前净值与毛收益率不一致，"
                    f"pre_trade={pre_trade:.6f}，beginning×(1+gross)={expected_pre:.6f}")

        weights = [row.get(f"w_{code}") for code in C.ASSET_CODES]
        if all(_is_number(w) for w in weights):
            total = math.fsum(float(w) for w in weights)
            if abs(total - 1.0) > WEIGHT_SUM_TOL:
                errors.append(f"{strategy} {date}：资金权重合计 {total:.6f}，不等于 1")
        begin_weights = [row.get(f"w_begin_{code}") for code in C.ASSET_CODES]
        if all(_is_number(w) for w in begin_weights):
            total = math.fsum(float(w) for w in begin_weights)
            if abs(total - 1.0) > WEIGHT_SUM_TOL:
                errors.append(f"{strategy} {date}：期初权重合计 {total:.6f}，不等于 1")

        if prev_ending is not None and _is_number(beginning):
            if abs(beginning - prev_ending) > NAV_TOL * max(1.0, abs(prev_ending)):
                errors.append(
                    f"{strategy} {date}：期初净值 {beginning:.6f} 与上一期末净值 "
                    f"{prev_ending:.6f} 不一致")
        if _is_number(ending):
            prev_ending = float(ending)


def validate_grouped(grouped: dict[str, list[dict]], mode: str = C.MODE_FORMAL) -> None:
    """校验七策略分组结果；非 mock 模式要求七策略齐全。"""
    errors: list[str] = []
    if mode not in UNIFIED_MODES:
        raise ValueError(
            f"未知运行模式：{mode!r}，仅支持 mock / offline / formal")

    if mode in (C.MODE_OFFLINE, C.MODE_FORMAL):
        missing = [k for k in C.STRATEGIES if k not in grouped]
        if missing:
            errors.append(f"{mode} 模式缺少策略结果，禁止自动补模拟曲线：{missing}")

    present = [k for k in C.STRATEGIES if k in grouped]
    for key in present:
        rows = grouped[key]
        if not rows:
            errors.append(f"{key}：结果表为空")
            continue
        if mode == C.MODE_FORMAL and len(rows) != C.FORMAL_TRADING_DAYS:
            errors.append(
                f"{key}：正式交易日数为 {len(rows)}，与冻结口径 "
                f"{C.FORMAL_TRADING_DAYS} 不符；不得通过日期交集静默排除缺失记录"
            )
        _check_row(rows, key, errors)

    calendars: dict[str, list[str]] = {}
    for key in present:
        calendars[key] = sorted(str(r["date"]) for r in grouped[key])
    if calendars:
        base = next(iter(calendars.values()))
        for key, dates in calendars.items():
            if dates != base:
                errors.append(
                    f"{key} 的交易日历与基准不一致：start={dates[0] if dates else None}，"
                    f"end={dates[-1] if dates else None}，days={len(dates)}")
                break

    if errors:
        raise ValueError("绩效输入完整性检查未通过：\n- " + "\n- ".join(errors[:30]))


# --------------------------------------------------------------------------- #
# 四、调仓表与 Stage4 正式运行门禁
# --------------------------------------------------------------------------- #
def _read_json(path: Path) -> dict:
    with open(path, encoding="utf-8") as stream:
        return json.load(stream)


def _load_cycle_records(run_dir: Path) -> list[dict]:
    cycles = Path(run_dir) / "cycles"
    records: list[dict] = []
    if cycles.exists():
        for path in sorted(cycles.glob("cycle_*.json")):
            records.append(_read_json(path))
        return records
    log = Path(run_dir) / "run_log.jsonl"
    if log.exists():
        with log.open(encoding="utf-8") as stream:
            for line in stream:
                if line.strip():
                    records.append(json.loads(line))
    return records


def _finite(row: dict, field: str) -> bool:
    value = row.get(field)
    return _is_number(value)


def validate_rebalance_tables(rebalance_grouped: dict[str, list[dict]],
                              daily_grouped: dict[str, list[dict]],
                              signals: list[str]) -> None:
    """校验七策略调仓表：135 期、无重复、模型风险字段齐全、与逐日表一致。"""

    errors: list[str] = []
    expected_signals = list(signals)
    trade_dates: dict[str, list[str]] = {}
    for key in C.STRATEGIES:
        rows = rebalance_grouped.get(key)
        if not rows:
            errors.append(f"{key}：调仓风险表缺失或为空")
            continue
        dates = [str(row.get("signal_date", "")) for row in rows]
        duplicates = [d for d, n in Counter(dates).items() if n > 1]
        if duplicates:
            errors.append(f"{key}：调仓信号日重复 {duplicates[:3]}")
        if len(rows) != C.EVAL_REBALANCES:
            errors.append(
                f"{key}：调仓期数为 {len(rows)}，与冻结口径 "
                f"{C.EVAL_REBALANCES} 不符；不得通过信号日交集静默排除缺失记录"
            )
        if dates != expected_signals:
            errors.append(
                f"{key}：调仓信号日与冻结 135 期不一致，"
                f"rows={len(rows)}，first={dates[0] if dates else None}，"
                f"last={dates[-1] if dates else None}")
        trades = [str(row.get("trade_date", "")) for row in rows]
        if len(set(trades)) != len(trades):
            errors.append(f"{key}：调仓成交日重复")
        trade_dates[key] = trades
        if key in C.MODEL_KEYS:
            for row in rows:
                date = row.get("signal_date")
                for field in C.REQUIRED_REBALANCE_NUMERIC:
                    if not _finite(row, field):
                        errors.append(
                            f"{key} {date}：研究风险/成交字段 {field} 缺失或非数值")
                        break
    if trade_dates:
        base_key = next(iter(trade_dates))
        for key, trades in trade_dates.items():
            if trades != trade_dates[base_key]:
                errors.append(f"{key} 的调仓成交日与 {base_key} 不一致")
                break

    # 调仓表与逐日表的成交前净值、费用必须一致（按 trade_date 精确匹配）。
    for key in C.MODEL_KEYS:
        daily_by_date = {str(row.get("date")): row for row in daily_grouped.get(key, [])}
        for row in rebalance_grouped.get(key, []):
            trade_date = str(row.get("trade_date"))
            daily = daily_by_date.get(trade_date)
            if daily is None:
                errors.append(f"{key} {trade_date}：调仓日不在逐日表中")
                continue
            for field in ("pre_trade_nav", "cost_amount"):
                if _finite(row, field) and _finite(daily, field):
                    if abs(float(row[field]) - float(daily[field])) > 1e-6:
                        errors.append(
                            f"{key} {trade_date}：{field} 两表不一致 "
                            f"{row[field]!r} != {daily[field]!r}")

    if errors:
        raise ValueError("调仓表完整性检查未通过：\n- " + "\n- ".join(errors[:30]))


def validate_formal_run(run_dir, grouped: dict[str, list[dict]],
                        rebalance_grouped: dict[str, list[dict]],
                        signals: list[str], *, daily_csv=None,
                        rebalance_csv=None) -> None:
    """Formal 门禁：拒绝 Offline / Mock、缺策略、缺期数与不可交叉验证的结果。

    ``daily_csv`` / ``rebalance_csv`` 是实际送入分析模块的统一结果表路径；
    提供时会要求其内容哈希与运行摘要登记的输出哈希一致，防止运行目录正确但
    分析输入来自另一批次。
    """

    errors: list[str] = []
    run_dir = Path(run_dir)
    required_files = ("run_config.json", "summary.json", "state.json")
    for name in required_files:
        if not (run_dir / name).exists():
            errors.append(f"缺少正式运行文件 {name}")
    if errors:
        raise ValueError("Formal 门禁未通过：\n- " + "\n- ".join(errors))

    run_config = _read_json(run_dir / "run_config.json")
    summary = _read_json(run_dir / "summary.json")
    state = _read_json(run_dir / "state.json")
    config_block = run_config.get("config") or {}
    backtest = config_block.get("backtest") or {}
    resolved = run_config.get("resolved") or {}
    initial = config_block.get("initial_conditions") or {}

    if run_config.get("mode") != C.MODE_LIVE:
        errors.append(f"Formal 只接受 live 结果，实际 mode={run_config.get('mode')!r}")
    if state.get("mode") != C.MODE_LIVE:
        errors.append(f"state 记录不是 live 模式：{state.get('mode')!r}")
    if str(state.get("provider", "")).lower() == "offline_mock":
        errors.append("state.provider 为 offline_mock，禁止进入 Formal")
    if run_config.get("api_called") is not True:
        errors.append("Formal 要求 api_called=true，当前不是真实调用")
    if str(run_config.get("provider", "")).lower() == "offline_mock":
        errors.append("Formal 拒绝 offline_mock provider，不能仅凭 CSV 来源判定真实")
    if summary.get("status") != "completed":
        errors.append(f"运行摘要未完成：{summary.get('status')!r}")
    if summary.get("provider") and str(summary["provider"]).lower() == "offline_mock":
        errors.append("summary.provider 为 offline_mock，禁止进入 Formal")

    # 结果文件必须与本次运行记录绑定：summary 登记的输出哈希必须与磁盘一致，
    # 拒绝同日期、不同运行批次的 CSV 错配。
    outputs = summary.get("outputs_sha256")
    required_outputs = ("daily_portfolio.csv", "rebalance_risk.csv")
    if not isinstance(outputs, dict) or not outputs:
        errors.append("缺少运行结果文件哈希清单 summary.outputs_sha256，无法绑定结果文件与运行记录")
    else:
        for name in required_outputs:
            if name not in outputs:
                errors.append(f"运行摘要未登记结果文件哈希：{name}")
        for name, expected_hash in outputs.items():
            path = run_dir / name
            if not path.exists():
                errors.append(f"摘要登记的 {name} 在运行目录中不存在")
                continue
            actual_hash = hashlib.sha256(path.read_bytes()).hexdigest()
            if actual_hash != expected_hash:
                errors.append(
                    f"{name} 哈希与运行记录不一致，疑似同日期不同运行批次的 CSV 错配")

    for name, candidate in (("daily_portfolio.csv", daily_csv),
                            ("rebalance_risk.csv", rebalance_csv)):
        if candidate is None:
            continue
        analysis_path = Path(candidate)
        if not analysis_path.exists():
            errors.append(f"分析模块传入的 {name} 不存在：{analysis_path}")
            continue
        registered = (outputs or {}).get(name) if isinstance(outputs, dict) else None
        if registered is None:
            errors.append(f"无法绑定分析模块的 {name}：运行摘要未登记其哈希")
            continue
        analysis_hash = hashlib.sha256(analysis_path.read_bytes()).hexdigest()
        if analysis_hash != registered:
            errors.append(
                f"分析模块传入的 {name} 与运行记录哈希不一致，疑似来自另一批次")

    expected = {
        "start_date": C.EVAL_START,
        "end_date": C.EVAL_END,
        "first_signal_date": C.EVAL_FIRST_SIGNAL,
        "last_signal_date": C.EVAL_LAST_SIGNAL,
        "expected_signal_count": C.EVAL_REBALANCES,
    }
    for field, value in expected.items():
        if backtest.get(field) != value:
            errors.append(f"运行配置 {field}={backtest.get(field)!r}，冻结口径为 {value!r}")
    if list(resolved.get("signals") or []) != list(signals):
        errors.append("运行配置的信号日与冻结 135 期不一致")
    if not math.isclose(float(initial.get("initial_nav", 0.0)), 1_000_000.0):
        errors.append("初始资金不是 1,000,000")
    for block in ("initial_weights", "initial_risk_budget"):
        values = initial.get(block) or {}
        if set(values) != set(C.ASSET_CODES):
            errors.append(f"{block} 不是三资产权重")
            continue
        if any(not math.isclose(float(values[c]), 1.0 / 3.0, rel_tol=1e-9, abs_tol=1e-9)
               for c in C.ASSET_CODES):
            errors.append(f"{block} 不是等权 1/3")

    if run_config.get("prompt_version") != "2.1":
        errors.append(f"Prompt 版本不是 2.1：{run_config.get('prompt_version')!r}")
    matrix_sha = (run_config.get("matrix") or {}).get("sha256")
    if not isinstance(matrix_sha, str) or len(matrix_sha) != 64:
        errors.append("缺少有效的数据指纹 matrix.sha256")
    if run_config.get("config_hash") != state.get("config_hash"):
        errors.append("run_config 与 state 的 config_hash 不一致")
    if matrix_sha != state.get("matrix_sha256"):
        errors.append("run_config 与 state 的数据指纹不一致")
    if summary.get("initial_conditions_identical") is not True:
        errors.append("七策略预热/初始条件未标记为一致")
    if not summary.get("warmup_history_sha256"):
        errors.append("缺少统一的预热历史指纹")
    if summary.get("feedback_isolation_ok") is False:
        errors.append("A-D 反馈隔离校验失败")

    records = _load_cycle_records(run_dir)
    if len(records) != C.EVAL_REBALANCES * len(C.GROUP_STRATEGY):
        errors.append(f"完整决策记录 {len(records)} 条，应为 540 条")
    completed = state.get("completed") or {}
    if len(completed) != C.EVAL_REBALANCES * len(C.GROUP_STRATEGY):
        errors.append(f"state.completed 记录 {len(completed)} 条，应为 540 条")
    seen = set()
    trade_by_cycle: dict[int, str] = {}
    for record in records:
        group = record.get("group")
        cycle = record.get("cycle_index")
        if group not in C.GROUP_STRATEGY:
            errors.append(f"非法实验组 {group!r}")
            continue
        if not isinstance(cycle, int) or not 1 <= cycle <= C.EVAL_REBALANCES:
            errors.append(f"{group} 的 cycle_index 非法：{cycle!r}")
            continue
        key = (cycle, group)
        if key in seen:
            errors.append(f"重复决策记录 cycle={cycle} group={group}")
        seen.add(key)
        if not 1 <= cycle <= len(signals):
            errors.append(
                f"{group} cycle={cycle} 超出冻结信号日数量 {len(signals)}，无法核对信号日")
        elif record.get("signal_date") != signals[cycle - 1]:
            errors.append(f"{group} cycle={cycle} 信号日与冻结日历不一致")
        if record.get("mode") != C.MODE_LIVE:
            errors.append(f"{group} cycle={cycle} 不是 live 模式")
        if record.get("api_called") is not True:
            errors.append(f"{group} cycle={cycle} 未真实调用模型")
        if (record.get("decision") or {}).get("decision_status") != "ok":
            errors.append(f"{group} cycle={cycle} 决策状态不是 ok")
        expected_run_id = completed.get(f"{cycle}:{group}")
        if expected_run_id is not None and record.get("run_id") != expected_run_id:
            errors.append(f"{group} cycle={cycle} checkpoint run_id 不一致")
        trade_by_cycle.setdefault(cycle, str(record.get("trade_date")))
        if trade_by_cycle[cycle] != str(record.get("trade_date")):
            errors.append(f"cycle={cycle} 的七策略成交日不一致")

    if errors:
        raise ValueError("Formal 门禁未通过：\n- " + "\n- ".join(errors[:30]))
