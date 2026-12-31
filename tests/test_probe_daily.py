import json
from datetime import UTC, date, datetime, timedelta
from http.client import HTTPResponse, IncompleteRead
from io import BytesIO
from unittest.mock import MagicMock

import pytest

from scripts import probe_daily as probe

SERIES = "Time Series (Daily)"
DAY = "2000-01-03"
BAR = {"1. open": "2", "2. high": "3", "3. low": "1", "4. close": "2.50", "5. volume": "0"}


def sample():
    return {
        "Meta Data": {"2. Symbol": "IBM", "3. Last Refreshed": "synthetic-marker"},
        SERIES: {DAY: BAR.copy(), "2000-01-04": BAR.copy()},
    }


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
    result.read.return_value = json.dumps(sample()).encode()
    return result


@pytest.mark.parametrize(
    ("args", "code"), [([], 0), (["--help"], 0), (["--li"], 2), (["--live", "synthetic-marker"], 2)]
)
def test_offline_by_default(args, code, connection, capsys):
    assert probe.main(args) == code
    connection.assert_not_called()
    assert "synthetic-marker" not in str(capsys.readouterr())


def test_one_request_only_returns_summary(connection, response, capsys):
    before = datetime.now(UTC)
    assert probe.main(["--live"]) == 0
    connection.assert_called_once_with("www.alphavantage.co", timeout=10)
    client = connection.return_value
    client.request.assert_called_once_with(
        "GET",
        "/query?function=TIME_SERIES_DAILY&symbol=IBM&apikey=demo",
        headers={"Accept": "application/json"},
    )
    client.close.assert_called_once()
    response.read.assert_called_once_with(probe.MAX_BYTES + 1)
    captured = capsys.readouterr()
    assert not captured.err
    summary = json.loads(captured.out)
    assert before <= datetime.fromisoformat(summary.pop("collected_at")) <= datetime.now(UTC)
    assert summary == {
        "source": "alpha_vantage_daily_demo",
        "rows": 2,
        "published_at": None,
        "available_at": None,
    }


def assert_failure(capsys, category):
    assert probe.main(["--live"]) == 1
    captured = capsys.readouterr()
    assert not captured.out
    assert captured.err.strip() == category


def set_http_response(connection, header, body):
    # 用标准库解析合成报文并实际读取到 EOF，不预设 read 的返回值或异常。
    sock = MagicMock()
    sock.makefile.return_value = BytesIO(b"HTTP/1.1 200 OK\r\n" + header + b"\r\n\r\n" + body)
    response = HTTPResponse(sock)
    response.begin()
    connection.return_value.getresponse.return_value = response


