import logging
import re

import pytest

from logging_config import LOGGER_NAME, configure_logging


@pytest.fixture
def app_logger():
    logger = logging.getLogger(LOGGER_NAME)

    original_level = logger.level
    original_propagate = logger.propagate
    original_handlers = logger.handlers[:]

    for handler in original_handlers:
        logger.removeHandler(handler)

    yield logger

    for handler in logger.handlers[:]:
        logger.removeHandler(handler)
        handler.close()

    for handler in original_handlers:
        logger.addHandler(handler)

    logger.setLevel(original_level)
    logger.propagate = original_propagate


def test_configure_logging_defaults(app_logger):
    configure_logging()

    assert app_logger.level == logging.INFO
    assert app_logger.propagate is False
    assert len(app_logger.handlers) == 1
    assert isinstance(app_logger.handlers[0], logging.StreamHandler)


@pytest.mark.parametrize(
    "level, expected",
    [
        ("DEBUG", logging.DEBUG),
        ("INFO", logging.INFO),
        ("WARNING", logging.WARNING),
        ("ERROR", logging.ERROR),
        ("CRITICAL", logging.CRITICAL),
    ],
)
def test_configure_logging_levels(app_logger, level, expected):
    configure_logging(level)

    assert app_logger.level == expected


def test_configure_logging_filters_messages(app_logger, capsys):
    configure_logging("INFO")

    app_logger.debug("Debug message")
    app_logger.info("Info message")
    app_logger.warning("Warning message")

    captured = capsys.readouterr()

    assert "Debug message" not in captured.err
    assert "Info message" in captured.err
    assert "Warning message" in captured.err


def test_configure_logging_format(app_logger, capsys):
    configure_logging()

    app_logger.info("ETL started")

    captured = capsys.readouterr()

    pattern = (
        r"\d{4}-\d{2}-\d{2} "
        r"\d{2}:\d{2}:\d{2}"
        r" \| INFO \| mini_etl \| ETL started"
    )

    assert re.fullmatch(pattern, captured.err.strip())


def test_child_logger_uses_parent_handlers(app_logger, capsys):
    configure_logging("DEBUG")

    child_logger = logging.getLogger("mini_etl.extract")
    child_logger.debug("Extract started")

    captured = capsys.readouterr()

    assert "DEBUG | mini_etl.extract | Extract started" in captured.err


def test_configure_logging_creates_file(app_logger, tmp_path):
    log_file = tmp_path / "logs" / "etl.log"

    configure_logging(log_file=log_file)

    app_logger.info("File logging works")

    assert log_file.is_file()

    content = log_file.read_text(encoding="utf-8")

    assert "File logging works" in content
    assert len(app_logger.handlers) == 2

    assert any(
        isinstance(handler, logging.FileHandler) for handler in app_logger.handlers
    )


def test_configure_logging_console_and_file(app_logger, tmp_path, capsys):
    log_file = tmp_path / "etl.log"

    configure_logging("DEBUG", log_file)

    app_logger.debug("Debug message")

    captured = capsys.readouterr()
    content = log_file.read_text(encoding="utf-8")

    assert "Debug message" in captured.err
    assert "Debug message" in content


def test_configure_logging_appends_to_file(app_logger, tmp_path):
    log_file = tmp_path / "etl.log"

    log_file.write_text(
        "Previous message\n",
        encoding="utf-8",
    )

    configure_logging(log_file=log_file)

    app_logger.info("New message")

    content = log_file.read_text(encoding="utf-8")

    assert "Previous message" in content
    assert "New message" in content


def test_configure_logging_utf8(app_logger, tmp_path):
    log_file = tmp_path / "etl.log"

    configure_logging(log_file=log_file)

    app_logger.info("Загрузка завершена")

    content = log_file.read_text(encoding="utf-8")

    assert "Загрузка завершена" in content


def test_configure_logging_does_not_duplicate_handlers(app_logger, capsys):
    configure_logging()
    configure_logging()

    app_logger.info("Unique message")

    captured = capsys.readouterr()

    assert len(app_logger.handlers) == 1
    assert captured.err.count("Unique message") == 1


def test_configure_logging_closes_old_file_handler(app_logger, tmp_path):
    log_file = tmp_path / "etl.log"

    configure_logging(log_file=log_file)

    old_handler = next(
        handler
        for handler in app_logger.handlers
        if isinstance(handler, logging.FileHandler)
    )

    old_stream = old_handler.stream

    configure_logging()

    assert old_handler not in app_logger.handlers
    assert old_stream.closed


def test_configure_logging_invalid_level(app_logger):
    with pytest.raises(ValueError):
        configure_logging("INVALID")


def test_configure_logging_directory_as_file(app_logger, tmp_path):
    with pytest.raises(OSError):
        configure_logging(log_file=tmp_path)


def test_logging_exception_hides_sensitive_message(app_logger, tmp_path, capsys):
    log_file = tmp_path / "etl.log"

    configure_logging(log_file=log_file)

    sensitive_value = "secret_test_password"

    try:
        raise RuntimeError(sensitive_value)
    except RuntimeError:
        app_logger.exception("ETL run failed")

    captured = capsys.readouterr()

    file_content = log_file.read_text(encoding="utf-8")

    for output in (captured.err, file_content):
        assert "ETL run failed" in output
        assert "Traceback (most recent call last):" in output
        assert "RuntimeError" in output
        assert sensitive_value not in output
