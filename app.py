"""ADAPT-AI P0 read-only Streamlit workbench.

Default mode is local offline replay. A live DeepSeek call is available only
behind an explicit user action and never substitutes for an archive result.
"""
from __future__ import annotations

import os
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.express as px
import streamlit as st
from dotenv import load_dotenv

from ui_data import ASSETS, GROUPS, archive_status, grouped_records, load_formal_metadata, load_formal_nav, load_formal_strategy_metrics, load_offline_snapshot, load_single_date_snapshot

load_dotenv()
try:
    # Streamlit Community Cloud injects secrets through st.secrets rather than
    # the process environment. Keep the local .env workflow unchanged while
    # allowing the same server-side key to work after deployment.
    if "DEEPSEEK_API_KEY" in st.secrets and st.secrets["DEEPSEEK_API_KEY"]:
        os.environ.setdefault("DEEPSEEK_API_KEY", str(st.secrets["DEEPSEEK_API_KEY"]))
except Exception:
    # Missing local secrets.toml is normal during offline development.
    pass

st.set_page_config(page_title="ADAPT-AI 智能决策系统", page_icon="◈", layout="wide", initial_sidebar_state="expanded")

COLORS = {"bg": "#0B1220", "panel": "#111C2E", "panel2": "#162438", "border": "#304158", "text": "#F1F5F9", "muted": "#A8B8CC", "blue": "#6495ED", "teal": "#42B8A5", "gold": "#D4AE6A", "red": "#E87979"}
GROUP_MEANINGS = {
    "A": "无风险反馈",
    "B": "收益反馈",
    "C": "整体风险反馈",
    "D": "多维风险归因反馈",
}
st.markdown(f"""<style>
html, body, [data-testid='stAppViewContainer'] {{ background: {COLORS['bg']}; color: {COLORS['text']}; }}
[data-testid='stSidebar'] {{ background: {COLORS['panel']}; }}
[data-testid='stSidebar'] > div:first-child {{ padding: 2.2rem 1.15rem 1.5rem; }}
[data-testid='stSidebar'] [data-testid='stMarkdownContainer'] h2 {{ letter-spacing: .08em; margin-bottom: .15rem; }}
[data-testid='stSidebar'] .adapt-brand-sub {{ color: {COLORS['muted']}; font-size: .72rem; letter-spacing: .16em; text-transform: uppercase; margin-bottom: 1.65rem; }}
[data-testid='stSidebar'] .adapt-nav-title {{ color: {COLORS['muted']}; font-size: .73rem; letter-spacing: .14em; text-transform: uppercase; margin: .4rem 0 .55rem; }}
[data-testid='stSidebar'] [role='radiogroup'] {{ gap: .35rem; }}
[data-testid='stSidebar'] [role='radiogroup'] label {{ border: 1px solid transparent; border-radius: 9px; padding: .58rem .7rem; color: {COLORS['muted']}; transition: background .15s ease, border-color .15s ease, color .15s ease; }}
[data-testid='stSidebar'] [role='radiogroup'] label:hover {{ background: rgba(100,149,237,.10); border-color: rgba(100,149,237,.25); color: {COLORS['text']}; }}
[data-testid='stSidebar'] [role='radiogroup'] label:has(input[aria-checked='true']) {{ background: linear-gradient(90deg, rgba(100,149,237,.24), rgba(66,184,165,.12)); border-color: rgba(100,149,237,.55); color: {COLORS['text']}; box-shadow: inset 3px 0 0 {COLORS['blue']}, 0 5px 18px rgba(0,0,0,.14); }}
[data-testid='stSidebar'] [role='radiogroup'] label p {{ font-size: .98rem; font-weight: 600; }}
[data-testid='stSidebar'] [role='radiogroup'] label div:first-child {{ width: 0; margin: 0; overflow: hidden; }}
[data-testid='stMetricValue'] {{ color: {COLORS['text']}; }}
.adapt-card {{ background: {COLORS['panel']}; border: 1px solid {COLORS['border']}; border-radius: 12px; padding: 16px; min-height: 108px; }}
.adapt-muted {{ color: {COLORS['muted']}; font-size: 0.9rem; }}
.adapt-flow-card {{ background: linear-gradient(145deg, {COLORS['panel']}, {COLORS['panel2']}); border: 1px solid {COLORS['border']}; border-radius: 12px; padding: 14px 16px; min-height: 112px; }}
.adapt-flow-kicker {{ color: {COLORS['blue']}; font-size: .72rem; font-weight: 700; letter-spacing: .12em; }}
.adapt-flow-title {{ color: {COLORS['text']}; font-size: 1.02rem; font-weight: 700; margin: 5px 0 7px; }}
.adapt-flow-copy {{ color: {COLORS['muted']}; font-size: .84rem; line-height: 1.45; }}
.adapt-flow-arrow {{ color: {COLORS['teal']}; font-size: 1.55rem; text-align: center; padding-top: 42px; }}
</style>""", unsafe_allow_html=True)


