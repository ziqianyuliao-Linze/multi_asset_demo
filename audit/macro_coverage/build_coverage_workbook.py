# -*- coding: utf-8 -*-
"""由 coverage_audit.json 生成《指标覆盖与缺失统计.xlsx》（新建工作簿，最小必要样式）。"""
import json
import os
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

HERE = Path(__file__).resolve().parent
# 默认假定本目录位于 <repo>/audit/macro_coverage；可用 MACRO_REPO 覆盖
REPO = Path(os.environ["MACRO_REPO"]).resolve() if os.environ.get("MACRO_REPO") else HERE.parents[1]
R = json.loads((HERE / "coverage_audit.json").read_text(encoding="utf-8"))

TITLE_FILL = PatternFill("solid", fgColor="3370FF")
HEADER_FONT = Font(name="微软雅黑", bold=True, color="FFFFFF", size=11)
BODY_FONT = Font(name="微软雅黑", size=11)
LINE = Side(style="thin", color="B8C7D9")
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
LEFT = Alignment(horizontal="left", vertical="center", wrap_text=True)
RIGHT = Alignment(horizontal="right", vertical="center")

wb = Workbook()
wb.remove(wb.active)


def make_sheet(name, headers, rows, widths, num_cols=(), center_cols=(), freeze=False):
    ws = wb.create_sheet(name)
    for j, h in enumerate(headers, 1):
        c = ws.cell(1, j, h)
        c.fill = TITLE_FILL
        c.font = HEADER_FONT
        c.alignment = CENTER
        c.border = c.border.copy(bottom=LINE)
    for i, row in enumerate(rows, 2):
        for j, v in enumerate(row, 1):
            c = ws.cell(i, j, v)
            c.font = BODY_FONT
            if j in num_cols:
                c.alignment = RIGHT
            elif j in center_cols:
                c.alignment = CENTER
            else:
                c.alignment = LEFT
    for j, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(j)].width = w
    if freeze:
        ws.freeze_panes = "A2"
    return ws


# ---------- Sheet1 指标覆盖统计 ----------
rows1 = []
for r in R["indicators"]:
    if not r.get("enabled"):
        rows1.append([r["indicator"], "7天逆回购操作利率（预留）", "core(预留)", r["freq"],
                      "未启用", None, None, None, None, None, None, 0,
                      "无稳定公开历史接口，仅预留键位，不用估计值填充"])
        continue
    note = ""
    if r["indicator"] in ("industrial_yoy", "retail_yoy"):
        note = "每年1–2月统计局合并发布，源表无单月值；缺失期按陈旧剔除（optional，不影响status）"
    elif r["indicator"] == "sf_flow_12m_yoy":
        note = "需24个月社融流量，2016-12起才有派生值；源仅到2026-04，2026-06-22起按陈旧剔除"
    elif r["indicator"] == "fdr007":
        note = "源2025-11-27起发布，之前not_started（optional）"
    elif r["indicator"] == "lpr_1y":
        note = "2013-10-25改革后才有报价；每月20日报价，stale阈值40天"
    elif r["indicator"] == "lpr_1y_chg_12m":
        note = "需365天LPR历史，2014-10-27起可得"
    elif r["indicator"] == "shibor_3m_chg_60d":
        note = "需60个交易日SHIBOR历史，2013-10-31起可得；报价断档>10天不计算"
    elif r["indicator"] == "m2_gdp_ratio":
        note = "M2存量/滚动4季GDP，2012年起观测保留作暖启动"
    elif r["indicator"] == "shibor_3m":
        note = "raw自2006-10，底稿保留2012年起作暖启动"
    rows1.append([r["indicator"], r["label"], r["tier"], r["freq"], r["enabled_from"],
                  r["n_vintages"], r["first_period"], r["last_period"],
                  r["first_available"], r["last_available"],
                  r.get("expected_periods"), r.get("missing_count", 0), note])
ws1 = make_sheet("指标覆盖统计",
                 ["指标", "中文名", "层级", "频率", "启用起点", "观测数", "首期", "末期",
                  "首个可得日", "末个可得日", "应有期数", "缺失期数", "说明"],
                 rows1,
                 [20, 26, 10, 7, 12, 9, 12, 12, 12, 12, 10, 10, 52],
                 num_cols=(6, 11, 12), center_cols=(3, 4, 5, 7, 8, 9, 10), freeze=True)
