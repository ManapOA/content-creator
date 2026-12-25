from __future__ import annotations

import logging

import httpx
import openai

from .usage import UsageLimitError

logger = logging.getLogger(__name__)


def public_pipeline_error(error: Exception) -> str:
    if isinstance(error, UsageLimitError):
        return str(error)
    # Provider response bodies can contain request data. Log only the class and HTTP status.
    if isinstance(error, (httpx.HTTPStatusError, openai.APIStatusError)):
        status = error.response.status_code
        logger.warning("Pipeline provider returned HTTP %s (%s)", status, type(error).__name__)
        return f"Ошибка внешнего сервиса (HTTP {status}). Проверьте ключ, баланс и статус задачи."
    if isinstance(error, (TimeoutError, httpx.TimeoutException, openai.APITimeoutError)):
        logger.warning("Pipeline timeout (%s)", type(error).__name__)
        return "Время ожидания истекло. Если получен ID fal, задачу можно продолжить."
    message = str(error)
    known = ("Озвучка:", "fal submission is unconfirmed", "Video budget limit", "Новый дубль", "Режим запуска",
             "Invalid episode boundaries", "Scene ", "Storyboard ")
    if type(error) in {RuntimeError, ValueError} and message.startswith(known):
        return message[:240]
    logger.warning("Pipeline failed (%s)", type(error).__name__)
    return "Этап не завершён. Сохранённые результаты доступны. Проверьте настройки и повторите этап."
