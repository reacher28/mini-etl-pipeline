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
    "LOG_LEVEL",
    "LOG_FILE",
)


@pytest.fixture(autouse=True)
def clear_etl_env(monkeypatch):
    for name in ETL_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def mock_configure_logging(monkeypatch):
    mock = Mock()

    monkeypatch.setattr(main, "configure_logging", mock)

    return mock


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
    assert args.log_level == "INFO"
    assert args.log_file is None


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


@pytest.mark.parametrize(
    "value, expected",
    [
        ("debug", "DEBUG"),
        ("INFO", "INFO"),
        ("Warning", "WARNING"),
        ("ERROR", "ERROR"),
        ("critical", "CRITICAL"),
    ],
)
def test_parse_args_log_level_cli(value, expected):
    args = parse_args(["--log-level", value])

    assert args.log_level == expected


def test_parse_args_log_level_environment(monkeypatch):
    monkeypatch.setenv("LOG_LEVEL", " debug ")

    args = parse_args([])

    assert args.log_level == "DEBUG"


def test_parse_args_log_level_cli_overrides_environment(monkeypatch):
    monkeypatch.setenv("LOG_LEVEL", "ERROR")

    args = parse_args(["--log-level", "DEBUG"])

    assert args.log_level == "DEBUG"


def test_parse_args_invalid_log_level_cli():
    with pytest.raises(SystemExit) as exc_info:
        parse_args(["--log-level", "INVALID"])

    assert exc_info.value.code == 2


def test_parse_args_invalid_log_level_environment(monkeypatch):
    monkeypatch.setenv("LOG_LEVEL", "INVALID")

    with pytest.raises(SystemExit) as exc_info:
        parse_args([])

    assert exc_info.value.code == 2


def test_parse_args_cli_overrides_invalid_log_level(monkeypatch):
    monkeypatch.setenv("LOG_LEVEL", "INVALID")

    args = parse_args(["--log-level", "INFO"])

    assert args.log_level == "INFO"


@pytest.mark.parametrize(
    "value, expected",
    [
        ("logs/etl.log", "logs/etl.log"),
        ("  logs/etl.log  ", "logs/etl.log"),
        ("", None),
        ("   ", None),
    ],
)
def test_parse_args_log_file_environment(monkeypatch, value, expected):
    monkeypatch.setenv("LOG_FILE", value)

    args = parse_args([])

    assert args.log_file == expected


@pytest.mark.parametrize(
    "value, expected",
    [
        ("logs/cli.log", "logs/cli.log"),
        ("  logs/cli.log  ", "logs/cli.log"),
        ("", None),
        ("   ", None),
    ],
)
def test_parse_args_log_file_cli(monkeypatch, value, expected):
    monkeypatch.setenv("LOG_FILE", "logs/env.log")

    args = parse_args(["--log-file", value])

    assert args.log_file == expected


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
def test_main_does_not_run_etl_on_cli_exit(
    monkeypatch, argv, exit_code, mock_configure_logging
):
    mock_run_etl = Mock()

    monkeypatch.setattr(main, "load_dotenv", Mock())
    monkeypatch.setattr(main, "run_etl", mock_run_etl)

    with pytest.raises(SystemExit) as exc_info:
        main.main(argv)

    assert exc_info.value.code == exit_code

    mock_configure_logging.assert_not_called()
    mock_run_etl.assert_not_called()


def test_main_configures_logging_before_etl(monkeypatch, mock_configure_logging):
    mock_run_etl = Mock()
    mock_manager = Mock()

    mock_manager.attach_mock(mock_configure_logging, "configure_logging")
    mock_manager.attach_mock(mock_run_etl, "run_etl")

    monkeypatch.setattr(main, "load_dotenv", Mock())
    monkeypatch.setattr(main, "run_etl", mock_run_etl)

    main.main(
        [
            "--log-level",
            "DEBUG",
            "--log-file",
            "logs/test.log",
        ]
    )

    mock_configure_logging.assert_called_once_with(
        level="DEBUG",
        log_file="logs/test.log",
    )

    mock_run_etl.assert_called_once()

    assert [call[0] for call in mock_manager.mock_calls] == [
        "configure_logging",
        "run_etl",
    ]


def test_main_invalid_configuration(monkeypatch, capsys, mock_configure_logging):
    monkeypatch.setattr(main, "load_dotenv", Mock())

    monkeypatch.setenv("ALLOW_EMPTY_CATALOG", "invalid")

    mock_run_etl = Mock()

    monkeypatch.setattr(main, "run_etl", mock_run_etl)

    exit_code = main.main([])

    captured = capsys.readouterr()

    assert exit_code == 2
    assert "Configuration error" in captured.err
    assert "ALLOW_EMPTY_CATALOG" in captured.err

    mock_configure_logging.assert_not_called()
    mock_run_etl.assert_not_called()


@pytest.mark.parametrize(
    "function_name, expected_message",
    [
        (
            "load_dotenv",
            "Application initialization failed",
        ),
        (
            "configure_logging",
            "Logging initialization failed",
        ),
    ],
)
def test_main_initialization_error(
    monkeypatch,
    capsys,
    function_name,
    expected_message,
):
    monkeypatch.setattr(main, "load_dotenv", Mock())

    monkeypatch.setattr(
        main,
        function_name,
        Mock(side_effect=OSError("Initialization error")),
    )

    mock_run_etl = Mock()

    monkeypatch.setattr(main, "run_etl", mock_run_etl)

    exit_code = main.main([])

    captured = capsys.readouterr()

    assert exit_code == 1
    assert expected_message in captured.err
    assert "OSError" in captured.err

    mock_run_etl.assert_not_called()
