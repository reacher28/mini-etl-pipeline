"""Интеграционные тесты Incremental ETL на настоящей PostgreSQL.

Нужна отдельная база (например, mini_etl_integration_test), указанная
в TEST_DB_NAME. Ниже TEST_DB_NAME не может совпадать с DB_NAME.

Каждый тест создаёт изолированную схему внутри тестовой БД и удаляет её.
"""

import hashlib
import os
import uuid
from decimal import Decimal
from pathlib import Path

import pandas as pd
import psycopg
import pytest
from dotenv import load_dotenv
from psycopg import sql

import load as load_module
from etl_pipeline import run_etl
from transform import transform_data

load_dotenv()

ORDER_COLUMNS = [
    "order_item_id",
    "order_id",
    "product_id",
    "quantity",
    "unit_price",
    "date",
]
PRODUCT_COLUMNS = ["id", "title", "category"]


def make_orders(*records):
    return pd.DataFrame(records, columns=ORDER_COLUMNS)


def make_products(*records):
    return pd.DataFrame(records, columns=PRODUCT_COLUMNS)


def order(item_id="501", product_id="5", quantity="2", price="10.00"):
    return {
        "order_item_id": str(item_id),
        "order_id": "1001",
        "product_id": str(product_id),
        "quantity": quantity,
        "unit_price": price,
        "date": "2026-12-05",
    }


def product(product_id=5, title="Keyboard", category="Electronics"):
    return {"id": product_id, "title": title, "category": category}


def schema_file():
    """Находит актуальную SQL-схему в папке sql проекта."""
    project_root = Path(__file__).resolve().parent.parent
    sql_dir = project_root / "sql"

    candidates = [
        sql_dir / "schema_final.sql",
        sql_dir / "schema_revised.sql",
        sql_dir / "schema.sql",
        *sorted(sql_dir.glob("*.sql")),
    ]

    required = (
        "CREATE TABLE",
        "PRODUCT_VERSIONS",
        "ETL_BATCHES",
        "ORDER_STATES",
        "PRODUCT_VERSION_ID",
        "EXCLUDE USING GIST",
    )

    for path in candidates:
        if path.is_file():
            schema = path.read_text(encoding="utf-8")
            normalized = schema.upper()

            if all(fragment in normalized for fragment in required):
                return schema

    raise FileNotFoundError(
        f"Не найдена полная SQL-схема в папке {sql_dir}. "
        "Проверь, что файл содержит таблицы второго этапа."
    )


@pytest.fixture
def pg_db(monkeypatch):
    """Тестовая БД + уникальная временная схема для каждого теста."""
    dbname = os.getenv("TEST_DB_NAME", "").strip()
    production_name = os.getenv("DB_NAME", "").strip()

    if not dbname:
        pytest.skip("Установи TEST_DB_NAME в .env для PostgreSQL-тестов")

    # Предотвращаем случайную запись тестовых данных в рабочую БД.
    if not dbname.lower().endswith("_test") or dbname == production_name:
        pytest.fail(
            "TEST_DB_NAME должна заканчиваться на '_test' " "и отличаться от DB_NAME"
        )

    connection_params = {
        "host": os.getenv("DB_HOST", "localhost"),
        "port": os.getenv("DB_PORT", "5432"),
        "dbname": dbname,
        "user": os.environ["DB_USER"],
        "password": os.environ["DB_PASSWORD"],
    }
    schema_name = f"etl_it_{uuid.uuid4().hex}"
    # Безопасное имя составлено из латиницы, цифр и '_'.
    connection_options = f"-csearch_path={schema_name},public"

    def connect():
        return psycopg.connect(
            **connection_params,
            options=connection_options,
        )

    with psycopg.connect(**connection_params, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema_name)))

    try:
        with connect() as conn:
            # Нет параметров — Psycopg 3 допускает несколько SQL-команд.
            conn.execute(schema_file())

        # Меняем только точку подключения. Все SQL-функции — настоящие.
        monkeypatch.setattr(load_module, "get_connection", connect)
        yield connect
    finally:
        with psycopg.connect(**connection_params, autocommit=True) as admin:
            admin.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                    sql.Identifier(schema_name)
                )
            )


def read_one(connect, query, params=()):
    with connect() as conn:
        return conn.execute(query, params).fetchone()


def read_all(connect, query, params=()):
    with connect() as conn:
        return conn.execute(query, params).fetchall()