def card(label: str, value: str, note: str = "") -> None:
    st.markdown(f"<div class='adapt-card'><div class='adapt-muted'>{label}</div><div style='font-size:1.55rem;font-weight:700;margin-top:8px'>{value}</div><div class='adapt-muted'>{note}</div></div>", unsafe_allow_html=True)


def flow_card(kicker: str, title: str, copy: str) -> None:
    st.markdown(
        f"<div class='adapt-flow-card'><div class='adapt-flow-kicker'>{kicker}</div>"
        f"<div class='adapt-flow-title'>{title}</div><div class='adapt-flow-copy'>{copy}</div></div>",
        unsafe_allow_html=True,
    )


def page_overview() -> None:
    st.title("ADAPT-AI 智能决策系统")
    st.caption("P0 基础框架 · 本地离线只读回放 · Python / Streamlit / Plotly")
    formal = load_formal_metadata()
    offline = load_offline_snapshot()
    window = formal.get("backtest_window", {})
    c = st.columns(4)
    with c[0]: card("收益矩阵", str(formal.get("matrix", {}).get("rows", "未知")), "行数以审计归档为准")
    with c[1]: card("正式月度信号", str(window.get("n_monthly_signals", "未知")), "2015-08 至 2026-10")
    with c[2]: card("正式回测区间", "2015—2026", f"{window.get('first_feasible_signal', '未知')} → {window.get('last_feasible_signal', '未知')}")
    with c[3]: card("当前运行模式", "离线只读", "API 未调用")
    st.subheader("归档与可用性")
    st.dataframe(pd.DataFrame(archive_status()), width="stretch", hide_index=True)
    source_label = "已组装的正式 A-D 归档" if offline.mode == "formal_assembled" else "离线集成样例"
    st.info(f"当前可直接回放：{source_label} {offline.summary.get('decisions', '未知')} 条；正式、修订与消融批次分开标识，未找到的批次显示为未知。")
    st.subheader("决策闭环")
    st.caption("每一期只使用信号日之前可获得的信息；成交日为 T+1，执行反馈进入下一期。")
    f1, a1, f2, a2, f3 = st.columns([1, 0.12, 1, 0.12, 1])
    with f1:
        flow_card("01 · 输入", "双层信息", "战略层与战术层信息、历史决策、A-D 组反馈")
    with a1:
        st.markdown("<div class='adapt-flow-arrow'>→</div>", unsafe_allow_html=True)
    with f2:
        flow_card("02 · 处理", "校验与求解", "结构校验 → 风险预算平滑 → 数值求解")
    with a2:
        st.markdown("<div class='adapt-flow-arrow'>→</div>", unsafe_allow_html=True)
    with f3:
        flow_card("03 · 输出", "组合决策", "市场状态、资金权重、风险贡献与模型解释")
    st.markdown(
        "<div class='adapt-flow-card' style='margin-top:10px;border-color:rgba(66,184,165,.55)'>"
        "<div class='adapt-flow-kicker' style='color:#42B8A5'>04 · T+1 反馈</div>"
        "<div class='adapt-flow-title'>实际执行结果回到下一期</div>"
        "<div class='adapt-flow-copy'>记录成交、换手、成本与风险归因；正式归档只读，实时请求单独保存，不覆盖历史实验。</div></div>",
        unsafe_allow_html=True,
    )


