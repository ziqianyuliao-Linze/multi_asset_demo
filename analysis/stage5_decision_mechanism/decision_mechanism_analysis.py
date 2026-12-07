# -*- coding: utf-8 -*-
"""
2号 · 大模型决策机制分析（第五阶段，540 条真实决策，零 API 调用）
数据源：stage5_live_2015-2026 冻结结果包（cycles/*.json + market_state_labels.csv + daily_portfolio.csv）
口径声明：
  - 战略/战术“状态”：包内 state_context 仅有 status='ok' 与证据数值，无显式分类标签。
    本分析用证据数值构造可复核的代理指标（阈值见 PROXY 注释），全部标注为“分析口径”，非模型/系统原生输出。
  - 系统市场状态：market_state_labels.csv（objective-rules-v1，neutral/risk_off/risk_on）。
  - 模型市场状态：decision.market_state（normal/risk_elevated/risk_transition）。
  - raw 预算 = decision.risk_budget（模型原始输出）；eff 预算 = smoothed_risk_budget
    = 0.5×上期生效预算 + 0.5×本期模型输出（risk_integration.py decision_to_weights，已核对源码）。
输出：decisions_master.csv、stats_*.csv、fig_*.png、cases_auto.json
"""
import json, glob, csv, os, argparse, collections
import pandas as pd
import numpy as np

ASSETS = ['510300', '511010', '518880']
NAMES = {'510300': '沪深300ETF', '511010': '国债ETF', '518880': '黄金ETF'}
GROUPS = ['A', 'B', 'C', 'D']

# 冻结包（stage5_live_2015-2026，解压后的目录形态）固定指纹。
# 用途：完整性检查不再只看文件数，而是把目录树哈希与这组固定值整体比对；
# 任何文件增删或内容改动都会使 tree_sha256 变化，从而 FAIL。
PKG_EXPECT = {
    'n_files': 571,
    'bytes': 35080379,
    'tree_sha256': '664950cdaebcf91e6b5c8e9ea7ed025d95e6d236447e04aeaed3ca74b6452265',
}

