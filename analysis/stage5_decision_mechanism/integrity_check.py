# -*- coding: utf-8 -*-
"""2号 · 独立数据完整性复核（可选步骤，不产出统计结论）

两部分：
  A. 结构/指纹/合计/字段/成本检查（复用 decision_mechanism_analysis.integrity_check，写 stats_0_完整性检查.csv）
     其中目录树哈希与冻结数据的固定期望值（PKG_EXPECT）整体比对，不依赖文件数近似判断。
  B. 主表逐字段复核：若 --dir 下已有 decisions_master.csv，则对全部 56 列逐格比对冻结包重算结果，
     覆盖 标识/日期（signal_date、trade_date、group、cycle_index）、
          模型状态（model_state、system_label、confidence）、
          反馈字段（fb_dd、fb_mdd、fb_vol20、fb_ret20、trig_dd、trig_vol、trig_corr）、
          交易成本（trade_turnover、trade_cost）及预算/权重/偏差/风险贡献/环比等全部数值列，
     输出 stats_0c_主表核对.csv（逐列）与 stats_0d_主表核对汇总.json（汇总）。

用法（冻结包必须先解压，本脚本不接受 zip）：
    python3 integrity_check.py --package <解压后的冻结包目录> --dir <产物目录>
"""
import os
import sys
import json
import argparse
import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from decision_mechanism_analysis import (load_cycles, integrity_check,  # noqa: E402
                                         ASSETS, PKG_EXPECT)

TOL = 1e-12

# ── 主表 56 列的字段分类（与实际比对逻辑一一对应，避免说明与检查范围不一致）──
ID_COLS = ['cycle_index', 'group', 'signal_date', 'trade_date']
STATE_COLS = ['model_state', 'system_label', 'confidence']
EVID_COLS = ['pmi', 'cpi_yoy', 'ppi_yoy', 'gdp_yoy', 'm2_yoy', 'lpr_1y', 'lpr_chg_12m',
             'shibor_3m', 'shibor_chg_60d', 'mom_60d', 'ma_gap_120d', 'vol_20d_ann',
             'corr_sb', 'corr_sg']
FLAG_COLS = ['pmi_expansion', 'lpr_easing', 'shibor_loosening', 'trend_up', 'high_vol']
FB_COLS = ['fb_dd', 'fb_mdd', 'fb_vol20', 'fb_ret20', 'trig_dd', 'trig_vol', 'trig_corr']
BUDGET_COLS = [f'{k}_{a}' for k in ('raw', 'eff', 'w') for a in ASSETS]
RISK_COLS = [f'{k}_{a}' for k in ('dev', 'rc') for a in ASSETS]
COST_COLS = ['trade_turnover', 'trade_cost']
TEXT_COLS = ['summary', 'file']
LAG_COLS = ['draw_L1', 'draw_stock', 'deff_L1', 'deff_stock']

FIELD_GROUP = {}
for c in ID_COLS:
    FIELD_GROUP[c] = '标识与日期'
for c in STATE_COLS:
    FIELD_GROUP[c] = '模型状态与置信度'
for c in EVID_COLS:
    FIELD_GROUP[c] = '宏观与市场证据'
for c in FLAG_COLS:
    FIELD_GROUP[c] = '证据代理标志'
for c in FB_COLS:
    FIELD_GROUP[c] = '反馈字段'
for c in BUDGET_COLS:
    FIELD_GROUP[c] = '风险预算与权重'
for c in RISK_COLS:
    FIELD_GROUP[c] = '预算偏差与风险贡献'
for c in COST_COLS:
    FIELD_GROUP[c] = '交易成本'
for c in TEXT_COLS:
    FIELD_GROUP[c] = '文本字段'
for c in LAG_COLS:
    FIELD_GROUP[c] = '环比调整幅度（派生）'

NUM_COLS = [c for c in FIELD_GROUP if c not in FLAG_COLS + ['group', 'signal_date', 'trade_date',
                                                             'model_state', 'system_label',
                                                             'summary', 'file']]
