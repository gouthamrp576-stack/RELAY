from base64 import b64encode

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.api import intake_photo
from base64 import b64decode
from io import BytesIO
from types import SimpleNamespace

from PIL import Image


@pytest.mark.parametrize(
    "encoded",
    [
        "!!!!",
        b64encode(b"This file is plain text.").decode("ascii"),
        b64encode(b"\x89PNG\r\n\x1a\n").decode("ascii"),
    ],
    ids=["invalid-base64", "non-image", "truncated-png"],
)
def test_invalid_photo_is_rejected_before_ai_call(monkeypatch, encoded):
    def unexpected_client(*args, **kwargs):
        pytest.fail("Invalid upload reached the AI client")

    monkeypatch.setattr(intake_photo, "OpenAI", unexpected_client)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    app = FastAPI()
    app.include_router(intake_photo.router, prefix="/api/v1")

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/intake/photo",
            json={"photo_base64": encoded},
        )

    assert response.status_code == 422
    
    
def test_valid_photo_returns_model_observations(monkeypatch):
    original = BytesIO()
    Image.new("RGB", (80, 40), "green").save(original, format="PNG")

    expected = {
        "observations": ["A green surface is visible."],
        "limitations": ["No food is visible."],
        "follow_up_questions": ["What food are you donating?"],
    }

    def parse_response(**kwargs):
        content = kwargs["input"][0]["content"]
        assert content[0]["text"] == "Donor note: Test donation photo."
        assert content[1]["type"] == "input_image"

        prefix, encoded = content[1]["image_url"].split(",", 1)
        assert prefix == "data:image/jpeg;base64"
        with Image.open(BytesIO(b64decode(encoded, validate=True))) as photo:
            photo.load()
            assert photo.format == "JPEG"
            assert photo.size == (80, 40)

        return SimpleNamespace(
            status="completed",
            output_parsed=intake_photo.PhotoObservations(**expected),
        )

    fake_client = SimpleNamespace(responses=SimpleNamespace(parse=parse_response))

    class FakeOpenAI:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return fake_client

        def __exit__(self, *exc):
            return False

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(intake_photo, "OpenAI", FakeOpenAI)

    app = FastAPI()
    app.include_router(intake_photo.router, prefix="/api/v1")

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/intake/photo",
            json={
                "photo_base64": b64encode(original.getvalue()).decode("ascii"),
                "donor_note": "Test donation photo.",
            },
        )

    assert response.status_code == 200, response.text
    assert response.json() == expected