import logging

from app.core import log
from app.core.config import settings


def test_setup_puts_one_terminal_handler_on_the_app_logger():
    log.setup_logging()
    log.setup_logging()                                   # called twice (reload, tests): still one handler
    app_logger = logging.getLogger("app")
    ours = [h for h in app_logger.handlers if getattr(h, "_nimbli", False)]
    assert len(ours) == 1 and app_logger.level == logging.getLevelName(settings.log_level.upper())


def test_modules_get_their_logger_from_the_central_place(caplog):
    logger = log.get_logger("app.modules.demo")
    with caplog.at_level(logging.INFO, logger="app"):
        logger.info("hello %s", "world")
    assert "hello world" in caplog.text


def test_bad_level_falls_back_to_info(monkeypatch):
    monkeypatch.setattr(settings, "log_level", "loud")
    log.setup_logging()
    assert logging.getLogger("app").level == logging.INFO