BOOL_COLS = FLAG_COLS
# 枚举/文本列按字符串逐条全等比对（含日期、组别、模型状态、系统标签），避免被数值化后误判为一致
STR_COLS = ['group', 'signal_date', 'trade_date', 'model_state', 'system_label', 'summary', 'file']


def _bool_norm(s):
    return (s.astype(str).str.strip().str.lower()
            .replace({'true': 'true', 'false': 'false', '1': 'true', '1.0': 'true',
                      '0': 'false', '0.0': 'false'}))


def _first_bad(m, mask):
    idx = m.index[mask]
    if len(idx) == 0:
        return '—'
    i = idx[0]
    return f"{m.loc[i, 'signal_date']}/{m.loc[i, 'group']}"


def compare_master(df, dirpath):
    """逐列比对已生成的主表与冻结包重算结果，返回（逐列明细表, 汇总字典）。"""
    p = os.path.join(dirpath, 'decisions_master.csv')
    if not os.path.exists(p):
        return None, None

    m = pd.read_csv(p)
    d = df.copy()
    details, problems = [], []

    missing = [c for c in d.columns if c not in m.columns]
    extra = [c for c in m.columns if c not in d.columns and c != 'Unnamed: 0']
    if missing:
        problems.append(f'主表缺列：{",".join(missing)}')
    if extra:
        problems.append(f'主表多列：{",".join(extra)}')

    cols = [c for c in d.columns if c in m.columns]
    keys = ['signal_date', 'group']
    if not all(k in m.columns for k in keys):
        problems.append('主表缺少 signal_date/group，无法对齐')
        m = m.reset_index(drop=True)
        d = d.reset_index(drop=True)
    else:
        m = m.sort_values(keys).reset_index(drop=True)
        d = d.sort_values(keys).reset_index(drop=True)

    if len(m) != len(d):
        problems.append(f'行数不一致：主表 {len(m)} vs 重算 {len(d)}')

    n = min(len(m), len(d))
    m, d = m.iloc[:n].reset_index(drop=True), d.iloc[:n].reset_index(drop=True)

    key_bad = 0
    if all(k in m.columns for k in keys):
        key_bad = int(((m['signal_date'].astype(str) != d['signal_date'].astype(str)) |
                       (m['group'].astype(str) != d['group'].astype(str))).sum())

    total_cells = 0
    for c in cols:
        grp = FIELD_GROUP.get(c, '其他')
        if c in BOOL_COLS:
            a, b = _bool_norm(m[c]), _bool_norm(d[c])
            bad = int((a != b).sum())
            note = f'布尔一致性：不一致 {bad} 条'
            worst = ''
        elif c in STR_COLS:
            a, b = m[c].astype(str).fillna('nan'), d[c].astype(str).fillna('nan')
            bad = int((a != b).sum())
            note = f'字符串逐条全等：不一致 {bad} 条'
            worst = ''
        else:
            a = pd.to_numeric(m[c], errors='coerce').astype(float)
            b = pd.to_numeric(d[c], errors='coerce').astype(float)
            nan_bad = int((a.isna() != b.isna()).sum())
            diff = (a - b).abs()
            worst = float(np.nanmax(diff.values)) if diff.notna().any() else 0.0
            bad = int((diff > TOL).sum()) + nan_bad
            note = f'数值差 ≤{TOL:g}；空值位置不一致 {nan_bad} 条'

        total_cells += n
        mask = pd.Series(False, index=m.index)
        if bad and c not in BOOL_COLS and c not in STR_COLS:
            a = pd.to_numeric(m[c], errors='coerce').astype(float)
            b = pd.to_numeric(d[c], errors='coerce').astype(float)
            mask = ((a - b).abs() > TOL) | (a.isna() != b.isna())
        elif bad:
            aa = _bool_norm(m[c]) if c in BOOL_COLS else m[c].astype(str)
            bb = _bool_norm(d[c]) if c in BOOL_COLS else d[c].astype(str)
            mask = aa != bb

        details.append({
            '列名': c, '字段类别': grp, '核对口径': note,
            '比对条数': n, '不一致条数': bad,
            '最大绝对差': (f'{worst:.2e}' if isinstance(worst, float) else '—'),
            '首个不一致(日期/组)': _first_bad(m, mask) if bad else '—',
            '结论': 'PASS' if bad == 0 else 'FAIL',
        })

    det = pd.DataFrame(details)
    det.to_csv(os.path.join(dirpath, 'stats_0c_主表核对.csv'), index=False, encoding='utf-8-sig')

    bad_cols = det.loc[det['结论'] == 'FAIL', '列名'].tolist()
    summary = {
        '核对对象': 'decisions_master.csv（与冻结包重算结果逐格比对）',
        '行数': n,
        '列数': len(cols),
        '总单元格数': int(total_cells),
        '不一致单元格数': int(det['不一致条数'].sum()),
        '不一致列数': len(bad_cols),
        '不一致列': bad_cols,
        '对齐键': 'signal_date + group（排序后逐行对齐）',
        '键不一致条数': key_bad,
        '字段覆盖': {
            '标识与日期': ID_COLS,
            '模型状态与置信度': STATE_COLS,
            '宏观与市场证据': EVID_COLS,
            '证据代理标志': FLAG_COLS,
            '反馈字段': FB_COLS,
            '风险预算与权重': BUDGET_COLS,
            '预算偏差与风险贡献': RISK_COLS,
            '交易成本': COST_COLS,
            '文本字段': TEXT_COLS,
            '环比调整幅度（派生）': LAG_COLS,
        },
        '结构问题': problems,
        '结论': 'PASS' if (not bad_cols and key_bad == 0 and not problems) else 'FAIL',
    }
    json.dump(summary, open(os.path.join(dirpath, 'stats_0d_主表核对汇总.json'), 'w'),
              ensure_ascii=False, indent=1)
    return det, summary


