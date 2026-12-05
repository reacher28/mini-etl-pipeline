from pathlib import Path

from extract import extract_orders, extract_products
from load import (
    calculate_api_checksum,
    calculate_file_checksum,
    load_data,
)
from transform import transform_data


def run_etl(
    orders_path: str | Path,
    api_url: str,
    *,
    snapshot_is_complete: bool = True,
    allow_empty_snapshot: bool = False,
    allow_empty_catalog: bool = False,
) -> dict[str, bool]:
    """Загружает один снимок CSV и API в PostgreSQL."""

    path = Path(orders_path)
    orders_checksum_before = calculate_file_checksum(path)
    source_orders = extract_orders(str(path))
    orders_checksum_after = calculate_file_checksum(path)

    if orders_checksum_before != orders_checksum_after:
        raise RuntimeError("CSV изменился во время чтения. Загрузка отменена.")

    products, raw_products = extract_products(api_url, return_raw=True)
    products_checksum = calculate_api_checksum(raw_products)

    (
        processed_orders,
        valid_products,
        invalid_orders,
        invalid_products,
    ) = transform_data(source_orders, products)

    return load_data(
        source_orders,
        processed_orders,
        valid_products,
        invalid_orders,
        invalid_products,
        orders_checksum=orders_checksum_after,
        products_checksum=products_checksum,
        snapshot_is_complete=snapshot_is_complete,
        allow_empty_snapshot=allow_empty_snapshot,
        allow_empty_catalog=allow_empty_catalog,
    )
