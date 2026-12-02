import hashlib
import json
import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv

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
