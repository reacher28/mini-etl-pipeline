import hashlib
import json
import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv
import pandas as pd

load_dotenv()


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