# 缺失期数：工业/社零用 COUNTIFS 联动明细页
for i, r in enumerate(R["indicators"], 2):
    if r.get("enabled") and r["indicator"] in ("industrial_yoy", "retail_yoy"):
        ws1.cell(i, 12).value = (
            f"=COUNTIFS('缺失与缺口明细'!$A:$A,$A{i},'缺失与缺口明细'!$B:$B,\"源表单月缺失\")")

# ---------- Sheet2 缺失与缺口明细 ----------
rows2 = []
for r in R["indicators"]:
    if r.get("enabled") and r["indicator"] in ("industrial_yoy", "retail_yoy"):
        for p in r["missing_periods"]:
            rows2.append([r["indicator"], "源表单月缺失", p, p, 1,
                          "1–2月合并发布，源表无该单月值；不插值，按陈旧剔除"])
seg = [
    ["lpr_1y", "未启动", "2013-07-30", "2013-10-24", 56,
     "LPR改革前无报价；该56个交易日strategic=partial，均在建议起点之前"],
    ["shibor_3m_chg_60d", "窗口不足", "2013-07-30", "2013-10-30", 60,
     "60个交易日差分窗口未满；均在建议起点之前"],
    ["lpr_1y_chg_12m", "窗口不足", "2013-10-25", "2014-10-24", None,
     "365天差分窗口未满，2014-10-27起可得；在建议起点之前"],
    ["sf_flow_12m_yoy", "未启动", "2013-07-30", "2016-12-30", None,
     "需24个月社融流量；首个派生期2016-12，首个可得日2017-01-16"],
    ["sf_flow_12m_yoy", "窗口不足", "2017-01-03", "2017-01-13", 9,
     "派生值已存在但尚未到可得日（2017-01-16发布兜底）"],
    ["sf_flow_12m_yoy", "陈旧剔除", "2026-06-22", "2026-11-20", 104,
     "源仅到2026-04，观测龄超50天阈值；optional，不影响status"],
    ["fdr007", "未启动", "2013-07-30", "2025-11-26", None,
     "源2025-11-27起发布；optional，不影响status"],
    ["industrial_yoy", "陈旧剔除(汇总)", "2015-08-31", "2026-11-20", 437,
     "建议区间内每年1–4月合并缺失导致的陈旧剔除天数合计"],
    ["retail_yoy", "陈旧剔除(汇总)", "2015-08-31", "2026-11-20", 437,
     "建议区间内每年1–4月合并缺失导致的陈旧剔除天数合计"],
]
rows2 += seg
make_sheet("缺失与缺口明细",
           ["指标", "类型", "起期/起始日", "止期/结束日", "期数/天数", "原因与处理"],
           rows2, [20, 16, 14, 14, 12, 60],
           num_cols=(5,), center_cols=(2, 3, 4), freeze=True)

# ---------- Sheet3 发布规则分布 ----------
daily = pd.read_excel(REPO / "data/macro_daily.xlsx", sheet_name="日频指标")
daily_rule = daily.groupby(["indicator", "rule"]).size().unstack(fill_value=0)
rows3 = []
for r in R["release_rules"]:
    rows3.append([r["indicator"], "月度/季度", r["n_periods"], r["verified_actual"],
                  r["standing_schedule"], r["fallback_rule"], r["verified_range"],
                  "历史期按官方窗口上界保守近似（未逐期核实真实公告日）" if r["fallback_rule"] else ""])
for ind, grp in daily_rule.iterrows():
    rows3.append([ind, "日频", int(grp.sum()), 0, int(grp.get("standing_schedule", 0)),
                  int(grp.get("fallback_rule", 0)), "",
                  "当日固定时刻发布，15:00前当日可得；派生值观测日当天可得"])
make_sheet("发布规则分布",
           ["指标", "频率", "期数", "verified_actual", "standing_schedule", "fallback_rule",
            "已核实期间", "说明"],
           rows3, [20, 11, 9, 16, 18, 14, 20, 46],
           num_cols=(3, 4, 5, 6), center_cols=(2, 7))

