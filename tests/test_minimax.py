from pathlib import Path

from content_creator.config import Settings
from content_creator.providers import LiveMediaProvider


def test_minimax_uses_one_fal_key_for_images_and_video(
    tmp_path: Path, monkeypatch,
) -> None:
    settings = Settings(
        _env_file=None, image_provider="fal", video_provider="fal",
        text_provider="cerebras", vision_provider="local", enable_audio=False,
    )
    checks = settings.diagnostics()["checks"]
    assert "FAL_KEY" in checks
    assert not {"GEMINI_API_KEY", "RUNWAYML_API_SECRET", "OPENAI_API_KEY"} & checks.keys()
    provider = LiveMediaProvider(settings)

    requests = []

    def fake_request(endpoint, payload):
        requests.append((endpoint, payload))
        return {"images": [{"url": "image"}], "video": {"url": "video"}}, "test-id"

    monkeypatch.setattr(provider, "fal_request", fake_request)
    image = tmp_path / "reference.png"
    image.write_bytes(b"test reference")
    assert provider.generate_image("portrait", []) == ("image", "test-id")
    assert provider.generate_image("film shot", [("Alice", str(image))]) == ("image", "test-id")
    assert provider.fal_video("camera pans", "first", "last") == ("video", "test-id")
    assert [endpoint for endpoint, _ in requests] == [
        "minimax/h3-image/text-to-image",
        "minimax/h3-image/edit",
        "minimax/h3-max/image-to-video",
    ]
    assert requests[1][1]["image_urls"][0].startswith("data:image/png;base64,")
    assert requests[2][1]["end_image_url"] == "last"

