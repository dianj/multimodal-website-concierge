"""Review T21.A9: audio length cap (T25.S6), no exception text for users (T25.S12), screenshots downscaled."""
import base64
import io
import re
import wave

import httpx
import pytest
from PIL import Image

from concierge import config, lmstudio, voice


@pytest.fixture()
def client(app_url):
    with httpx.Client(base_url=app_url, timeout=30) as c:
        yield c


def silent_wav(seconds: float) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(bytes(2) * int(16000 * seconds))
    return buffer.getvalue()


def png(width: int, height: int) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), "#3366cc").save(buffer, format="PNG")
    return buffer.getvalue()


def sent_image(fake_lm) -> Image.Image:
    url = re.search(r"data:image/\w+;base64,([A-Za-z0-9+/=]+)", str(fake_lm.requests[0]["messages"])).group(1)
    return Image.open(io.BytesIO(base64.b64decode(url)))


# --- T25.S6: audio length is measured after decoding ---

def test_a_recording_over_the_cap_is_refused_before_whisper_runs(tmp_path, monkeypatch):
    """15 MB of Opus is about an hour of speech for Whisper on the CPU; a real 90 s file is refused unheard."""
    monkeypatch.setattr(voice, "get_whisper_model", lambda: pytest.fail("Whisper must not run"))
    path = tmp_path / "long.wav"
    path.write_bytes(silent_wav(90))
    with pytest.raises(voice.AudioTooLong):
        voice.transcribe_audio(str(path))


def test_a_too_long_recording_gets_a_friendly_413(client, srv, monkeypatch):
    def too_long(path):
        raise voice.AudioTooLong(95.0)

    monkeypatch.setattr(srv, "transcribe_audio", too_long)
    response = client.post("/api/transcribe", files={"audio": ("clip.webm", b"x" * 100, "audio/webm")})
    assert response.status_code == 413
    assert f"{config.MAX_AUDIO_SECONDS} seconds" in response.json()["message"]


# --- T25.S12: exception text stays in the server log ---

def test_a_speech_recognition_failure_does_not_show_the_exception(client, srv, monkeypatch):
    def broken(path):
        raise RuntimeError(r"C:\internal\whisper\model.bin is missing")

    monkeypatch.setattr(srv, "transcribe_audio", broken)
    response = client.post("/api/transcribe", files={"audio": ("clip.webm", b"x" * 100, "audio/webm")})
    assert response.status_code == 500
    assert "internal" not in response.json()["message"]
    assert "speech" in response.json()["message"].lower()


def test_an_unexpected_chat_error_does_not_show_the_exception(client, srv, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("KeyError 'tool_calls' at agent.py line 99")

    monkeypatch.setattr(srv, "run_llm_turn", broken)
    reply = client.post("/api/chat", data={"message": "hello"}).json()["reply"]
    assert "KeyError" not in reply and "agent.py" not in reply
    assert "Nothing was changed" in reply


def test_a_failed_model_switch_does_not_show_the_exception(monkeypatch):
    def broken(model):
        if model == "qwen3.8-27b":
            raise RuntimeError("HTTP 500 from http://127.0.0.1:1235/api/v1/models/load: CUDA blob")

    monkeypatch.setattr(lmstudio, "activate_model", broken)
    result = lmstudio.switch_model("qwen3.8-27b")
    assert result["status"] == "error"
    assert "CUDA" not in result["message"] and "1235" not in result["message"]
    assert "qwen3.8-27b" in result["message"]
    assert "CUDA" not in (lmstudio.model_state["error"] or "")


# --- screenshots are downscaled before they go to the model ---

def test_a_large_screenshot_is_downscaled_before_it_reaches_the_model(client, fake_lm):
    fake_lm.script(reply="Nice screenshot.")
    client.post("/api/chat", data={"message": "look"}, files={"file": ("shot.png", png(3200, 1000), "image/png")})
    image = sent_image(fake_lm)
    assert max(image.size) == config.MAX_IMAGE_SIDE
    assert image.size[0] / image.size[1] == pytest.approx(3.2, rel=0.01)   # aspect ratio kept


def test_a_small_screenshot_is_sent_unchanged(client, fake_lm):
    fake_lm.script(reply="Nice screenshot.")
    original = png(800, 600)
    client.post("/api/chat", data={"message": "look"}, files={"file": ("shot.png", original, "image/png")})
    assert base64.b64encode(original).decode() in str(fake_lm.requests[0]["messages"])
