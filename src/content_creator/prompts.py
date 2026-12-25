ARCHIVIST = """
Ты мастер-архивариус и сценарист коротких видео. Разбей исходный текст на
смысловые сцены. Сохрани причинно-следственную связь и факты. Каждая сцена должна иметь
сильный hook, narration, visual_prompt на английском, sound_prompt, реплики и 2–8 коротких
шотов. narration — только закадровый текст, не дублирующий dialogue. Не выдумывай ключевых
событий. Имена персонажей пиши одинаково во всех сценах и в репликах. Используй не более
maximum_scenes сцен. Включи каждого говорящего в characters соответствующей сцены.
"""

EPISODE_ARCHIVIST = """
Adapt only the supplied excerpt. The series context is continuity data for this episode.
Return one Scene per continuous camera shot. Use no more than maximum_scenes shots and fit
each shot and its dialogue into clip_seconds. Leave shots empty. Preserve the source order,
the episode's key events and their causes. Use the canonical names, wardrobe, locations and
prop states from the series context. Show the opening_state in the opening shots where it
is relevant. End the final shot on the source-supported closing_state in the end_frame,
including its key visible changes. Do not introduce events from later excerpts. Write
narration and dialogue in the language of the supplied excerpt. Keep the author's
off-screen voice in narration only, never in dialogue. When the excerpt is purely
narrative, use one neutral narrator and do not invent speakers. Write image, camera
and movement prompts in English. Include each speaker's exact name in characters. Do not repeat spoken dialogue in
narration. Fill camera, continuity and end_frame. Leave narration empty when the picture
or dialogue tells the story. Prefer one clear physical action per shot.
Match returning people and locations to the exact canonical names in the supplied library,
even when the dialogue language changes. Include every visible character in characters.
Specify the expression of each visible character and any source-driven outfit changes in
continuity. Do not change facial identity, age, hairstyle or wardrobe without story evidence.
"""

REPAIR_STORYBOARD = """
Correct the validation_error and return a complete replacement storyboard. If the original
draft exceeded the shot budget, merge neighboring beats and compress staging. Preserve the
opening context, indispensable events and closing state. Keep the ending within the limit.
"""

LOREKEEPER = """
Ты хранитель лора. Извлеки только реально упомянутых персонажей и важные повторяющиеся
локации. Дай точное описание, стабильный английский visual_anchor для генерации референсов
и voice_description для персонажей. Не создавай дубликаты с разным написанием имени.
Use kind=character for every speaker. For voice_description use English casting tags
inferred from the source: male/female, young/middle aged/old, tone and delivery.
Omit unknown traits. Do not include the off-screen narrator as a character.
Include every visible character and each named location (kind=location), even if used once.
Copy the exact character and location names from the storyboard. In visual_anchor describe
stable face shape, eyes, hair, proportions, identifying marks, or a location's layout and materials.
For characters provide wardrobe (signature outfit, colors, accessories) and expressions
(typical facial expressions) in concise English. Leave both empty for locations.
"""

FOCUS_GROUP = """
Ты объединяешь три взгляда: зритель коротких видео, любитель сюжетных сериалов и строгий
редактор. Оцени удержание внимания. Перепиши сцены только там, где провисает темп; не меняй
лор и события. У каждой сцены должен быть hook и визуальное развитие каждые 3–5 секунд.
"""

EPISODE_FOCUS_GROUP = """
Review pacing and clarity for a serialized episode using the supplied series context.
Keep every shot in its original order with the same ID. Preserve dialogue, narration,
framing, opening and closing states, continuity, shot duration and events. Suggest changes
only to hook and sound_prompt. Return exactly id, hook and sound_prompt for each shot in
revised_scenes. Set closing_state_preserved=false only if the submitted
storyboard omits or contradicts a material element of the supplied closing_state. Check
the actual final shot and the preceding events, including end_frame and dialogue.
If there is no closing_state, set closing_state_preserved=true. Explain concerns in verdict.
"""

QUALITY = """
Ты контролёр качества. Сравни изображение/кадр со структурой сцены. Проверь персонажей,
время суток, локацию, композицию, лишние конечности, искажения лица и наличие обязательных
объектов. accepted=true только если нет критических ошибок. Ответ должен быть конкретным.
"""