def load_cycles(pkg):
    # 只接受解压后的目录：本脚本不做 zip 解包，避免在压缩包内直接读文件带来的路径歧义。
    if os.path.isfile(pkg):
        raise SystemExit(
            f'输入必须是已解压的冻结包目录，当前收到的是文件：{pkg}\n'
            '本流程不支持直接读取 zip，请先解压后指向目录：\n'
            '  Linux/macOS: unzip stage5_live_2015-2026.zip -d stage5_live_2015-2026\n'
            '  Windows    : Expand-Archive stage5_live_2015-2026.zip -DestinationPath .\n'
            '  然后：python3 decision_mechanism_analysis.py --package <解压后的目录> --outdir <输出目录>'
        )
    if not os.path.isdir(pkg):
        raise SystemExit(f'冻结包目录不存在：{pkg}')
    rows = []
    labels = {r['signal_date']: r['market_state_label'] for r in
              csv.DictReader(open(os.path.join(pkg, 'market_state_labels.csv'), encoding='utf-8-sig'))}
    for f in sorted(glob.glob(os.path.join(pkg, 'cycles', '*.json'))):
        c = json.load(open(f, encoding='utf-8'))
        dec = c['decision']; sc = c['state_context']; fb = c['feedback'] or {}
        s = {e['name']: e.get('value') for e in sc['strategic']['evidence']}
        t = {e['name']: e.get('value') for e in sc['tactical']['evidence']}
        row = {
            'cycle_index': c['cycle_index'], 'group': c['group'],
            'signal_date': c['signal_date'], 'trade_date': c['trade_date'],
            'model_state': dec['market_state'], 'system_label': labels[c['signal_date']],
            'confidence': dec['confidence'],
            # 战略证据（原值）
            'pmi': s.get('pmi'), 'cpi_yoy': s.get('cpi_yoy'), 'ppi_yoy': s.get('ppi_yoy'),
            'gdp_yoy': s.get('gdp_yoy'), 'm2_yoy': s.get('m2_yoy'),
            'lpr_1y': s.get('lpr_1y'), 'lpr_chg_12m': s.get('lpr_1y_chg_12m'),
            'shibor_3m': s.get('shibor_3m'), 'shibor_chg_60d': s.get('shibor_3m_chg_60d'),
            # PROXY 战略代理（分析口径）：景气=PMI≥50；货币宽松=LPR12月变动<0；资金面转松=SHIBOR60日变动<0
            'pmi_expansion': (s.get('pmi') is not None) and s['pmi'] >= 50,
            'lpr_easing': (s.get('lpr_1y_chg_12m') is not None) and s['lpr_1y_chg_12m'] < 0,
            'shibor_loosening': (s.get('shibor_3m_chg_60d') is not None) and s['shibor_3m_chg_60d'] < 0,
            # 战术证据（原值）
            'mom_60d': t.get('mom_60d'), 'ma_gap_120d': t.get('ma_gap_120d'),
            'vol_20d_ann': t.get('vol_20d_ann'),
            'corr_sb': t.get('corr_60d_stock_bond'), 'corr_sg': t.get('corr_60d_stock_gold'),
            # PROXY 战术代理：趋势向上=60日动量>0 且 价格高于120日均线；高波动=年化波动≥25%（与系统规则同阈值）
            'trend_up': (t.get('mom_60d', 0) > 0) and (t.get('ma_gap_120d', 0) > 0),
            'high_vol': t.get('vol_20d_ann', 0) >= 0.25,
            # 反馈（B/C/D）
            'fb_dd': fb.get('current_drawdown'), 'fb_mdd': fb.get('max_drawdown'),
            'fb_vol20': (fb.get('portfolio_volatility') or {}).get('d20') if fb.get('portfolio_volatility') else None,
            'fb_ret20': (fb.get('portfolio_return') or {}).get('d20') if fb.get('portfolio_return') else None,
            'trig_dd': (fb.get('trigger_flags') or {}).get('drawdown'),
            'trig_vol': (fb.get('trigger_flags') or {}).get('volatility'),
            'trig_corr': (fb.get('trigger_flags') or {}).get('correlation'),
        }
        bd = fb.get('budget_deviation') or {}
        rc = fb.get('risk_contribution') or {}
        for a in ASSETS:
            row[f'raw_{a}'] = dec['risk_budget'][a]
            row[f'eff_{a}'] = c['smoothed_risk_budget'][a]
            row[f'w_{a}'] = c['target_weights'][a]
            row[f'dev_{a}'] = bd.get(a)
            row[f'rc_{a}'] = rc.get(a)
        row['trade_turnover'] = c['trade'].get('turnover')
        row['trade_cost'] = c['trade'].get('cost_amount')
        row['summary'] = dec['decision_summary']
        row['file'] = os.path.basename(f)
        rows.append(row)
    df = pd.DataFrame(rows).sort_values(['signal_date', 'group']).reset_index(drop=True)
    # 组内环比调整幅度（raw 与 eff），L1=三资产绝对变动之和
    for g in GROUPS:
        m = df.group == g
        sub = df.loc[m].sort_values('signal_date')
        for kind in ('raw', 'eff'):
            cols = [f'{kind}_{a}' for a in ASSETS]
            d = sub[cols].diff()
            df.loc[sub.index, f'd{kind}_L1'] = d.abs().sum(axis=1, skipna=False)
            df.loc[sub.index, f'd{kind}_stock'] = d[f'{kind}_510300']
    return df

def pkg_fingerprint(pkg):
    """冻结包目录指纹：按相对路径排序，对"相对路径\tSHA256\t字节"清单求 SHA-256。
    仅支持目录形态（zip 需先解压），因此不与文件形态混用口径。"""
    import hashlib
    if os.path.isfile(pkg):
        raise SystemExit(f'pkg_fingerprint 只接受目录，请先解压：{pkg}')
    files = sorted(f for f in glob.glob(os.path.join(pkg, '**', '*'), recursive=True) if os.path.isfile(f))
    lines, tot = [], 0
    for f in files:
        rel = os.path.relpath(f, pkg).replace(os.sep, '/')
        h = hashlib.sha256(open(f, 'rb').read()).hexdigest()
        n = os.path.getsize(f)
        lines.append(f'{rel}\t{h}\t{n}')
        tot += n
    tree = hashlib.sha256('\n'.join(lines).encode('utf-8')).hexdigest()
    return {'type': 'dir', 'tree_sha256': tree, 'bytes': tot, 'n_files': len(files)}