def load_snapshot(orders, products):
    """Реальные Transform + Load; только источник данных синтетический."""
    processed, valid_products, invalid_orders, invalid_products = transform_data(
        orders, products
    )
    # Здесь моделируем контрольную сумму CSV. Отдельный тест ниже
    # проверяет реальный calculate_file_checksum через run_etl().
    orders_checksum = hashlib.sha256(
        orders.to_csv(index=False).encode("utf-8")
    ).hexdigest()
    products_checksum = load_module.calculate_api_checksum(
        products.to_dict(orient="records")
    )
    return load_module.load_data(
        orders,
        processed,
        valid_products,
        invalid_orders,
        invalid_products,
        orders_checksum=orders_checksum,
        products_checksum=products_checksum,
    )


def test_first_load_and_repeat_are_idempotent(pg_db):
    orders = make_orders(order())
    products = make_products(product())

    first = load_snapshot(orders, products)
    second = load_snapshot(orders, products)

    assert first == {
        "orders_changed": True,
        "products_changed": True,
        "orders_revalidated": True,
    }
    assert second == {
        "orders_changed": False,
        "products_changed": False,
        "orders_revalidated": False,
    }
    assert read_one(pg_db, "SELECT COUNT(*) FROM etl_batches") == (2,)
    assert read_one(pg_db, "SELECT COUNT(*) FROM product_versions") == (1,)
    assert read_one(pg_db, "SELECT COUNT(*) FROM processed_orders") == (1,)
    assert read_one(pg_db, "SELECT COUNT(*) FROM order_states") == (1,)


def test_scd2_a_b_a_preserves_historical_order_version(pg_db):
    orders = make_orders(order())

    load_snapshot(orders, make_products(product(title="A")))
    original_version_id = read_one(
        pg_db,
        "SELECT product_version_id FROM processed_orders WHERE order_item_id = 501",
    )[0]

    load_snapshot(orders, make_products(product(title="B")))
    load_snapshot(orders, make_products(product(title="A")))

    versions = read_all(
        pg_db,
        """SELECT version_id, title, observed_from, observed_to
           FROM product_versions WHERE product_id = 5
           ORDER BY observed_from""",
    )
    assert [row[1] for row in versions] == ["A", "B", "A"]
    assert len({row[0] for row in versions}) == 3
    assert versions[0][3] == versions[1][2]
    assert versions[1][3] == versions[2][2]
    assert versions[2][3] is None
    assert original_version_id == versions[0][0]
    assert read_one(
        pg_db,
        "SELECT product_version_id FROM processed_orders WHERE order_item_id = 501",
    ) == (original_version_id,)


def test_order_valid_invalid_valid_keeps_error_history(pg_db):
    products = make_products(product())
    load_snapshot(make_orders(order(quantity="2")), products)
    assert read_one(
        pg_db, "SELECT status FROM order_states WHERE order_item_id = 501"
    ) == ("valid",)

    load_snapshot(make_orders(order(quantity="0")), products)
    assert read_one(pg_db, "SELECT COUNT(*) FROM processed_orders") == (0,)
    assert read_one(
        pg_db, "SELECT status FROM order_states WHERE order_item_id = 501"
    ) == ("invalid",)
    assert read_one(pg_db, "SELECT COUNT(*) FROM invalid_orders") == (1,)

    load_snapshot(make_orders(order(quantity="3")), products)
    assert read_one(
        pg_db, "SELECT status FROM order_states WHERE order_item_id = 501"
    ) == ("valid",)
    assert read_one(
        pg_db, "SELECT quantity FROM processed_orders WHERE order_item_id = 501"
    ) == (3,)
    assert read_one(pg_db, "SELECT COUNT(*) FROM invalid_orders") == (1,)


def test_missing_order_removed_without_deleting_history(pg_db):
    products = make_products(product())
    initial = make_orders(order("501"), order("502"))
    load_snapshot(initial, products)

    load_snapshot(make_orders(order("502")), products)

    assert read_all(
        pg_db, "SELECT order_item_id FROM processed_orders ORDER BY order_item_id"
    ) == [(502,)]
    assert read_all(
        pg_db, "SELECT order_item_id FROM order_states ORDER BY order_item_id"
    ) == [(502,)]


