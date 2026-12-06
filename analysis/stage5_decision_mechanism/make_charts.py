# -*- coding: utf-8 -*-
"""2号 · 决策机制分析图表生成（依赖 decision_mechanism_analysis.py 的输出）"""
import pandas as pd, numpy as np, json, os, argparse
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager

for f in font_manager.fontManager.ttflist:
    if 'Noto Sans CJK SC' in f.name:
        plt.rcParams['font.family'] = f.name; break
plt.rcParams['axes.unicode_minus'] = False
C = {'A': '#4C72B0', 'B': '#DD8452', 'C': '#55A868', 'D': '#C44E52'}
ASSETS = ['510300', '511010', '518880']
AN = {'510300': '股票', '511010': '债券', '518880': '黄金'}

def main(d):
    df = pd.read_csv(os.path.join(d, 'decisions_master.csv'))
    per = pd.read_csv(os.path.join(d, 'stats_5_逐期四组差异.csv'))
    t3 = pd.read_csv(os.path.join(d, 'stats_3_战略战术代理与预算.csv'))
    t6 = pd.read_csv(os.path.join(d, 'stats_6_调整幅度与趋同.csv'))
    G = ['A', 'B', 'C', 'D']

    # 图1 四组原始股票风险预算时序
    fig, ax = plt.subplots(figsize=(11, 4.2))
    for g in G:
        s = df[df.group == g]
        ax.plot(pd.to_datetime(s.signal_date), s.raw_510300, label=f'{g}组', color=C[g], lw=1.2, alpha=.85)
    ax.set_ylabel('模型原始股票风险预算'); ax.legend(ncol=4); ax.grid(alpha=.3)
    ax.set_title('图1  四组模型原始股票风险预算（135期，2015-08-31～2026-10-30）')
    fig.tight_layout(); fig.savefig(f'{d}/fig1_股票预算时序.png', dpi=150); plt.close(fig)

    # 图2 模型状态×三资产预算（四组均值）
    fig, axes = plt.subplots(1, 3, figsize=(12, 3.6), sharey=True)
    states = ['normal', 'risk_transition', 'risk_elevated']
    zh = {'normal': '正常', 'risk_transition': '风险切换', 'risk_elevated': '风险抬升'}
    for ax, a in zip(axes, ASSETS):
        w = 0.2
        for i, g in enumerate(G):
            m = [df[(df.group == g) & (df.model_state == s)][f'raw_{a}'].mean() for s in states]
            ax.bar(np.arange(3) + (i - 1.5) * w, m, w, color=C[g], label=f'{g}组')
        ax.set_xticks(range(3)); ax.set_xticklabels([zh[s] for s in states]); ax.set_title(AN[a]); ax.grid(alpha=.3, axis='y')
    axes[0].set_ylabel('原始风险预算均值'); axes[0].legend(fontsize=8)
    fig.suptitle('图2  模型市场状态判断与三资产风险预算（按组）', y=1.02)
    fig.tight_layout(); fig.savefig(f'{d}/fig2_状态与预算.png', dpi=150, bbox_inches='tight'); plt.close(fig)

    # 图3 战略/战术代理对股票预算的影响（ALL）
    sub = t3[t3.group == 'ALL'].reset_index(drop=True)
    fig, ax = plt.subplots(figsize=(9, 3.8))
    x = np.arange(len(sub))
    ax.bar(x - .2, sub.stock_rb_true, .4, label='条件成立', color='#55A868')
    ax.bar(x + .2, sub.stock_rb_false, .4, label='条件不成立', color='#BBBBBB')
    for i, r in sub.iterrows():
        ax.text(i, max(r.stock_rb_true, r.stock_rb_false) + .008, f"{r.diff_stock:+.3f}", ha='center', fontsize=9)
    ax.set_xticks(x); ax.set_xticklabels(sub.proxy, fontsize=8.5); ax.set_ylabel('股票风险预算均值')
    ax.set_ylim(0, .5)
    ax.legend(); ax.grid(alpha=.3, axis='y')
    ax.set_title('图3  战略/战术代理条件与模型股票风险预算（540条合并，差值标注）')
    fig.tight_layout(); fig.savefig(f'{d}/fig3_状态代理与预算.png', dpi=150); plt.close(fig)

    # 图4 环比调整幅度分布（raw L1）
    fig, ax = plt.subplots(figsize=(9, 3.8))
    data = [df[(df.group == g) & df.draw_L1.notna()].draw_L1 for g in G]
    bp = ax.boxplot(data, tick_labels=[f'{g}组' for g in G], showfliers=False, patch_artist=True)
    for p, g in zip(bp['boxes'], G): p.set_facecolor(C[g]); p.set_alpha(.6)
    for i, s in enumerate(data):
        ax.scatter(np.random.default_rng(7).normal(i + 1, .05, len(s)), s, s=6, alpha=.3, color=C[G[i]])
    ax.set_ylabel('原始预算环比 L1 变动（三资产绝对变动之和）'); ax.grid(alpha=.3, axis='y')
    ax.set_title('图4  四组预算环比调整幅度分布（D组显著更小）')
    fig.tight_layout(); fig.savefig(f'{d}/fig4_调整幅度.png', dpi=150); plt.close(fig)

    # 图5 组间差异的两级衰减（raw → eff → weights）
    t9 = pd.read_csv(os.path.join(d, 'stats_9_三环节差异分解.csv'))
    fig, ax = plt.subplots(figsize=(9.6, 4.0))
    x = np.arange(len(t9)); w = 0.26
    ax.bar(x - w, t9['raw差异'], w, label='原始预算 (raw)', color='#4C72B0')
    ax.bar(x, t9['eff差异'], w, label='平滑后 (eff)', color='#8C9BB5')
    ax.bar(x + w, t9['weights差异'], w, label='资金权重 (weights)', color='#DD8452')
    for i, r in t9.iterrows():
        ax.text(i + w, r['weights差异'] + .002, f"{r['总压缩(raw→w)']:.1f}×", ha='center', fontsize=9)
    ax.set_xticks(x); ax.set_xticklabels(t9['组对'])
    ax.set_ylabel('逐期平均 L1 差异'); ax.legend(fontsize=8.5); ax.grid(alpha=.3, axis='y')
    ax.set_title('图5  组间预算差异的两级衰减：平滑 1.34–1.53× + 求解 4.18–4.35×（标注总压缩）')
    fig.tight_layout(); fig.savefig(f'{d}/fig5_差异压缩.png', dpi=150); plt.close(fig)

    # 图6 D组：债券预算偏差 vs 当期债券预算环比调整
    dd = df[df.group == 'D'].sort_values('signal_date').copy()
    dd['d_bond'] = dd.raw_511010.diff()
    m = dd.dev_511010.notna() & dd.d_bond.notna()
    fig, ax = plt.subplots(figsize=(7.2, 4.6))
    ax.scatter(dd.loc[m, 'dev_511010'], dd.loc[m, 'd_bond'], s=18, alpha=.65, color=C['D'])
    ax.axhline(0, color='k', lw=.6); ax.axvline(0, color='k', lw=.6)
    rho = dd.loc[m, 'dev_511010'].rank().corr(dd.loc[m, 'd_bond'].rank())
    ax.set_xlabel('反馈：债券实际风险贡献 − 生效预算（偏差）'); ax.set_ylabel('本期债券原始预算环比变动')
    ax.grid(alpha=.3); ax.set_title(f'图6  D组预算偏差与调整方向（Spearman ρ={rho:.3f}，n={int(m.sum())}）')
    for sd, lab in [('2016-12-30', '2016-12-30 债市冲击'), ('2024-09-30', '2024-09-30 股市大涨')]:
        r = dd[dd.signal_date == sd].iloc[0]
        ax.annotate(lab, (r.dev_511010, r.d_bond), fontsize=8, xytext=(6, 6), textcoords='offset points')
    fig.tight_layout(); fig.savefig(f'{d}/fig6_D组偏差响应.png', dpi=150); plt.close(fig)
    print('6张图完成')

if __name__ == '__main__':
    ap = argparse.ArgumentParser(); ap.add_argument('--dir', default='.'); a = ap.parse_args()
    main(a.dir)