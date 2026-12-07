# -*- coding: utf-8 -*-
"""2号 · 独立数据完整性复核（可选步骤）

用途：不生成任何统计结论，只对冻结包做结构/指纹/合计/字段/成本五类检查，
并把结果写到 --dir 指定目录（stats_0_完整性检查.csv / stats_0b_包指纹.json）。
若该目录已存在 decisions_master.csv，会额外校验其与冻结包逐条一致。

用法：
    python3 integrity_check.py --package <冻结包目录或zip> --dir <产物目录>
"""
import os
import sys
import argparse
import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from decision_mechanism_analysis import load_cycles, integrity_check  # noqa: E402


def compare_master(df, dirpath):
    """若产物目录已有 decisions_master.csv，逐格复核其与冻结包是否一致。"""
    p = os.path.join(dirpath, 'decisions_master.csv')
    if not os.path.exists(p):
        return None
    m = pd.read_csv(p)
    d = df.sort_values(['signal_date', 'group']).reset_index(drop=True)
    m = m.sort_values(['signal_date', 'group']).reset_index(drop=True)
    if len(m) != len(d):
        return {'结论': 'FAIL', '说明': f'行数不一致：{len(m)} vs {len(d)}'}
    worst, worst_col = 0.0, ''
    for a in ['510300', '511010', '518880']:
        for kind in ['raw', 'eff', 'w']:
            c = f'{kind}_{a}'
            diff = float(np.nanmax(np.abs(m[c].values - d[c].values)))
            if diff > worst:
                worst, worst_col = diff, c
    ok = worst < 1e-12
    return {'结论': 'PASS' if ok else 'FAIL', '最大差异': f'{worst:.2e}', '差异列': worst_col or '—'}


def main(pkg, dirpath):
    os.makedirs(dirpath, exist_ok=True)
    df = load_cycles(pkg)
    t0 = integrity_check(pkg, df, dirpath)
    n_fail = int((t0['结论'] == 'FAIL').sum())

    cmp = compare_master(df, dirpath)
    if cmp:
        print('\n与已有 decisions_master.csv 比对：', cmp)
        if cmp['结论'] == 'FAIL':
            n_fail += 1

    print(f'\n完整性检查：{len(t0) - n_fail}/{len(t0)} PASS')
    if n_fail:
        raise SystemExit(f'完整性检查未通过：{n_fail} 项')
    print('结论：全部通过')


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description='冻结包数据完整性独立复核')
    ap.add_argument('--package', required=True, help='stage5_live_2015-2026 目录或 zip')
    ap.add_argument('--dir', default='.', help='结果输出目录（也是 decisions_master.csv 的查找目录）')
    a = ap.parse_args()
    main(a.package, a.dir)
