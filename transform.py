import pandas as pd
import numpy as np
import re
from numbers import Integral
from decimal import Decimal, InvalidOperation
from datetime import date
import logging

logger = logging.getLogger("mini_etl.transform")


def parse_unit_price(value: object) -> Decimal | None:
    if isinstance(value, (bool, np.bool_)):
        return None

    try:
        price = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError):
        return None

    if not price.is_finite():
        return None

    if not Decimal("0") <= price <= Decimal("9999999999.99"):
        return None

    try:
        normalized_price = price.quantize(Decimal("0.01"))
    except InvalidOperation:
        return None

    if price != normalized_price:
        return None

    return normalized_price


def parse_order_date(value: object) -> date | None:
    if type(value) is date:
        return value

    if not isinstance(value, str):
        return None

    text = value.strip()

    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text) is None:
        return None

    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def parse_bigint(value: object) -> int | None:
    if isinstance(value, (bool, np.bool_)):
        return None

    if isinstance(value, Integral):
        number = int(value)
    elif isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r"[+-]?[0-9]+", text) is None:
            return None

        digits = text.lstrip("+-").lstrip("0") or "0"
        if len(digits) > 19:
            return None

        number = int(digits)
        if text.startswith("-"):
            number = -number
    elif isinstance(value, (float, np.floating)):
        if not np.isfinite(value) or value % 1 != 0:
            return None
        number = int(value)
    else:
        return None

    return number if -(2**63) <= number <= (2**63 - 1) else None


def parse_bigint_column(column: pd.Series) -> pd.Series:
    return pd.Series(
        [parse_bigint(value) for value in column],
        index=column.index,
        dtype=object,
    ).astype("Int64")


