# -*- coding: utf-8 -*-
"""2号 · 生成决策机制分析交付物（v2，第六阶段补充研究）：统计表xlsx + 报告docx"""
import pandas as pd, numpy as np, json, os
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils.dataframe import dataframe_to_rows
from docx import Document
from docx.shared import Pt, Cm, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

D = os.path.dirname(os.path.abspath(__file__))
PKG_SHA = '989c19442657295e4336e98729912c62e333c4c881dbc5155701cf8c17cea745'

def load():
    df = pd.read_csv(f'{D}/decisions_master.csv')
    files = {
        't1': 'stats_1_模型状态与风险预算.csv', 't2': 'stats_2_系统标签与模型状态交叉.csv',
        't2b': 'stats_2b_粗一致率.csv', 't3': 'stats_3_战略战术代理与预算.csv',
        't4': 'stats_4_证据与预算相关性.csv', 't5': 'stats_5_逐期四组差异.csv',
        't5b': 'stats_5b_组间差异汇总.csv', 't6': 'stats_6_调整幅度与趋同.csv',
        't7': 'stats_7_反馈触发响应.csv', 't9': 'stats_9_三环节差异分解.csv',
        't10': 'stats_10_意图强度与环比.csv', 't11': 'stats_11_D组距离变化.csv',
        't12': 'stats_12_D组配对检验.csv'}
    t = {k: pd.read_csv(f'{D}/{v}') for k, v in files.items()}
    t['t8'] = pd.DataFrame([(k, str(v) if isinstance(v, (list, dict)) else v)
                            for k, v in json.load(open(f'{D}/stats_8_补充.json')).items()],
                           columns=['指标', '值'])
    return df, t

# ───────────────────────── XLSX ─────────────────────────
def build_xlsx(df, t):
    wb = Workbook(); wb.remove(wb.active)
    head_fill = PatternFill('solid', fgColor='1F4E79')
    head_font = Font(color='FFFFFF', bold=True, size=10)
    thin = Border(*[Side(style='thin', color='D9D9D9')]*4)
    def sheet(name, frame, widths=None):
        ws = wb.create_sheet(name)
        frame = frame.where(frame.notna(), '')
        for r in dataframe_to_rows(frame, index=False, header=True):
            ws.append(r)
        for c in ws[1]:
            c.fill = head_fill; c.font = head_font
            c.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        for row in ws.iter_rows(min_row=2):
            for c in row:
                c.border = thin; c.font = Font(size=10)
                if isinstance(c.value, float): c.number_format = '0.0000'
        ws.freeze_panes = 'A2'
        for i, col in enumerate(frame.columns, 1):
            w = (widths or {}).get(col, min(40, int(frame[col].astype(str).str.len().max() if len(frame) else 10) + 2))
            ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = max(w, len(str(col))*2 + 2)
        return ws
    info = pd.DataFrame([
        ['报告定位', '第六阶段补充研究（基于第五阶段冻结结果），非新增实验'],
        ['数据源', 'stage5_live_2015-2026.zip 冻结结果包（571文件）'],
        ['包SHA-256', PKG_SHA],
        ['决策记录', '540条 = 135个共同信号日 × A/B/C/D四组；四组共享同一市场信息，非相互独立观测'],
        ['系统市场状态', 'market_state_labels.csv，objective-rules-v1（neutral/risk_off/risk_on，参照510300的60日动量与20日年化波动）'],
        ['模型市场状态', 'decision.market_state（normal/risk_elevated/risk_transition），模型自主判断'],
        ['战略/战术状态', '包内无显式分类标签（state_context仅status=ok+证据数值）；本表代理条件为分析口径：PMI≥50、LPR12月变动<0、SHIBOR60日变动<0、动量>0且价>120日均线、年化波动≥25%'],
        ['raw预算', 'decision.risk_budget，模型原始输出（0.01网格）'],
        ['eff预算', 'smoothed_risk_budget = 0.5×上期生效预算 + 0.5×本期raw（risk_integration.py decision_to_weights）'],
        ['指标A 原始预算环比', 'raw_L1 = Σ|raw_t − raw_{t−1}|，衡量模型输出相对上一期输出的变化'],
        ['指标B 模型意图强度', 'intent_L1 = Σ|raw_t − eff_{t−1}|，衡量模型相对上期生效预算想调整多少；恒有 Δeff_L1 = 0.5×intent_L1'],
        ['fb_vol20', 'feedback.portfolio_volatility.d20，组合20日年化波动率；仅C/D组有（A/B无波动率反馈）'],
        ['trade_cost', 'trade.cost_amount，单期交易成本（元）；四组合计与 metrics_*.json 的 total_cost 逐一吻合'],
        ['反馈回撤口径', 'current_drawdown/max_drawdown基于含预热期的全历史NAV（ledger自2013-07-30起），与评估期2015-09-01起口径不同；已用ledger净收益逐日复算至1e-15'],
        ['API调用', '本分析0次；全部离线读取冻结包'],
        ['生成脚本', 'decision_mechanism_analysis.py / make_charts.py / build_deliverables.py'],
        ['主表列说明', '决策主表540为56列中的55列；decision_summary 全文未放入表内，见 decisions_master.csv 的 summary 列'],
    ], columns=['项目', '说明'])
    ws = sheet('说明', info); ws.column_dimensions['B'].width = 110
    for row in ws.iter_rows(min_row=2):
        row[1].alignment = Alignment(wrap_text=True, vertical='top')
    sheet('决策主表540', df.drop(columns=['summary']))
    sheet('表1_状态与预算', t['t1'])
    sheet('表2_状态交叉', t['t2'].merge(t['t2b'], on='group', how='left'))
    sheet('表3_代理条件', t['t3'])
    sheet('表4_相关性', t['t4'])
    sheet('表5_逐期差异', t['t5'])
    sheet('表5b_组间汇总', t['t5b'])
    sheet('表6_调整幅度', t['t6'])
    sheet('表7_触发响应', t['t7'])
    sheet('表8_补充统计', t['t8'])
    sheet('表9_三环节分解', t['t9'])
    sheet('表10_意图强度', t['t10'])
    sheet('表11_D组距离', t['t11'])
    sheet('表12_D组配对检验', t['t12'])
    wb.save(f'{D}/2号_决策差异统计表_20261205.xlsx')