@pytest.mark.parametrize("mode", ["fixed", "close", "chunked", "at_limit"])
def test_complete_http_response(connection, capsys, mode):
    body = json.dumps(sample()).encode()
    if mode == "chunked":
        header = b"Transfer-Encoding: chunked"
        body = b"%x\r\n" % len(body) + body + b"\r\n0\r\n\r\n"
    elif mode == "close":
        header = b"Connection: close"
    else:
        if mode == "at_limit":
            body = body.ljust(probe.MAX_BYTES)
        header = b"Content-Length: %d" % len(body)
    set_http_response(connection, header, body)
    assert probe.main(["--live"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["rows"] == 2
    assert "synthetic-marker" not in captured.out
    assert not captured.err
    connection.return_value.request.assert_called_once()


@pytest.mark.parametrize(
    ("mode", "category"),
    [
        ("short_one", "transport_error"),
        ("short_oversize", "response_too_large"),
        ("missing_last_chunk", "transport_error"),
    ],
)
def test_incomplete_http_response_rejects_valid_json(connection, capsys, mode, category):
    body = json.dumps(sample()).encode()
    if mode == "missing_last_chunk":
        header = b"Transfer-Encoding: chunked"
        body = b"%x\r\n" % len(body) + body + b"\r\n"
    else:
        size = len(body) + 1 if mode == "short_one" else probe.MAX_BYTES + 1
        header = b"Content-Length: %d" % size
    set_http_response(connection, header, body)
    assert_failure(capsys, category)
    connection.return_value.request.assert_called_once()
    connection.return_value.close.assert_called_once()


def test_excessive_content_length_stops_before_read(response, capsys):
    response.length = probe.MAX_BYTES + 1
    assert_failure(capsys, "response_too_large")
    response.read.assert_not_called()


@pytest.mark.parametrize(
    ("status", "category"),
    [
        (302, "http_error"),
        (401, "access_denied"),
        (403, "access_denied"),
        (429, "rate_limited"),
        (503, "http_error"),
    ],
)
def test_stop_without_reading_or_retrying(connection, response, capsys, status, category):
    response.status = status
    assert_failure(capsys, category)
    connection.return_value.request.assert_called_once()
    response.read.assert_not_called()
    connection.return_value.close.assert_called_once()


@pytest.mark.parametrize(
    ("error", "category"),
    [
        (TimeoutError("synthetic-marker"), "timeout"),
        (OSError("synthetic-marker"), "transport_error"),
        (IncompleteRead(b"synthetic-marker"), "transport_error"),
    ],
)
def test_transport_errors_are_private(connection, response, capsys, error, category):
    response.read.side_effect = error
    assert_failure(capsys, category)
    connection.return_value.request.assert_called_once()


@pytest.mark.parametrize(
    ("field", "text", "category"),
    [
        ("Note", "API rate limit", "rate_limited"),
        ("Information", "RATE LIMIT", "rate_limited"),
        ("Information", "access", "provider_message"),
        ("Error Message", "error", "provider_message"),
    ],
)
def test_message_rejected_even_with_data(response, capsys, field, text, category):
    response.read.return_value = json.dumps(
        {**sample(), field: text + " synthetic-marker"}
    ).encode()
    assert_failure(capsys, category)


@pytest.mark.parametrize(
    ("body", "category"),
    [
        (b" " * (probe.MAX_BYTES + 1), "response_too_large"),
        (b"\xff", "invalid_json"),
        (b"<html>synthetic-marker</html>", "invalid_json"),
        (b"[]", "invalid_payload"),
        (b"{}", "invalid_payload"),
        (b'{"Error Message": "synthetic-marker"}', "provider_message"),
    ],
)
def test_invalid_response(response, capsys, body, category):
    response.read.return_value = body
    assert_failure(capsys, category)


@pytest.mark.parametrize(
    ("original", "replacement", "category"),
    [
        ("2000-01-04", DAY, "duplicate_key"),
        ("1. open", "2. high", "duplicate_key"),
        ("IBM", "synthetic-marker", "invalid_payload"),
    ],
)
def test_duplicate_keys_and_wrong_symbol(response, capsys, original, replacement, category):
    response.read.return_value = json.dumps(sample()).replace(original, replacement).encode()
    assert_failure(capsys, category)


@pytest.mark.parametrize("field", [*BAR])
def test_missing_column_rejects_whole_sample(response, capsys, field):
    payload = sample()
    del payload[SERIES][DAY][field]
    response.read.return_value = json.dumps(payload).encode()
    assert_failure(capsys, "invalid_columns")


@pytest.mark.parametrize(
    ("field", "value", "category"),
    [
        ("1. open", "3.00000000000000001", "invalid_price"),
        ("2. high", "0.5", "invalid_price"),
        ("3. low", "0", "invalid_price"),
        ("4. close", "0.9", "invalid_price"),
        ("4. close", "NaN", "invalid_price"),
        ("2. high", "Infinity", "invalid_price"),
        ("1. open", None, "invalid_price"),
        ("5. volume", "1.2", "invalid_volume"),
        ("5. volume", "-1", "invalid_volume"),
        ("5. volume", True, "invalid_volume"),
    ],
)
def test_invalid_values(response, capsys, field, value, category):
    payload = sample()
    payload[SERIES][DAY][field] = value
    response.read.return_value = json.dumps(payload).encode()
    assert_failure(capsys, category)


@pytest.mark.parametrize("day", ["2000-02-30", "20000103", "9999-01-01"])
def test_invalid_trade_date(response, capsys, day):
    response.read.return_value = json.dumps(sample()).replace(DAY, day).encode()
    assert_failure(capsys, "invalid_date")


@pytest.mark.parametrize("rows", [0, 100, 101])
def test_compact_bounds(response, capsys, rows):
    payload = sample()
    payload[SERIES] = {
        (date.fromisoformat(DAY) + timedelta(days=n)).isoformat(): BAR for n in range(rows)
    }
    response.read.return_value = json.dumps(payload).encode()
    if rows == 100:
        assert probe.main(["--live"]) == 0
        assert json.loads(capsys.readouterr().out)["rows"] == rows
    else:
        assert_failure(capsys, "invalid_payload")