def integrity_check(pkg, df, outdir):
    """数据完整性检查：组唯一性、包指纹（对固定期望值整体比对）、预算/权重合计、字段覆盖、成本核验。"""
    rows = []
    def add(item, spec, got, expect, ok):
        rows.append({'检查项': item, '口径': spec, '实测': got, '期望': expect, '结论': 'PASS' if ok else 'FAIL'})

    add('决策记录数', 'cycles/*.json 条数', len(df), 540, len(df) == 540)
    nd = df.signal_date.nunique()
    add('共同信号日数', '唯一 signal_date', nd, 135, nd == 135)

    dup = int(df.duplicated(['signal_date', 'group']).sum())
    add('日期×组唯一性', '同一 signal_date 同一 group 重复条数', dup, 0, dup == 0)
    sets = df.groupby('signal_date').group.apply(lambda x: set(x))
    ok4 = all(s == {'A', 'B', 'C', 'D'} for s in sets)
    add('每组每日齐备', '每个信号日恰好含 A/B/C/D 各一条', f'{int(sum(s == {"A","B","C","D"} for s in sets))}/{nd}', f'{nd}/{nd}', ok4)

    ok_ci, detail_ci = True, []
    for g in GROUPS:
        ci = df.loc[df.group == g, 'cycle_index'].sort_values().tolist()
        if ci != list(range(1, 136)):
            ok_ci = False
            detail_ci.append(f'{g}: n={len(ci)}, 重复={len(ci) - len(set(ci))}')
    add('组内 cycle_index 连续且唯一', '每组 1..135 各恰好一次（cycle_index 为组内期号，跨组重复属正常）',
        '通过' if ok_ci else '；'.join(detail_ci), '每组 1..135', ok_ci)

    for kind, lab in [('raw', '模型原始风险预算'), ('eff', '平滑后生效预算'), ('w', '决策目标资金权重')]:
        dev = float((df[[f'{kind}_{a}' for a in ASSETS]].sum(axis=1) - 1).abs().max())
        add(f'{lab}合计=1', f'max|Σ{kind}−1|（三资产）', f'{dev:.2e}', '≤1e-9', dev <= 1e-9)

    fp = pkg_fingerprint(pkg)
    add('数据包文件数', '解压目录内文件总数', fp['n_files'], PKG_EXPECT['n_files'],
        fp['n_files'] == PKG_EXPECT['n_files'])
    add('数据包总字节', '解压目录内全部文件字节数之和', fp['bytes'], PKG_EXPECT['bytes'],
        fp['bytes'] == PKG_EXPECT['bytes'])
    # 关键项：目录树哈希与冻结数据的固定期望值逐字符全等，而不是用文件数近似判断
    add('数据包目录树哈希', '按"相对路径\\tSHA256\\t字节"排序清单求 SHA-256，与冻结数据固定期望值全等比对',
        fp['tree_sha256'], PKG_EXPECT['tree_sha256'], fp['tree_sha256'] == PKG_EXPECT['tree_sha256'])

    n_vol = int(df.fb_vol20.notna().sum())
    add('fb_vol20 覆盖（字段修复后）', 'feedback.portfolio_volatility.d20 非空条数（仅 C/D 有波动率反馈）', n_vol, 270, n_vol == 270)
    n_ret = int(df.fb_ret20.notna().sum())
    add('fb_ret20 覆盖', 'feedback.portfolio_return.d20 非空条数（B/C/D）', n_ret, 405, n_ret == 405)
    n_cost = int(df.trade_cost.notna().sum())
    add('trade_cost 覆盖（字段修复后）', 'trade.cost_amount 非空条数', n_cost, 540, n_cost == 540)

    for g in GROUPS:
        s = float(df[df.group == g].trade_cost.sum())
        mj = json.load(open(os.path.join(pkg, f'metrics_{g}.json'), encoding='utf-8'))
        ref = float(mj.get('total_cost', mj.get('cost_total')))
        add(f'交易成本合计 {g} 组', 'Σtrade.cost_amount vs metrics total_cost', f'{s:.6f} vs {ref:.6f}',
            '|差|≤1e-6', abs(s - ref) <= 1e-6)

    t0 = pd.DataFrame(rows)
    t0.to_csv(os.path.join(outdir, 'stats_0_完整性检查.csv'), index=False, encoding='utf-8-sig')
    json.dump(fp, open(os.path.join(outdir, 'stats_0b_包指纹.json'), 'w'), ensure_ascii=False, indent=1)
    print('\n表0 数据完整性：'); print(t0.to_string(index=False))
    print('包指纹：', json.dumps(fp, ensure_ascii=False))
    return t0


