"""Voice: local speech-to-text (faster-whisper) and text-to-speech helpers (edge-tts, online)."""
import asyncio
import re
import threading

from .config import (
    DEFAULT_VOICE_GENDER,
    LANGUAGE_CLEAR,
    MAX_AUDIO_SECONDS,
    PRIMARY_LANGUAGE,
    SUPPORTED_LANGUAGES,
    TTS_ATTEMPT_TIMEOUT,
    TTS_VOICES,
    WHISPER_MODEL_SIZE,
    WHISPER_PROMPTS,
)

SAMPLE_RATE = 16000  # faster_whisper.decode_audio resamples to 16 kHz mono

_whisper_model = None
_whisper_lock = threading.Lock()

class AudioTooLong(ValueError):
    """A recording longer than MAX_AUDIO_SECONDS (measured after decoding, not by file size)."""

    def __init__(self, seconds: float):
        super().__init__(f"{seconds:.0f} s of audio, more than {MAX_AUDIO_SECONDS} s")
        self.seconds = seconds

def get_whisper_model():
    """Load Whisper lazily on the first voice request so server start/reload stays fast."""
    global _whisper_model
    with _whisper_lock:
        if _whisper_model is None:
            from faster_whisper import WhisperModel
            _whisper_model = WhisperModel(WHISPER_MODEL_SIZE, device="cpu", compute_type="int8")
        return _whisper_model

def pick_supported_language(model, audio) -> str | None:
    """The spoken language when Whisper is clear about it (English or Bulgarian), else None.

    Whisper labels short Bulgarian clips as Russian, Italian, Czech ... and accented English as German, so only the
    supported languages count, and only when one of them reaches LANGUAGE_CLEAR. Below that, comparing the two small
    numbers picked English for "Да." (en 0.19, bg 0.00); transcribe_audio then lets the transcripts decide.
    """
    try:
        _, _, all_probs = model.detect_language(audio, vad_filter=True)
        probs = dict(all_probs)
    except Exception:
        return PRIMARY_LANGUAGE
    best = max(SUPPORTED_LANGUAGES, key=lambda lang: probs.get(lang, 0.0))
    return best if probs.get(best, 0.0) >= LANGUAGE_CLEAR else None


def _transcribe(model, audio, language: str) -> tuple[str, float]:
    """The transcript in one language and Whisper's mean log-probability for it (higher = surer)."""
    segments = list(model.transcribe(
        audio, language=language, vad_filter=True, beam_size=5, initial_prompt=WHISPER_PROMPTS[language]
    )[0])
    text = " ".join(segment.text.strip() for segment in segments).strip()
    score = sum(s.avg_logprob for s in segments) / len(segments) if segments else float("-inf")
    return text, score


def transcribe_audio(path: str):
    from faster_whisper import decode_audio
    # Decode first and measure: 15 MB of Opus is about an hour of speech, which Whisper on the CPU would grind through.
    audio = decode_audio(path)
    if len(audio) / SAMPLE_RATE > MAX_AUDIO_SECONDS:
        raise AudioTooLong(len(audio) / SAMPLE_RATE)
    model = get_whisper_model()
    language = pick_supported_language(model, audio)
    if language:
        return _transcribe(model, audio, language)[0], language
    # Unclear (usually a short clip): transcribe in both languages, keep the one Whisper is surer of.
    results = {lang: _transcribe(model, audio, lang) for lang in SUPPORTED_LANGUAGES}
    language = max(SUPPORTED_LANGUAGES, key=lambda lang: results[lang][1])
    return results[language][0], language


def clean_for_speech(text: str) -> str:
    text = re.sub(r"```.*?```", " ", text, flags=re.S)           # drop code blocks
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)          # [label](url) -> label
    text = re.sub(r"^\s{0,3}(#{1,6}|>|[-*•])\s+", "", text, flags=re.M)
    text = re.sub(r"[*`_#]", "", text)
    text = re.sub(r"https?://\S+", "", text)
    return re.sub(r"\s+", " ", text).strip()

def trim_to_sentences(text: str, limit: int) -> str:
    """Cut text to at most `limit` characters, ending on a sentence boundary when possible."""
    if len(text) <= limit:
        return text
    cut = text[:limit + 1]
    # Sentence end = . ! ? followed by whitespace/end, but not a list number like "2." or a decimal.
    ends = [m.end() for m in re.finditer(r"(?<!\d)[.!?…](?=\s|$)", cut)]
    if ends and ends[-1] >= limit * 0.4:
        return cut[:ends[-1]].strip()
    cut = cut[:limit]
    space = cut.rfind(" ")
    return (cut[:space] if space > 0 else cut) + "..."

def detect_reply_language(text: str) -> str:
    cyrillic = len(re.findall(r"[Ѐ-ӿ]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    return "bg" if cyrillic and cyrillic >= latin * 0.3 else PRIMARY_LANGUAGE

async def synthesize_speech(spoken: str, gender: str):
    """Text -> MP3 bytes with edge-tts. Returns (audio, None) or (None, error description)."""
    import edge_tts
    lang = detect_reply_language(spoken)
    # The online edge-tts service intermittently answers with "No audio was received";
    # retry with a short backoff and use a fallback voice on the last attempt.
    primary, fallback = TTS_VOICES.get(gender, TTS_VOICES[DEFAULT_VOICE_GENDER])[lang]
    voices = [primary, primary, fallback]
    async def synthesize(voice: str) -> bytes:
        audio = bytearray()
        async for chunk in edge_tts.Communicate(spoken, voice).stream():
            if chunk["type"] == "audio":
                audio.extend(chunk["data"])
        return bytes(audio)

    last_error = None
    for attempt, voice in enumerate(voices):
        try:
            # Cap each attempt so a hanging connection does not keep the user waiting.
            audio = await asyncio.wait_for(synthesize(voice), timeout=TTS_ATTEMPT_TIMEOUT)
            if audio:
                return audio, None
            last_error = "empty audio"
        except TimeoutError:
            last_error = f"timeout after {TTS_ATTEMPT_TIMEOUT}s"
        except Exception as e:
            last_error = e
        await asyncio.sleep(0.6 * (attempt + 1))
    return None, f"Text-to-speech failed after {len(voices)} attempts: {last_error}"