# ───────────────────────── DOCX helpers ─────────────────────────
def set_font(run, size=10.5, bold=False, color=None):
    run.font.size = Pt(size); run.font.bold = bold
    run.font.name = 'Times New Roman'; run._element.rPr.rFonts.set(qn('w:eastAsia'), '宋体')
    if color: run.font.color.rgb = RGBColor(*color)

def para(doc, text, size=10.5, bold=False, indent=True, space=4):
    p = doc.add_paragraph(); p.paragraph_format.space_after = Pt(space)
    if indent: p.paragraph_format.first_line_indent = Cm(0.74)
    set_font(p.add_run(text), size, bold); return p

def heading(doc, text, level=1):
    p = doc.add_paragraph(); p.paragraph_format.space_before = Pt(10); p.paragraph_format.space_after = Pt(6)
    set_font(p.add_run(text), 14 if level == 1 else 12, True, (31, 78, 121)); return p

def table(doc, headers, rows, fontsize=9):
    tb = doc.add_table(rows=1, cols=len(headers)); tb.style = 'Table Grid'
    for i, h in enumerate(headers):
        c = tb.rows[0].cells[i]; c.text = ''
        set_font(c.paragraphs[0].add_run(h), fontsize, True)
        c.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
        sh = OxmlElement('w:shd'); sh.set(qn('w:fill'), '1F4E79'); c._tc.get_or_add_tcPr().append(sh)
        c.paragraphs[0].runs[0].font.color.rgb = RGBColor(255, 255, 255)
    for r in rows:
        cells = tb.add_row().cells
        for i, v in enumerate(r):
            cells[i].text = ''
            set_font(cells[i].paragraphs[0].add_run(str(v)), fontsize)
            cells[i].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
    return tb

def fig(doc, path, caption, width=15.5):
    doc.add_picture(path, width=Cm(width))
    doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
    p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    set_font(p.add_run(caption), 9, False, (89, 89, 89))

