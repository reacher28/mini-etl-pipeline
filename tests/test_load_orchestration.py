from unittest.mock import MagicMock, Mock

import pandas as pd
import pytest

import load as load_module


@pytest.fixture
def mocked_loader(monkeypatch):
    conn = MagicMock()
    cur = MagicMock()
    conn.__enter__.return_value = conn
    conn.cursor.return_value.__enter__.return_value = cur

    monkeypatch.setattr(load_module, "get_connection", lambda: conn)

    patched = {}
    for name in (
        "is_source_changed",
        "register_batch",
        "load_product_versions",
        "load_invalid_products",
        "load_processed_orders",
        "update_order_states",
        "load_invalid_orders",
        "remove_missing_orders",
    ):
        patched[name] = Mock()
        monkeypatch.setattr(load_module, name, patched[name])

    return conn, cur, patched


def make_load_args():
    return {
        "source_orders": pd.DataFrame({"order_item_id": ["501"]}),
        "processed_orders": pd.DataFrame({"order_item_id": [501]}),
        "valid_products": pd.DataFrame({"product_id": [5]}),
        "invalid_orders": pd.DataFrame(columns=["order_item_id"]),
        "invalid_products": pd.DataFrame(columns=["validation_errors"]),
        "orders_checksum": "a" * 64,
        "products_checksum": "b" * 64,
    }


def test_load_data_skips_unchanged_sources(mocked_loader):
    _, _, patched = mocked_loader
    patched["is_source_changed"].side_effect = [False, False]

    result = load_module.load_data(**make_load_args())

    assert result == {
        "orders_changed": False,
        "products_changed": False,
        "orders_revalidated": False,
    }
    patched["register_batch"].assert_not_called()
    patched["load_processed_orders"].assert_not_called()


def test_load_data_both_sources_changed(mocked_loader):
    _, cur, patched = mocked_loader
    patched["is_source_changed"].side_effect = [True, True]
    patched["register_batch"].side_effect = [11, 12]
    patched["load_product_versions"].return_value = {5: 15}

    result = load_module.load_data(**make_load_args())

    assert result["orders_changed"] is True
    assert result["products_changed"] is True
    assert patched["register_batch"].call_count == 2
    assert patched["load_product_versions"].call_args.kwargs == {
        "catalog_is_valid": True,
    }
    assert patched["load_invalid_products"].call_args.args[2] == 11
    assert patched["load_processed_orders"].call_args.args[2] == {5: 15}
    assert patched["update_order_states"].call_args.args[3] == 12
    assert patched["load_invalid_orders"].call_args.args[2] == 12
    patched["remove_missing_orders"].assert_called_once()


def test_load_data_orders_only_changed(mocked_loader):
    _, cur, patched = mocked_loader
    patched["is_source_changed"].side_effect = [True, False]
    patched["register_batch"].return_value = 22
    cur.fetchall.return_value = [(5, 15)]

    result = load_module.load_data(**make_load_args())

    assert result["orders_changed"] is True
    assert result["products_changed"] is False
    patched["load_product_versions"].assert_not_called()
    patched["load_invalid_products"].assert_not_called()
    assert patched["load_processed_orders"].call_args.args[2] == {5: 15}
    assert patched["register_batch"].call_count == 1


def test_load_data_catalog_only_changed(mocked_loader):
    _, _, patched = mocked_loader
    patched["is_source_changed"].side_effect = [False, True]
    patched["register_batch"].side_effect = [31, 32]
    patched["load_product_versions"].return_value = {5: 16}

    result = load_module.load_data(**make_load_args())

    assert result == {
        "orders_changed": False,
        "products_changed": True,
        "orders_revalidated": True,
    }
    assert patched["register_batch"].call_count == 2
    patched["update_order_states"].assert_called_once()


def test_load_data_propagates_error_for_transaction_rollback(mocked_loader):
    conn, _, patched = mocked_loader
    patched["is_source_changed"].side_effect = [True, True]
    patched["register_batch"].side_effect = [41, 42]
    patched["load_product_versions"].return_value = {5: 15}
    patched["load_invalid_orders"].side_effect = RuntimeError("DB error")

    with pytest.raises(RuntimeError, match="DB error"):
        load_module.load_data(**make_load_args())

    assert conn.__exit__.call_args.args[0] is RuntimeError


def test_load_data_rejects_empty_catalog_by_default(mocked_loader):
    _, _, patched = mocked_loader
    args = make_load_args()
    args["valid_products"] = pd.DataFrame()
    args["invalid_products"] = pd.DataFrame()

    with pytest.raises(ValueError, match="Пустой каталог API"):
        load_module.load_data(**args)

    patched["register_batch"].assert_not_called()
