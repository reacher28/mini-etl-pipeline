from unittest.mock import Mock

import pandas as pd
import pytest
import json
from uuid import UUID

import etl_pipeline as pipeline


@pytest.fixture
def csv_file(tmp_path):
    path = tmp_path / "orders.csv"
    path.write_text(
        "order_item_id,order_id,product_id,quantity,unit_price,date\n"
        "501,100,5,2,12.50,2026-12-05\n",
        encoding="utf-8",
    )
    return path


@pytest.fixture
def fake_api(monkeypatch):
    raw_products = [
        {"id": 5, "title": "Keyboard", "category": "Electronics"},
    ]
    products = pd.DataFrame(raw_products)
    extract_mock = Mock(return_value=(products, raw_products))
    monkeypatch.setattr(pipeline, "extract_products", extract_mock)
    return extract_mock, raw_products


def test_run_etl_passes_transformed_frames_and_checksums(
    monkeypatch, csv_file, fake_api
):
    _, raw_products = fake_api
    loader = Mock(
        return_value={
            "orders_changed": True,
            "products_changed": True,
            "orders_revalidated": True,
        }
    )
    monkeypatch.setattr(pipeline, "load_data", loader)

    result = pipeline.run_etl(csv_file, "https://example.test/products")

    assert result["orders_revalidated"] is True
    source_orders, processed, valid_products, invalid_orders, invalid_products = (
        loader.call_args.args
    )
    assert source_orders["order_item_id"].tolist() == ["501"]
    assert processed["order_item_id"].tolist() == [501]
    assert processed["product_id"].tolist() == [5]
    assert "product_version_id" not in processed.columns
    assert valid_products["product_id"].tolist() == [5]
    assert invalid_orders.empty
    assert invalid_products.empty
    assert loader.call_args.kwargs["orders_checksum"] == (
        pipeline.calculate_file_checksum(csv_file)
    )
    assert loader.call_args.kwargs["products_checksum"] == (
        pipeline.calculate_api_checksum(raw_products)
    )


def test_run_etl_checksums_use_raw_api_once(monkeypatch, csv_file, fake_api):
    extract_mock, raw_products = fake_api
    checksum_mock = Mock(return_value="c" * 64)
    monkeypatch.setattr(pipeline, "calculate_api_checksum", checksum_mock)
    monkeypatch.setattr(pipeline, "load_data", Mock(return_value={}))

    pipeline.run_etl(csv_file, "https://example.test/products")

    extract_mock.assert_called_once_with(
        "https://example.test/products", return_raw=True
    )
    checksum_mock.assert_called_once_with(raw_products)


def test_run_etl_aborts_if_csv_changes_during_read(monkeypatch, csv_file):
    monkeypatch.setattr(
        pipeline,
        "calculate_file_checksum",
        Mock(side_effect=["a" * 64, "b" * 64]),
    )
    api_mock = Mock()
    load_mock = Mock()
    monkeypatch.setattr(pipeline, "extract_products", api_mock)
    monkeypatch.setattr(pipeline, "load_data", load_mock)

    with pytest.raises(RuntimeError, match="CSV изменился"):
        pipeline.run_etl(csv_file, "https://example.test/products")

    api_mock.assert_not_called()
    load_mock.assert_not_called()


def test_run_etl_forwards_snapshot_flags(monkeypatch, csv_file, fake_api):
    loader = Mock(return_value={})
    monkeypatch.setattr(pipeline, "load_data", loader)

    pipeline.run_etl(
        csv_file,
        "https://example.test/products",
        snapshot_is_complete=False,
        allow_empty_snapshot=True,
        allow_empty_catalog=True,
    )

    assert loader.call_args.kwargs["snapshot_is_complete"] is False
    assert loader.call_args.kwargs["allow_empty_snapshot"] is True
    assert loader.call_args.kwargs["allow_empty_catalog"] is True


def test_run_etl_api_error_does_not_write(monkeypatch, csv_file):
    api_mock = Mock(side_effect=RuntimeError("API unavailable"))
    load_mock = Mock()
    monkeypatch.setattr(pipeline, "extract_products", api_mock)
    monkeypatch.setattr(pipeline, "load_data", load_mock)

    with pytest.raises(RuntimeError, match="API unavailable"):
        pipeline.run_etl(csv_file, "https://example.test/products")

    load_mock.assert_not_called()


def test_run_etl_transform_error_does_not_write(monkeypatch, csv_file, fake_api):
    transform_mock = Mock(side_effect=ValueError("bad source data"))
    load_mock = Mock()
    monkeypatch.setattr(pipeline, "transform_data", transform_mock)
    monkeypatch.setattr(pipeline, "load_data", load_mock)

    with pytest.raises(ValueError, match="bad source data"):
        pipeline.run_etl(csv_file, "https://example.test/products")

    load_mock.assert_not_called()


@pytest.mark.parametrize("sources_changed", [True, False])
def test_run_etl_execution_statistics(
    monkeypatch,
    csv_file,
    fake_api,
    sources_changed,
):
    extract_mock, _ = fake_api

    with csv_file.open("a", encoding="utf-8") as file:
        file.write("502,101,999,1,10.00,2026-12-05\n")

    raw_products = [
        {
            "id": 5,
            "title": "Keyboard",
            "category": "Electronics",
        },
        {
            "id": 6,
            "title": "",
            "category": "Electronics",
        },
    ]

    extract_mock.return_value = (
        pd.DataFrame(raw_products),
        raw_products,
    )

    load_result = {
        "orders_changed": sources_changed,
        "products_changed": sources_changed,
        "orders_revalidated": sources_changed,
    }

    mock_loader = Mock(return_value=load_result)

    monkeypatch.setattr(pipeline, "load_data", mock_loader)

    monkeypatch.setattr(
        pipeline,
        "perf_counter",
        Mock(
            side_effect=[
                100.0,
                101.5,
                102.0,
                105.0,
            ]
        ),
    )

    result = pipeline.run_etl(
        csv_file,
        "https://example.test/products",
    )

    assert UUID(result["run_id"]).version == 4

    assert result["extract_seconds"] == pytest.approx(1.5)
    assert result["transform_seconds"] == pytest.approx(0.5)
    assert result["load_seconds"] == pytest.approx(3.0)
    assert result["total_seconds"] == pytest.approx(5.0)

    assert result["extracted_order_rows"] == 2
    assert result["valid_order_rows"] == 1
    assert result["invalid_order_rows"] == 1

    assert result["extracted_product_rows"] == 2
    assert result["valid_product_rows"] == 1
    assert result["invalid_product_rows"] == 1

    assert result["orders_changed"] is sources_changed
    assert result["products_changed"] is sources_changed
    assert result["orders_revalidated"] is sources_changed

    assert json.loads(json.dumps(result)) == result

    mock_loader.assert_called_once()


def test_run_etl_generates_unique_run_ids(
    monkeypatch,
    csv_file,
    fake_api,
):
    monkeypatch.setattr(
        pipeline,
        "load_data",
        Mock(
            return_value={
                "orders_changed": False,
                "products_changed": False,
                "orders_revalidated": False,
            }
        ),
    )

    first = pipeline.run_etl(
        csv_file,
        "https://example.test/products",
    )

    second = pipeline.run_etl(
        csv_file,
        "https://example.test/products",
    )

    assert first["run_id"] != second["run_id"]
