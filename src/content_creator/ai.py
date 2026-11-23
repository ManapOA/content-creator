from __future__ import annotations

import base64
import json
import mimetypes
from pathlib import Path
from typing import TypeVar

import httpx
from openai import OpenAI
from pydantic import BaseModel

from .config import Settings

T = TypeVar("T", bound=BaseModel)


class OpenAIRoleEngine:
    """One API client, isolated role prompts, typed outputs."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.client = OpenAI(api_key=settings.openai_api_key) if settings.openai_api_key else None
        self.cerebras = OpenAI(
            api_key=settings.cerebras_api_key, base_url="https://api.cerebras.ai/v1", timeout=120,
        ) if settings.use_cerebras else None

    def structured(
        self,
        *,
        role: str,
        instructions: str,
        payload: object,
        output_type: type[T],
        vision_url: str | list[str] | None = None,
    ) -> T:
        text = json.dumps(payload, ensure_ascii=False)
        images = [vision_url] if isinstance(vision_url, str) else vision_url or []
        if not images and self.cerebras:
            response = self.cerebras.beta.chat.completions.parse(
                model=self.settings.cerebras_model,
                messages=[{"role": "system", "content": instructions},
                          {"role": "user", "content": text}],
                response_format=output_type,
            )
            parsed = response.choices[0].message.parsed
            if parsed is None:
                raise RuntimeError(f"Role {role} returned no structured output")
            return parsed

        encoded = []
        for image in images:
            mime = mimetypes.guess_type(image)[0] or "image/jpeg"
            data = base64.b64encode(Path(image).read_bytes()).decode("ascii")
            encoded.append((mime, data))
        if images and self.settings.use_gemini:
            response = httpx.post(
                "https://generativelanguage.googleapis.com/v1beta/models/"
                f"{self.settings.gemini_model}:generateContent",
                headers={"x-goog-api-key": self.settings.gemini_api_key},
                json={
                    "systemInstruction": {"parts": [{"text": instructions}]},
                    "contents": [{"parts": [{"text": text}, *[
                        {"inlineData": {"mimeType": mime, "data": data}}
                        for mime, data in encoded
                    ]]}],
                    "generationConfig": {"responseMimeType": "application/json",
                                         "responseJsonSchema": output_type.model_json_schema()},
                },
                timeout=120,
            )
            response.raise_for_status()
            candidates = response.json().get("candidates", [])
            if not candidates:
                raise RuntimeError(f"Role {role} returned no Gemini candidate")
            parts = candidates[0].get("content", {}).get("parts", [])
            return output_type.model_validate_json(
                "".join(p.get("text", "") for p in parts if not p.get("thought"))
            )

        if self.client is None:
            raise RuntimeError("OPENAI_API_KEY is required for this role")
        content = [{"type": "input_text", "text": text}]
        content.extend({"type": "input_image", "image_url": f"data:{mime};base64,{data}",
                        "detail": "high"} for mime, data in encoded)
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