def main(pkg, dirpath):
    if os.path.isfile(pkg):
        raise SystemExit(f'输入必须是已解压的冻结包目录，收到文件：{pkg}\n请先解压后再运行（本流程不读 zip）。')
    os.makedirs(dirpath, exist_ok=True)
    df = load_cycles(pkg)
    t0 = integrity_check(pkg, df, dirpath)
    n_fail = int((t0['结论'] == 'FAIL').sum())

    det, summ = compare_master(df, dirpath)
    if summ:
        print('\n主表逐字段核对：')
        print(f"  行×列 = {summ['行数']}×{summ['列数']}，总单元格 {summ['总单元格数']}，"
              f"不一致 {summ['不一致单元格数']}，键不一致 {summ['键不一致条数']}")
        if summ['不一致列']:
            print('  不一致列：', ', '.join(summ['不一致列']))
        if summ['结构问题']:
            print('  结构问题：', '；'.join(summ['结构问题']))
        print('  结论：', summ['结论'])
        if summ['结论'] == 'FAIL':
            n_fail += 1
    else:
        print('\n未发现 decisions_master.csv，跳过主表逐字段核对（仅做结构检查）。')

    print(f'\n完整性检查：{len(t0) - int((t0["结论"] == "FAIL").sum())}/{len(t0)} PASS')
    print(f'目录树哈希：{PKG_EXPECT["tree_sha256"][:16]}…（固定期望值，整体比对）')
    if n_fail:
        raise SystemExit(f'完整性检查未通过：{n_fail} 项')
    print('结论：全部通过')


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description='冻结包数据完整性独立复核（仅接受解压后的目录）')
    ap.add_argument('--package', required=True, help='已解压的 stage5_live_2015-2026 目录')
    ap.add_argument('--dir', default='.', help='结果输出目录（也是 decisions_master.csv 的查找目录）')
    a = ap.parse_args()
    main(a.package, a.dir)