def test_catalog_only_change_revalidates_orders(pg_db):
    orders = make_orders(order(product_id="5"))
    initial_catalog = make_products(product(5), product(6, "Mouse"))
    without_five = make_products(product(6, "Mouse"))

    load_snapshot(orders, initial_catalog)
    change = load_snapshot(orders, without_five)

    assert change == {
        "orders_changed": False,
        "products_changed": True,
        "orders_revalidated": True,
    }
    assert read_one(pg_db, "SELECT COUNT(*) FROM processed_orders") == (0,)
    assert read_one(
        pg_db, "SELECT status FROM order_states WHERE order_item_id = 501"
    ) == ("invalid",)
    assert read_one(
        pg_db, "SELECT validation_errors FROM invalid_orders ORDER BY id DESC LIMIT 1"
    ) == (["unmatched_product_id"],)
    assert (
        read_one(
            pg_db,
            """SELECT COUNT(*) FROM product_versions
           WHERE product_id = 5 AND observed_to IS NULL""",
        )
        == (0,)
    )

    load_snapshot(orders, initial_catalog)
    assert read_one(pg_db, "SELECT COUNT(*) FROM processed_orders") == (1,)
    assert read_one(
        pg_db, "SELECT status FROM order_states WHERE order_item_id = 501"
    ) == ("valid",)
    # Предыдущая ошибка остаётся в истории.
    assert read_one(pg_db, "SELECT COUNT(*) FROM invalid_orders") == (1,)


def test_invalid_catalog_keeps_versions_and_records_error(pg_db):
    orders = make_orders(order())
    valid_catalog = make_products(product(5), product(6, "Mouse"))
    broken_catalog = make_products(product(5), product(6, ""))

    load_snapshot(orders, valid_catalog)
    load_snapshot(orders, broken_catalog)

    assert read_one(pg_db, "SELECT COUNT(*) FROM invalid_products") == (1,)
    assert (
        read_one(
            pg_db,
            """SELECT COUNT(*) FROM product_versions
           WHERE product_id = 6 AND observed_to IS NULL""",
        )
        == (1,)
    )
    assert (
        read_one(
            pg_db,
            """SELECT b.source_type FROM invalid_products AS i
           JOIN etl_batches AS b ON b.id = i.batch_id""",
        )
        == ("products_api",)
    )


def test_rollback_removes_all_partial_changes(pg_db):
    empty_orders = make_orders()
    products = make_products(product())

    # При пустом CSV remove_missing_orders() вызовет ошибку в самом конце,
    # уже ПОСЛЕ INSERT партий и товаров — проверяем настоящий rollback.
    with pytest.raises(ValueError, match="Пустой CSV"):
        load_snapshot(empty_orders, products)

    for table in (
        "etl_batches",
        "product_versions",
        "processed_orders",
        "order_states",
        "invalid_orders",
        "invalid_products",
    ):
        assert read_one(pg_db, f"SELECT COUNT(*) FROM {table}") == (0,)


def test_full_extract_transform_load_with_real_file(pg_db, tmp_path, monkeypatch):
    csv_path = tmp_path / "orders.csv"
    csv_path.write_text(
        "order_item_id,order_id,product_id,quantity,unit_price,date\n"
        "9007199254740993,1001,5,2,12.50,2026-12-05\n",
        encoding="utf-8",
    )

    class FakeResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return {"products": [product()]}

    def fake_get(url, timeout):
        assert url == "https://example.test/products"
        assert timeout == 10
        return FakeResponse()

    monkeypatch.setattr("extract.requests.get", fake_get)

    first = run_etl(csv_path, "https://example.test/products")
    second = run_etl(csv_path, "https://example.test/products")

    assert first["orders_revalidated"] is True
    assert second["orders_revalidated"] is False
    assert first["run_id"] != second["run_id"]
    for result in (first, second):
        assert result["extracted_order_rows"] == 1
        assert result["valid_order_rows"] == 1
        assert result["invalid_order_rows"] == 0

        assert result["extracted_product_rows"] == 1
        assert result["valid_product_rows"] == 1
        assert result["invalid_product_rows"] == 0

        assert result["total_seconds"] >= 0

    assert read_one(pg_db, "SELECT COUNT(*) FROM etl_batches") == (2,)
    assert read_one(
        pg_db,
        "SELECT order_item_id, quantity, unit_price, revenue FROM processed_orders",
    ) == (
        9007199254740993,
        2,
        Decimal("12.50"),
        Decimal("25.00"),
    )


def test_invalid_order_id_is_stored_in_history_without_state(pg_db):
    orders = make_orders(order(item_id="bad-id"))
    load_snapshot(orders, make_products(product()))

    raw_id = read_one(
        pg_db,
        """SELECT order_item_id, raw_data ->> 'order_item_id', validation_errors
           FROM invalid_orders""",
    )
    assert raw_id[0] is None
    assert raw_id[1] == "bad-id"
    assert "invalid_order_item_id" in raw_id[2]
    assert read_one(pg_db, "SELECT COUNT(*) FROM order_states") == (0,)
    assert read_one(pg_db, "SELECT COUNT(*) FROM processed_orders") == (0,)