# ---------- Sheet4 逐日状态与防未来 ----------
ss = R["state_stats"]
la = R["lookahead_audit"]
rows4 = [
    ["矩阵行数", 3236, "2013-07-30 ~ 2026-11-20，SHA-256前12位 " + R["matrix"]["sha256_12"]],
    ["状态表与矩阵逐日对齐", "通过", "as_of_date 逐行相等"],
    ["strategic_status=ok", ss["status_counts"]["ok"], "全区间"],
    ["strategic_status=partial", ss["status_counts"]["partial"],
     "全部在 2013-07-30 ~ 2013-10-24（LPR未启动），建议区间内为0"],
    ["strategic_status=missing", 0, "全区间无核心指标全缺日"],
    ["防未来逐日断言", f"{la['days']}天 / {la['evidence_items']}条证据 / {len(la['violations'])}违例",
     "available_date≤as_of 且 observation_date≤available_date"],
    ["release_date≤as_of", "全部通过", "状态表逐行核验"],
    ["接口status与状态表一致", f"{len(la['status_mismatch'])}处不一致", "逐日比对"],
    ["建议区间内天数", 2725, "2015-08-31 ~ 2026-11-20，status全部ok"],
    ["区间内证据数分布", "10条×40天 / 11条×361天 / 12条×331天 / 13条×1895天 / 14条×98天",
     "最低10条仅在2016-02-22~2016-04-18（工业/社零合并缺失且社融未启动）"],
    ["证据数首次达到13条", "2017-01-16", "社融派生值进入"],
    ["证据数首次达到14条", "2025-11-27", "FDR007进入"],
    ["全区间stale天数", "工业493 / 社零515 / 社融104", "均为optional，剔除不影响status"],
    ["全区间insufficient_window", "SHIBOR差分60天 / 社融9天", "均在建议起点之前"],
]
make_sheet("逐日状态与防未来", ["项目", "数值/结果", "说明"], rows4,
           [26, 46, 60], center_cols=())

# ---------- Sheet5 建议回测区间 ----------
bw = R["backtest_window"]
rows5 = [
    ["信号网格", "各完整月份最后一个共同交易日", "与PR14基准、第二阶段冻结口径一致"],
    ["最早可行信号日", bw["first_feasible_signal"],
     "集成守卫signal_index≥500；dates[500]=2015-08-14，其后首个月末为2015-08-31（index=511）"],
    ["首次成交日", bw["first_trade"], "信号日次一共同交易日收盘成交"],
    ["最后可行信号日", bw["last_feasible_signal"], "矩阵止于2026-11-20，11月月末不在矩阵内"],
    ["最后成交日", bw["last_trade"], "2026-10-30的次一交易日"],
    ["净值评估终点", bw["evaluation_end"], "矩阵最后一行"],
    ["月度信号次数", bw["n_monthly_signals"], "2015-08-31 ~ 2026-10-30，共135个月末"],
    ["约束1：前置观测", "≥500个交易日", "stage3/integration.py与multiperiod.py硬守卫"],
    ["约束2：协方差窗口", "250个交易日", "risk_metrics.covariance_at要求恰好250条"],
    ["约束3：D组归因基准", "信号日-250个交易日",
     "首个信号日基准=2014-08-22，该日自身已有261条观测≥250，满足"],
    ["约束4：宏观核心指标", "2013-10-25起status=ok", "LPR启动后核心齐全；宏观不是起点的绑定约束"],
    ["起点处证据构成", "12条（缺社融、FDR007）", "两者均optional且not_started，status=ok"],
    ["与基准对比窗口", "2015-09-01 ~ 2026-11-20（由3号确认口径）",
     "PR14基准起点2014-12-01（首信号2014-11-28，index=325<500）早于A–D可行起点，默认区间不同不可直接比；统一口径由3号定：A净值重归一化(normalized_nav(start=2015-09-01)，不改结果、含预热影响) vs B统一起点重新回测(重跑基准、口径最干净)"],
    ["缺口处理", "不插值、不回填、不虚构",
     "optional缺失自动剔除并记stale/insufficient_window；核心缺失才partial；论文披露证据数动态与fallback_rule口径"],
    ["局限1：冻结快照", "不能证明无历史修订",
     "可证底稿=快照、快照只增不改、同期单值；不可证快照数值=当时市场可见初值，若官方曾修订历史期则存在以修订值代表初值的偏差"],
    ["局限2：发布日兜底", "保守估计，非逐期核实",
     "verified_actual仅2025-12~2026-10；2012–2025取官方窗口上界，未逐期比对公告日，不绝对保证无前视；表述应为“按官方窗口上界保守近似”"],
]
make_sheet("建议回测区间", ["项目", "取值", "依据"], rows5, [22, 34, 72])

out = HERE / "指标覆盖与缺失统计.xlsx"
wb.save(out)
print("saved", out)