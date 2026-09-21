from __future__ import annotations

import base64
import json
import mimetypes
from pathlib import Path
from typing import TypeVar

from openai import OpenAI
from pydantic import BaseModel

from .config import Settings

T = TypeVar("T", bound=BaseModel)


class OpenAIRoleEngine:
    """One API client, isolated role prompts, typed outputs."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.client = OpenAI(api_key=settings.openai_api_key)

    def structured(
        self,
        *,
        role: str,
        instructions: str,
        payload: object,
        output_type: type[T],
        vision_url: str | None = None,
    ) -> T:
        content: list[dict[str, object]] = [{
            "type": "input_text",
            "text": json.dumps(payload, ensure_ascii=False),
        }]
        if vision_url:
            if not vision_url.startswith(("http://", "https://", "data:")) and Path(vision_url).is_file():
                mime = mimetypes.guess_type(vision_url)[0] or "image/jpeg"
                data = base64.b64encode(Path(vision_url).read_bytes()).decode("ascii")
                vision_url = f"data:{mime};base64,{data}"
            content.append({"type": "input_image", "image_url": vision_url, "detail": "high"})
        response = self.client.responses.parse(
            model=self.settings.openai_vision_model if vision_url else self.settings.openai_model,
            instructions=f"Ты работаешь в роли: {role}. {instructions}",
            input=[{"role": "user", "content": content}],
            text_format=output_type,
            store=False,
        )
        parsed = response.output_parsed
        if parsed is None:
            raise RuntimeError(f"Role {role} returned no structured output")
        return parsed
