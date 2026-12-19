import argparse
import os
import sys
from logging_config import LOG_LEVELS, configure_logging
import logging
from dotenv import load_dotenv

from etl_pipeline import run_etl

logger = logging.getLogger("mini_etl.main")


class ConfigurationError(ValueError):
    """Invalid application configuration."""


def get_env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)

    if value is None:
        return default

    normalized = value.strip().lower()

    if normalized in {"true", "1", "yes"}:
        return True

    if normalized in {"false", "0", "no"}:
        return False

    raise ConfigurationError(
        f"Invalid boolean value for {name}. " "Expected true, false, 1, 0, yes or no."
    )


def parse_args(
    argv: list[str] | None = None,
) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Mini ETL Pipeline")

    parser.add_argument(
        "--orders-path",
        type=str,
        default=os.getenv("ORDERS_PATH", "data/orders.csv"),
        help="Path to orders CSV file",
    )

    parser.add_argument(
        "--api-url",
        type=str,
        default=os.getenv(
            "API_URL",
            "https://dummyjson.com/products?limit=0",
        ),
        help="Products API URL",
    )

    parser.add_argument(
        "--snapshot-is-complete",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Treat the orders CSV as a complete snapshot",
    )

    parser.add_argument(
        "--allow-empty-snapshot",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Allow an empty orders snapshot",
    )

    parser.add_argument(
        "--allow-empty-catalog",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Allow an empty products catalog",
    )

    parser.add_argument(
        "--log-level",
        type=str.upper,
        choices=LOG_LEVELS,
        default=None,
        help="Application logging level",
    )

    parser.add_argument(
        "--log-file",
        type=str,
        default=None,
        help="Optional path to log file",
    )

    args = parser.parse_args(argv)

    if args.snapshot_is_complete is None:
        args.snapshot_is_complete = get_env_bool("SNAPSHOT_IS_COMPLETE", True)

    if args.allow_empty_snapshot is None:
        args.allow_empty_snapshot = get_env_bool("ALLOW_EMPTY_SNAPSHOT", False)

    if args.allow_empty_catalog is None:
        args.allow_empty_catalog = get_env_bool("ALLOW_EMPTY_CATALOG", False)

    if args.log_level is None:
        args.log_level = os.getenv("LOG_LEVEL", "INFO").strip().upper()

    if args.log_level not in LOG_LEVELS:
        parser.error(
            f"Invalid logging level: {args.log_level!r}. "
            f"Expected one of: {', '.join(LOG_LEVELS)}"
        )

    if args.log_file is None:
        args.log_file = os.getenv("LOG_FILE")

    if args.log_file is not None:
        args.log_file = args.log_file.strip() or None

    return args


def main(argv: list[str] | None = None) -> int:
    try:
        load_dotenv()
        args = parse_args(argv)

    except ConfigurationError as exc:
        print(
            f"Configuration error: {exc}",
            file=sys.stderr,
        )
        return 2

    except Exception as exc:
        print(
            f"Application initialization failed: {type(exc).__name__}",
            file=sys.stderr,
        )
        return 1

    try:
        configure_logging(
            level=args.log_level,
            log_file=args.log_file,
        )

    except Exception as exc:
        print(
            f"Logging initialization failed: {type(exc).__name__}",
            file=sys.stderr,
        )
        return 1

    logger.info("ETL run started")

    logger.debug(
        "Snapshot configuration: complete=%s, "
        "allow_empty_snapshot=%s, allow_empty_catalog=%s",
        args.snapshot_is_complete,
        args.allow_empty_snapshot,
        args.allow_empty_catalog,
    )

    try:
        run_etl(
            orders_path=args.orders_path,
            api_url=args.api_url,
            snapshot_is_complete=args.snapshot_is_complete,
            allow_empty_snapshot=args.allow_empty_snapshot,
            allow_empty_catalog=args.allow_empty_catalog,
        )

    except Exception:
        logger.exception("ETL run failed")
        return 1

    logger.info("ETL run completed successfully")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
