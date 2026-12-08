from ui_data import archive_status, grouped_records, load_formal_metadata, load_offline_snapshot


def test_offline_archive_is_read_only_and_complete():
    snapshot = load_offline_snapshot()
    assert snapshot.mode in {"offline", "formal_assembled"}
    assert snapshot.summary["api_called"] is False or snapshot.mode == "formal_assembled"
    assert len(snapshot.records) == snapshot.summary["decisions"]
    assert len(snapshot.records) in {12, 540}
    assert all(record["no_lookahead"] is True for record in snapshot.records)


def test_a_to_d_records_are_isolated():
    grouped = grouped_records(load_offline_snapshot())
    assert set(grouped) == {"A", "B", "C", "D"}
    expected = 135 if len(grouped["A"]) == 135 else 3
    assert all(len(records) == expected for records in grouped.values())


def test_formal_numbers_come_from_archive():
    audit = load_formal_metadata()
    assert audit["matrix"]["rows"] == 3236
    assert audit["backtest_window"]["n_monthly_signals"] == 135


def test_archive_status_does_not_claim_missing_batches():
    statuses = {item["batch"]: item["status"] for item in archive_status()}
    assert statuses["修订批次"] == "unknown"
    assert statuses["消融批次"] == "unknown"
