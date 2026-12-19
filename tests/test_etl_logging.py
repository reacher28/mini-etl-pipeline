import argparse
import logging
from unittest.mock import MagicMock, Mock

import pandas as pd
import pytest
import requests

import etl_pipeline as pipeline
import load as load_module
import main
from extract import extract_products

# Fixtures


@pytest.fixture(autouse=True)
def capture_etl_logs(monkeypatch, caplog):
    logger = logging.getLogger("mini_etl")

    monkeypatch.setattr(logger, "propagate", True)

    caplog.set_level(logging.DEBUG, logger="mini_etl")


@pytest.fixture
def csv_file(tmp_path):
    path = tmp_path / "orders.csv"

    path.write_text(
        "order_item_id,order_id,product_id,quantity,unit_price,date\n"
        "501,100,5,2,12.50,2026-12-05\n"
        "502,101,999,1,10.00,2026-12-05\n",
        encoding="utf-8",
    )

    return path


@pytest.fixture
def fake_response():
    response = Mock()

    response.json.return_value = {
        "products": [
            {
                "id": 5,
                "title": "Keyboard",
                "category": "Electronics",
            },
        ]
    }

    return response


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

    patched["is_source_changed"].side_effect = [True, True]
    patched["register_batch"].side_effect = [11, 12]
    patched["load_product_versions"].return_value = {5: 15}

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


# Extract


def test_extract_products_logs_retry(monkeypatch, caplog, fake_response):
    mock_get = Mock(
        side_effect=[
            requests.exceptions.Timeout(),
            fake_response,
        ]
    )

    monkeypatch.setattr(requests, "get", mock_get)

    result = extract_products("https://example.test/products")

    assert len(result) == 1
    assert mock_get.call_count == 2

    assert "extract_products failed (Timeout). Retrying: attempt 2/3" in caplog.messages

    assert "Extracted 1 product rows" in caplog.messages

    assert any(
        record.levelno == logging.WARNING and "Retrying" in record.getMessage()
        for record in caplog.records
    )


# Pipeline and Transform


def test_pipeline_logs_stages(monkeypatch, caplog, csv_file, fake_response):
    monkeypatch.setattr(
        requests,
        "get",
        Mock(return_value=fake_response),
    )

    monkeypatch.setattr(
        pipeline,
        "load_data",
        Mock(
            return_value={
                "orders_changed": True,
                "products_changed": True,
                "orders_revalidated": True,
            }
        ),
    )

    pipeline.run_etl(
        csv_file,
        "https://example.test/products",
    )

    stage_messages = [
        record.getMessage()
        for record in caplog.records
        if record.name == "mini_etl.pipeline"
    ]

    assert stage_messages == [
        "Extract stage started",
        "Extract stage completed",
        "Transform stage started",
        "Transform stage completed",
        "Load stage started",
        "Load stage completed",
    ]

    assert "Extracted 2 order rows" in caplog.messages
    assert "Extracted 1 product rows" in caplog.messages

    assert "Orders transformation completed: valid=1, invalid=1" in caplog.messages

    assert "Products transformation completed: valid=1, invalid=0" in caplog.messages

    assert "Orders with unmatched products: 1" in caplog.messages

    assert (
        "mini_etl.transform",
        logging.WARNING,
        "Data validation issues detected: orders=1, products=0",
    ) in caplog.record_tuples

    assert any(message.startswith("ETL run ID: ") for message in caplog.messages)

    assert any(message.startswith("ETL run summary: ") for message in caplog.messages)


def test_pipeline_does_not_log_success_on_extract_error(monkeypatch, caplog, csv_file):
    monkeypatch.setattr(
        pipeline,
        "extract_products",
        Mock(side_effect=RuntimeError("API unavailable")),
    )

    mock_loader = Mock()

    monkeypatch.setattr(pipeline, "load_data", mock_loader)

    with pytest.raises(RuntimeError, match="API unavailable"):
        pipeline.run_etl(
            csv_file,
            "https://example.test/products",
        )

    assert "Extract stage started" in caplog.messages

    assert "Extract stage completed" not in caplog.messages
    assert "Transform stage started" not in caplog.messages
    assert "Load stage started" not in caplog.messages

    mock_loader.assert_not_called()

    assert any(
        record.name == "mini_etl.stats"
        and record.levelno == logging.ERROR
        and record.getMessage().startswith("ETL run aborted: ")
        for record in caplog.records
    )

    assert not any(
        message.startswith("ETL run summary: ") for message in caplog.messages
    )


