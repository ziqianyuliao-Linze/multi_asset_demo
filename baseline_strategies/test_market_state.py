"""战术层（tactical）证据的接口与鲁棒性测试。"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from baseline_strategies import state_indicators as si

AS_OF = "2026-10-30"
COLS = [si.STOCK, si.BOND, si.GOLD]


def _synthetic(n=250, zero_var=None, seed=7):
    """构造 n 日三资产收益率；zero_var 指定某资产恒为常数（零方差）。"""
    rng = np.random.default_rng(seed)
    data = rng.normal(0.0, 0.01, size=(n, 3))
    idx = pd.bdate_range(end="2026-10-30", periods=n)
    frame = pd.DataFrame(data, index=idx, columns=COLS)
    if zero_var:
        frame[zero_var] = 0.0
    return frame


def test_evidence_fields_and_available_date():
    ctx = si.build_state_context(AS_OF)
    tactical = ctx["tactical"]
    assert tactical["status"] == "ok"
    assert [e["name"] for e in tactical["evidence"]] == list(si.EVIDENCE_NAMES)
    for item in tactical["evidence"]:
        assert item["unit"] == "ratio"
        assert item["observation_date"] == AS_OF
        assert item["available_date"] == AS_OF
        assert item["source"].startswith("data/unified_returns.xlsx#sha256:")
        assert np.isfinite(item["value"])
    assert "state" not in tactical


def test_ratio_scale_and_sanity():
    values = {e["name"]: e["value"]
              for e in si.compute_evidence(AS_OF)["evidence"]}
    assert -1.0 < values["mom_60d"] < 1.0
    assert -1.0 < values["ma_gap_120d"]
    assert 0.0 <= values["vol_20d_ann"] < 5.0
    assert -1.0 <= values["corr_60d_stock_bond"] <= 1.0
    assert -1.0 <= values["corr_60d_stock_gold"] <= 1.0


def test_window_insufficient_raises():
    with pytest.raises(ValueError):
        si.compute_evidence("2013-08-01")


def test_strategic_is_missing_placeholder():
    assert si.build_state_context(AS_OF)["strategic"]["status"] == "missing"


def test_zero_variance_drops_evidence_and_marks_partial():
    """零方差资产使相关系数无定义：对应两项剔除，status 降级 partial。"""
    rets = _synthetic(zero_var=si.STOCK)
    tactical = si.build_evidence(rets, AS_OF, "synthetic#sha256:test")
    names = [e["name"] for e in tactical["evidence"]]
    assert "corr_60d_stock_bond" not in names
    assert "corr_60d_stock_gold" not in names
    assert tactical["status"] == "partial"
    assert len(tactical["evidence"]) == len(si.EVIDENCE_NAMES) - 2
    for item in tactical["evidence"]:
        assert np.isfinite(item["value"])


def test_all_invalid_marks_missing_with_empty_evidence():
    """全部指标失去定义时，status=missing 且 evidence 为空列表。"""
    rets = _synthetic()
    rets[si.STOCK] = np.nan          # 五项指标全部无法定义
    with np.errstate(all="ignore"):
        tactical = si.build_evidence(rets, AS_OF, "synthetic#sha256:test")
    assert tactical["status"] == "missing"
    assert tactical["evidence"] == []
    assert si.dumps_context({"as_of_date": AS_OF, "tactical": tactical})


def test_json_serializable_with_allow_nan_false():
    text = si.dumps_context(si.build_state_context(AS_OF), decimals=6)
    json.loads(text, parse_constant=lambda c: (_ for _ in ()).throw(
        ValueError(f"非标准 JSON 常量: {c}")))
    assert "Infinity" not in text and "NaN" not in text