def _record_frame(record: dict[str, Any]) -> pd.DataFrame:
    rows = []
    budget = record.get("smoothed_risk_budget") or record.get("decision", {}).get("risk_budget") or {}
    weights = record.get("target_weights") or {}
    rc = record.get("solver", {}).get("rc_pct", [])
    for i, asset in enumerate(ASSETS):
        rows.append({"asset": asset, "risk_budget": budget.get(asset), "target_weight": weights.get(asset), "risk_contribution": rc[i] if i < len(rc) else None})
    return pd.DataFrame(rows)


def page_workbench() -> None:
    st.title("智能决策工作台")
    snapshot = load_offline_snapshot()
    groups = grouped_records(snapshot)
    group = st.selectbox("实验组（A-D 隔离）", GROUPS)
    mode = st.radio("数据模式", ["离线归档回放", "实时 DeepSeek（显式触发）"], horizontal=True)
    if mode == "实时 DeepSeek（显式触发）":
        st.warning("实时调用不会写入历史归档；仅在勾选确认并点击按钮后尝试，失败也不会伪装成历史结果。")
        confirm = st.checkbox("我确认主动触发一次实时请求")
        if st.button("触发实时决策", type="primary", disabled=not confirm):
            if not os.getenv("DEEPSEEK_API_KEY"):
                st.error("未发现 DEEPSEEK_API_KEY，未发起请求。")
            else:
                try:
                    from llm_decision.decision import generate_decision

                    # Reuse the selected historical market package; no future data
                    # or automatic refresh is introduced by the live entry point.
                    live_record = groups[group][-1] if groups.get(group) else {}
                    raw_input = live_record.get("model_input", {})
                    # The archive stores the expanded prompt (including feedback
                    # and state_context). The decision engine expects the public
                    # MarketDataInput shape and adds those layers itself.
                    live_input = {key: raw_input[key] for key in ("as_of_date", "market_features", "asset_correlations", "data_quality") if key in raw_input}
                    # A is the no-risk-feedback control group. An empty dict is
                    # still interpreted as feedback by the validator, so pass
                    # None explicitly for A rather than forwarding the archive
                    # placeholder.
                    from llm_decision.validator import GROUP_FEEDBACK_FIELDS

                    signal_date = live_record.get("signal_date") or live_input.get("as_of_date")
                    feedback_source = live_record.get("feedback") or {}
                    if group == "A":
                        feedback = None
                    else:
                        allowed_feedback = GROUP_FEEDBACK_FIELDS[group]
                        feedback = {
                            "as_of_date": signal_date,
                            **{key: feedback_source[key] for key in allowed_feedback if key in feedback_source},
                        }
                    result, metadata = generate_decision(live_input, group=group, feedback=feedback, state_context=live_record.get("state_context"))
                    # Continue the live proposal through the same local risk
                    # integration used by the archive.
                    from data_processing.feature_builder import read_matrix
                    from risk_metrics.risk_feedback import covariance_at
                    from risk_metrics.risk_integration import decision_to_weights

                    matrix_path = Path(__file__).resolve().parent / "data" / "unified_returns.xlsx"
                    market_records = read_matrix(matrix_path)
                    covariance, shrinkage = covariance_at(market_records, signal_date)
                    state_before = live_record.get("state_before") or {}
                    previous_budget = live_record.get("previous_effective_budget") or state_before.get("effective_budget") or {asset: 1 / 3 for asset in ASSETS}
                    closing_weights = live_record.get("closing_weights_on_signal_date") or state_before.get("closing_weights") or {asset: 1 / 3 for asset in ASSETS}
                    proposal = decision_to_weights(
                        result,
                        [previous_budget[asset] for asset in ASSETS],
                        [closing_weights[asset] for asset in ASSETS],
                        covariance,
                        signal_date,
                    )
                    if proposal.get("status") != "proposal":
                        raise ValueError("本地风险预算求解未收敛，未展示为可执行权重")
                    run_id = datetime.now(timezone.utc).strftime("live-%Y%m%dT%H%M%SZ")
                    payload = {
                        "run_id": run_id,
                        "mode": "live",
                        "group": group,
                        "result": result,
                        "metadata": metadata,
                        "risk_integration": {
                            "signal_date": signal_date,
                            "covariance_shrinkage": shrinkage,
                            "smoothed_risk_budget": proposal["risk_budget"],
                            "target_weights": proposal["weights"],
                            "solver": proposal["solver"],
                        },
                    }
                    artifact_dir = Path(__file__).resolve().parent / "runtime_artifacts"
                    artifact_dir.mkdir(exist_ok=True)
                    (artifact_dir / f"{run_id}.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
                    st.success(f"实时决策已完成并独立保存：{run_id}")
                    result_view = result or {}
                    m1, m2 = st.columns(2)
                    with m1:
                        st.metric("市场状态", result_view.get("market_state", "未知"))
                    with m2:
                        st.metric("模型置信度", f"{result_view.get('confidence', 0):.1%}" if isinstance(result_view.get("confidence"), (int, float)) else "未知")
                    budget = result_view.get("risk_budget") or {}
                    if budget:
                        budget_frame = pd.DataFrame([{"资产": asset, "模型风险预算": value} for asset, value in budget.items()])
                        st.dataframe(budget_frame.style.format({"模型风险预算": "{:.2%}"}), width="stretch", hide_index=True)
                    integration = payload["risk_integration"]
                    st.subheader("风险预算求解结果")
                    solved_frame = pd.DataFrame([
                        {
                            "资产": asset,
                            "生效风险预算": integration["smoothed_risk_budget"].get(asset),
                            "最终资金权重": integration["target_weights"].get(asset),
                            "实际风险贡献": integration["solver"]["rc_pct"][idx],
                        }
                        for idx, asset in enumerate(ASSETS)
                    ])
                    st.dataframe(solved_frame.style.format({"生效风险预算": "{:.2%}", "最终资金权重": "{:.2%}", "实际风险贡献": "{:.2%}"}), width="stretch", hide_index=True)
                    st.caption(f"求解器：{integration['solver'].get('method', 'unknown')} · {'已收敛' if integration['solver'].get('converged') else '未收敛'} · 最大预算误差 {integration['solver'].get('max_budget_error', float('nan')):.4f}")
                    st.markdown(f"**模型摘要：** {result_view.get('decision_summary', '未返回摘要')}")
                    with st.expander("查看完整实时结果与元数据", expanded=False):
                        st.json(payload)
                except Exception as exc:
                    st.error(f"实时决策失败：{exc}")
        return
    records = groups[group]
    if not records:
        st.warning("当前离线归档没有该组记录。")
        return
    labels = [f"{r.get('signal_date', r.get('as_of_date', '?'))} → {r.get('trade_date', '?')}" for r in records]
    selected = st.selectbox("信号期 / T+1 成交期", range(len(records)), format_func=lambda i: labels[i])
    record = records[selected]
    st.caption(f"只读来源：{snapshot.source} · api_called={record.get('decision_metadata', {}).get('api_called', record.get('api_called', False))}")
    frame = _record_frame(record)
    decision = record.get("decision", {})
    state = record.get("state_context", {})
    process_steps = [
        ("信息读取", bool(state), "战略层 / 战术层"),
        ("历史记录 / API", True, "离线归档读取" if not record.get("decision_metadata", {}).get("api_called") else "实时 API 返回"),
        ("结构校验", decision.get("decision_status") == "ok", "JSON 决策结构"),
        ("预算平滑", bool(record.get("smoothed_risk_budget")), "前期预算 → 生效预算"),
        ("数值求解", bool(record.get("solver", {}).get("converged")), record.get("solver", {}).get("method", "unknown")),
    ]
    left, middle, right = st.columns(3, gap="medium")
    with left:
        st.subheader("决策输入")
        st.metric("信号日期", record.get("signal_date", record.get("as_of_date", "未知")))
        st.metric("T+1 成交日", record.get("trade_date", "未知"))
        st.markdown(f"**实验组：** {group}  · **模式：** 离线只读")
        st.markdown("**战略层**")
        st.json(state.get("strategic", {}), expanded=False)
        st.markdown("**战术层**")
        st.json(state.get("tactical", {}), expanded=False)
    with middle:
        st.subheader("真实处理过程")
        for label, ok, detail in process_steps:
            icon = "✅" if ok else "⚠️"
            st.markdown(f"{icon} **{label}**  \n<span class='adapt-muted'>{detail}</span>", unsafe_allow_html=True)
        with st.expander("执行证据", expanded=False):
            st.json({"fallback": {"used": record.get("fallback_used"), "action": record.get("fallback_action")}, "no_lookahead": record.get("no_lookahead"), "state_before": record.get("state_before"), "state_after": record.get("state_after")})
    with right:
        st.subheader("决策输出")
        st.metric("市场状态", decision.get("market_state", "未知"))
        st.markdown("**风险预算 → 资金权重 → 实际风险贡献**")
        st.dataframe(frame.style.format({c: "{:.2%}" for c in frame.columns if c != "asset"}), width="stretch", hide_index=True)
        st.caption(f"求解状态：{'收敛' if record.get('solver', {}).get('converged') else '待核查'} · 最大预算误差 {record.get('solver', {}).get('max_budget_error', '未知')}")
    st.subheader("风险预算传导")
    fig = px.bar(frame, x="asset", y=["risk_budget", "risk_contribution"], barmode="group", text_auto=".1%", color_discrete_sequence=[COLORS["gold"], COLORS["teal"]], title="预算与实际风险贡献")
    fig.update_layout(template="plotly_dark", paper_bgcolor=COLORS["panel"], plot_bgcolor=COLORS["panel"], legend_title_text="", yaxis={"range": [0, 0.52], "dtick": 0.05, "tickformat": ".0%"})
    st.plotly_chart(fig, width="stretch")


def page_risk() -> None:
    st.title("风险分析中心")
    snapshot = load_single_date_snapshot()
    rows = []
    for record in snapshot.records:
        feedback = record.get("feedback") or {}
        rows.append({"group": record.get("group"), "drawdown": feedback.get("current_drawdown"), "cvar95": feedback.get("cvar_95"), "neff": (feedback.get("concentration_state") or {}).get("neff"), "budget_deviation": str(feedback.get("budget_deviation", {}))})
    risk_frame = pd.DataFrame(rows)
    st.dataframe(risk_frame, width="stretch", hide_index=True)
    if not risk_frame.empty:
        c1, c2 = st.columns(2)
        with c1:
            drawdown = px.bar(risk_frame, x="group", y="drawdown", text_auto=".2%", title="当前回撤（独立量纲）", color="group", color_discrete_sequence=[COLORS["blue"], COLORS["teal"], COLORS["gold"], COLORS["red"]])
            drawdown.update_layout(template="plotly_dark", paper_bgcolor=COLORS["panel"], plot_bgcolor=COLORS["panel"], yaxis={"nticks": 5, "tickformat": ".1%"})
            st.plotly_chart(drawdown, width="stretch")
        with c2:
            cvar = px.bar(risk_frame, x="group", y="cvar95", text_auto=".3%", title="CVaR 95%（独立量纲）", color="group", color_discrete_sequence=[COLORS["blue"], COLORS["teal"], COLORS["gold"], COLORS["red"]])
            cvar.update_layout(template="plotly_dark", paper_bgcolor=COLORS["panel"], plot_bgcolor=COLORS["panel"], yaxis={"nticks": 5, "tickformat": ".2%"})
            st.plotly_chart(cvar, width="stretch")
    st.info("风险中心读取单日期离线样例；A-D 的反馈字段按原归档隔离展示。")


def page_history() -> None:
    st.title("历史实验回放")
    snapshot = load_offline_snapshot()
    st.write("模式：离线、只读、T+1。")
    grouped = grouped_records(snapshot)
    rows = []
    for group, records in grouped.items():
        for record in records:
            rows.append({"group": group, "组别含义": GROUP_MEANINGS[group], "signal_date": record.get("signal_date"), "trade_date": record.get("trade_date"), "fallback": record.get("fallback_used"), "no_lookahead": record.get("no_lookahead"), "run_id": record.get("run_id")})
    history_frame = pd.DataFrame(rows)
    dates = sorted(history_frame["signal_date"].dropna().unique().tolist()) if not history_frame.empty else []
    if dates:
        st.subheader("三期对比")
        st.caption("可分别设置起始期、中间期和末期；每个日期都会展示 A-D 四组的同日决策。")
        c1, c2, c3 = st.columns(3)
        with c1:
            start_date = st.selectbox("起始期", dates, index=0, key="history_start_date")
        with c2:
            middle_date = st.selectbox("中间期", dates, index=len(dates) // 2, key="history_middle_date")
        with c3:
            end_date = st.selectbox("末期", dates, index=len(dates) - 1, key="history_end_date")
        selected_dates = [start_date, middle_date, end_date]
        selected_records = []
        for group, records in grouped.items():
            selected_records.extend([r for r in records if r.get("signal_date") in selected_dates])
        result_rows = []
        audit_rows = []
        for record in sorted(selected_records, key=lambda r: (r.get("signal_date", ""), r.get("group", ""))):
            group = record.get("group", "?")
            decision = record.get("decision", {})
            weights = record.get("target_weights", {})
            budget = record.get("smoothed_risk_budget") or decision.get("risk_budget") or {}
            result_rows.append({
                "信号日": record.get("signal_date"),
                "组别": f"{group}组 · {GROUP_MEANINGS.get(group, '')}",
                "市场状态": decision.get("market_state", "未知"),
                "置信度": decision.get("confidence"),
                "换手率": (record.get("trade") or {}).get("turnover"),
                "交易成本": (record.get("trade") or {}).get("cost_amount"),
            })
            result_rows[-1]["_budget"] = " · ".join(f"{a} {v:.1%}" for a, v in budget.items())
            result_rows[-1]["_weights"] = " · ".join(f"{a} {v:.1%}" for a, v in weights.items())
            audit_rows.append({"组别": group, "信号日": record.get("signal_date"), "成交日": record.get("trade_date"), "无未来数据": record.get("no_lookahead"), "run_id": record.get("run_id")})
        st.subheader("三期决策结果")
        compact = pd.DataFrame(result_rows).drop(columns=["_budget", "_weights"])
        st.dataframe(compact.style.format({"置信度": "{:.1%}", "换手率": "{:.1%}", "交易成本": "¥{:,.2f}"}), width="stretch", hide_index=True)
        with st.expander("查看各组风险预算与最终资金权重", expanded=False):
            detail = pd.DataFrame(result_rows).rename(columns={"_budget": "生效风险预算", "_weights": "最终资金权重"})[["信号日", "组别", "生效风险预算", "最终资金权重"]]
            st.dataframe(detail, width="stretch", hide_index=True)
        if selected_records:
            states = sorted({r.get("decision", {}).get("market_state", "未知") for r in selected_records})
            latest_records = [r for r in selected_records if r.get("signal_date") == end_date]
            latest_weights = {
                r.get("group"): (r.get("target_weights") or {})
                for r in latest_records
            }
            max_asset, max_gap = "未知", 0.0
            for asset in ASSETS:
                values = [weights.get(asset, 0.0) for weights in latest_weights.values()]
                if values and max(values) - min(values) > max_gap:
                    max_asset, max_gap = asset, max(values) - min(values)
            highest_cost = max(selected_records, key=lambda r: (r.get("trade") or {}).get("cost_amount", 0.0))
            highest_cost_group = highest_cost.get("group", "未知")
            highest_cost_value = (highest_cost.get("trade") or {}).get("cost_amount", 0.0)
            st.subheader("三期回放结论")
            st.info(
                f"本次选定的起始期、中间期和末期共覆盖 {len(states)} 种市场状态（{ '、'.join(states) }）。"
                f"末期 A-D 组之间差异最大的资产是 {max_asset}，权重极差约 {max_gap:.1%}；"
                f"选定记录中 {highest_cost_group} 组单期交易成本最高，为 ¥{highest_cost_value:,.2f}。"
                "这些结果说明风险反馈会改变部分风险预算和配置路径，但不能仅凭三期样本判断长期收益优劣。"
            )
        with st.expander("查看审计字段（信号日 / T+1 / 无未来数据）"):
            st.dataframe(pd.DataFrame(audit_rows), width="stretch", hide_index=True)
    else:
        st.dataframe(history_frame, width="stretch", hide_index=True)


def page_results() -> None:
    st.title("研究成果分析")
    st.write("正式 2015—2026 A-D 决策结果；传统基准策略待接入独立正式指标。")
    metrics = load_formal_strategy_metrics()
    if not metrics:
        st.warning("尚未找到 A-D 正式指标归档。")
        return
    frame = pd.DataFrame(metrics)
    frame["策略"] = frame["group"].map(lambda g: f"{g}组")
    display = frame[["策略", "total_return", "annual_return", "annual_vol", "sharpe", "max_drawdown", "total_turnover", "total_cost", "rebalances"]].rename(columns={
        "total_return": "累计收益", "annual_return": "年化收益", "annual_vol": "年化波动", "sharpe": "Sharpe", "max_drawdown": "最大回撤", "total_turnover": "总换手", "total_cost": "交易成本", "rebalances": "调仓次数"
    })
    st.dataframe(display.style.format({c: "{:.2%}" for c in ["累计收益", "年化收益", "年化波动", "最大回撤"]} | {"Sharpe": "{:.3f}", "总换手": "{:.3f}", "交易成本": "¥{:,.2f}"}), width="stretch", hide_index=True)
    nav = load_formal_nav()
    if not nav.empty:
        nav["组别"] = nav["group"].map(lambda g: f"{g}组 · {GROUP_MEANINGS.get(g, '')}")
        chart = px.line(nav, x="date", y="nav", color="组别", title="A-D 组合累计净值（正式 2015—2026 归档）", labels={"nav": "净值", "date": "日期", "组别": "实验组"})
        chart.update_traces(line={"width": 1.7})
        chart.update_layout(template="plotly_dark", paper_bgcolor=COLORS["panel"], plot_bgcolor=COLORS["panel"])
        st.plotly_chart(chart, width="stretch")
        pivot = nav.pivot_table(index="date", columns="group", values="nav", aggfunc="last")
        if "A" in pivot.columns:
            delta = pivot.subtract(pivot["A"], axis=0).drop(columns=["A"]).reset_index().melt(id_vars="date", var_name="group", value_name="delta")
            delta["组别"] = delta["group"].map(lambda g: f"{g}组 · {GROUP_MEANINGS.get(g, '')}")
            delta_chart = px.line(delta, x="date", y="delta", color="组别", markers=True, title="相对 A 组的净值差异", labels={"delta": "净值差异", "date": "日期", "组别": "实验组"})
            delta_chart.update_layout(template="plotly_dark", paper_bgcolor=COLORS["panel"], plot_bgcolor=COLORS["panel"], yaxis={"tickformat": ".2%"})
            st.plotly_chart(delta_chart, width="stretch")
    c1, c2 = st.columns(2)
    with c1:
        cost = frame[["group", "total_cost"]].rename(columns={"group": "组别", "total_cost": "交易成本"})
        st.plotly_chart(px.bar(cost, x="组别", y="交易成本", text_auto="¥,.0f", title="累计交易成本", color="组别", color_discrete_sequence=[COLORS["blue"], COLORS["teal"], COLORS["gold"], COLORS["red"]]).update_layout(template="plotly_dark", paper_bgcolor=COLORS["panel"], plot_bgcolor=COLORS["panel"]), width="stretch")
    with c2:
        st.info("传统等权、最小方差、风险平价的正式指标仍未并入当前分支，因此不展示未经核实的数值。")


def main() -> None:
    st.sidebar.markdown("## ADAPT-AI")
    st.sidebar.markdown("<div class='adapt-brand-sub'>Adaptive Decision Intelligence</div>", unsafe_allow_html=True)
    st.sidebar.markdown("<div class='adapt-nav-title'>Workspace navigation</div>", unsafe_allow_html=True)
    pages = ["01  ·  系统总览", "02  ·  智能决策工作台", "03  ·  风险分析中心", "04  ·  历史实验回放", "05  ·  研究成果分析"]
    selected = st.sidebar.radio("导航", pages, label_visibility="collapsed")
    with st.sidebar.expander("A-D 实验组含义", expanded=False):
        for code, meaning in GROUP_MEANINGS.items():
            st.markdown(f"**{code} 组** · {meaning}")
    page = selected.split("·", 1)[1].strip()
    {"系统总览": page_overview, "智能决策工作台": page_workbench, "风险分析中心": page_risk, "历史实验回放": page_history, "研究成果分析": page_results}[page]()


if __name__ == "__main__":
    main()