# ───────────────────────── DOCX ─────────────────────────
def build_docx(df, t):
    doc = Document()
    sec = doc.sections[0]
    sec.left_margin = sec.right_margin = Cm(2.2); sec.top_margin = sec.bottom_margin = Cm(2.2)
    p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    set_font(p.add_run('大模型决策机制分析报告'), 18, True)
    p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    set_font(p.add_run('第六阶段补充研究 · 基于第五阶段 540 条真实决策 · 2号（数据与核验）'), 11, False, (89, 89, 89))
    p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    set_font(p.add_run('2026年12月6日 · 冻结结果包离线读取，零 API 调用'), 10, False, (89, 89, 89))

    heading(doc, '摘要')
    for s in [
        '一、股票风险预算与战术趋势指标的关联更强：与120日均线缺口、60日动量的Spearman相关为0.741、0.706，战略层PMI为0.363。但540条记录来自135个共同信号日、四组共享同一市场信息，属非独立观测，上述系数仅作描述性参考；战略层是否具有独立贡献，需以消融实验验证，本报告不作因果推断。',
        '二、四组决策高度趋同：65.2%的期数四组市场状态判断完全一致，4期原始预算完全相同。组间预算差异沿"原始预算→平滑预算→资金权重"两级递减，平滑环节压缩1.34–1.53倍、求解环节压缩4.18–4.35倍，总体5.60–6.61倍，不宜将压缩全部归因于求解器。',
        '三、D组调整幅度显著更小：原始预算环比L1均值0.0831，A/B/C为0.152–0.157；逐期配对差异经块bootstrap，95%置信区间均不含0（D−A −0.093～−0.042，D−B −0.095～−0.050，D−C −0.097～−0.036），Wilcoxon检验p<0.001。这是本报告中唯一做了显著性检验的结论。',
        '四、D组调整方向与实际风险贡献偏差同号（Spearman ρ=0.40–0.46），但新预算到本期实际风险贡献的距离仅在约半数期数缩小（股票56.0%、债券51.5%、黄金48.5%），不构成系统性收敛，不能解释为"向最优风险结构靠拢"。',
        '五、反馈的边际作用集中于波动率类信息：C组波动预警触发期股票预算均值0.3436，低于未触发期0.3939（差5.0个百分点）；回撤水平本身与股票预算调整的相关很弱（ρ=−0.030）。该比较为描述性统计，未做显著性检验。']:
        para(doc, s)

    heading(doc, '一、数据、样本与指标口径')
    para(doc, '本报告基于第五阶段冻结结果包 stage5_live_2015-2026（SHA-256：989c1944…745，571文件）中的540条真实模型决策（135个信号日×A/B/C/D四组，2015-08-31至2026-10-30），全部离线读取，未重新调用API，未改动任何冻结文件。绩效对照数字引自《第五阶段结项报告》。本报告定位为第六阶段补充研究，不新增实验、不改变主实验结论。')
    para(doc, '三项必须先说明的口径事实：', bold=True)
    for s in [
        '（1）样本独立性。540条记录对应135个共同市场信号日，四组在同一日面对完全相同的市场信息与战略/战术证据，差异仅来自风险反馈。因此组间比较天然是配对设计（有效独立观测135期、环比134期），正文中凡涉及组间推断均按配对处理；四组合并的相关系数（n=540）存在重复计数，只作描述，不据此报p值。',
        '（2）战略/战术无原生状态标签。state_context.strategic/tactical仅含status="ok"与证据数值（战略证据每期10–14项，随数据可得性变化；战术5项）。本报告用证据数值构造代理条件（PMI≥50为扩张；LPR12月变动<0为宽松；SHIBOR60日变动<0为资金面转松；60日动量>0且价格高于120日均线为趋势向上；20日年化波动≥25%为高波动），阈值对齐系统规则。代理条件是分析口径，不是模型或系统的原生输出。',
        '（3）反馈回撤含预热期。C/D组current_drawdown/max_drawdown基于全历史NAV（台账自2013-07-30起），与评估期（2015-09-01起）口径不同。已用ledger_C/D净收益逐日复算，与反馈值吻合至1e-15。例如2016-12-30反馈回撤−16.4%，评估期最大回撤仅−4.66%，引用时不可混用。']:
        para(doc, s)

    para(doc, '另需与4号统一的一个定义问题：调整幅度有两个不同指标，混用会得出不同结论。', bold=True)
    para(doc, '指标A「原始预算环比」= Σ|raw_t − raw_{t−1}|，衡量模型本期输出相对上一期输出的变化；指标B「模型意图强度」= Σ|raw_t − eff_{t−1}|，衡量模型相对上一期生效预算想调整多少。由于生效预算按 eff=0.5×eff_{t−1}+0.5×raw 平滑，恒有 Δeff_L1 = 0.5 × 意图强度，实测四组比值均为0.5000。两者数值接近但含义不同：A/B/C组环比略大于意图强度（差0.009–0.013），说明这些组上一期原始输出与生效预算存在偏离；D组两者几乎相等（差0.0016），因其调整幅度小、生效预算紧跟上一期输出。本报告及统计表统一采用指标A，并在表10同时列出指标B。')
    table(doc, ['组', '环比Δraw（指标A）', '意图强度（指标B）', '生效Δeff', 'Δeff/意图', 'A−B'],
          [[r['group'], f"{r['原始预算环比L1均值']:.4f}", f"{r['模型意图强度L1均值']:.4f}",
            f"{r['生效预算变动L1均值']:.4f}", f"{r['生效/意图比']:.2f}",
            f"{r['环比-意图差']:+.4f}"] for _, r in t['t10'].iterrows()])

    para(doc, '字段口径修正：表内fb_vol20取自feedback.portfolio_volatility.d20（组合20日年化波动率，仅C/D组有，270条），trade_cost取自trade.cost_amount。四组交易成本合计为1759.316/1779.142/1784.685/1447.734元，与metrics_A~D.json的total_cost逐一吻合，可作为字段提取正确性的交叉验证。')

    heading(doc, '二、战略/战术证据与股票风险预算的关联')
    para(doc, '表1给出模型三种市场状态下的平均预算（A组示例，全组见统计表）。状态判断与预算方向一致：risk_elevated期股票预算均值0.3056，较normal期0.4396低13.4个百分点，债券预算相应抬升，四组方向一致。')
    t1a = t['t1'][t['t1'].group == 'A']
    table(doc, ['模型状态', '期数', '置信度', '股票raw', '债券raw', '黄金raw'],
          [[r.model_state, int(r.n), f'{r.conf:.3f}', f'{r.raw_510300:.4f}', f'{r.raw_511010:.4f}', f'{r.raw_518880:.4f}'] for r in t1a.itertuples()])
    para(doc, '代理条件分析（540条合并，描述性）显示战术趋势类条件与股票预算的关联强于战略景气类：', bold=True)
    t3a = t['t3'][t['t3'].group == 'ALL'].reset_index(drop=True)
    table(doc, ['代理条件', '成立/不成立期数', '成立时股票预算', '不成立时', '差值(pp)'],
          [[r['proxy'], f"{int(r['n_true'])}/{int(r['n_false'])}", f"{r['stock_rb_true']:.4f}",
            f"{r['stock_rb_false']:.4f}", f"{r['diff_stock']*100:+.2f}"] for _, r in t3a.iterrows()])
    para(doc, '连续证据与股票预算的Spearman相关：均线缺口0.741、60日动量0.706、PMI 0.363、20日波动−0.254、LPR12月变动0.130；债券预算方向镜像（均线缺口−0.709、动量−0.647、PMI−0.295）。')
    para(doc, '解读需克制三点：其一，趋势向上条件成立时股票预算平均高10.3个百分点，在全部代理条件中差值最大，说明模型决策与战术趋势的同步性更强；但这只是关联，不能说明模型"依据"趋势指标定预算。其二，战略景气（PMI扩张）对应股票预算高4.5个百分点，方向符合直觉但幅度有限，且PMI与动量本身相关（景气改善期往往伴随趋势上行），战略层的独立贡献无法从本数据中分离，须待消融实验。其三，LPR下行期股票预算反而低2.7个百分点，并非模型误判：宽松周期多与增长偏弱同步，模型实际对应的是增长状态而非利率本身。以上均为观察性关联。')
    fig(doc, f'{D}/fig2_状态与预算.png', '图2 模型市场状态与三资产风险预算（按组）')
    fig(doc, f'{D}/fig3_状态代理与预算.png', '图3 战略/战术代理条件与股票风险预算')

    heading(doc, '三、四组决策差异及其沿流程的衰减')
    para(doc, '状态判断分布（normal/risk_elevated/risk_transition）：A组70/41/24，B组73/30/32，C组61/44/30，D组60/41/34；同一期四组判断完全一致的有88/135期（65.2%）。平均置信度A 0.734、B 0.725、C 0.721、D 0.735。')
    para(doc, '与系统客观标签的关系（合并四组）：模型risk_elevated的156条中130条对应系统risk_off（83.3%）；模型normal的264条中168条对应neutral、82条对应risk_on。模型三态与系统三态语义不同（模型risk_transition多为趋势切换过渡期），粗映射一致率A 53.3%、B 51.1%、C 48.1%、D 45.9%，仅作参考，不应解读为模型判错。')
    para(doc, '组间差异沿三个环节逐级衰减（表9，逐期L1均值）：', bold=True)
    t9 = t['t9']
    table(doc, ['组对', 'raw差异', '平滑后eff差异', '资金权重差异', '平滑压缩', '求解压缩', '总压缩'],
          [[r['组对'], f"{r['raw差异']:.4f}", f"{r['eff差异']:.4f}", f"{r['weights差异']:.4f}",
            f"{r['平滑环节压缩(raw→eff)']:.2f}×", f"{r['求解环节压缩(eff→w)']:.2f}×",
            f"{r['总压缩(raw→w)']:.2f}×"] for _, r in t9.iterrows()])
    para(doc, '这一分解修正了"差异主要由求解器压缩"的表述：两级都在起作用，且求解环节贡献更大。平滑环节把组间差异压低1.34–1.53倍（因为各组生效预算被自身历史锚定，单期差异只有一半进入生效值）；求解环节再把0.058–0.095的预算差异压到0.013–0.023，压缩4.18–4.35倍。两者相乘即总压缩5.60–6.61倍。因此完整表述应为：组间预算分歧在"平滑"与"风险预算求解"两个环节连续衰减，其中求解环节承担主要部分。')
    para(doc, '另外，反馈越完整的组与A组差异越大（A–D 0.1233 > A–C 0.0990 > A–B 0.0840），说明反馈信息确实改变了模型预算；D组股票预算低于A组69期、高于46期、相等20期，方向上D整体略偏保守。')
    fig(doc, f'{D}/fig1_股票预算时序.png', '图1 四组原始股票风险预算时序')
    fig(doc, f'{D}/fig5_差异压缩.png', '图5 预算差异经平滑与求解两级衰减')

    heading(doc, '四、决策趋同与调整幅度')
    para(doc, '趋同证据：四组raw预算完全相同的有4期（2018-10-31、2018-11-30、2022-03-31、2024-01-31）；股票预算组间极差均值0.0817（最大0.21）。趋同主要出现在市场信号明确期，如2018-10股市下行时四组一致给出0.30/0.45/0.25。')
    para(doc, '调整幅度（指标A，环比L1，134期）：', bold=True)
    t6 = t['t6']
    table(doc, ['组', 'raw L1均值', 'raw L1中位数', '股票|Δ|均值', 'L1≤0.06占比', 'eff L1均值', '单期换手均值'],
          [[r['group'], f"{r['raw_L1均值']:.4f}", f"{r['raw_L1中位数']:.4f}", f"{r['raw股票|Δ|均值']:.4f}",
            f"{r['raw_L1≤0.06占比']:.1%}", f"{r['eff_L1均值']:.4f}", f"{r['单期换手均值']:.4%}"] for _, r in t6.iterrows()])
    para(doc, 'D组调整幅度是否真的更小，做了逐期配对检验（表12）：', bold=True)
    t12 = t['t12']
    table(doc, ['比较', '配对数', '均值差', '95%CI下', '95%CI上', '块bootstrap p', 'Wilcoxon p'],
          [[r['比较'], int(r['n期']), f"{r['均值差']:.4f}", f"{r['95%CI下']:.4f}", f"{r['95%CI上']:.4f}",
            f"{r['块bootstrap p']:.4f}", ("p<0.001" if r['Wilcoxon p'] < 1e-3 else f"{r['Wilcoxon p']:.2e}")] for _, r in t12.iterrows()])
    para(doc, '块长12期（约一年）的配对块bootstrap与Wilcoxon符号秩检验结论一致：D组相对A/B/C的环比调整幅度小0.069–0.074（区间估计下限约−0.093至−0.095，上限约−0.042至−0.050），95%区间均不含0。差异的经济含义是：D组每期平均调整三资产预算合计约7个百分点，A/B/C约15个百分点。')
    para(doc, '机制层面有两点可解释这一差异：（1）0.5系数平滑使生效预算变动恒为意图强度的一半（实测比值0.5000），因此各组生效变动都约为其意图的一半，D组绝对值仍最低（0.0407 vs 0.070–0.072）。（2）状态切换期A组调整明显放大（0.2149 vs 不变期0.1177），D组几乎不受切换影响（0.0864 vs 0.0808）——即D组的稳定性主要体现为"状态切换时不放大动作"。这一现象与结项报告中D组换手1.29%（其余1.55%–1.57%）、成本较A低17.71%的证据方向一致；但状态切换期差异未单独做检验，属描述性观察。')
    fig(doc, f'{D}/fig4_调整幅度.png', '图4 四组预算环比调整幅度分布')

    heading(doc, '五、反馈信息的响应：方向与幅度')
    para(doc, 'C组（回撤/波动/相关性预警）：波动率预警触发的28期中，股票预算均值0.3436，低于未触发期的0.3939（差5.0个百分点），触发当期股票预算平均下调0.0378（其中27期有环比数据）。回撤预警触发的46期中，有环比数据的45期股票预算平均变动+0.0042，方向与幅度都不明显。回撤水平与股票预算环比变动的相关仅−0.030（精确值−0.0299）。相关性预警仅7期，样本太少，不作解读。')
    para(doc, '以上说明：在本样本中，C组反馈里与模型调整行为关联更明确的是波动率类信息，回撤数值本身与减仓行为关联很弱。但这是描述性说法，不能表述为"回撤信息未被使用"——模型可能通过波动率或相关性间接响应了回撤，本分析无法区分；也未做显著性检验。')
    para(doc, 'D组（风险贡献偏差反馈）：偏差（实际风险贡献−上期生效预算）与当期raw预算调整同号，Spearman相关股票0.461、债券0.399、黄金0.401（n=134）。债券偏差>0.05的10期中8期上调债券预算；偏差<−0.05的16期中（首期无环比，可比15期）8期下调。')
    para(doc, '但方向同号不等于收敛。为此补充了距离检验（表11）：以本期实际风险贡献为目标，比较"上期生效预算到它的距离"与"本期新预算到它的距离"。', bold=True)
    t11 = t['t11']
    table(doc, ['资产', '配对数', '旧距离', '新距离', '均值变化', '缩小期数', '缩小占比'],
          [[int(float(r['资产'])), int(r['n']), f"{r['旧距离(上期eff→本期RC)']:.4f}", f"{r['新距离(本期raw→本期RC)']:.4f}",
            f"{r['均值变化']:+.4f}", int(r['距离缩小期数']), f"{r['缩小占比']:.1%}"] for _, r in t11.iterrows()])
    para(doc, '结果只在股票上略偏向缩小（56.0%），债券51.5%、黄金48.5%基本等同于随机。因此更准确的表述是：D组的预算调整方向与风险偏差一致（偏差大的资产倾向被调向实际贡献一侧），但调幅不足以系统性地缩小距离，且原报告所称的"锚定已实现风险贡献"是对该方向性的解读，不构成收敛证据，也不应作为D组风险结构改善的因果解释。结项报告中D组风险结构改善（平均最大风险贡献下降2.88个百分点）是独立的绩效层证据，本报告不声称已从决策层解释其成因。')
    para(doc, '另需说明一处易误读的表述：D组决策摘要中的"上调/下调"以实际风险贡献为参照，而非以上期预算为参照。例如2016-12-30债券实际风险贡献0.5638，模型给出0.42，摘要称"下调债券预算"，但相对上期raw 0.36实为上调。按环比口径解读D组行为时须注意这一参照系差异。')
    fig(doc, f'{D}/fig6_D组偏差响应.png', '图6 D组债券预算偏差与调整方向（同号，ρ=0.399）')

    heading(doc, '六、典型决策案例')
    para(doc, '五个案例的完整数据、四组对照与逐条分析见随附《典型决策案例》，此处仅列要点。案例选取覆盖四组全部状态类型与三类预警触发情形，所有数值可在决策主表与包内cycle JSON中逐条回指。')
    table(doc, ['案例', '市场背景', '决策要点'],
          [['2015-08-31 股市异常波动', '60日动量−34.4%，年化波动70%', '四组一致risk_elevated（置信0.78）；A/C股票预算压至0.15，D为0.30；D看到股票实际风险贡献94.95%（偏差+0.616）'],
           ['2016-12-30 债市冲击后', '股债相关升至0.325，C/D三预警齐发', 'A/B判risk_transition，C/D判risk_elevated；D债券实际贡献0.5638、raw债券0.36→0.42，摘要"下调"以实际贡献为参照；反馈回撤−16.4%含预热期'],
           ['2020-03-31 疫情冲击', '动量−8.7%，波动31.6%，股债相关−0.678', '四组一致risk_elevated；债券预算0.42–0.55；D黄金0.28为四组最高，与其债券实际贡献0.4109相符'],
           ['2024-09-30 股市大涨高波动', '动量+21.8%，波动骤升至44.6%', '组间分化最大期之一：A股票0.55（全样本最高），D 0.45；D股票实际贡献63.3%、偏差+0.302'],
           ['2018-10-31 趋同期', '动量−10.4%，波动39.2%，PMI 50.2', '四组raw完全一致0.30/0.45/0.25，状态同为risk_elevated；信号明确时反馈差异不改变预算结论']])

    heading(doc, '七、四组绩效接近的决策层解释')
    para(doc, '结项报告显示A–D组年化收益4.40%–4.43%、Sharpe差异均不显著，而D组风险结构与交易效率显著改善。从决策层面，绩效接近可由四个机制解释（均为描述性分析，未做显著性检验）：')
    for s in [
        '（1）债权重主导。四组国债资金权重均值81.2%–81.3%（股票9.0%–9.4%、黄金9.3%–9.8%），组合收益主要由债券驱动；求解器在低波动债券上分配大量资金，组间债券权重差异极小。',
        '（2）预算分歧沿两级衰减。组间raw预算L1差异0.084–0.127，经平滑降至0.058–0.095，再经求解器降至0.013–0.023；两级合计压缩5.60–6.61倍。模型层面的分歧大部分未传导到资金层面。',
        '（3）平滑机制减半。生效变动恒为意图强度的一半（实测0.5000），任何单期预算意图只有一半进入生效预算，进一步收敛四组路径。',
        '（4）状态判断高度一致。65.2%的期数四组状态相同，4期预算完全一致；分歧期股票预算极差均值仅8.2个百分点。',
        '在此背景下，D组完整反馈的作用体现为"更小、更稳的调整"（环比低0.069–0.074，已通过配对检验；状态切换期不放大），而非平均配置方向的改变——这与换手与成本显著下降、收益与Sharpe几乎不变的现象在方向上一致。结项报告"反馈价值在风险结构与交易效率、而非已验证的超额收益"的结论，在决策层面得到机制上的呼应，但不构成因果证明。']:
        para(doc, s)

    heading(doc, '八、局限与边界')
    for s in [
        '（1）样本独立性：540条记录对应135个共同信号日，四组共享同一市场信息，合并样本的相关系数存在重复计数；本报告仅对组间配对差异（有效n=134）做了检验，其余均为描述性统计。',
        '（2）战略/战术"状态"为代理口径，包内无原生标签，阈值见第一节；战略层的独立贡献无法与战术层分离，须待消融实验。',
        '（3）单模型单次运行（deepseek-flash，temperature 0.1），未检验跨运行稳定性；deepseek-flash标识不保证后台版本永久冻结。',
        '（4）反馈回撤含预热期，与评估期口径不同，已在案例中区分；该口径差异是机制事实，不是数据错误。',
        '（5）D组"向实际风险贡献靠拢"仅为方向性描述，距离检验显示未系统收敛（缩小占比48.5%–56.0%），不能作为风险结构改善的因果解释。',
        '（6）C组回撤预警与调整行为的弱关联为描述性观察，不能推断"回撤信息未被使用"；相关性预警样本仅7期，不作解读。',
        '（7）本报告全部数字可由随附代码从冻结包复算；30条证据抽查（另件交付）支持数值可回指，不覆盖因果论证的正确性。',
        '（8）本报告为第六阶段补充研究，不预设结论、不改变第五阶段主实验结果。']:
        para(doc, s)

    heading(doc, '附：交付物与复现')
    para(doc, '交付物：本报告（docx）、决策差异统计表（xlsx，14张表含540条主表）、典型决策案例（md）、分析代码（decision_mechanism_analysis.py、make_charts.py、build_deliverables.py）与6张图（png）。')
    para(doc, '复现命令：python3 decision_mechanism_analysis.py --package <结果包目录> --outdir . ；python3 make_charts.py --dir . ；python3 build_deliverables.py。数据源包SHA-256：' + PKG_SHA)
    doc.save(f'{D}/2号_大模型决策机制分析报告_20261205.docx')

if __name__ == '__main__':
    df, t = load()
    build_xlsx(df, t)
    build_docx(df, t)
    print('xlsx + docx 完成')