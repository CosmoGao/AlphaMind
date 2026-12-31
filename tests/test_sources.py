"""只用内置样例和合成供应方选列，校验源文件与授权边界。"""

import json
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from alphamind.sources.__main__ import main
from alphamind.sources.common import SourceError
from alphamind.sources.contracts import Daily, Fact, Grant, instant
from alphamind.sources.examples import example
from alphamind.sources.files import MAX_FILE_BYTES, check_file, read_for_storage, synthetic_batch


def local(market="US", kind="daily"):
    return {**example(market, kind), "source_key": "local-test"}


def grant(
    market="US",
    kind="daily",
    source="local-test",
    validate=True,
    retain=True,
    data_class="verified_real",
):
    # 仅模拟外部台账的授权决定，输入始终由合成样例生成。
    return Grant(
        source_key=source,
        market=market,
        kind=kind,
        evidence_id="offline-proof",
        data_class=data_class,
        can_validate=validate,
        can_retain=retain,
    )


def write(tmp_path, payload):
    path = tmp_path / "private-marker.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


@pytest.mark.parametrize("market", ["US", "HK", "CN_A"])
@pytest.mark.parametrize("kind", ["daily", "fact"])
def test_standard_round_trip_visible_revision(tmp_path, market, kind, capsys):
    args = ["--market", market, "--kind", kind]
    assert main([*args, "--sample"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload == example(market, kind)
    path = write(tmp_path, payload)
    assert main([*args, "--file", str(path), "--as-of", "2024-04-01T21:29:59Z"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "market": market,
        "kind": kind,
        "mode": "synthetic",
        "data_class": "synthetic",
        "rows": 2,
        "revisions": 1,
        "visible": 1,
        "visible_revisions": 0,
        "retain": False,
    }
    payload = local(market, kind)
    payload["records"].reverse()
    accepted = grant(market, kind)
    batch = read_for_storage(write(tmp_path, payload), accepted)
    assert read_for_storage(path, accepted) == batch
    assert (
        not batch.grant.can_display
        and not batch.grant.can_derive
        and not batch.grant.can_redistribute
    )
    assert batch.as_of(instant("2024-03-15T21:29:59Z")) == ()
    # 美东夏令时与亚洲次日指向同一截止时刻。补采时刻不能替代当时的可用时刻。
    (old,) = batch.as_of(instant("2024-04-01T17:15:00-04:00"))
    assert (old,) == batch.as_of(instant("2024-04-02T05:15:00+08:00"))
    (latest,) = batch.as_of(instant("2024-04-01T21:30:00Z"))
    assert latest.revision_no == 2 and latest.supersedes == old.source_version == "v1"
    assert latest.published_at.tzinfo == UTC and old.issuer_id == latest.issuer_id
    if kind == "daily":
        assert (
            isinstance(old, Daily)
            and old.close == Decimal("2.5")
            and latest.close == Decimal("2.7")
        )
        assert market in old.security_id
    else:
        assert isinstance(old, Fact) and old.value == Decimal("123.50") and latest.value == 120
        assert (old.issuer_id, old.currency) == ("SYN-ISSUER", "USD" if market == "US" else "CNY")
        assert not hasattr(old, "security_id")
    with pytest.raises(SourceError, match="invalid_time"):
        batch.as_of(datetime(2024, 4, 1))


@pytest.mark.parametrize(
    "source", ["synthetic", "alpha_vantage_daily_demo", "fdic_bankfind_financials", "unreviewed"]
)
def test_no_probe_or_synthetic_promotion(tmp_path, source):
    path = write(tmp_path, {**local(), "source_key": source})
    with pytest.raises(SourceError, match="retention_denied"):
        read_for_storage(path, grant(source=source))


def test_rights_checked_separately_and_before_file_access(tmp_path):
    path = tmp_path / "absent"
    with pytest.raises(SourceError, match="retention_denied"):
        read_for_storage(path, grant(retain=False))
    with pytest.raises(SourceError, match="access_denied"):
        read_for_storage(path, grant(validate=False))
    with pytest.raises(ValidationError):
        grant(retain="false")
    path = write(tmp_path, local())
    assert check_file(path, grant(retain=False))["rows"] == 2
    for wrong in [grant("CN_A"), grant(kind="fact"), grant(source="local-other")]:
        with pytest.raises(SourceError, match="scope_mismatch"):
            read_for_storage(path, wrong)
    with pytest.raises(SourceError, match="invalid_columns"):
        read_for_storage(write(tmp_path, {**local(), "can_retain": True}), grant())


def test_check_does_not_print_file_data_or_untrusted_errors(tmp_path, capsys):
    payload = local()
    payload["records"][0]["evidence_id"] = "private-marker"
    path = write(tmp_path, payload)
    args = ["--market", "US", "--kind", "daily", "--file", str(path)]
    assert main(args) == 1
    assert capsys.readouterr().err == "scope_mismatch\n"
    args += ["--authorized-source", "local-test"]
    assert main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert (
        result["mode"] == "local_check"
        and result["data_class"] == "pending_authorization"
        and not result["retain"]
        and "private-marker" not in str(result)
    )
    payload["records"][1]["volume"] = "private-marker"
    write(tmp_path, payload)
    assert main(args) == 1
    captured = capsys.readouterr()
    assert captured.err == "invalid_columns\n" and not captured.out


@pytest.mark.parametrize(
    ("data", "category"),
    [
        (b'{"x":1,"x":2}', "duplicate_key"),
        (b'{"x":NaN}', "invalid_json"),
        (b'{"x":1e9999999999999999999999}', "invalid_json"),
        (b'{"x":[{}', "invalid_json"),
        (b"\xff", "invalid_json"),
        (b"[]", "invalid_payload"),
    ],
)
def test_malformed_local_file(tmp_path, data, category):
    path = tmp_path / "batch"
    path.write_bytes(data)
    with pytest.raises(SourceError, match=category):
        read_for_storage(path, grant())


def test_incomplete_or_oversize_batch(tmp_path):
    payload = local()
    payload["records"].pop()
    path = write(tmp_path, payload)
    with pytest.raises(SourceError, match="count_mismatch"):
        read_for_storage(path, grant())
    with path.open("wb") as file:
        file.truncate(MAX_FILE_BYTES + 1)
    with pytest.raises(SourceError, match="file_too_large"):
        read_for_storage(path, grant())


@pytest.mark.parametrize(
    ("change", "category"),
    [
        ({"revision_no": 3}, "invalid_revision"),
        ({"supersedes": "v0"}, "invalid_revision"),
        ({"supersedes": None}, "invalid_revision"),
        ({"source_version": "v1"}, "duplicate_record"),
        ({"revision_no": 1, "supersedes": None}, "duplicate_record"),
        ({"issuer_id": "other"}, "identity_conflict"),
        ({"trade_date": "2024-03-18"}, "invalid_revision"),
        ({"published_at": "2024-03-14T18:00:00Z"}, "invalid_date"),
        ({"published_at": "2024-03-15T20:00:00Z"}, "invalid_revision"),
        ({"available_at": "2024-03-31T22:00:00Z"}, "invalid_time"),
        ({"collected_at": "2024-03-15T22:00:00Z"}, "invalid_time"),
        ({"collected_at": "9999-12-31T22:00:00Z"}, "invalid_time"),
        ({"available_at": "2024-04-01T21:30:00"}, "invalid_time"),
        ({"available_at": "2024-04-01T21:30:00-00:00"}, "invalid_time"),
        ({"available_at": "2024-04-01T21:30:00+14:01"}, "invalid_time"),
        ({"currency": "CNY"}, "market_mismatch"),
        ({"adjustment": "adjusted"}, "invalid_columns"),
        ({"close": "3.0000000001"}, "invalid_price"),
        ({"low": "0"}, "invalid_price"),
        ({"volume": True}, "invalid_columns"),
        ({"volume": None}, "invalid_columns"),
        ({"open": 1.2}, "invalid_amount"),
        ({"high": "NaN"}, "invalid_amount"),
        ({"extra": "unknown"}, "invalid_columns"),
    ],
)
def test_reject_bad_row_as_whole(tmp_path, change, category):
    payload = local()
    payload["records"][1].update(change)
    with pytest.raises(SourceError, match=category):
        read_for_storage(write(tmp_path, payload), grant())


def test_local_calendar_and_dst(tmp_path):
    payload = local()
    row = payload["records"][0]
    row["published_at"] = "2024-03-15T03:59:59Z"
    with pytest.raises(SourceError, match="invalid_date"):
        read_for_storage(write(tmp_path, payload), grant())
    row["published_at"] = "2024-03-15T04:00:00Z"
    with pytest.raises(SourceError, match="before_close"):
        read_for_storage(write(tmp_path, payload), grant())
    row["published_at"] = "2024-03-15T20:00:00Z"
    assert read_for_storage(write(tmp_path, payload), grant()).records
    payload["timezone"] = "Asia/Shanghai"
    with pytest.raises(SourceError, match="market_mismatch"):
        read_for_storage(write(tmp_path, payload), grant())


@pytest.mark.parametrize(
    "change",
    [
        {"value": None},
        {"unit": "thousands"},
        {"period_start": None},
        {"period_start": "2024-01-01"},
        {"metric_code": "assets"},
        {"security_id": "unexpected"},
    ],
)
def test_bad_fact(tmp_path, change):
    payload = local("HK", "fact")
    payload["records"][0].update(change)
    with pytest.raises(SourceError):
        read_for_storage(write(tmp_path, payload), grant("HK", "fact"))


def test_missing_not_zero(tmp_path):
    payload = local("HK", "fact")
    row = payload["records"][0]
    del row["value"]
    with pytest.raises(SourceError, match="invalid_columns"):
        read_for_storage(write(tmp_path, payload), grant("HK", "fact"))
    row["value"] = "0"
    batch = read_for_storage(write(tmp_path, payload), grant("HK", "fact"))
    assert batch.records[0].value == 0


def projected(market, kind):
    payload = local(market, kind)
    payload["row_count"] = 1
    payload["records"].pop()
    row = payload["records"][0]
    del row["currency"]
    if kind == "daily":
        for key in ("open", "high", "low", "close", "volume", "range_session", "adjustment"):
            del row[key]
        if market == "US":
            payload["layout"] = "alpha_daily"
            row["fields"] = {
                "1. open": "2",
                "2. high": "3",
                "3. low": "1",
                "4. close": "2.5",
                "5. volume": "123",
            }
        else:
            del row["trade_date"], row["source_symbol"]
            payload["layout"] = "hk_daily" if market == "HK" else "daily"
            row["fields"] = {
                "ts_code": "00000.HK" if market == "HK" else "000000.SZ",
                "trade_date": "20240315",
                "open": "4" if market == "HK" else "2",
                "high": "3",
                "low": "1",
                "close": "2.5",
                "vol": "123" if market == "HK" else "1.23",
            }
    else:
        for key in ("source_symbol", "metric_code", "period_end", "unit", "value"):
            del row[key]
        if market == "US":
            del row["period_start"], row["source_version"]
            payload["layout"] = "sec_revenues"
            row["fields"] = {
                "cik": "0000000000",
                "taxonomy": "us-gaap",
                "tag": "Revenues",
                "unit": "USD",
                "start": "2023-01-01",
                "end": "2023-12-31",
                "val": "123.50",
                "accn": "0000000000-00-000000",
                "form": "10-K",
            }
        elif market == "HK":
            payload["layout"] = "hk_income"
            row["fields"] = {
                "ts_code": "00000.HK",
                "end_date": "20231231",
                "ind_name": "营业额",
                "ind_value": "123.50",
            }
        else:
            payload["layout"] = "income"
            row["fields"] = {
                "ts_code": "000000.SZ",
                "end_date": "20231231",
                "report_type": "1",
                "revenue": "123.50",
            }
    return payload


@pytest.mark.parametrize("market", ["US", "HK", "CN_A"])
@pytest.mark.parametrize("kind", ["daily", "fact"])
def test_provider_projections(tmp_path, market, kind):
    payload = projected(market, kind)
    batch = read_for_storage(write(tmp_path, payload), grant(market, kind))
    (row,) = batch.records
    if kind == "daily":
        assert row.volume == 123 and row.close == Decimal("2.5")
        assert row.trade_date.isoformat() == "2024-03-15"
        if market == "HK":
            assert row.open > row.high and row.range_session == "continuous"
    else:
        assert row.value == Decimal("123.50") and row.metric_code == "revenue"
        assert row.period_end.isoformat() == "2023-12-31"
        if market == "US":
            assert row.source_version == payload["records"][0]["fields"]["accn"]
    fields = payload["records"][0]["fields"]
    fields["renamed"] = fields.pop(next(iter(fields)))
    with pytest.raises(SourceError):
        read_for_storage(write(tmp_path, payload), grant(market, kind))


@pytest.mark.parametrize(
    ("market", "kind", "change"),
    [
        ("HK", "daily", {"vol": "0.1"}),
        ("CN_A", "daily", {"vol": "0.001"}),
        ("CN_A", "daily", {"ts_code": "00000.HK"}),
        ("HK", "daily", {"trade_date": "20240230"}),
        ("CN_A", "fact", {"report_type": "4"}),
        ("HK", "fact", {"ind_name": "其他"}),
        ("US", "fact", {"unit": "CNY"}),
        ("US", "fact", {"tag": "Assets"}),
        ("US", "daily", {"5. volume": None}),
    ],
)
def test_provider_drift(tmp_path, market, kind, change):
    payload = projected(market, kind)
    payload["records"][0]["fields"].update(change)
    with pytest.raises(SourceError):
        read_for_storage(write(tmp_path, payload), grant(market, kind))


def test_mapped_columns_cannot_be_overridden(tmp_path):
    payload = projected("HK", "fact")
    payload["records"][0]["currency"] = "USD"
    with pytest.raises(SourceError, match="invalid_columns"):
        read_for_storage(write(tmp_path, payload), grant("HK", "fact"))


def test_delayed_use_after_collection(tmp_path):
    payload = local()
    payload["records"][1]["available_at"] = "2024-04-02T22:00:00Z"
    path = write(tmp_path, payload)
    accepted = grant()
    before = check_file(path, accepted, instant("2024-04-02T21:59:59Z"))
    after = check_file(path, accepted, instant("2024-04-02T22:00:00Z"))
    assert before["visible_revisions"] == 0 and after["visible_revisions"] == 1


def test_interleaved_corrections_are_independent(tmp_path):
    payload = local("CN_A", "fact")
    first, second = payload["records"]
    payload["records"] = [
        second,
        first | {"metric_code": "assets", "period_start": None},
        first,
        first | {"period_start": "2023-10-01"},
    ]
    payload["row_count"] = 4
    accepted = grant("CN_A", "fact")
    batch = read_for_storage(write(tmp_path, payload), accepted)
    payload["records"].reverse()
    assert batch == read_for_storage(write(tmp_path, payload), accepted)
    latest = batch.as_of(instant("2024-04-03T00:00:00Z"))
    assert [r.revision_no for r in latest] == [1, 2, 1]


def test_sec_amendment_cannot_replace_unseen_original(tmp_path):
    payload = projected("US", "fact")
    original = payload["records"][0]
    original["fields"]["form"] = "10-K/A"
    with pytest.raises(SourceError, match="invalid_revision"):
        read_for_storage(write(tmp_path, payload), grant("US", "fact"))
    original["fields"]["form"] = "10-K"
    correction = original | {
        "revision_no": 2,
        "supersedes": original["fields"]["accn"],
        "fields": original["fields"]
        | {"form": "10-K/A", "val": "122", "accn": "0000000000-00-000001"},
        "published_at": "2024-03-18T20:00:00Z",
        "available_at": "2024-03-18T21:00:00Z",
        "collected_at": "2024-03-19T00:00:00Z",
        "evidence_id": "synthetic-2",
    }
    payload["records"].append(correction)
    payload["row_count"] = 2
    batch = read_for_storage(write(tmp_path, payload), grant("US", "fact"))
    assert batch.as_of(instant("2024-03-18T20:45:00Z"))[0].value == Decimal("123.50")
    assert batch.as_of(instant("2024-03-18T21:00:00Z"))[0].value == 122


@pytest.mark.parametrize(
    ("market", "close"),
    [
        ("US", "2024-03-15T16:00:00-04:00"),
        ("US", "2024-01-10T16:00:00-05:00"),
        ("HK", "2024-03-15T16:10:00+08:00"),
        ("CN_A", "2024-03-15T15:00:00+08:00"),
    ],
)
def test_publication_cannot_precede_local_close(tmp_path, market, close):
    payload = projected(market, "daily")
    row = payload["records"][0]
    if market == "US":
        row["trade_date"] = close[:10]
    cutoff = instant(close)
    just_before = cutoff - timedelta(microseconds=1)
    for early in [close[:10] + "T00:00:00" + close[-6:], just_before.isoformat()]:
        row["published_at"] = row["available_at"] = early
        with pytest.raises(SourceError, match="before_close"):
            read_for_storage(write(tmp_path, payload), grant(market))
    row["published_at"] = row["available_at"] = close
    batch = read_for_storage(write(tmp_path, payload), grant(market))
    assert not batch.as_of(just_before)
    assert batch.as_of(cutoff) == batch.records


@pytest.mark.parametrize(("market", "close"), [("US", "13:00:00-04:00"), ("HK", "12:10:00+08:00")])
def test_half_day_requires_external_calendar(tmp_path, market, close):
    payload = projected(market, "daily")
    row = payload["records"][0]
    row["published_at"] = row["available_at"] = f"2024-03-15T{close}"
    path = write(tmp_path, payload)
    with pytest.raises(SourceError, match="before_close"):
        check_file(path, grant(market))
    # 模拟外部日历，不声明实际交易日为半日市。
    dates = frozenset({date(2024, 3, 15)})
    assert check_file(path, grant(market), half_days=dates)["rows"] == 1
    assert len(read_for_storage(path, grant(market), half_days=dates).records) == 1
    row["published_at"] = (instant(row["published_at"]) - timedelta(seconds=1)).isoformat()
    with pytest.raises(SourceError, match="before_close"):
        read_for_storage(write(tmp_path, payload), grant(market), half_days=dates)


@pytest.mark.parametrize("market", ["US", "HK", "CN_A"])
@pytest.mark.parametrize("kind", ["daily", "fact"])
def test_source_identity_cannot_be_remapped(tmp_path, market, kind):
    payload = projected(market, kind)
    original = payload["records"][0]
    internal_id = "security_id" if kind == "daily" else "issuer_id"
    payload.update(records=[original, original | {internal_id: "SYN-OTHER"}], row_count=2)
    with pytest.raises(SourceError, match="identity_conflict"):
        read_for_storage(write(tmp_path, payload), grant(market, kind))


@pytest.mark.parametrize("other_listing", [True, False])
def test_source_identity_distinguishes_symbol_and_day(tmp_path, other_listing):
    payload = projected("HK", "daily")
    other = deepcopy(payload["records"][0])
    if other_listing:
        other["security_id"] = "SYN-OTHER"
        other["fields"]["ts_code"] = "99999.HK"
    else:
        other["fields"]["trade_date"] = "20240314"
    payload["records"].append(other)
    payload["row_count"] = 2
    batch = read_for_storage(write(tmp_path, payload), grant("HK"))
    assert len(batch.as_of(instant("2024-03-16T03:00:00Z"))) == 2


@pytest.mark.parametrize("kind", ["daily", "fact"])
def test_record_hash_canonical_content_and_scope(tmp_path, kind):
    payload = projected("US", kind)
    row = payload["records"][0]
    amount = "val" if kind == "fact" else "4. close"

    def digest():
        batch = read_for_storage(write(tmp_path, payload), grant("US", kind, payload["source_key"]))
        record = batch.records[0]
        assert record.record_hash == record.model_dump(mode="json")["record_hash"]
        return record.record_hash

    original = digest()
    assert len(original) == 64 and original == digest()
    row["fields"][amount] += "00"
    row["published_at"] = "2024-03-15T17:00:00-04:00"
    row["collected_at"] = "2024-03-17T02:00:00Z"
    assert original == digest()
    row["fields"][amount] = "2.55" if kind == "daily" else "123.55"
    changed = digest()
    assert changed != original
    payload["source_key"] = "local-other"
    assert changed != digest()


@pytest.mark.parametrize("data_class", ["synthetic", "pending_authorization", "probe_only"])
def test_classification_blocks_retention_even_with_flags(tmp_path, data_class):
    unverified = grant(data_class=data_class)
    assert unverified.can_retain and unverified.can_validate
    with pytest.raises(SourceError, match="retention_denied"):
        read_for_storage(tmp_path / "absent", unverified)


def test_automatic_access_is_independent_and_off_by_default(tmp_path):
    defaults = Grant(market="HK", kind="fact", source_key="local-test", evidence_id="offline-proof")
    assert defaults.data_class == "pending_authorization"
    assert not defaults.can_validate and not defaults.can_auto_access
    assert not grant().can_auto_access
    auto = Grant(**(defaults.model_dump() | {"can_auto_access": True}))
    with pytest.raises(SourceError, match="access_denied"):
        check_file(tmp_path / "absent", auto)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("data_class", "verified_real"),
        ("can_auto_access", True),
        ("record_hash", "0" * 64),
        ("half_days", ["2024-03-15"]),
    ],
)
def test_untrusted_file_cannot_declare_scope_or_hash(tmp_path, field, value):
    payload = local()
    for target in (payload, payload["records"][0]):
        target[field] = value
        with pytest.raises(SourceError, match="invalid_columns"):
            read_for_storage(write(tmp_path, payload), grant())
        del target[field]


def test_sec_cik_belongs_to_one_issuer_across_periods(tmp_path):
    payload = projected("US", "fact")
    other = deepcopy(payload["records"][0])
    other["fields"].update(start="2022-01-01", end="2022-12-31", accn="0000000000-00-000002")
    payload["records"].append(other)
    payload["row_count"] = 2
    accepted = grant("US", "fact")
    assert len(read_for_storage(write(tmp_path, payload), accepted).records) == 2
    other["issuer_id"] = "SYN-OTHER"
    with pytest.raises(SourceError, match="identity_conflict"):
        read_for_storage(write(tmp_path, payload), accepted)


def test_v1_record_hash_reference():
    # 以契约独立重算内置合成原版，防止序列化口径无意漂移。
    row = synthetic_batch("US", "fact").records[0]
    assert row.record_hash == "30299092bf5131469cd19cc92cd5d4bc58a2f985b4fd6db1afc81e2bf2e20c55"
