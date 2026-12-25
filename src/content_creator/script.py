"""Plain-text production notes built from the current, operator-edited plan."""

from .models import LoreEntity, PipelineRun
from .season import Season


def episode_script(run: PipelineRun, purpose: str = "") -> str:
    lines = [run.title]
    if purpose:
        lines.append("Задача серии — " + purpose)
    for shot in run.scenes:
        mock = run.mode == "mock"
        title = "" if mock and shot.title == f"Сцена {shot.ordinal}" else f". {shot.title}"
        lines.extend(["", f"План {shot.ordinal}{title} · {shot.duration_seconds} с"])
        # The local storyboard copies the same passage into the placeholder and the narration.
        placeholder = mock and shot.visual_prompt.startswith("Cinematic story scene: ")
        for label, value in (
            ("Место", shot.location if shot.location != "unknown" else ""),
            ("Время", shot.time_of_day if shot.time_of_day != "unspecified" else ""),
            ("В кадре", ", ".join(shot.characters)),
            ("Завязка", shot.hook),
            ("Действие", "" if placeholder else shot.visual_prompt),
            ("Камера", shot.camera),
            ("Детали для стыковки", shot.continuity),
            ("Звук", shot.sound_prompt),
        ):
            if value:
                lines.append(f"{label} — {value}")
        lines.extend(f"• {item}" for item in shot.shots)
        embedded = set(shot.narration.splitlines()) if mock else set()
        if shot.narration:
            lines.append(shot.narration if mock else f"За кадром — {shot.narration}")
        for line in shot.dialogue:
            if f"{line.character}: {line.text}" in embedded:
                continue
            emotion = f" ({line.emotion})" if line.emotion and line.emotion != "neutral" else ""
            lines.append(f"{line.character}{emotion} — {line.text}")
        if shot.end_frame:
            lines.append(f"Финальный кадр — {shot.end_frame}")
    return "\n".join(lines) + "\n"


def season_script(season: Season, episodes: list[PipelineRun], lore: list[LoreEntity]) -> str:
    sections = [season.title]
    if season.bible:
        sections.append("БИБЛИЯ СЕРИАЛА\n" + season.bible)
    lore = [item for item in lore if item.kind != "narrator"]
    if lore:
        sections.append("ПЕРСОНАЖИ И ЛОКАЦИИ")
        for item in lore:
            sections.append(f"{item.name} — {item.description}\nРеференс — {item.visual_anchor}")
    for index, (episode, outline) in enumerate(zip(episodes, season.outline, strict=True), 1):
        # Mock outlines use verbatim source snippets, which may predate the operator's edits.
        if season.mode == "mock":
            text = episode_script(episode).removeprefix(f"Episode {index}\n")
            sections.append(f"СЕРИЯ {index}\n{text.rstrip()}")
        else:
            sections.append(f"СЕРИЯ {index}. {episode_script(episode, outline.purpose)}"
                            f"\nСостояние к концу серии — {outline.closing_state}")
    return "\n\n".join(sections) + "\n"