# Load


def test_load_logs_unchanged_sources(mocked_loader, caplog):
    _, _, patched = mocked_loader

    patched["is_source_changed"].side_effect = [
        False,
        False,
    ]

    result = load_module.load_data(**make_load_args())

    assert result["orders_revalidated"] is False

    assert "Source changes: orders=False, products=False" in caplog.messages

    assert "Sources unchanged. Loading skipped" in caplog.messages

    assert "Synchronizing orders" not in caplog.messages

    patched["register_batch"].assert_not_called()


@pytest.mark.parametrize("commit_fails", [False, True])
def test_load_logs_transaction_result(mocked_loader, caplog, commit_fails):
    conn, _, _ = mocked_loader

    def fake_connection_exit(*args):
        assert "Transaction committed" not in caplog.messages

        if commit_fails:
            raise RuntimeError("Commit failed")

        return False

    conn.__exit__.side_effect = fake_connection_exit

    if commit_fails:
        with pytest.raises(RuntimeError, match="Commit failed"):
            load_module.load_data(**make_load_args())

        assert "Transaction committed" not in caplog.messages

    else:
        load_module.load_data(**make_load_args())

        assert "Transaction committed" in caplog.messages

    conn.__exit__.assert_called_once()

    assert "Synchronizing product catalog" in caplog.messages
    assert "Synchronizing orders" in caplog.messages

    assert "Products batch registered: id=11" in caplog.messages

    assert "Orders batch registered: id=12" in caplog.messages


@pytest.mark.parametrize(
    "source_ids, complete, expected_level, expected_message",
    [
        (
            ["501"],
            False,
            logging.DEBUG,
            "Missing orders removal skipped: partial snapshot",
        ),
        (
            ["invalid"],
            True,
            logging.WARNING,
            "Missing orders removal skipped: invalid order_item_id",
        ),
        (
            ["501", "501"],
            True,
            logging.WARNING,
            "Missing orders removal skipped: duplicate order_item_id",
        ),
    ],
)
def test_remove_missing_orders_logs_skip_reason(
    caplog,
    source_ids,
    complete,
    expected_level,
    expected_message,
):
    cur = Mock()

    source_orders = pd.DataFrame({"order_item_id": source_ids})

    load_module.remove_missing_orders(
        cur,
        source_orders,
        snapshot_is_complete=complete,
    )

    assert (
        "mini_etl.load",
        expected_level,
        expected_message,
    ) in caplog.record_tuples

    cur.execute.assert_not_called()


# Main


@pytest.mark.parametrize("etl_fails", [False, True])
def test_main_logs_run_result(monkeypatch, caplog, etl_fails):
    args = argparse.Namespace(
        orders_path="data/orders.csv",
        api_url="https://example.test/products",
        snapshot_is_complete=True,
        allow_empty_snapshot=False,
        allow_empty_catalog=False,
        log_level="DEBUG",
        log_file=None,
    )

    monkeypatch.setattr(main, "load_dotenv", Mock())

    monkeypatch.setattr(
        main,
        "parse_args",
        Mock(return_value=args),
    )

    monkeypatch.setattr(main, "configure_logging", Mock())

    mock_run_etl = Mock()

    if etl_fails:
        mock_run_etl.side_effect = RuntimeError("ETL failed")

    monkeypatch.setattr(main, "run_etl", mock_run_etl)

    exit_code = main.main([])

    if etl_fails:
        assert exit_code == 1

        assert "ETL run completed successfully" not in caplog.messages

        error_records = [
            record
            for record in caplog.records
            if record.name == "mini_etl.main" and record.levelno == logging.ERROR
        ]

        assert len(error_records) == 1
        assert error_records[0].getMessage() == "ETL run failed"
        assert error_records[0].exc_info is not None
        assert error_records[0].exc_info[0] is RuntimeError

    else:
        assert exit_code == 0

        assert "ETL run completed successfully" in caplog.messages

        assert "ETL run failed" not in caplog.messages

    assert "ETL run started" in caplog.messages

    mock_run_etl.assert_called_once()
