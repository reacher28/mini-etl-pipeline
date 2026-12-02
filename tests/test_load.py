import hashlib
from unittest.mock import Mock

import pytest

from load import (
    calculate_file_checksum,
    get_last_checksum,
    register_batch,
    calculate_api_checksum,
    is_source_changed,
)


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"Hello, world!",
        b"a" * 8192 + b"b" * 100,
    ],
)
def test_calculate_file_checksum(tmp_path, content):
    filepath = tmp_path / "test.csv"
    filepath.write_bytes(content)

    expected = hashlib.sha256(content).hexdigest()
    result = calculate_file_checksum(filepath)

    assert result == expected
    assert len(result) == 64


def test_calculate_file_checksum_changed_content(tmp_path):
    filepath = tmp_path / "test.csv"

    filepath.write_bytes(b"501,2")
    first_checksum = calculate_file_checksum(filepath)

    filepath.write_bytes(b"501,3")
    second_checksum = calculate_file_checksum(filepath)

    assert first_checksum != second_checksum


def test_get_last_checksum_existing_source():
    cur = Mock()
    expected_checksum = "a" * 64
    cur.fetchone.return_value = (expected_checksum,)

    result = get_last_checksum(
        cur,
        "orders_csv",
        "orders",
    )

    assert result == expected_checksum

    cur.execute.assert_called_once()
    cur.fetchone.assert_called_once()

    sql, params = cur.execute.call_args.args

    assert "FROM etl_batches" in sql
    assert "ORDER BY id DESC" in sql
    assert "LIMIT 1" in sql

    assert params == ("orders_csv", "orders")


def test_get_last_checksum_new_source():
    cur = Mock()
    cur.fetchone.return_value = None

    result = get_last_checksum(
        cur,
        "orders_csv",
        "orders",
    )

    assert result is None

    cur.execute.assert_called_once()
    cur.fetchone.assert_called_once()


def test_register_batch():
    cur = Mock()
    cur.fetchone.return_value = (15,)

    checksum = "a" * 64

    result = register_batch(
        cur,
        "orders_csv",
        "orders",
        checksum,
    )

    assert result == 15

    cur.execute.assert_called_once()
    cur.fetchone.assert_called_once()

    sql, params = cur.execute.call_args.args

    assert "INSERT INTO etl_batches" in sql
    assert "RETURNING id" in sql

    assert params == (
        "orders_csv",
        "orders",
        checksum,
    )


def test_api_checksum_ignores_product_order():
    products_1 = [
        {"id": 5, "title": "Keyboard"},
        {"id": 8, "title": "Mouse"},
    ]

    products_2 = [
        {"title": "Mouse", "id": 8},
        {"title": "Keyboard", "id": 5},
    ]

    assert calculate_api_checksum(products_1) == calculate_api_checksum(products_2)


def test_api_checksum_detects_product_changes():
    products_1 = [{"id": 5, "title": "Keyboard"}]
    products_2 = [{"id": 5, "title": "Gaming Keyboard"}]

    assert calculate_api_checksum(products_1) != calculate_api_checksum(products_2)


def test_api_checksum_preserves_duplicates():
    products_1 = [{"id": 5, "title": "Keyboard"}]

    products_2 = [
        {"id": 5, "title": "Keyboard"},
        {"id": 5, "title": "Keyboard"},
    ]

    assert calculate_api_checksum(products_1) != calculate_api_checksum(products_2)


@pytest.mark.parametrize(
    ("last_checksum", "expected"),
    [
        (None, True),
        ("a" * 64, False),
        ("b" * 64, True),
    ],
)
def test_is_source_changed(last_checksum, expected):
    cur = Mock()

    cur.fetchone.return_value = (last_checksum,) if last_checksum is not None else None

    result = is_source_changed(
        cur,
        "orders_csv",
        "orders",
        "a" * 64,
    )

    assert result is expected