def spearman(x, y):
    m = x.notna() & y.notna()
    if m.sum() < 10: return np.nan, int(m.sum())
    return float(x[m].rank().corr(y[m].rank())), int(m.sum())

def main(pkg, outdir):
    os.makedirs(outdir, exist_ok=True)
    df = load_cycles(pkg)
    df.to_csv(os.path.join(outdir, 'decisions_master.csv'), index=False, encoding='utf-8-sig')
    assert len(df) == 540 and df.groupby('signal_date').size().eq(4).all()
    integrity_check(pkg, df, outdir)

    # ── 表1 模型状态 × 风险预算（raw，四组分别+合并） ──
    t1 = df.groupby(['group', 'model_state']).agg(
        n=('raw_510300', 'size'), conf=('confidence', 'mean'),
        **{f'raw_{a}': (f'raw_{a}', 'mean') for a in ASSETS},
        **{f'eff_{a}': (f'eff_{a}', 'mean') for a in ASSETS}).round(4).reset_index()
    t1.to_csv(os.path.join(outdir, 'stats_1_模型状态与风险预算.csv'), index=False, encoding='utf-8-sig')

    # ── 表2 系统标签 vs 模型状态 交叉（每组） ──
    t2 = df.groupby(['group', 'system_label', 'model_state']).size().unstack(fill_value=0).reset_index()
    t2.to_csv(os.path.join(outdir, 'stats_2_系统标签与模型状态交叉.csv'), index=False, encoding='utf-8-sig')
    agree = {'risk_on': 'normal', 'risk_off': 'risk_elevated', 'neutral': 'risk_transition'}
    df['broad_agree'] = df.apply(lambda r: r['model_state'] == agree[r['system_label']], axis=1)
    t2b = df.groupby('group')['broad_agree'].mean().round(4).reset_index(name='粗一致率')
    t2b.to_csv(os.path.join(outdir, 'stats_2b_粗一致率.csv'), index=False, encoding='utf-8-sig')

    # ── 表3 战略/战术代理 × 风险预算 ──
    rows = []
    for g in GROUPS + ['ALL']:
        sub = df if g == 'ALL' else df[df.group == g]
        for proxy, desc in [('pmi_expansion', 'PMI≥50(扩张)'), ('lpr_easing', 'LPR12月下行(宽松)'),
                            ('shibor_loosening', 'SHIBOR60日下行'), ('trend_up', '动量>0且价>120日均线'),
                            ('high_vol', '年化波动≥25%')]:
            a = sub[sub[proxy] == True]; b = sub[sub[proxy] == False]
            rows.append({'group': g, 'proxy': desc, 'n_true': len(a), 'n_false': len(b),
                         'stock_rb_true': round(a.raw_510300.mean(), 4), 'stock_rb_false': round(b.raw_510300.mean(), 4),
                         'bond_rb_true': round(a.raw_511010.mean(), 4), 'bond_rb_false': round(b.raw_511010.mean(), 4),
                         'gold_rb_true': round(a.raw_518880.mean(), 4), 'gold_rb_false': round(b.raw_518880.mean(), 4),
                         'diff_stock': round(a.raw_510300.mean() - b.raw_510300.mean(), 4)})
    t3 = pd.DataFrame(rows)
    t3.to_csv(os.path.join(outdir, 'stats_3_战略战术代理与预算.csv'), index=False, encoding='utf-8-sig')

    # ── 表4 连续证据与预算的 Spearman 相关 ──
    rows = []
    for g in GROUPS + ['ALL']:
        sub = df if g == 'ALL' else df[df.group == g]
        for ev in ['pmi', 'lpr_chg_12m', 'shibor_chg_60d', 'ppi_yoy', 'm2_yoy', 'mom_60d', 'ma_gap_120d', 'vol_20d_ann', 'corr_sb', 'corr_sg']:
            for a in ASSETS:
                rho, n = spearman(sub[ev], sub[f'raw_{a}'])
                rows.append({'group': g, 'evidence': ev, 'asset': a, 'spearman': round(rho, 4) if rho == rho else None, 'n': n})
    t4 = pd.DataFrame(rows)
    t4.to_csv(os.path.join(outdir, 'stats_4_证据与预算相关性.csv'), index=False, encoding='utf-8-sig')

    # ── 表5 四组决策差异（135 期逐期） ──
    piv_raw = {a: df.pivot(index='signal_date', columns='group', values=f'raw_{a}') for a in ASSETS}
    piv_eff = {a: df.pivot(index='signal_date', columns='group', values=f'eff_{a}') for a in ASSETS}
    piv_w = {a: df.pivot(index='signal_date', columns='group', values=f'w_{a}') for a in ASSETS}
    per = pd.DataFrame(index=pd.Index(sorted(df.signal_date.unique()), name='signal_date'))
    per['raw_range_stock'] = piv_raw['510300'].max(axis=1) - piv_raw['510300'].min(axis=1)
    per['raw_L1_maxpair'] = 0.0
    for i, g1 in enumerate(GROUPS):
        for g2 in GROUPS[i+1:]:
            l1 = sum((df[df.group == g1].set_index('signal_date')[f'raw_{a}'] -
                      df[df.group == g2].set_index('signal_date')[f'raw_{a}']).abs() for a in ASSETS)
            per['raw_L1_maxpair'] = np.maximum(per['raw_L1_maxpair'], l1.reindex(per.index))
            per[f'rawL1_{g1}{g2}'] = l1.reindex(per.index)
            wl1 = sum((df[df.group == g1].set_index('signal_date')[f'w_{a}'] -
                       df[df.group == g2].set_index('signal_date')[f'w_{a}']).abs() for a in ASSETS)
            per[f'wL1_{g1}{g2}'] = wl1.reindex(per.index)
    st = df.pivot(index='signal_date', columns='group', values='model_state')
    per['state_all_same'] = st.nunique(axis=1).eq(1)
    per['raw_all_same'] = (per[[f'rawL1_{g1}{g2}' for i, g1 in enumerate(GROUPS) for g2 in GROUPS[i+1:]]] < 1e-12).all(axis=1)
    per.to_csv(os.path.join(outdir, 'stats_5_逐期四组差异.csv'), encoding='utf-8-sig')

    summ = {
        '期数': len(per),
        '四组模型状态完全一致期数': int(per.state_all_same.sum()),
        '四组raw预算完全一致期数': int(per.raw_all_same.sum()),
        'raw预算最大组间L1均值': round(float(per.raw_L1_maxpair.mean()), 4),
        'raw预算最大组间L1中位数': round(float(per.raw_L1_maxpair.median()), 4),
        'raw股票预算组间极差均值': round(float(per.raw_range_stock.mean()), 4),
        'raw股票预算组间极差最大': round(float(per.raw_range_stock.max()), 4),
    }
    for pair in ['AB', 'AC', 'AD', 'BC', 'BD', 'CD']:
        summ[f'rawL1_{pair}均值'] = round(float(per[f'rawL1_{pair}'].mean()), 4)
        summ[f'wL1_{pair}均值'] = round(float(per[f'wL1_{pair}'].mean()), 4)
    pd.DataFrame([{'指标': k, '值': v} for k, v in summ.items()]).to_csv(
        os.path.join(outdir, 'stats_5b_组间差异汇总.csv'), index=False, encoding='utf-8-sig')

    # ── 表6 调整幅度与趋同 ──
    rows = []
    for g in GROUPS:
        sub = df[(df.group == g) & df.draw_L1.notna()]
        rows.append({
            'group': g, 'n环比': len(sub),
            'raw_L1均值': round(sub.draw_L1.mean(), 4), 'raw_L1中位数': round(sub.draw_L1.median(), 4),
            'raw_L1最大': round(sub.draw_L1.max(), 4),
            'raw股票|Δ|均值': round(sub.draw_stock.abs().mean(), 4),
            'raw_L1≤0.02占比': round((sub.draw_L1 <= 0.02).mean(), 4),
            'raw_L1≤0.06占比': round((sub.draw_L1 <= 0.06).mean(), 4),
            'raw_L1=0占比': round((sub.draw_L1 < 1e-12).mean(), 4),
            'eff_L1均值': round(sub.deff_L1.mean(), 4),
            'eff/raw幅度比': round(sub.deff_L1.mean() / sub.draw_L1.mean(), 4),
            'raw股票预算区间': f"{df[df.group==g].raw_510300.min():.2f}~{df[df.group==g].raw_510300.max():.2f}",
            'eff股票预算区间': f"{df[df.group==g].eff_510300.min():.4f}~{df[df.group==g].eff_510300.max():.4f}",
            '单期换手均值': round(df[df.group == g].trade_turnover.mean(), 6),
        })
    t6 = pd.DataFrame(rows)
    t6.to_csv(os.path.join(outdir, 'stats_6_调整幅度与趋同.csv'), index=False, encoding='utf-8-sig')

    # ── 表7 反馈触发后的响应（C/D） ──
    rows = []
    for g in ['C', 'D']:
        sub = df[df.group == g].sort_values('signal_date').reset_index(drop=True)
        for flag in ['trig_dd', 'trig_vol', 'trig_corr']:
            hit = sub[sub[flag] == True]
            nohit = sub[sub[flag] == False]
            rows.append({'group': g, 'flag': flag, 'n_triggered': len(hit),
                         '触发时raw_L1均值': round(hit.draw_L1.mean(), 4) if len(hit) else None,
                         '未触发raw_L1均值': round(nohit.draw_L1.mean(), 4),
                         '触发时raw股票Δ均值': round(hit.draw_stock.mean(), 4) if len(hit) else None,
                         '触发时股票预算均值': round(hit.raw_510300.mean(), 4) if len(hit) else None,
                         '未触发股票预算均值': round(nohit.raw_510300.mean(), 4)})
    t7 = pd.DataFrame(rows)
    t7.to_csv(os.path.join(outdir, 'stats_7_反馈触发响应.csv'), index=False, encoding='utf-8-sig')

    # ── 案例自动候选 ──
    cases = {}
    def snap(sd):
        return df[df.signal_date == sd][['group', 'model_state', 'confidence',
               'raw_510300', 'raw_511010', 'raw_518880', 'eff_510300', 'eff_511010', 'eff_518880',
               'draw_L1', 'draw_stock', 'fb_dd', 'trig_dd', 'trig_vol', 'dev_511010', 'summary']].to_dict('records')
    # 候选日期：2015-08-31 首个信号；2016-12-30 债灾后首个信号；2020-03-31 疫情；2022-12-30 债跌；2024-10-31 股市大涨高波动；D组反馈修正最大期
    dd = df[(df.group == 'D') & df.dev_511010.notna()].copy()
    dd['abs_dev_bond'] = dd.dev_511010.abs()
    top_dev = dd.nlargest(3, 'abs_dev_bond')[['signal_date', 'dev_511010', 'draw_stock']].to_dict('records')
    for sd in ['2015-08-31', '2016-12-30', '2020-03-31', '2022-12-30', '2024-10-31']:
        cases[sd] = snap(sd)
    cases['top_budget_deviation_D'] = top_dev
    for r in top_dev:
        cases.setdefault(r['signal_date'], snap(r['signal_date']))
    json.dump(cases, open(os.path.join(outdir, 'cases_auto.json'), 'w'), ensure_ascii=False, indent=1, default=str)


    # ── 表8 补充统计 ──
    extra = {}
    for g in GROUPS:
        s = df[df.group == g].sort_values('signal_date').reset_index(drop=True)
        ch = s.model_state.ne(s.model_state.shift()) & s.model_state.shift().notna()
        extra[f'{g}_状态切换期rawL1'] = round(float(s.loc[ch, 'draw_L1'].mean()), 4)
        extra[f'{g}_状态不变期rawL1'] = round(float(s.loc[~ch & s.draw_L1.notna(), 'draw_L1'].mean()), 4)
        extra[f'{g}_切换期数'] = int(ch.sum())
    d = df[df.group == 'D'].sort_values('signal_date').reset_index(drop=True)
    for a in ASSETS:
        x = d[f'dev_{a}']; y = d[f'raw_{a}'].diff()
        m = x.notna() & y.notna()
        extra[f'D_dev_{a}_vs_Δraw_{a}_spearman'] = round(float(x[m].rank().corr(y[m].rank())), 4)
        extra[f'D_dev_{a}_n'] = int(m.sum())
    c = df[df.group == 'C'].sort_values('signal_date').reset_index(drop=True)
    x = c.fb_dd; y = c.raw_510300.diff(); m = x.notna() & y.notna()
    extra['C_fbdd_vs_Δrawstock_spearman'] = round(float(x[m].rank().corr(y[m].rank())), 4)
    for g in GROUPS:
        s = df[df.group == g]
        extra[f'{g}_债权重均值'] = round(float(s.w_511010.mean()), 4)
        extra[f'{g}_债权重min'] = round(float(s.w_511010.min()), 4)
        extra[f'{g}_债权重max'] = round(float(s.w_511010.max()), 4)
        extra[f'{g}_confidence均值'] = round(float(s.confidence.mean()), 4)
    extra['状态一致期占比'] = round(float(per.state_all_same.mean()), 4)
    vals = sorted(set(df[[f'raw_{a}' for a in ASSETS]].values.flatten()))
    extra['raw预算取值个数'] = len(vals)
    piv = df.pivot(index='signal_date', columns='group', values='raw_510300')
    extra['D股票预算低于A的期数'] = int((piv.D < piv.A).sum())
    extra['D高于A期数'] = int((piv.D > piv.A).sum())
    extra['相等'] = int((piv.D == piv.A).sum())
    json.dump(extra, open(os.path.join(outdir, 'stats_8_补充.json'), 'w'), ensure_ascii=False, indent=1)


    # ── 表9 组间差异的三环节分解（raw → eff → weights） ──
    piv_eff = {a: df.pivot(index='signal_date', columns='group', values=f'eff_{a}') for a in ASSETS}
    piv_raw = {a: df.pivot(index='signal_date', columns='group', values=f'raw_{a}') for a in ASSETS}
    piv_w = {a: df.pivot(index='signal_date', columns='group', values=f'w_{a}') for a in ASSETS}
    def pair_l1(piv, g1, g2):
        return float(sum((piv[a][g1] - piv[a][g2]).abs() for a in ASSETS).mean())
    rows = []
    for i, g1 in enumerate(GROUPS):
        for g2 in GROUPS[i+1:]:
            r_, e_, w_ = pair_l1(piv_raw, g1, g2), pair_l1(piv_eff, g1, g2), pair_l1(piv_w, g1, g2)
            rows.append({'组对': f'{g1}-{g2}', 'raw差异': round(r_, 4), 'eff差异': round(e_, 4),
                         'weights差异': round(w_, 4),
                         '平滑环节压缩(raw→eff)': round(r_/e_, 2), '求解环节压缩(eff→w)': round(e_/w_, 2),
                         '总压缩(raw→w)': round(r_/w_, 2)})
    t9 = pd.DataFrame(rows)
    t9.to_csv(os.path.join(outdir, 'stats_9_三环节差异分解.csv'), index=False, encoding='utf-8-sig')

    # ── 表10 模型意图强度 vs 原始预算环比（两个指标） ──
    rows = []
    for g in GROUPS:
        s = df[df.group == g].sort_values('signal_date').reset_index(drop=True)
        intent, circ, deffv = [], [], []
        for i in range(1, len(s)):
            intent.append(sum(abs(s.loc[i, f'raw_{a}'] - s.loc[i-1, f'eff_{a}']) for a in ASSETS))
            circ.append(sum(abs(s.loc[i, f'raw_{a}'] - s.loc[i-1, f'raw_{a}']) for a in ASSETS))
            deffv.append(sum(abs(s.loc[i, f'eff_{a}'] - s.loc[i-1, f'eff_{a}']) for a in ASSETS))
        rows.append({'group': g, 'n': len(intent),
                     '模型意图强度L1均值': round(float(np.mean(intent)), 4),
                     '原始预算环比L1均值': round(float(np.mean(circ)), 4),
                     '生效预算变动L1均值': round(float(np.mean(deffv)), 4),
                     '生效/意图比': round(float(np.mean([d/i for d, i in zip(deffv, intent) if i > 1e-12])), 4),
                     '环比-意图差': round(float(np.mean(circ) - np.mean(intent)), 4)})
    t10 = pd.DataFrame(rows)
    t10.to_csv(os.path.join(outdir, 'stats_10_意图强度与环比.csv'), index=False, encoding='utf-8-sig')

    # ── 表11 D组：新预算到实际风险贡献的距离是否缩小 ──
    rows = []
    for a in ASSETS:
        old, new, imp, n = [], [], 0, 0
        s = df[df.group == 'D'].sort_values('signal_date').reset_index(drop=True)
        for i in range(1, len(s)):
            rc = s.loc[i, f'rc_{a}']
            if pd.isna(rc):
                continue
            o = s.loc[i-1, f'eff_{a}']; nn = s.loc[i, f'raw_{a}']
            old.append(abs(o - rc)); new.append(abs(nn - rc)); n += 1
            if abs(nn - rc) < abs(o - rc):
                imp += 1
        rows.append({'资产': a, 'n': n, '旧距离(上期eff→本期RC)': round(float(np.mean(old)), 4),
                     '新距离(本期raw→本期RC)': round(float(np.mean(new)), 4),
                     '均值变化': round(float(np.mean(new) - np.mean(old)), 4),
                     '距离缩小期数': imp, '缩小占比': round(imp/n, 4)})
    t11 = pd.DataFrame(rows)
    t11.to_csv(os.path.join(outdir, 'stats_11_D组距离变化.csv'), index=False, encoding='utf-8-sig')

    # ── 表12 D组调整幅度的配对检验（块bootstrap + Wilcoxon） ──
    from scipy import stats as sstats
    def block_boot(x, B=5000, blk=12, seed=20261206):
        rng = np.random.default_rng(seed); n = len(x); obs = float(x.mean()); c = x - obs
        bp, bs = [], []
        for _ in range(B):
            idx = []
            while len(idx) < n:
                st0 = rng.integers(0, n); idx.extend([(st0 + j) % n for j in range(blk)])
            idx = np.array(idx[:n]); bp.append(c[idx].mean()); bs.append(x[idx].mean())
        return obs, float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5)), float((np.abs(bp) >= abs(obs)).mean())
    piv_l1 = df.pivot(index='signal_date', columns='group', values='draw_L1')
    rows = []
    for other in ['A', 'B', 'C']:
        pair = (piv_l1['D'] - piv_l1[other]).dropna()
        obs, lo, hi, p = block_boot(pair.values)
        try:
            wp = float(sstats.wilcoxon(pair.values).pvalue)
        except Exception:
            wp = None
        rows.append({'比较': f'D-{other}', 'n期': len(pair), '均值差': round(obs, 4),
                     '95%CI下': round(lo, 4), '95%CI上': round(hi, 4),
                     '块bootstrap p': round(p, 4), 'Wilcoxon p': round(wp, 6) if wp is not None else None})
    t12 = pd.DataFrame(rows)
    t12.to_csv(os.path.join(outdir, 'stats_12_D组配对检验.csv'), index=False, encoding='utf-8-sig')

    # ── 表12b Bootstrap 块长敏感性（块长 6/12/24 期 = 半年/一年/两年） ──
    rows = []
    for blk in (6, 12, 24):
        for other in ['A', 'B', 'C']:
            pair = (piv_l1['D'] - piv_l1[other]).dropna().values
            o, lo, hi, p = block_boot(pair, blk=blk)
            rows.append({'块长(期)': blk, '比较': f'D-{other}', 'n期': len(pair), '均值差': round(o, 4),
                         '95%CI下': round(lo, 4), '95%CI上': round(hi, 4), '块bootstrap p': round(p, 4)})
    t12b = pd.DataFrame(rows)
    t12b.to_csv(os.path.join(outdir, 'stats_12b_块长敏感性.csv'), index=False, encoding='utf-8-sig')
    print('\n表12b 块长敏感性：'); print(t12b.to_string(index=False))
    print('\n表9 三环节：'); print(t9.to_string(index=False))
    print('\n表10 意图强度：'); print(t10.to_string(index=False))
    print('\n表11 D组距离：'); print(t11.to_string(index=False))
    print('\n表12 D组配对检验：'); print(t12.to_string(index=False))

    print('=== 汇总 ==='); print(json.dumps(summ, ensure_ascii=False, indent=1))
    print('\n表6 调整幅度：'); print(t6.to_string(index=False))
    print('\n表7 触发响应：'); print(t7.to_string(index=False))
    print('\n表3 ALL：'); print(t3[t3.group == 'ALL'].to_string(index=False))
    print('\nD组反馈偏差最大3期：', top_dev)

if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--package', required=True)
    ap.add_argument('--outdir', default='.')
    a = ap.parse_args()
    main(a.package, a.outdir)