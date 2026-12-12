from unittest.mock import Mock

import pytest

import main
from main import get_env_bool, parse_args

ETL_ENV_VARS = (
    "ORDERS_PATH",
    "API_URL",
    "SNAPSHOT_IS_COMPLETE",
    "ALLOW_EMPTY_SNAPSHOT",
    "ALLOW_EMPTY_CATALOG",
)


@pytest.fixture(autouse=True)
def clear_etl_env(monkeypatch):
    for name in ETL_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize(
    "value, expected",
    [
        ("true", True),
        ("1", True),
        ("yes", True),
        ("false", False),
        ("0", False),
        ("no", False),
        (" TRUE ", True),
        (" FaLsE ", False),
    ],
)
def test_get_env_bool_valid(monkeypatch, value, expected):
    monkeypatch.setenv("ALLOW_EMPTY_CATALOG", value)

    result = get_env_bool("ALLOW_EMPTY_CATALOG", not expected)

    assert result is expected


@pytest.mark.parametrize("default", [True, False])
def test_get_env_bool_default(default):
    result = get_env_bool("ALLOW_EMPTY_CATALOG", default)

    assert result is default


@pytest.mark.parametrize("value", ["ture", "", "2", "unknown"])
def test_get_env_bool_invalid(monkeypatch, value):
    monkeypatch.setenv("ALLOW_EMPTY_CATALOG", value)

    with pytest.raises(ValueError, match="ALLOW_EMPTY_CATALOG"):
        get_env_bool("ALLOW_EMPTY_CATALOG", False)


def test_parse_args_defaults():
    args = parse_args([])

    assert args.orders_path == "data/orders.csv"
    assert args.api_url == "https://dummyjson.com/products?limit=0"
    assert args.snapshot_is_complete is True
    assert args.allow_empty_snapshot is False
    assert args.allow_empty_catalog is False


def test_parse_args_environment(monkeypatch):
    monkeypatch.setenv("ORDERS_PATH", "data/env_orders.csv")
    monkeypatch.setenv("API_URL", "https://example.test/env")
    monkeypatch.setenv("SNAPSHOT_IS_COMPLETE", "false")
    monkeypatch.setenv("ALLOW_EMPTY_SNAPSHOT", "true")
    monkeypatch.setenv("ALLOW_EMPTY_CATALOG", "true")

    args = parse_args([])

    assert args.orders_path == "data/env_orders.csv"
    assert args.api_url == "https://example.test/env"
    assert args.snapshot_is_complete is False
    assert args.allow_empty_snapshot is True
    assert args.allow_empty_catalog is True


def test_parse_args_cli_overrides_environment(monkeypatch):
    monkeypatch.setenv("ORDERS_PATH", "data/env_orders.csv")
    monkeypatch.setenv("API_URL", "https://example.test/env")
    monkeypatch.setenv("SNAPSHOT_IS_COMPLETE", "true")
    monkeypatch.setenv("ALLOW_EMPTY_SNAPSHOT", "false")
    monkeypatch.setenv("ALLOW_EMPTY_CATALOG", "true")

    args = parse_args(
        [
            "--orders-path",
            "data/cli_orders.csv",
            "--api-url",
            "https://example.test/cli",
            "--no-snapshot-is-complete",
            "--allow-empty-snapshot",
            "--no-allow-empty-catalog",
        ]
    )

    assert args.orders_path == "data/cli_orders.csv"
    assert args.api_url == "https://example.test/cli"
    assert args.snapshot_is_complete is False
    assert args.allow_empty_snapshot is True
    assert args.allow_empty_catalog is False


@pytest.mark.parametrize(
    "flag, attribute, expected",
    [
        ("--snapshot-is-complete", "snapshot_is_complete", True),
        ("--no-snapshot-is-complete", "snapshot_is_complete", False),
        ("--allow-empty-snapshot", "allow_empty_snapshot", True),
        ("--no-allow-empty-snapshot", "allow_empty_snapshot", False),
        ("--allow-empty-catalog", "allow_empty_catalog", True),
        ("--no-allow-empty-catalog", "allow_empty_catalog", False),
    ],
)
def test_parse_args_boolean_flags(flag, attribute, expected):
    args = parse_args([flag])

    assert getattr(args, attribute) is expected


def test_parse_args_invalid_environment(monkeypatch):
    monkeypatch.setenv("ALLOW_EMPTY_CATALOG", "invalid")

    with pytest.raises(ValueError, match="ALLOW_EMPTY_CATALOG"):
        parse_args([])


@pytest.mark.parametrize(
    "flag, expected",
    [
        ("--allow-empty-catalog", True),
        ("--no-allow-empty-catalog", False),
    ],
)
def test_parse_args_cli_overrides_invalid_environment(monkeypatch, flag, expected):
    monkeypatch.setenv("ALLOW_EMPTY_CATALOG", "invalid")

    args = parse_args([flag])

    assert args.allow_empty_catalog is expected


def test_parse_args_unknown_argument():
    with pytest.raises(SystemExit) as exc_info:
        parse_args(["--unknown-argument"])

    assert exc_info.value.code == 2


def test_main_calls_run_etl(monkeypatch):
    mock_load_dotenv = Mock()
    mock_run_etl = Mock()

    monkeypatch.setattr(main, "load_dotenv", mock_load_dotenv)
    monkeypatch.setattr(main, "run_etl", mock_run_etl)

    main.main(
        [
            "--orders-path",
            "data/test_orders.csv",
            "--api-url",
            "https://example.test/products",
            "--no-snapshot-is-complete",
            "--allow-empty-snapshot",
            "--no-allow-empty-catalog",
        ]
    )

    mock_load_dotenv.assert_called_once_with()

    mock_run_etl.assert_called_once_with(
        orders_path="data/test_orders.csv",
        api_url="https://example.test/products",
        snapshot_is_complete=False,
        allow_empty_snapshot=True,
        allow_empty_catalog=False,
    )


def test_main_loads_environment_before_parsing(monkeypatch):
    def fake_load_dotenv():
        monkeypatch.setenv("ORDERS_PATH", "data/env_orders.csv")

    mock_run_etl = Mock()

    monkeypatch.setattr(main, "load_dotenv", fake_load_dotenv)
    monkeypatch.setattr(main, "run_etl", mock_run_etl)

    main.main([])

    mock_run_etl.assert_called_once_with(
        orders_path="data/env_orders.csv",
        api_url="https://dummyjson.com/products?limit=0",
        snapshot_is_complete=True,
        allow_empty_snapshot=False,
        allow_empty_catalog=False,
    )


@pytest.mark.parametrize(
    "argv, exit_code",
    [
        (["--help"], 0),
        (["--unknown-argument"], 2),
    ],
)
def test_main_does_not_run_etl_on_cli_exit(monkeypatch, argv, exit_code):
    mock_run_etl = Mock()

    monkeypatch.setattr(main, "load_dotenv", Mock())
    monkeypatch.setattr(main, "run_etl", mock_run_etl)

    with pytest.raises(SystemExit) as exc_info:
        main.main(argv)

    assert exc_info.value.code == exit_code
    mock_run_etl.assert_not_called()
