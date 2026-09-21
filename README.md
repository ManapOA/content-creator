# AI Content Studio

Локальная студия для одного автора: вставляете главу, а независимые AI-роли готовят
раскадровку, Lorebook, голос, видеоклипы, проверяют результат и собирают выпуск.

Это single-user приложение. Для запуска не нужны Redis, Kubernetes, облачная база или
корпоративная авторизация. Состояние хранится в SQLite, файлы — в `data/assets`.

## Роли

1. **Мастер-архивариус** — превращает исходный текст в типизированные сцены и шоты.
2. **Арт-директор** — создаёт визуальные референсы через Runway.
3. **Хранитель лора** — сохраняет персонажей и локации между выпусками.
4. **Кастинг-директор** — берёт постоянные Voice ID из Lorebook.
5. **Режиссёр** — генерирует короткие видеофрагменты.
6. **Звукорежиссёр** — создаёт речь через ElevenLabs.
7. **Монтажёр** — собирает принятые клипы через FFmpeg.
8. **Контролёр качества** — проверяет результат мультимодальной моделью.
9. **Фокус-группа** — исправляет темп до начала платной видеогенерации.

LLM-роли изолированы системными инструкциями в `prompts.py` и общаются через Pydantic,
а не через произвольный текст. Для OpenAI используется Responses API со Structured Outputs —
официальный API позволяет передавать инструкции отдельно и получать JSON по схеме:
[OpenAI Responses API](https://developers.openai.com/api/reference/cli/resources/responses/methods/create).

## Установка на Windows

Нужен только Python 3.11+. FFmpeg устанавливается как Python-зависимость и находится автоматически.

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
Copy-Item .env.example .env
```

Сначала ничего не покупайте. Оставьте в `.env`:

```dotenv
CC_MODE=mock
```

Проверьте приложение:

```powershell
content-creator doctor
content-creator serve
```

Откройте <http://127.0.0.1:8000>. Mock-режим проходит весь процесс и создаёт JSON вместо
платных медиа. Swagger остаётся на <http://127.0.0.1:8000/docs>.

## ENV для настоящей генерации

Все поддерживаемые переменные уже находятся в `.env.example`.

```dotenv
# mock — бесплатный тест; live — настоящие API
CC_MODE=live

# Пути
CC_DATABASE_PATH=data/content_creator.db
CC_ASSET_DIR=data/assets

# Ограничители расходов
CC_MAX_QC_RETRIES=2
CC_MAX_SCENES=12
CC_MAX_VIDEO_SECONDS=60
CC_ENABLE_VIDEO=true
CC_ENABLE_AUDIO=true

# AI-роли
OPENAI_API_KEY=sk-...
CC_OPENAI_MODEL=gpt-5-mini
CC_OPENAI_VISION_MODEL=gpt-5-mini

# Речь
ELEVENLABS_API_KEY=...
ELEVENLABS_NARRATOR_VOICE_ID=...
CC_ELEVENLABS_MODEL=eleven_multilingual_v2

# Картинки и видео
RUNWAYML_API_SECRET=...
CC_RUNWAY_IMAGE_MODEL=gen4_image
CC_RUNWAY_VIDEO_MODEL=gen4_turbo
CC_VIDEO_RATIO=720:1280
CC_VIDEO_CLIP_SECONDS=5

# Сборка
CC_FFMPEG_BINARY=auto
```

После заполнения:

```powershell
content-creator doctor
content-creator serve
```

`doctor` завершится с ошибкой, если для `live` не хватает ключа или FFmpeg. Секреты из
`.env` не попадают в Git.

## Защита от случайных расходов

- `CC_MAX_VIDEO_SECONDS` — жёсткий лимит реально отправленных на генерацию секунд, включая
  повторные попытки QC;
- `CC_MAX_SCENES` — максимальное число сцен в одном запуске;
- `CC_MAX_QC_RETRIES` — число перегенераций;
- встроенный исполнитель обрабатывает только один выпуск одновременно;
- можно поставить `CC_ENABLE_VIDEO=false` и получить только сценарий, Lorebook и аудио;
- можно поставить `CC_ENABLE_AUDIO=false` для теста визуальной части.

Для первого live-теста рекомендуется:

```dotenv
CC_MAX_SCENES=2
CC_MAX_VIDEO_SECONDS=10
CC_MAX_QC_RETRIES=0
```

## Голоса персонажей

На первом запуске все персонажи используют `ELEVENLABS_NARRATOR_VOICE_ID`. После появления
Lorebook можно назначить каждому персонажу собственный `voice_id` в SQLite/API. Уже назначенный
ID сохраняется между главами проекта. Это специально сделано так, чтобы автоматический кастинг
не создавал платные голоса без вашего утверждения.

## API

- `POST /runs` — создать выпуск;
- `GET /runs` — история;
- `GET /runs/{id}` — состояние и артефакты;
- `POST /runs/{id}/retry` — повторить упавший запуск;
- `GET /projects/{id}/lore` — Lorebook;
- `GET /diagnostics` — готовность ENV;
- `GET /health` — healthcheck.

## Что хранится

```text
data/
  content_creator.db
  assets/
    run_<id>/
      concept_*.png
      audio_*.mp3
      video_*.mp4
      final_video.mp4
```

Каждый запуск сохраняется после границы агента. Ошибка API записывается в `run.error` и видна
на главном экране. Внешние task ID, URL, попытки QC и стоимость ElevenLabs в символах сохраняются
в metadata артефактов.

## Команды

```powershell
content-creator serve
content-creator doctor
content-creator run .\story.txt --title "Глава 1" --project my-novel
pytest
ruff check .
```

## Ограничение первой версии

FFmpeg склеивает принятые видеоклипы, объединяет речь и добавляет её в итоговый MP4. Точная
синхронизация губ, музыка, автоматический ducking и покадровые субтитры потребуют отдельной
тайм-линии. Также Runway получает первый утверждённый референс; для сцен с несколькими героями
понадобится композитный reference frame.
