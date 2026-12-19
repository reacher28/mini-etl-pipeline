import logging
from dataclasses import asdict, dataclass
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from extract import extract_orders, extract_products
from load import (
    calculate_api_checksum,
    calculate_file_checksum,
    load_data,
)
from transform import transform_data

logger = logging.getLogger("mini_etl.pipeline")
stats_logger = logging.getLogger("mini_etl.stats")


@dataclass(frozen=True, slots=True)
class ETLRunStats:
    run_id: str

    extract_seconds: float
    transform_seconds: float
    load_seconds: float
    total_seconds: float

    extracted_order_rows: int
    extracted_product_rows: int

    valid_order_rows: int
    invalid_order_rows: int

    valid_product_rows: int
    invalid_product_rows: int


def run_etl(
    orders_path: str | Path,
    api_url: str,
    *,
    snapshot_is_complete: bool = True,
    allow_empty_snapshot: bool = False,
    allow_empty_catalog: bool = False,
) -> dict[str, str | int | float | bool]:
    """Загружает один снимок CSV и API в PostgreSQL."""

    run_id = str(uuid4())
    start_time = perf_counter()

    stats_logger.info("ETL run ID: %s", run_id)

    try:
        # Extract
        logger.info("Extract stage started")

        path = Path(orders_path)
        orders_checksum_before = calculate_file_checksum(path)
        source_orders = extract_orders(str(path))
        orders_checksum_after = calculate_file_checksum(path)

        if orders_checksum_before != orders_checksum_after:
            raise RuntimeError("CSV изменился во время чтения. Загрузка отменена.")

        products, raw_products = extract_products(api_url, return_raw=True)

        products_checksum = calculate_api_checksum(raw_products)

        logger.info("Extract stage completed")

        extract_end = perf_counter()

        # Transform
        logger.info("Transform stage started")

        (
            processed_orders,
            valid_products,
            invalid_orders,
            invalid_products,
        ) = transform_data(source_orders, products)

        logger.info("Transform stage completed")

        transform_end = perf_counter()

        # Load
        logger.info("Load stage started")

        load_result = load_data(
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

        logger.info("Load stage completed")

        load_end = perf_counter()

    except Exception:
        stats_logger.error(
            "ETL run aborted: run_id=%s, total_seconds=%.3f",
            run_id,
            perf_counter() - start_time,
        )
        raise

    stats = ETLRunStats(
        run_id=run_id,
        extract_seconds=extract_end - start_time,
        transform_seconds=transform_end - extract_end,
        load_seconds=load_end - transform_end,
        total_seconds=load_end - start_time,
        extracted_order_rows=len(source_orders),
        extracted_product_rows=len(products),
        valid_order_rows=len(processed_orders),
        invalid_order_rows=len(invalid_orders),
        valid_product_rows=len(valid_products),
        invalid_product_rows=len(invalid_products),
    )

    result = {
        **load_result,
        **asdict(stats),
    }

    stats_logger.info("ETL run summary: %s", result)

    return result
