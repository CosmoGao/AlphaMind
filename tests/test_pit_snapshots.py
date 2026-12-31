from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from alphamind import cli
from alphamind.db.models import (
    DecisionSnapshot,
    FundamentalFact,
    IngestionRun,
    ModelRuntime,
    SnapshotItem,
)
from alphamind.domain import pit
from alphamind.domain.synthetic import T1, T2, digest, seed
from alphamind.llm.service import verify_models

API = "/api/v1/snapshots"


def test_dual_listing_and_duplicate(client, db):
    assert client.post(API + "/seed").json() == {"rows_inserted": 8, "rows_skipped_duplicate": 0}
    assert client.post(API + "/seed").json() == {"rows_inserted": 0, "rows_skipped_duplicate": 8}
    assert db.scalar(select(func.sum(IngestionRun.rows_skipped_duplicate))) == 8
    hk, cn, us = [pit.as_of(db, m, T1)["items"][0] for m in ("HK", "CN_A", "US")]
    assert hk["facts"] == cn["facts"] and hk["issuer_id"] == cn["issuer_id"] != us["issuer_id"]
    for field in ["security_id", "currency", "lot_size", "latest_bar_id", "close"]:
        assert len({item[field] for item in (hk, cn, us)}) == 3


def test_freeze_before_later_import(client, db):
    assert client.post(API + "/seed?phase=later").status_code == 409
    client.post(API + "/seed")

    def freeze(t):
        return client.post(API + "/freeze", json={"market": "HK", "cutoff": t.isoformat()}).json()

    def lookup(t):
        return client.get(API + "/as-of", params={"market": "HK", "as_of": t.isoformat()}).json()

    old = freeze(T1)
    snapshot_id = old.pop("id")
    assert old == lookup(T1)
    assert client.post(API + "/seed?phase=later").json()["rows_inserted"] == 2
    assert client.post(API + "/seed?phase=later").json()["rows_inserted"] == 0
    assert old == client.get(f"{API}/{snapshot_id}").json() == lookup(T1)
    assert freeze(T1) == {"id": snapshot_id, **old}
    v1 = old["items"][0]["facts"][0]
    assert v1["revision_no"] == 1 and Decimal(v1["value"]) == 100
    assert not lookup(T1 - timedelta(seconds=1))["items"][0]["facts"]
    assert lookup(T2 - timedelta(seconds=1))["items"][0]["facts"][0] == v1
    new = freeze(T2)
    assert old["snapshot_digest"] != new["snapshot_digest"]
    v2, future = new["items"][0]["facts"]
    assert future["period"] == "2025Q1"
    assert v2["period"] == v1["period"] and v2["revision_no"] == 2 and Decimal(v2["value"]) == 125
    assert v2["supersedes_id"] == v1["id"]
    assert db.get(FundamentalFact, v1["id"]).metric_value == 100
    assert client.post(f"{API}/{snapshot_id}/baseline").json()["scores"]
    assert (
        client.post(
            API + "/freeze", json={"market": "HK", "cutoff": "2025-04-04T22:00:00"}
        ).status_code
        == 422
    )


def test_all_models_off(db):
    verify_models(db)
    for runtime in db.scalars(select(ModelRuntime)):
        runtime.is_enabled = False
    db.flush()
    seed(db)
    current = pit.freeze(db, "US", T1)
    assert len({pit.baseline(db, current)["result_digest"] for _ in range(4)}) == 1
    assert pit.verify_pit(db)["old_unchanged"]


@pytest.mark.parametrize(
    "table",
    [
        "market_bars",
        "corporate_actions",
        "fundamental_facts",
        "decision_snapshots",
        "decision_snapshot_items",
        "baseline_runs",
    ],
)
@pytest.mark.parametrize(
    "operation", ["DELETE FROM {}", "UPDATE {} SET id=id", "TRUNCATE {} CASCADE"]
)
def test_immutable(db, table, operation):
    seed(db)
    pit.baseline(db, pit.freeze(db, "HK", T1))
    with pytest.raises(DBAPIError, match="immutable history"), db.begin_nested():
        db.execute(text(operation.format(table)))


def test_publication_guard(db):
    seed(db)
    with pytest.raises(IntegrityError), db.begin_nested():
        db.execute(
            text(
                "INSERT INTO fundamental_facts SELECT (jsonb_populate_record(NULL::fundamental_facts,"
                "to_jsonb(f) || jsonb_build_object('id',-1,'metric_code','new','record_hash',repeat('0',64),"
                "'available_at',published_at-interval '1 second'))).* FROM fundamental_facts f LIMIT 1"
            )
        )


