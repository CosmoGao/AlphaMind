"""固定合成发行人和三个独立证券，用于离线交换契约验证。"""

from .contracts import CURRENCIES, ZONES, Kind, Market


def example(market: Market, kind: Kind) -> dict[str, object]:
    original: dict[str, object] = {
        "issuer_id": "SYN-ISSUER",
        "source_symbol": f"SYN-{market}",
        "published_at": "2024-03-15T21:00:00Z",
        "available_at": "2024-03-15T21:30:00Z",
        "collected_at": "2024-03-16T02:00:00Z",
        "revision_no": 1,
        "source_version": "v1",
        "supersedes": None,
        "evidence_id": "synthetic-1",
    }
    if kind == "daily":
        original.update(
            security_id=f"SYN-LISTING-{market}",
            currency=CURRENCIES[market],
            trade_date="2024-03-15",
            adjustment="raw",
            range_session="full",
            open="2",
            high="3",
            low="1",
            close="2.5",
            volume=100,
        )
    else:
        original.update(
            period_start="2023-01-01",
            period_end="2023-12-31",
            metric_code="revenue",
            currency="USD" if market == "US" else "CNY",
            unit="currency",
            value="123.50",
        )
    correction = {
        **original,
        "published_at": "2024-04-01T21:00:00Z",
        "available_at": "2024-04-01T21:30:00Z",
        "collected_at": "2024-04-02T02:00:00Z",
        "revision_no": 2,
        "source_version": "v2",
        "supersedes": "v1",
        "evidence_id": "synthetic-2",
        ("close" if kind == "daily" else "value"): "2.7" if kind == "daily" else "120",
    }
    return {
        "schema_version": "v1",
        "source_key": "synthetic",
        "market": market,
        "kind": kind,
        "timezone": ZONES[market],
        "layout": "standard",
        "row_count": 2,
        "records": [original, correction],
    }
