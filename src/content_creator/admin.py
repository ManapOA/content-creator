"""Local-only routes. Provider keys travel only in explicit POSTs, never in page data."""

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse

from . import casting, usage
from .admin_settings import AdminSettings, AdminSettingsError
from .config import Settings

ROOT = Path(__file__).parent
store = AdminSettings(Path(".env"))
MAX_BODY = 64 * 1024


def local_admin(request: Request) -> None:
    host = request.headers.get("host", "").lower()
    # Allow a link from the local PDF or README to open the empty HTML shell.
    navigation = request.url.path == "/admin" and request.headers.get("sec-fetch-mode") == "navigate"
    if (
        request.client is None or (request.client.host not in {"127.0.0.1", "::1"}
                                   and not request.state.container_admin)
        or not re.fullmatch(r"(localhost|127\.0\.0\.1|\[::1\])(:[0-9]{1,5})?", host)
        or any(h == "forwarded" or h.startswith("x-forwarded-") for h in request.headers)
        or (not navigation and request.headers.get("sec-fetch-site", "none")
            not in {"same-origin", "none"})
    ):
        raise HTTPException(403, "Управление доступно только с этого компьютера.")
    if (request.url.path.startswith("/admin/api/")
            and request.headers.get("x-studio-admin") != "1"):
        raise HTTPException(403, "Откройте настройки из админ-панели.")


async def payload(request: Request) -> dict:
    # FastAPI validation responses may echo bad inputs, including pasted credentials.
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        raise HTTPException(415, "Требуется JSON.")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_BODY:
            raise HTTPException(413, "Слишком большой запрос.")
        data.extend(chunk)
    try:
        body = json.loads(data)
    except (ValueError, RecursionError):
        body = None
    if not isinstance(body, dict):
        raise HTTPException(400, "Некорректный запрос.")
    return body


def admin_router(current: Callable[[], Settings]) -> APIRouter:
    router = APIRouter(
        prefix="/admin", dependencies=[Depends(local_admin)], include_in_schema=False,
    )

    @router.get("")
    def page():
        return FileResponse(ROOT / "admin.html", media_type="text/html")

    @router.get("/admin.js")
    def javascript():
        return FileResponse(ROOT / "admin.js", media_type="text/javascript")

    @router.get("/admin.css")
    def stylesheet():
        return FileResponse(ROOT / "admin.css", media_type="text/css")

    @router.get("/api/usage")
    def expenses(days: int = 30):
        if days not in {0, 1, 7, 30}:
            raise HTTPException(400, "Неизвестный период.")
        return usage.summary(current(), days)

    @router.get("/api/voices")
    def voices():
        active = current()
        if not active.enable_audio or active.mode != "live":
            return []
        try:
            library = casting.catalog(active)
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            raise HTTPException(502, "Не удалось загрузить библиотеку голосов ElevenLabs.") from exc
        return [{"id": v["voice_id"], "name": v.get("name") or v["voice_id"],
                 "sample": v.get("preview_url") or ""} for v in library]

    @router.get("/api/forecast")
    def forecast():
        active = current()
        spent, unpriced = usage.monthly_spend(active)
        return {
            "rates": usage.VIDEO_RATES, "spent": spent, "unpriced": unpriced,
            "speech": usage.SPEECH_PER_THOUSAND,
            "settings": active.model_dump(include={
                "mode", "enable_video", "enable_audio", "fal_resolution", "video_clip_seconds",
                "max_scenes", "max_video_seconds", "max_manual_video_seconds",
                "max_qc_retries", "usd_kzt", "monthly_budget_kzt",
            }),
        }

    @router.get("/api/settings")
    def settings():
        active = current()
        try:
            return {**store.snapshot(active), "active": active.diagnostics()}
        except AdminSettingsError as exc:
            raise HTTPException(exc.status_code, str(exc)) from None

    @router.post("/api/settings")
    def save(body: Annotated[dict, Depends(payload)]):
        revision, changes = body.get("revision"), body.get("changes")
        if (
            set(body) != {"revision", "changes"} or not isinstance(revision, str)
            or not isinstance(changes, dict) or not changes
            or not all(isinstance(v, str) for v in changes.values())
        ):
            raise HTTPException(422, "Проверьте формат изменений.")
        active = current()
        try:
            return {**store.save(active, revision, changes), "active": active.diagnostics()}
        except AdminSettingsError as exc:
            raise HTTPException(exc.status_code, str(exc)) from None

    @router.post("/api/reveal")
    def reveal(body: Annotated[dict, Depends(payload)]):
        if set(body) != {"name"} or not isinstance(body["name"], str):
            raise HTTPException(422, "Укажите имя ключа.")
        try:
            return {"value": store.reveal(body["name"])}
        except AdminSettingsError as exc:
            raise HTTPException(exc.status_code, str(exc)) from None

    return router
