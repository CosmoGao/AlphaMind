import json
from unittest.mock import MagicMock

import pytest

from alphamind.sources import probe
from alphamind.sources.__main__ import main
from alphamind.sources.common import SourceError


@pytest.fixture(autouse=True)
def connection(monkeypatch):
    factory = MagicMock()
    monkeypatch.setattr(probe, "HTTPSConnection", factory)
    return factory


@pytest.fixture
def response(connection):
    result = connection.return_value.getresponse.return_value.__enter__.return_value
    result.status = 200
    result.length = None
    result.read.return_value = financials()
    return result


def financials(**updates):
    data = {"CERT": 14, "REPDTE": "20000331", "ASSET": 123, "ID": "private-marker"}
    return json.dumps({"data": [{"data": data | updates}]}).encode()


def test_offline_matrix(connection, capsys):
    assert main([]) == 0
    reports = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert {(r["market"], r["kind"]) for r in reports} == {
        (m, k) for m in ("US", "HK", "CN_A") for k in ("daily", "fact")
    }
    assert all(
        r["mode"] == "synthetic" and r["rows"] == 2 and r["retain"] is False for r in reports
    )
    connection.assert_not_called()


@pytest.mark.parametrize(
    "args",
    [
        ["--live"],
        ["--li", "fdic"],
        ["--live", "sec"],
        ["--live", "fdic", "private-marker"],
        ["--file", "private-marker", "--live", "fdic"],
        ["--market", "private-marker"],
        ["--sample", "--file", "private-marker"],
    ],
)
def test_fail_closed(args, connection, capsys):
    assert main(args) == 2
    assert capsys.readouterr().err == "invalid_arguments\n"
    with pytest.raises(SourceError, match="access_denied"):
        probe.probe("unknown")
    connection.assert_not_called()


def test_fdic_one_request_summary(connection, response, capsys):
    assert main(["--live", "fdic"]) == 0
    connection.assert_called_once_with("api.fdic.gov", timeout=10)
    client = connection.return_value
    client.request.assert_called_once_with(
        "GET", probe.FDIC_PATH, headers={"Accept": "application/json"}
    )
    assert "limit=1" in probe.FDIC_PATH
    response.read.assert_called_once_with(probe.MAX_BYTES + 1)
    client.close.assert_called_once()
    out = json.loads(capsys.readouterr().out)
    assert out.pop("collected_at").endswith("+00:00")
    assert out == {
        "mode": "probe",
        "source": "fdic_bankfind_financials",
        "market": "US",
        "kind": "fact",
        "rows": 1,
        "retain": False,
        "published_at": None,
        "available_at": None,
    }


@pytest.mark.parametrize(
    ("body", "code"),
    [
        (b'{"data":[]}', "invalid_payload"),
        (b'{"data":[{"data":{}}]}', "invalid_columns"),
        (financials(NEW="private-marker"), "invalid_columns"),
        (financials(CERT=1), "invalid_payload"),
        (financials(REPDTE="99990331"), "invalid_date"),
        (financials(REPDTE="20240229"), "invalid_date"),
        (financials(ASSET=True), "invalid_amount"),
        (financials(ASSET=None), "invalid_amount"),
        (financials().replace(b'"CERT"', b'"CERT":14,"CERT"'), "duplicate_key"),
        (financials()[:-1] + b',"error":"private-marker"}', "provider_message"),
        (b'{"message":"rate limit private-marker"}', "rate_limited"),
        (b'{"data":[{}],"data":[]}', "duplicate_key"),
        (b"<html>private-marker</html>", "invalid_json"),
    ],
)
def test_financial_rejection(connection, response, capsys, body, code):
    response.read.return_value = body
    assert main(["--live", "fdic"]) == 1
    logged = capsys.readouterr()
    assert not logged.out and logged.err == code + "\n"
    connection.return_value.request.assert_called_once()


@pytest.mark.parametrize(
    ("status", "code"),
    [(429, "rate_limited"), (403, "access_denied"), (302, "http_error"), (200, "transport_error")],
)
def test_no_retry_or_partial_data(connection, response, capsys, status, code):
    response.status = status
    response.length = len(financials()) + 1
    assert main(["--live", "fdic"]) == 1
    logged = capsys.readouterr()
    assert not logged.out and logged.err == code + "\n"
    if status != 200:
        response.read.assert_not_called()
    connection.return_value.request.assert_called_once()
    connection.return_value.close.assert_called_once()


@pytest.mark.parametrize("zone", ["US/Eastern", "Asia/Shanghai"])
def test_daily_probe_timezone(connection, response, capsys, zone):
    response.read.return_value = json.dumps(
        {
            "Meta Data": {"2. Symbol": "IBM", "5. Time Zone": zone},
            "Time Series (Daily)": {
                "2000-01-03": {
                    "1. open": "2",
                    "2. high": "3",
                    "3. low": "1",
                    "4. close": "2.5",
                    "5. volume": "123",
                }
            },
        }
    ).encode()
    if zone == "US/Eastern":
        assert main(["--live", "alpha-daily"]) == 0
        result = json.loads(capsys.readouterr().out)
        assert result["kind"] == "daily" and result["rows"] == 1 and not result["retain"]
    else:
        assert main(["--live", "alpha-daily"]) == 1
        assert capsys.readouterr().err == "invalid_payload\n"
    connection.return_value.request.assert_called_once()