def validate_orders(orders: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    original_orders = orders
    orders = orders.copy()

    orders["quantity"] = pd.to_numeric(orders["quantity"], errors="coerce")
    orders["unit_price"] = orders["unit_price"].map(parse_unit_price)
    orders["date"] = orders["date"].map(parse_order_date)

    quantity = orders["quantity"]
    unit_price = orders["unit_price"]
    raw_order_item_ids = original_orders["order_item_id"]
    raw_order_ids = original_orders["order_id"]
    raw_product_ids = original_orders["product_id"]

    order_item_ids = parse_bigint_column(raw_order_item_ids)
    order_ids = parse_bigint_column(raw_order_ids)
    product_ids = parse_bigint_column(raw_product_ids)

    missing_order_item_id = raw_order_item_ids.isna()
    missing_order_id = raw_order_ids.isna()
    missing_product_id = raw_product_ids.isna()

    invalid_order_item_id = ~missing_order_item_id & (
        order_item_ids.isna() | order_item_ids.le(0).fillna(False)
    )

    invalid_order_id = ~missing_order_id & (
        order_ids.isna() | order_ids.le(0).fillna(False)
    )

    invalid_product_id = ~missing_product_id & (
        product_ids.isna() | product_ids.le(0).fillna(False)
    )

    invalid_quantity = (
        quantity.isna()
        | (quantity <= 0)
        | ~np.isfinite(quantity)
        | (quantity % 1 != 0)
        | (quantity > 2**31 - 1)
    )

    invalid_unit_price = unit_price.isna()

    max_revenue = Decimal("999999999999.99")

    invalid_revenue = pd.Series(
        [
            (False if bad_quantity or bad_price else int(qty) * price > max_revenue)
            for qty, price, bad_quantity, bad_price in zip(
                quantity,
                unit_price,
                invalid_quantity,
                invalid_unit_price,
                strict=True,
            )
        ],
        index=orders.index,
        dtype=bool,
    )

    error_masks = {
        "missing_order_item_id": missing_order_item_id,
        "invalid_order_item_id": invalid_order_item_id,
        "missing_order_id": missing_order_id,
        "invalid_order_id": invalid_order_id,
        "missing_product_id": missing_product_id,
        "invalid_product_id": invalid_product_id,
        "invalid_quantity": invalid_quantity,
        "invalid_unit_price": invalid_unit_price,
        "invalid_revenue": invalid_revenue,
        "duplicate_order_item_id": (
            order_item_ids.notna() & order_item_ids.duplicated(keep=False)
        ),
        "invalid_date": orders["date"].isna(),
    }
    orders["order_item_id"] = order_item_ids
    orders["order_id"] = order_ids
    orders["product_id"] = product_ids

    errors = pd.DataFrame(error_masks)
    invalid_mask = errors.any(axis=1)

    valid_orders = orders[~invalid_mask].copy()
    valid_orders["quantity"] = valid_orders["quantity"].astype("Int64")
    invalid_orders = original_orders[invalid_mask].copy()
    invalid_orders["validation_errors"] = [
        [name for name, failed in row.items() if failed]
        for row in errors.loc[invalid_mask].to_dict(orient="records")
    ]

    return valid_orders, invalid_orders


def validate_products(
    products: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:

    original_ids = products["id"]
    ids = parse_bigint_column(original_ids)
    titles = products["title"].map(
        lambda value: value.strip() if isinstance(value, str) else None
    )
    categories = products["category"].map(
        lambda value: value.strip() if isinstance(value, str) else None
    )

    missing_id = original_ids.isna()

    invalid_id = ~missing_id & (ids.isna() | ids.le(0).fillna(False))

    error_masks = {
        "missing_id": missing_id,
        "invalid_id": invalid_id,
        "duplicate_id": (ids.notna() & ids.duplicated(keep=False)),
        "invalid_title": titles.isna() | (titles == ""),
        "invalid_category": categories.isna() | (categories == ""),
    }

    errors = pd.DataFrame(error_masks)
    invalid_mask = errors.any(axis=1)

    valid_products = products[~invalid_mask].copy()

    valid_products["id"] = ids.loc[~invalid_mask]
    valid_products["title"] = titles.loc[~invalid_mask]
    valid_products["category"] = categories.loc[~invalid_mask]

    invalid_products = products[invalid_mask].copy()

    invalid_products["validation_errors"] = [
        [name for name, failed in row.items() if failed]
        for row in errors.loc[invalid_mask].to_dict(orient="records")
    ]

    return valid_products, invalid_products


def transform_data(
    orders: pd.DataFrame, products: pd.DataFrame
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    raw_orders = orders.reset_index(drop=True)
    raw_products = products.reset_index(drop=True)

    valid_orders, invalid_orders = validate_orders(raw_orders)
    valid_products, invalid_products = validate_products(raw_products)

    matched = valid_orders["product_id"].isin(valid_products["id"])

    order_columns = [
        "order_item_id",
        "order_id",
        "product_id",
        "quantity",
        "unit_price",
        "date",
    ]

    processed_orders = valid_orders.loc[matched, order_columns].copy()

    processed_orders["revenue"] = (
        processed_orders["quantity"] * processed_orders["unit_price"]
    )

    unmatched_orders = raw_orders.loc[valid_orders.index[~matched]].copy()

    unmatched_orders["validation_errors"] = [
        ["unmatched_product_id"] for _ in range(len(unmatched_orders))
    ]

    invalid_orders = pd.concat(
        [invalid_orders, unmatched_orders],
        ignore_index=True,
    )

    valid_products = valid_products.loc[:, ["id", "title", "category"]].rename(
        columns={"id": "product_id"}
    )

    logger.info(
        "Orders transformation completed: valid=%d, invalid=%d",
        len(processed_orders),
        len(invalid_orders),
    )

    logger.info(
        "Products transformation completed: valid=%d, invalid=%d",
        len(valid_products),
        len(invalid_products),
    )

    if not invalid_orders.empty or not invalid_products.empty:
        logger.warning(
            "Data validation issues detected: orders=%d, products=%d",
            len(invalid_orders),
            len(invalid_products),
        )

    logger.debug(
        "Orders with unmatched products: %d",
        len(unmatched_orders),
    )

    return (
        processed_orders,
        valid_products,
        invalid_orders,
        invalid_products,
    )
