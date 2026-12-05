import hashlib
from unittest.mock import Mock
import json
import numpy as np
from psycopg.types.json import Jsonb
import pytest
from datetime import datetime, timezone, date
from decimal import Decimal
import pandas as pd
from load import (
    calculate_file_checksum,
    get_last_checksum,
    register_batch,
    calculate_api_checksum,
    is_source_changed,
    load_product_versions,
    prepare_processed_orders,
    load_processed_orders,
    update_order_states,
    to_json_compatible,
    prepare_invalid_orders,
    load_invalid_orders,
    prepare_invalid_products,
    load_invalid_products,
    remove_missing_orders,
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


OBSERVED_AT = datetime(2026, 12, 5, tzinfo=timezone.utc)


def make_product_cursor(current_rows, new_version_ids=()):
    cur = Mock()
    cur.fetchall.return_value = current_rows
    cur.fetchone.side_effect = [
        (OBSERVED_AT,),
        *((version_id,) for version_id in new_version_ids),
    ]
    return cur


def test_load_product_versions_new_product():
    cur = make_product_cursor([], [15])

    products = pd.DataFrame(
        [{"product_id": 5, "title": "Keyboard", "category": "Electronics"}]
    )

    result = load_product_versions(cur, products, catalog_is_valid=True)

    assert result == {5: 15}

    queries = [call.args[0] for call in cur.execute.call_args_list]

    assert any("INSERT INTO product_versions" in sql for sql in queries)
    assert not any("UPDATE product_versions" in sql for sql in queries)


def test_load_product_versions_unchanged():
    cur = make_product_cursor([(5, 12, "Keyboard", "Electronics")])

    products = pd.DataFrame(
        [{"product_id": 5, "title": "Keyboard", "category": "Electronics"}]
    )

    result = load_product_versions(cur, products, catalog_is_valid=True)

    assert result == {5: 12}

    queries = [call.args[0] for call in cur.execute.call_args_list]

    assert not any("INSERT INTO product_versions" in sql for sql in queries)
    assert not any("UPDATE product_versions" in sql for sql in queries)


def test_load_product_versions_changed():
    cur = make_product_cursor(
        [(5, 12, "Keyboard", "Electronics")],
        [15],
    )

    products = pd.DataFrame(
        [{"product_id": 5, "title": "Gaming Keyboard", "category": "Electronics"}]
    )

    result = load_product_versions(cur, products, catalog_is_valid=True)

    assert result == {5: 15}

    queries = [call.args[0] for call in cur.execute.call_args_list]

    assert any("UPDATE product_versions" in sql for sql in queries)
    assert any("INSERT INTO product_versions" in sql for sql in queries)


def test_load_product_versions_removed():
    cur = make_product_cursor([(5, 12, "Keyboard", "Electronics")])

    products = pd.DataFrame(columns=["product_id", "title", "category"])

    result = load_product_versions(cur, products, catalog_is_valid=True)

    assert result == {}

    queries = [call.args[0] for call in cur.execute.call_args_list]

    assert any("UPDATE product_versions" in sql for sql in queries)
    assert not any("INSERT INTO product_versions" in sql for sql in queries)


def test_load_product_versions_invalid_catalog():
    cur = make_product_cursor([(5, 12, "Keyboard", "Electronics")])

    products = pd.DataFrame(columns=["product_id", "title", "category"])

    result = load_product_versions(cur, products, catalog_is_valid=False)

    assert result == {}

    queries = [call.args[0] for call in cur.execute.call_args_list]

    assert not any("UPDATE product_versions" in sql for sql in queries)
    assert not any("INSERT INTO product_versions" in sql for sql in queries)


def make_processed_orders():
    return pd.DataFrame(
        [
            {
                "order_item_id": 9007199254740993,
                "order_id": 100,
                "product_id": 5,
                "quantity": 2,
                "unit_price": Decimal("2500.00"),
                "date": date(2026, 12, 5),
                "revenue": Decimal("5000.00"),
            }
        ]
    )


def test_prepare_processed_orders():
    orders = make_processed_orders()

    rows = prepare_processed_orders(orders, {5: 15})

    assert len(rows) == 1
    assert rows[0]["order_item_id"] == 9007199254740993
    assert isinstance(rows[0]["order_item_id"], int)
    assert rows[0]["product_version_id"] == 15
    assert rows[0]["unit_price"] == Decimal("2500.00")
    assert rows[0]["revenue"] == Decimal("5000.00")


def test_prepare_processed_orders_missing_version():
    orders = make_processed_orders()

    with pytest.raises(ValueError, match="product_id=5"):
        prepare_processed_orders(orders, {})


def test_load_processed_orders():
    cur = Mock()
    orders = make_processed_orders()

    load_processed_orders(cur, orders, {5: 15})

    cur.executemany.assert_called_once()

    sql, rows = cur.executemany.call_args.args

    assert len(rows) == 1
    assert rows[0]["product_version_id"] == 15

    assert "ON CONFLICT (order_item_id)" in sql
    assert "IS DISTINCT FROM" in sql

    comparison = sql.split("WHERE (", 1)[1]
    assert "product_version_id" not in comparison


def test_update_order_states_invalid():
    cur = Mock()

    processed = pd.DataFrame(columns=["order_item_id"])

    invalid = pd.DataFrame(
        [
            {"order_item_id": "501"},
            {"order_item_id": None},
        ]
    )

    update_order_states(cur, processed, invalid, batch_id=21)

    delete_sql, delete_params = cur.execute.call_args.args

    assert "DELETE FROM processed_orders" in delete_sql
    assert delete_params == ([501],)

    sql, rows = cur.executemany.call_args.args

    assert "ON CONFLICT (order_item_id)" in sql
    assert rows == [(501, 21, "invalid")]


def test_update_order_states_valid():
    cur = Mock()

    processed = pd.DataFrame(
        [
            {"order_item_id": 501},
        ]
    )

    invalid = pd.DataFrame(columns=["order_item_id"])

    update_order_states(cur, processed, invalid, batch_id=22)

    cur.execute.assert_not_called()

    sql, rows = cur.executemany.call_args.args

    assert "INSERT INTO order_states" in sql
    assert rows == [(501, 22, "valid")]


def test_update_order_states_invalid_id():
    cur = Mock()

    processed = pd.DataFrame(columns=["order_item_id"])

    invalid = pd.DataFrame(
        [
            {"order_item_id": "incorrect"},
            {"order_item_id": None},
        ]
    )

    update_order_states(cur, processed, invalid, batch_id=23)

    cur.execute.assert_not_called()
    cur.executemany.assert_not_called()


def test_update_order_states_overlap():
    cur = Mock()

    processed = pd.DataFrame(
        [
            {"order_item_id": 501},
        ]
    )

    invalid = pd.DataFrame(
        [
            {"order_item_id": "501"},
        ]
    )

    with pytest.raises(ValueError, match="одновременно"):
        update_order_states(
            cur,
            processed,
            invalid,
            batch_id=24,
        )

    cur.execute.assert_not_called()
    cur.executemany.assert_not_called()


def test_to_json_compatible_nested():
    raw = {
        "id": np.int64(9007199254740993),
        "price": Decimal("123.45"),
        "date": date(2026, 12, 5),
        "tags": [
            pd.NA,
            np.float64("nan"),
            np.float64("inf"),
            None,
            False,
        ],
    }

    result = to_json_compatible(raw)

    assert result == {
        "id": 9007199254740993,
        "price": "123.45",
        "date": "2026-12-05",
        "tags": [None, None, None, None, False],
    }

    json.dumps(result, allow_nan=False)


def test_prepare_invalid_orders_keeps_raw_id():
    invalid = pd.DataFrame(
        [
            {
                "order_item_id": "000501",
                "unit_price": "broken",
                "validation_errors": ["invalid_unit_price"],
            }
        ]
    )

    rows = prepare_invalid_orders(invalid, batch_id=21)

    assert rows == [
        {
            "batch_id": 21,
            "order_item_id": 501,
            "raw_data": {
                "order_item_id": "000501",
                "unit_price": "broken",
            },
            "validation_errors": ["invalid_unit_price"],
        }
    ]


@pytest.mark.parametrize(
    "value",
    [
        "bad",
        None,
        0,
        "-5",
        "9223372036854775808",
    ],
)
def test_prepare_invalid_orders_bad_id_becomes_null(value):
    invalid = pd.DataFrame(
        [
            {
                "order_item_id": value,
                "validation_errors": ["invalid_order_item_id"],
            }
        ]
    )

    rows = prepare_invalid_orders(invalid, batch_id=22)

    assert rows[0]["order_item_id"] is None


def test_prepare_invalid_orders_missing_value():
    invalid = pd.DataFrame(
        [
            {
                "order_item_id": "501",
                "quantity": pd.NA,
                "validation_errors": ["invalid_quantity"],
            }
        ]
    )

    row = prepare_invalid_orders(invalid, batch_id=30)[0]

    assert row["raw_data"] == {
        "order_item_id": "501",
        "quantity": None,
    }


def test_prepare_invalid_products_raw():
    invalid = pd.DataFrame(
        [
            {
                "id": "9007199254740993",
                "category": pd.NA,
                "validation_errors": ["invalid_category"],
            }
        ]
    )

    row = prepare_invalid_products(invalid, batch_id=31)[0]

    assert row == {
        "batch_id": 31,
        "raw_data": {
            "id": "9007199254740993",
            "category": None,
        },
        "validation_errors": ["invalid_category"],
    }


@pytest.mark.parametrize(
    "prepare, id_column",
    [
        (prepare_invalid_orders, "order_item_id"),
        (prepare_invalid_products, "id"),
    ],
)
def test_prepare_rejects_empty_error_list(
    prepare,
    id_column,
):
    invalid = pd.DataFrame(
        [
            {
                id_column: "501",
                "validation_errors": [],
            }
        ]
    )

    with pytest.raises(ValueError):
        prepare(invalid, batch_id=33)


def test_load_invalid_orders_uses_jsonb():
    cur = Mock()

    invalid = pd.DataFrame(
        [
            {
                "order_item_id": "000501",
                "quantity": "bad",
                "validation_errors": ["invalid_quantity"],
            }
        ]
    )

    load_invalid_orders(cur, invalid, batch_id=40)

    cur.executemany.assert_called_once()

    sql, rows = cur.executemany.call_args.args

    assert "INSERT INTO invalid_orders" in sql
    assert "batch_id" in sql
    assert "order_item_id" in sql

    assert rows[0]["batch_id"] == 40
    assert rows[0]["order_item_id"] == 501

    assert isinstance(rows[0]["raw_data"], Jsonb)
    assert rows[0]["raw_data"].obj["order_item_id"] == "000501"

    assert isinstance(rows[0]["validation_errors"], Jsonb)
    assert rows[0]["validation_errors"].obj == ["invalid_quantity"]


def test_load_invalid_products_uses_jsonb():
    cur = Mock()

    invalid = pd.DataFrame(
        [
            {
                "id": 5,
                "title": "",
                "validation_errors": ["invalid_title"],
            }
        ]
    )

    load_invalid_products(cur, invalid, batch_id=41)

    cur.executemany.assert_called_once()

    sql, rows = cur.executemany.call_args.args

    assert "INSERT INTO invalid_products" in sql
    assert "batch_id" in sql

    assert rows[0]["batch_id"] == 41
    assert isinstance(rows[0]["raw_data"], Jsonb)
    assert rows[0]["raw_data"].obj["title"] == ""
    assert rows[0]["validation_errors"].obj == ["invalid_title"]


def test_load_invalid_empty_frames():
    cur = Mock()

    load_invalid_orders(cur, pd.DataFrame(), batch_id=42)
    load_invalid_products(cur, pd.DataFrame(), batch_id=43)

    cur.executemany.assert_not_called()


def test_remove_missing_orders_from_current_tables():
    cur = Mock()

    source_orders = pd.DataFrame(
        {
            "order_item_id": [
                "501",
                "9007199254740993",
                "503",
            ]
        }
    )

    remove_missing_orders(
        cur,
        source_orders,
        snapshot_is_complete=True,
    )

    assert cur.execute.call_count == 2

    first_call = cur.execute.call_args_list[0]
    second_call = cur.execute.call_args_list[1]

    first_sql, first_params = first_call.args
    second_sql, second_params = second_call.args

    assert "DELETE FROM processed_orders" in first_sql
    assert "DELETE FROM order_states" in second_sql

    expected = ([501, 503, 9007199254740993],)

    assert first_params == expected
    assert second_params == expected


def test_remove_missing_orders_incomplete_snapshot():
    cur = Mock()

    source_orders = pd.DataFrame({"order_item_id": ["501"]})

    remove_missing_orders(
        cur,
        source_orders,
        snapshot_is_complete=False,
    )

    cur.execute.assert_not_called()


def test_remove_missing_orders_missing_column():
    cur = Mock()

    source_orders = pd.DataFrame({"order_id": ["100"]})

    with pytest.raises(ValueError, match="order_item_id"):
        remove_missing_orders(
            cur,
            source_orders,
            snapshot_is_complete=True,
        )

    cur.execute.assert_not_called()


def test_remove_missing_orders_empty_snapshot():
    cur = Mock()

    source_orders = pd.DataFrame(columns=["order_item_id"])

    with pytest.raises(ValueError, match="Пустой CSV"):
        remove_missing_orders(
            cur,
            source_orders,
            snapshot_is_complete=True,
        )

    cur.execute.assert_not_called()


def test_remove_missing_orders_explicit_empty_snapshot():
    cur = Mock()

    source_orders = pd.DataFrame(columns=["order_item_id"])

    remove_missing_orders(
        cur,
        source_orders,
        snapshot_is_complete=True,
        allow_empty_snapshot=True,
    )

    assert cur.execute.call_count == 2

    for call in cur.execute.call_args_list:
        assert call.args[1] == ([],)


@pytest.mark.parametrize(
    "bad_ids",
    [
        ["501", None],
        ["501", "not-an-id"],
        ["501", "-1"],
        ["501", "9223372036854775808"],
        ["00501", "501"],
    ],
)
def test_remove_missing_orders_uncertain_ids(bad_ids):
    cur = Mock()

    source_orders = pd.DataFrame({"order_item_id": bad_ids})

    remove_missing_orders(
        cur,
        source_orders,
        snapshot_is_complete=True,
    )

    cur.execute.assert_not_called()
