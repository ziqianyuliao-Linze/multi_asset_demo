"""宏观原始数据抓取（仅用于生成 data/raw 快照，不参与回测运行）。

设计原则：
1. 每个指标一条独立原始文件，原样落盘 akshare 返回的表，不做任何加工；
2. 同时写 raw_manifest.csv（接口名、行数、抓取时间、sha256），保证可追溯、可复现；
3. 回测/接口运行只读 data/raw 与 data/*.xlsx，不联网。

数据口径说明见 docs/stage3_macro_interface_requirements.md 第 3 节。
"""
from __future__ import annotations

import hashlib
import io
import contextlib
import datetime as dt
from pathlib import Path

import pandas as pd

RAW_DIR = Path(__file__).resolve().parents[1] / "data" / "raw"

# (文件名, akshare 接口名, 调用参数, 说明)
FETCH_SPECS = [
    ("pmi.csv", "macro_china_pmi", {}, "制造业/非制造业 PMI 月度"),
    ("cpi.csv", "macro_china_cpi", {}, "CPI 月度（同比/环比/当月指数）"),
    ("ppi.csv", "macro_china_ppi", {}, "PPI 月度（当月指数/同比/累计）"),
    ("industrial.csv", "macro_china_industrial_value_added", {}, "规上工业增加值月度同比"),
    ("retail.csv", "macro_china_consumer_goods_retail", {}, "社会消费品零售总额月度"),
    ("fai.csv", "macro_china_fixed_asset_investment", {}, "固定资产投资月度"),
    ("gdp.csv", "macro_china_gdp", {}, "GDP 季度累计"),
    ("m2.csv", "macro_china_money_supply_em", {}, "货币供应量月度"),
    ("social_financing.csv", "macro_china_social_financing", {}, "社会融资规模增量月度"),
    ("lpr.csv", "interest_rate_lpr_em", {}, "贷款市场报价利率（变动日序列）"),
    # 注：interest_rate_shibor_js 2016 年整段缺失，改用东财银行间拆借序列（2006-10 起连续）
    ("shibor.csv", "interest_rate_interbank_em",
     {"market": "上海银行同业拆借市场", "symbol": "Shibor人民币", "indicator": "3月"},
     "SHIBOR 3M 日频（东财银行间）"),
    ("fdr007.csv", "interest_rate_repo_query_cm", {"symbol": "FDR007"}, "银银间回购定盘利率 FDR007"),
]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch_all(raw_dir: Path = RAW_DIR) -> pd.DataFrame:
    import akshare as ak

    raw_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for fname, api, kwargs, note in FETCH_SPECS:
        fetched_at = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            fn = getattr(ak, api)
            with contextlib.redirect_stderr(io.StringIO()):
                df = fn(**kwargs)
            if not isinstance(df, pd.DataFrame) or df.empty:
                raise RuntimeError("空表")
            out = raw_dir / fname
            df.to_csv(out, index=False, encoding="utf-8-sig")
            rows.append({
                "file": fname, "api": api, "kwargs": str(kwargs), "rows": len(df),
                "cols": "|".join(map(str, df.columns)),
                "fetched_at": fetched_at, "sha256": _sha256(out), "note": note,
                "status": "ok",
            })
            print(f"[ok] {fname:22s} rows={len(df):5d} cols={len(df.columns)}")
        except Exception as exc:  # 单指标失败不阻断其余指标
            rows.append({
                "file": fname, "api": api, "kwargs": str(kwargs), "rows": 0, "cols": "",
                "fetched_at": fetched_at, "sha256": "", "note": note,
                "status": f"failed: {type(exc).__name__}: {exc}"[:200],
            })
            print(f"[fail] {fname}: {type(exc).__name__}: {exc}")
    manifest = pd.DataFrame(rows)
    manifest.to_csv(raw_dir / "raw_manifest.csv", index=False, encoding="utf-8-sig")
    return manifest


if __name__ == "__main__":
    m = fetch_all()
    print(m[["file", "rows", "status"]].to_string(index=False))
