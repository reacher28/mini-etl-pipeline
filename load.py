import hashlib
import json
import os
from pathlib import Path
import math
from datetime import date, datetime
from decimal import Decimal
import numpy as np
from psycopg.types.json import Jsonb
import psycopg
import logging
from dotenv import load_dotenv
import pandas as pd
from transform import parse_bigint

load_dotenv()
logger = logging.getLogger("mini_etl.load")


def get_connection() -> psycopg.Connection:
    return psycopg.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=os.getenv("DB_PORT", "5432"),
        dbname=os.environ["DB_NAME"],
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
    )


def calculate_file_checksum(filepath: str | Path) -> str:
    hasher = hashlib.sha256()

    with open(filepath, "rb") as file:
        while chunk := file.read(8192):
            hasher.update(chunk)

    return hasher.hexdigest()


def calculate_api_checksum(products: list[dict]) -> str:
    normalized_products = [
        json.dumps(
            product,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
        for product in products
    ]

    normalized_products.sort()

    canonical_json = json.dumps(
        normalized_products,
        ensure_ascii=False,
        separators=(",", ":"),
    )

    return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()


def is_source_changed(
    cur,
    source_type: str,
    source_name: str,
    new_checksum: str,
) -> bool:
    last_checksum = get_last_checksum(
        cur,
        source_type,
        source_name,
    )

    return new_checksum != last_checksum


def get_last_checksum(
    cur,
    source_type: str,
    source_name: str,
) -> str | None:
    sql = """
        SELECT checksum_sha256
        FROM etl_batches
        WHERE source_type = %s
          AND source_name = %s
        ORDER BY id DESC
        LIMIT 1
    """

    cur.execute(sql, (source_type, source_name))
    row = cur.fetchone()

    return row[0] if row is not None else None


def register_batch(
    cur,
    source_type: str,
    source_name: str,
    checksum: str,
) -> int:
    sql = """
        INSERT INTO etl_batches (
            source_type,
            source_name,
            checksum_sha256
        )
        VALUES (%s, %s, %s)
        RETURNING id;
    """

    cur.execute(sql, (source_type, source_name, checksum))
    row = cur.fetchone()

    if row is None:
        raise RuntimeError("Не удалось получить ID новой партии")

    return row[0]


def load_product_versions(
    cur,
    valid_products: pd.DataFrame,
    *,
    catalog_is_valid: bool,
) -> dict[int, int]:
    incoming = {
        int(product_id): (title, category)
        for product_id, title, category in valid_products[
            ["product_id", "title", "category"]
        ].itertuples(index=False, name=None)
    }

    if len(incoming) != len(valid_products):
        raise ValueError("Повторяющиеся product_id в valid_products")

    cur.execute("""
        SELECT product_id, version_id, title, category
        FROM product_versions
        WHERE observed_to IS NULL
        FOR UPDATE
    """)

    current = {
        int(product_id): (int(version_id), title, category)
        for product_id, version_id, title, category in cur.fetchall()
    }

    cur.execute("""
        SELECT GREATEST(
            clock_timestamp(),
            MAX(COALESCE(observed_to, observed_from))
                + INTERVAL '1 microsecond'
        )
        FROM product_versions
    """)

    observed_at = cur.fetchone()[0]

    versions = {}

    for product_id, (title, category) in incoming.items():
        previous = current.get(product_id)

        if previous is not None and previous[1:] == (title, category):
            versions[product_id] = previous[0]
            continue

        if previous is not None:
            cur.execute(
                """
                UPDATE product_versions
                SET observed_to = %s
                WHERE version_id = %s
            """,
                (observed_at, previous[0]),
            )

        cur.execute(
            """
            INSERT INTO product_versions (
                product_id,
                title,
                category,
                observed_from
            )
            VALUES (%s, %s, %s, %s)
            RETURNING version_id
        """,
            (product_id, title, category, observed_at),
        )

        row = cur.fetchone()

        if row is None:
            raise RuntimeError("Не удалось получить version_id товара")

        versions[product_id] = int(row[0])

    if catalog_is_valid:
        for product_id, (version_id, _, _) in current.items():
            if product_id not in incoming:
                cur.execute(
                    """
                    UPDATE product_versions
                    SET observed_to = %s
                    WHERE version_id = %s
                """,
                    (observed_at, version_id),
                )

    return versions


def prepare_processed_orders(
    processed_orders: pd.DataFrame,
    version_ids: dict[int, int],
) -> list[dict]:
    columns = [
        "order_item_id",
        "order_id",
        "product_id",
        "quantity",
        "unit_price",
        "date",
        "revenue",
    ]

    rows = []

    for (
        order_item_id,
        order_id,
        product_id,
        quantity,
        unit_price,
        order_date,
        revenue,
    ) in processed_orders[columns].itertuples(index=False, name=None):
        product_id = int(product_id)

        if product_id not in version_ids:
            raise ValueError(f"Не найдена версия товара: product_id={product_id}")

        rows.append(
            {
                "order_item_id": int(order_item_id),
                "order_id": int(order_id),
                "product_id": product_id,
                "product_version_id": int(version_ids[product_id]),
                "quantity": int(quantity),
                "unit_price": unit_price,
                "date": order_date,
                "revenue": revenue,
            }
        )

    return rows


def load_processed_orders(
    cur,
    processed_orders: pd.DataFrame,
    version_ids: dict[int, int],
) -> None:
    rows = prepare_processed_orders(
        processed_orders,
        version_ids,
    )

    if not rows:
        return

    sql = """
        INSERT INTO processed_orders (
            order_item_id,
            order_id,
            product_id,
            product_version_id,
            quantity,
            unit_price,
            date,
            revenue
        )
        VALUES (
            %(order_item_id)s,
            %(order_id)s,
            %(product_id)s,
            %(product_version_id)s,
            %(quantity)s,
            %(unit_price)s,
            %(date)s,
            %(revenue)s
        )
        ON CONFLICT (order_item_id)
        DO UPDATE SET
            order_id = EXCLUDED.order_id,
            product_id = EXCLUDED.product_id,
            product_version_id = EXCLUDED.product_version_id,
            quantity = EXCLUDED.quantity,
            unit_price = EXCLUDED.unit_price,
            date = EXCLUDED.date,
            revenue = EXCLUDED.revenue
        WHERE (
            processed_orders.order_id,
            processed_orders.product_id,
            processed_orders.quantity,
            processed_orders.unit_price,
            processed_orders.date,
            processed_orders.revenue
        ) IS DISTINCT FROM (
            EXCLUDED.order_id,
            EXCLUDED.product_id,
            EXCLUDED.quantity,
            EXCLUDED.unit_price,
            EXCLUDED.date,
            EXCLUDED.revenue
        )
    """

    cur.executemany(sql, rows)


def update_order_states(
    cur,
    processed_orders: pd.DataFrame,
    invalid_orders: pd.DataFrame,
    batch_id: int,
) -> None:
    valid_ids = {int(value) for value in processed_orders["order_item_id"]}

    invalid_ids = set()

    for value in invalid_orders["order_item_id"]:
        parsed = parse_bigint(value)

        if parsed is not None and parsed > 0:
            invalid_ids.add(parsed)

    overlap = valid_ids & invalid_ids

    if overlap:
        raise ValueError(f"Заказы одновременно valid и invalid: {sorted(overlap)}")

    if invalid_ids:
        cur.execute(
            """
            DELETE FROM processed_orders
            WHERE order_item_id = ANY(%s)
            """,
            (sorted(invalid_ids),),
        )

    rows = [(order_id, batch_id, "valid") for order_id in sorted(valid_ids)] + [
        (order_id, batch_id, "invalid") for order_id in sorted(invalid_ids)
    ]

    if not rows:
        return

    sql = """
        INSERT INTO order_states (
            order_item_id,
            last_batch_id,
            status
        )
        VALUES (%s, %s, %s)
        ON CONFLICT (order_item_id)
        DO UPDATE SET
            last_batch_id = EXCLUDED.last_batch_id,
            status = EXCLUDED.status,
            updated_at = NOW()
        WHERE (
            order_states.last_batch_id,
            order_states.status
        ) IS DISTINCT FROM (
            EXCLUDED.last_batch_id,
            EXCLUDED.status
        )
    """

    cur.executemany(sql, rows)


def to_json_compatible(value):
    if value is None or value is pd.NA or value is pd.NaT:
        return None

    if isinstance(value, np.generic):
        return to_json_compatible(value.item())

    if isinstance(value, dict):
        return {key: to_json_compatible(item) for key, item in value.items()}

    if isinstance(value, (list, tuple)):
        return [to_json_compatible(item) for item in value]

    if isinstance(value, float) and not math.isfinite(value):
        return None

    if isinstance(value, Decimal):
        return str(value) if value.is_finite() else None

    if isinstance(value, (date, datetime)):
        return value.isoformat()

    return value


def prepare_invalid_orders(
    invalid_orders: pd.DataFrame,
    batch_id: int,
) -> list[dict]:
    prepared = []

    for row in invalid_orders.to_dict(orient="records"):
        errors = row.pop("validation_errors")

        if not isinstance(errors, list) or not errors:
            raise ValueError("У невалидного заказа должен быть список ошибок")

        order_item_id = parse_bigint(row.get("order_item_id"))

        if order_item_id is not None and order_item_id <= 0:
            order_item_id = None

        prepared.append(
            {
                "batch_id": batch_id,
                "order_item_id": order_item_id,
                "raw_data": to_json_compatible(row),
                "validation_errors": errors,
            }
        )

    return prepared


def load_invalid_orders(
    cur,
    invalid_orders: pd.DataFrame,
    batch_id: int,
) -> None:
    rows = prepare_invalid_orders(invalid_orders, batch_id)

    if not rows:
        return

    params = [
        {
            **row,
            "raw_data": Jsonb(row["raw_data"]),
            "validation_errors": Jsonb(row["validation_errors"]),
        }
        for row in rows
    ]

    sql = """
        INSERT INTO invalid_orders (
            batch_id,
            order_item_id,
            raw_data,
            validation_errors
        )
        VALUES (
            %(batch_id)s,
            %(order_item_id)s,
            %(raw_data)s,
            %(validation_errors)s
        )
    """

    cur.executemany(sql, params)


def prepare_invalid_products(
    invalid_products: pd.DataFrame,
    batch_id: int,
) -> list[dict]:
    prepared = []

    for row in invalid_products.to_dict(orient="records"):
        errors = row.pop("validation_errors")

        if not isinstance(errors, list) or not errors:
            raise ValueError("У невалидного товара должен быть список ошибок")

        prepared.append(
            {
                "batch_id": batch_id,
                "raw_data": to_json_compatible(row),
                "validation_errors": errors,
            }
        )

    return prepared


def load_invalid_products(
    cur,
    invalid_products: pd.DataFrame,
    batch_id: int,
) -> None:
    rows = prepare_invalid_products(invalid_products, batch_id)

    if not rows:
        return

    params = [
        {
            **row,
            "raw_data": Jsonb(row["raw_data"]),
            "validation_errors": Jsonb(row["validation_errors"]),
        }
        for row in rows
    ]

    sql = """
        INSERT INTO invalid_products (
            batch_id,
            raw_data,
            validation_errors
        )
        VALUES (
            %(batch_id)s,
            %(raw_data)s,
            %(validation_errors)s
        )
    """

    cur.executemany(sql, params)


def remove_missing_orders(
    cur,
    source_orders: pd.DataFrame,
    *,
    snapshot_is_complete: bool,
    allow_empty_snapshot: bool = False,
) -> None:
    if not snapshot_is_complete:
        logger.debug("Missing orders removal skipped: partial snapshot")
        return

    if "order_item_id" not in source_orders.columns:
        raise ValueError("В CSV отсутствует столбец order_item_id")

    if source_orders.empty and not allow_empty_snapshot:
        raise ValueError(
            "Пустой CSV не может удалить все заказы " "без allow_empty_snapshot=True"
        )

    source_ids: set[int] = set()

    for value in source_orders["order_item_id"]:
        order_item_id = parse_bigint(value)

        if order_item_id is None or order_item_id <= 0:
            logger.warning("Missing orders removal skipped: invalid order_item_id")
            return

        if order_item_id in source_ids:
            logger.warning("Missing orders removal skipped: duplicate order_item_id")
            return

        source_ids.add(order_item_id)

    ids = sorted(source_ids)

    logger.debug("Removing orders missing from the complete snapshot")

    cur.execute(
        """
        DELETE FROM processed_orders
        WHERE NOT (order_item_id = ANY(%s::bigint[]))
        """,
        (ids,),
    )

    cur.execute(
        """
        DELETE FROM order_states
        WHERE NOT (order_item_id = ANY(%s::bigint[]))
        """,
        (ids,),
    )


def load_data(
    source_orders: pd.DataFrame,
    processed_orders: pd.DataFrame,
    valid_products: pd.DataFrame,
    invalid_orders: pd.DataFrame,
    invalid_products: pd.DataFrame,
    *,
    orders_checksum: str,
    products_checksum: str,
    orders_source_name: str = "orders",
    products_source_name: str = "catalog",
    snapshot_is_complete: bool = True,
    allow_empty_snapshot: bool = False,
    allow_empty_catalog: bool = False,
) -> dict[str, bool]:

    if valid_products.empty and invalid_products.empty and not allow_empty_catalog:
        raise ValueError("Пустой каталог API требует allow_empty_catalog=True")

    with get_connection() as conn:
        with conn.cursor() as cur:
            logger.debug("Database connection established")

            orders_changed = is_source_changed(
                cur, "orders_csv", orders_source_name, orders_checksum
            )

            products_changed = is_source_changed(
                cur, "products_api", products_source_name, products_checksum
            )

            logger.info(
                "Source changes: orders=%s, products=%s",
                orders_changed,
                products_changed,
            )

            result = {
                "orders_changed": orders_changed,
                "products_changed": products_changed,
                "orders_revalidated": orders_changed or products_changed,
            }

            if not result["orders_revalidated"]:
                logger.info("Sources unchanged. Loading skipped")
                return result

            if products_changed:
                logger.info("Synchronizing product catalog")

                products_batch_id = register_batch(
                    cur,
                    "products_api",
                    products_source_name,
                    products_checksum,
                )

                logger.debug(
                    "Products batch registered: id=%s",
                    products_batch_id,
                )

                if not invalid_products.empty:
                    logger.warning(
                        "Missing product versions will not be closed: "
                        "catalog contains invalid rows"
                    )

                version_ids = load_product_versions(
                    cur,
                    valid_products,
                    catalog_is_valid=invalid_products.empty,
                )

                load_invalid_products(cur, invalid_products, products_batch_id)

            else:
                logger.debug("Using existing product versions")

                cur.execute("""
                    SELECT product_id, version_id
                    FROM product_versions
                    WHERE observed_to IS NULL
                """)

                version_ids = {
                    int(product_id): int(version_id)
                    for product_id, version_id in cur.fetchall()
                }

            logger.info("Synchronizing orders")

            orders_batch_id = register_batch(
                cur,
                "orders_csv",
                orders_source_name,
                orders_checksum,
            )

            logger.debug(
                "Orders batch registered: id=%s",
                orders_batch_id,
            )

            load_processed_orders(cur, processed_orders, version_ids)

            update_order_states(
                cur,
                processed_orders,
                invalid_orders,
                orders_batch_id,
            )

            load_invalid_orders(cur, invalid_orders, orders_batch_id)

            remove_missing_orders(
                cur,
                source_orders,
                snapshot_is_complete=snapshot_is_complete,
                allow_empty_snapshot=allow_empty_snapshot,
            )

    logger.info("Transaction committed")

    return result
