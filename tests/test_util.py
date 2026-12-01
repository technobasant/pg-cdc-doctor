from __future__ import annotations

import pytest

from pg_cdc_doctor.util import (
    format_age,
    format_size,
    parse_duration_ms,
    parse_size,
    quote_ident,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1024", 1024),
        ("500MB", 500 * 1024**2),
        ("500 mb", 500 * 1024**2),
        ("5GB", 5 * 1024**3),
        ("1.5GiB", int(1.5 * 1024**3)),
        ("2k", 2048),
        ("1TB", 1024**4),
        ("0", 0),
    ],
)
def test_parse_size(text, expected):
    assert parse_size(text) == expected


@pytest.mark.parametrize("text", ["", "five", "5 parsecs", "-1GB", "1e3"])
def test_parse_size_rejects(text):
    with pytest.raises(ValueError):
        parse_size(text)


@pytest.mark.parametrize(
    ("n", "expected"),
    [
        (None, "unknown"),
        (0, "0 B"),
        (1023, "1023 B"),
        (1024, "1.0 KB"),
        (5 * 1024**2, "5.0 MB"),
        (int(1.5 * 1024**3), "1.5 GB"),
        (3 * 1024**4, "3.0 TB"),
        (5000 * 1024**4, "5000.0 TB"),
    ],
)
def test_format_size(n, expected):
    assert format_size(n) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [("10s", 10_000), ("10", 10_000), ("500ms", 500), ("2m", 120_000), ("1.5s", 1500)],
)
def test_parse_duration(text, expected):
    assert parse_duration_ms(text) == expected


@pytest.mark.parametrize("text", ["", "soon", "0s", "-5s", "5h"])
def test_parse_duration_rejects(text):
    with pytest.raises(ValueError):
        parse_duration_ms(text)


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [(None, "unknown"), (5, "5s"), (119, "119s"), (600, "10m"), (7200, "2h 0m"), (200000, "2d 7h")],
)
def test_format_age(seconds, expected):
    assert format_age(seconds) == expected


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("orders", "orders"),
        ("t1", "t1"),
        ("_x", "_x"),
        ("Orders", '"Orders"'),
        ("order-items", '"order-items"'),
        ("app@corp", '"app@corp"'),
        ('we"ird', '"we""ird"'),
        ("two words", '"two words"'),
        ("1abc", '"1abc"'),
        ("user", '"user"'),
        ("select", '"select"'),
        ("", '""'),
    ],
)
def test_quote_ident(name, expected):
    assert quote_ident(name) == expected
