# Скиллы Content Creator

Скиллы устанавливаются в `.agents/skills` этого репозитория. Их можно
использовать в новой сессии агента, открытой из папки проекта. Скелет студии
FastAPI и Docker собираются из `src/`. Скиллы нужны при разработке и разборе
контента в IDE.

## Разработка

| Источник | Установленные скиллы |
|---|---|
| [Cloudflare](https://github.com/cloudflare/security-audit-skill) | `security-audit` |
| [Prompt Master](https://github.com/nidhinjs/prompt-master) | `prompt-master` |
| [ECC](https://github.com/affaan-m/ECC) | `api-design`, `python-patterns`, `python-testing`, `verification-loop`, `security-review` |
| [Hallmark](https://github.com/Nutlope/hallmark) | `hallmark` |
| [Impeccable](https://github.com/pbakaus/impeccable) | `impeccable` |
| [Matt Pocock](https://github.com/mattpocock/skills) | `improve-codebase-architecture`, `codebase-design`, `tdd` |
| [Ponytail](https://github.com/DietrichGebert/ponytail) | `ponytail`, `ponytail-audit`, `ponytail-review` |

## Производство мини-сериала

[Drama Skills](https://github.com/zenstory-ai/drama-skills) даёт методы
адаптации, планирования и проверки материала. Установлены
`short-drama-novel-analyze`, `short-drama-develop`, `short-drama-write`,
`short-drama-assets`, `short-drama-storyboard`, `short-drama-review`,
`short-drama-image-prompts`, `short-drama-video-prompts` и `short-drama-edit`.

При работе над студией эти инструкции помогают проектировать схемы, промпты
и проверки. При запуске студии задачи и вызовы провайдеров выполняет
Python-пайплайн.

Тексты лицензий находятся в [licenses](licenses/).
