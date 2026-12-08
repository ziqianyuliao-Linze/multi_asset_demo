# Stage 7 data interface

The Streamlit layer is a read-only consumer of the research artifacts. It does
not mutate `data/`, `stage3/`, `results/`, or formal experiment logs.

| UI need | Source | Key fields |
|---|---|---|
| Overview | `audit/macro_coverage/coverage_audit.json` | matrix rows, formal signal window |
| Offline replay | `stage3/examples/multiperiod_3m_2026/*.json` | group, signal/trade dates, decision, budget, weights, solver, feedback |
| Single-date risk | `stage3/examples/single_date_2026-10-30/group_*.json` | feedback, drawdown, CVaR, concentration |
| Baseline metrics | `results/**/metrics_*.json` | discovered only when present |

All dates are interpreted as `signal_date` for information availability and
`trade_date` for execution. The adapter exposes `no_lookahead` and
`api_called` in the workbench so a reviewer can inspect the evidence directly.