def test_cannot_append_to_frozen_snapshot(db):
    seed(db)
    frozen = pit.freeze(db, "HK", T1)
    with pytest.raises(DBAPIError, match="snapshot full"), db.begin_nested():
        db.execute(
            text("""
            INSERT INTO decision_snapshot_items
              (snapshot_id, security_id, issuer_id, selected_fundamental_ids, item_digest)
            SELECT :frozen, id, issuer_id, '[]', repeat('0', 64) FROM securities WHERE market='US'
        """),
            {"frozen": frozen},
        )
    assert pit.read_snapshot(db, frozen) == pit.as_of(db, "HK", T1)


def freeze_request(client, market, cutoff):
    return client.post(API + "/freeze", json={"market": market, "cutoff": cutoff.isoformat()})


def test_out_of_order_freeze_then_recover(client, db):
    missing = freeze_request(client, "HK", T1)
    assert missing.status_code == 409
    assert "phase=initial" in missing.json()["detail"]
    assert client.post(API + "/seed").is_success
    old = freeze_request(client, "HK", T1).json()
    for market in ("HK", "CN_A"):
        early = freeze_request(client, market, T2)
        assert early.status_code == 409
        assert early.json()["code"] == "missing_batch"
        assert "phase=later" in early.json()["detail"]
    assert db.scalar(select(func.count()).select_from(DecisionSnapshot)) == 1
    assert db.scalar(select(func.count()).select_from(SnapshotItem)) == 1
    assert freeze_request(client, "US", T2).is_success
    assert client.post(API + "/seed?phase=later").json()["rows_inserted"] == 2
    for market in ("HK", "CN_A"):
        new = freeze_request(client, market, T2).json()
        assert new == freeze_request(client, market, T2).json()
        facts = new["items"][0]["facts"]
        assert [Decimal(f["value"]) for f in facts] == [125, 80]
        assert facts[0]["supersedes_id"] == old["items"][0]["facts"][0]["id"]
        assert new["snapshot_digest"] == pit.as_of(db, market, T2)["snapshot_digest"]
    for _ in range(2):
        assert client.post(API + "/verify").json()["old_unchanged"]
    assert freeze_request(client, "HK", T1).json() == old


def test_later_batch_required_at_first_visible_row(client):
    client.post(API + "/seed")
    first = T2 - timedelta(hours=12)
    before = first - timedelta(microseconds=1)
    previous = freeze_request(client, "CN_A", before).json()
    assert freeze_request(client, "CN_A", first).status_code == 409
    client.post(API + "/seed?phase=later")
    assert freeze_request(client, "CN_A", before).json() == previous
    current = freeze_request(client, "CN_A", first).json()
    assert [Decimal(f["value"]) for f in current["items"][0]["facts"]] == [100, 80]


def test_legacy_conflict_keeps_frozen_data(client, db, monkeypatch, capsys):
    # 模拟旧版在第二批到达前写入的冻结记录，不修改任何历史行。
    seed(db)
    original = pit.as_of(db, "HK", T2)
    item = original["items"][0]
    legacy = DecisionSnapshot(
        snapshot_key=digest([pit.UNIVERSE, "HK", T2]),
        market="HK",
        decision_cutoff_at=T2,
        universe_definition_version=pit.UNIVERSE,
        item_count=1,
        snapshot_digest=original["snapshot_digest"],
        is_synthetic=True,
    )
    db.add(legacy)
    db.flush()
    db.add(
        SnapshotItem(
            snapshot_id=legacy.id,
            security_id=item["security_id"],
            issuer_id=item["issuer_id"],
            latest_bar_id=item["latest_bar_id"],
            selected_fundamental_ids=[f["id"] for f in item["facts"]],
            item_digest=item["item_digest"],
        )
    )
    db.flush()
    assert freeze_request(client, "HK", T2).status_code == 409
    seed(db, "later")
    assert pit.as_of(db, "HK", T2)["snapshot_digest"] != original["snapshot_digest"]
    for response in (
        freeze_request(client, "HK", T2),
        client.post(API + "/verify"),
        client.post(API + "/verify"),
        client.post(f"{API}/{legacy.id}/baseline"),
    ):
        assert response.status_code == 409
        assert response.json()["code"] == "snapshot_conflict"
        assert f"{API}/{legacy.id}" in response.json()["detail"]
        assert "verify_compose_e2e.sh" in response.json()["detail"]
    monkeypatch.setattr(cli, "engine", lambda: db.bind)
    monkeypatch.setattr("sys.argv", ["alphamind", "verify-pit"])
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 1
    stderr = capsys.readouterr().err
    assert "snapshot_conflict" in stderr and "Traceback" not in stderr
    assert client.get(f"{API}/{legacy.id}").json() == original
    assert db.scalar(select(func.count()).select_from(DecisionSnapshot)) == 1
