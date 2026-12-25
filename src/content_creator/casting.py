"""Language choices and deterministic casting from the account's voice metadata."""
from __future__ import annotations

import re
from typing import Literal

import httpx

from .config import SPEECH_MODEL, Settings
from .models import LoreEntity
from .storage import Repository

Language = Literal["source", "ru", "kk", "en", "uk", "de", "fr", "es", "it", "pt", "tr",
                   "zh", "ja", "ko", "ar", "hi", "id", "nl", "fil", "pl", "sv", "bg",
                   "ro", "cs", "el", "fi", "hr", "ms", "sk", "da", "ta"]
LANGUAGES = {
    "source": "Как в оригинале", "ru": "Русский", "kk": "Казахский", "en": "Английский",
    "uk": "Украинский", "de": "Немецкий", "fr": "Французский", "es": "Испанский",
    "it": "Итальянский", "pt": "Португальский", "tr": "Турецкий", "zh": "Китайский",
    "ja": "Японский", "ko": "Корейский", "ar": "Арабский", "hi": "Хинди",
    "id": "Индонезийский", "nl": "Нидерландский", "fil": "Филиппинский", "pl": "Польский",
    "sv": "Шведский", "bg": "Болгарский", "ro": "Румынский", "cs": "Чешский",
    "el": "Греческий", "fi": "Финский", "hr": "Хорватский", "ms": "Малайский",
    "sk": "Словацкий", "da": "Датский", "ta": "Тамильский",
}


def speech_model(language: str) -> str:
    return "eleven_v3" if language == "kk" else SPEECH_MODEL


def catalog(settings: Settings) -> list[dict]:
    if settings.mode == "mock":
        return [{"voice_id": "mock-narrator", "name": "Нейтральный", "labels": {"tone": "neutral"}},
                *({"voice_id": f"mock-{i}", "name": f"Голос {i}"} for i in range(1, 13))]
    voices = {}
    params = {"page_size": "100"}
    seen = set()
    with httpx.Client(headers={"xi-api-key": settings.elevenlabs_api_key}, timeout=20) as client:
        while True:
            response = client.get("https://api.elevenlabs.io/v2/voices", params=params)
            response.raise_for_status()
            page = response.json()
            for voice in page["voices"]:
                key = voice.get("voice_id", "")
                if re.fullmatch(r"[A-Za-z0-9_-]{1,100}", key):
                    voices[key] = voice
            token = page.get("next_page_token")
            if not page.get("has_more") or not token or token in seen:
                break
            seen.add(token)
            params["next_page_token"] = token
    return list(voices.values())


def score(voice: dict, profile: str, language: str, narrator: bool) -> int:
    labels = voice.get("labels") or {}
    tags = set(re.findall("[a-z]+", (" ".join(str(v) for v in labels.values())
                                      + " " + str(voice.get("description") or "")).lower()))
    wanted = set(re.findall("[a-z]+", profile.lower()))
    languages = {v.get("language") for v in voice.get("verified_languages") or []}
    points = 6 if language in languages or language == labels.get("language") else 0
    if narrator:
        points += 12 * bool(tags & {"neutral", "calm", "balanced"})
        points += 5 * bool(tags & {"narration", "narrator", "audiobook"})
        points -= 15 * bool(tags & {"shouting", "aggressive", "excited", "cartoon"})
    else:
        gender = labels.get("gender")
        if gender and wanted & {"male", "female"}:
            points += 16 if gender in wanted else -16
        points += 4 * bool(tags & wanted & {"young", "old", "middle"})
        points += len(tags & wanted)
    return points


def cast(repository: Repository, settings: Settings, project: str, speakers: list[str],
         language: str) -> str:
    """Persist a single narrator and a separate cast. Preserve manual IDs across retries."""
    entities = repository.get_lore(project)
    if settings.mode == "live":
        for entity in entities:
            if (entity.voice_id or "").startswith("mock-"):
                entity.voice_id = None
                entity.voice_name = ""
    narrator = next((e for e in entities if e.kind == "narrator"), None)
    if narrator is None:
        narrator = LoreEntity(project_id=project, name="Рассказчик", kind="narrator",
                              description="Нейтральный закадровый голос", visual_anchor="",
                              voice_id=settings.elevenlabs_narrator_voice_id or None)
        repository.upsert_lore(narrator)
    by_name = {e.name: e for e in entities if e.kind == "character"}
    roles = [narrator]
    for name in dict.fromkeys(speakers):
        roles.append(by_name.get(name) or LoreEntity(
            project_id=project, name=name, kind="character", description=name, visual_anchor=name,
        ))
    assigned = [role.voice_id for role in roles if role.voice_id]
    if len(set(assigned)) != len(assigned):
        raise ValueError("Озвучка: один голос назначен разным ролям. Выберите разные голоса.")
    if all(role.voice_id for role in roles):
        return narrator.voice_id or ""
    available = catalog(settings)
    if not available:
        raise ValueError("Озвучка: добавьте голоса в библиотеку ElevenLabs.")
    used = {e.voice_id for e in entities if e.voice_id}
    for role in roles:
        if not role.voice_id:
            pool = [v for v in available if v["voice_id"] not in used]
            if not pool:
                raise ValueError("Озвучка: не хватает разных голосов. Добавьте голоса в ElevenLabs.")
            voice = max(pool, key=lambda v: score(v, role.voice_description, language, role is narrator))
            role.voice_id = str(voice["voice_id"])
            role.voice_name = voice.get("name") or ""
            repository.upsert_lore(role)
        used.add(role.voice_id)
    return narrator.voice_id or ""
