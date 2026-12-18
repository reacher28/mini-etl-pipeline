import logging
from pathlib import Path
import traceback

LOGGER_NAME = "mini_etl"

LOG_LEVELS = (
    "DEBUG",
    "INFO",
    "WARNING",
    "ERROR",
    "CRITICAL",
)

LOG_FORMAT = "%(asctime)s | %(levelname)s | %(name)s | %(message)s"

DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


class SafeExceptionFormatter(logging.Formatter):

    def formatException(self, exc_info):
        exc_type, _, tb = exc_info

        lines = ["Traceback (most recent call last):"]

        for frame in traceback.extract_tb(tb):
            lines.append(
                f'  File "{frame.filename}", ' f"line {frame.lineno}, in {frame.name}"
            )

        lines.append(f"{exc_type.__name__}: exception message omitted")

        return "\n".join(lines)


def configure_logging(
    level: str = "INFO",
    log_file: str | Path | None = None,
) -> None:
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(level)
    logger.propagate = False

    formatter = SafeExceptionFormatter(
        fmt=LOG_FORMAT,
        datefmt=DATE_FORMAT,
    )

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)

    handlers = [console_handler]

    if log_file:
        log_path = Path(log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)

        file_handler = logging.FileHandler(
            log_path,
            mode="a",
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)

        handlers.append(file_handler)

    for handler in logger.handlers[:]:
        logger.removeHandler(handler)
        handler.close()

    for handler in handlers:
        logger.addHandler(handler)
