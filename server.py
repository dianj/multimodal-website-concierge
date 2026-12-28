"""FastAPI app: HTTP endpoints for chat, site state, undo/redo, models, tickets and voice.

The logic lives in the `concierge` package; this module wires it to HTTP. Run with: uvicorn server:app
"""
import asyncio
import base64
import json
import logging
import os
import tempfile
import threading
import uuid
from collections import OrderedDict
from contextlib import asynccontextmanager

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from openai import APIConnectionError, APITimeoutError

from concierge import agent, attachments, export, lmstudio, ratelimit
from concierge.agent import compact_history, run_llm_turn, strip_images_from_history, trim_history
from concierge.config import (
    ALLOWED_MODELS,
    CHAT_PER_MINUTE,
    DEFAULT_VOICE_GENDER,
    INDEX_PATH,
    LLM_BASE_URL,
    MAX_AUDIO_BYTES,
    MAX_AUDIO_SECONDS,
    MAX_BRIEF_TTS_CHARS,
    MAX_IMAGE_BYTES,
    MAX_SESSIONS,
    MAX_SKILL_BYTES,
    MAX_TEXT_BYTES,
    MAX_TTS_CHARS,
    UI_DIR,
    WHISPER_MODEL_SIZE,
)
from concierge.db import get_latest_state, init_db, latest_version_read_only
from concierge.images import downscale_image
from concierge.lmstudio import ensure_default_model_on_startup, list_available_models, model_state, switch_model
from concierge.tickets import TICKET_STATUSES, get_ticket, list_tickets, parse_ticket_id, set_ticket_status
from concierge.tools import redo_version, rollback_version
from concierge.voice import AudioTooLong, clean_for_speech, synthesize_speech, transcribe_audio, trim_to_sentences

log = logging.getLogger("concierge.server")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Load the default model in the background so the web UI is available while LM Studio loads it.
    threading.Thread(target=ensure_default_model_on_startup, daemon=True).start()
    yield

app = FastAPI(title="Multimodal AI Website Maintenance Concierge", lifespan=lifespan)
# The client site's renderer and styles (ui/site.js, ui/site.css), shared with exported versions.
app.mount("/ui", StaticFiles(directory=UI_DIR), name="ui")

# Chat sessions (history and active Skills) are kept in memory, keyed by a cookie; at most MAX_SESSIONS, the least
# recently used is dropped first (review T21.A6). active_skills: {file name: text}; the same name replaces it.
sessions: OrderedDict[str, dict] = OrderedDict()
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
# Chat requests per minute and client address (token bucket, T25.S5).
chat_limiter = ratelimit.RateLimiter(CHAT_PER_MINUTE)

def get_session(request: Request, create: bool = True):
    """This browser's session. Only a chat message makes a new one: polling without a cookie (the page loading its
    state) makes none, so it cannot push real sessions out. (None, None) when there is none and create is False."""
    session_id = request.cookies.get("concierge_session")
    if session_id in sessions:
        sessions.move_to_end(session_id)
        return session_id, sessions[session_id]
    if not create:
        return None, None
    session_id = str(uuid.uuid4())
    sessions[session_id] = {"active_skills": {}, "chat_history": [], "lock": asyncio.Lock()}
    while len(sessions) > MAX_SESSIONS:
        sessions.popitem(last=False)
    return session_id, sessions[session_id]

def set_session_cookie(response: JSONResponse, session_id: str | None):
    if session_id is None:
        return response
    response.set_cookie(
        key="concierge_session",
        value=session_id,
        httponly=True,
        samesite="lax"
    )
    return response

init_db()

@app.post("/api/transcribe")
async def api_transcribe(audio: UploadFile = File(...)):
    raw = await audio.read()
    if not raw:
        return JSONResponse({"status": "error", "message": "Empty audio."}, status_code=400)
    if len(raw) > MAX_AUDIO_BYTES:
        return JSONResponse({"status": "error", "message": "Audio is too long."}, status_code=413)
    suffix = os.path.splitext(audio.filename or "")[1] or ".webm"
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
    try:
        tmp.write(raw)
        tmp.close()
        text, language = await run_in_threadpool(transcribe_audio, tmp.name)
    except AudioTooLong:
        return JSONResponse({"status": "error", "message": f"The recording is too long. Please keep it under "
                                                          f"{MAX_AUDIO_SECONDS} seconds."}, status_code=413)
    except Exception:
        # The exception text stays in the server log; the user gets a plain line (T25.S12).
        log.exception("Speech recognition failed")
        return JSONResponse({"status": "error", "message": "Speech recognition failed. Please try again or type "
                                                          "your request."}, status_code=500)
    finally:
        os.remove(tmp.name)
    return JSONResponse({"status": "success", "text": text, "language": language})

@app.post("/api/tts")
async def api_tts(text: str = Form(...), brief: bool = Form(False), gender: str = Form(DEFAULT_VOICE_GENDER)):
    spoken = clean_for_speech(text)
    # Auto-played replies are capped at a sentence boundary; the manual "Read aloud" button reads everything.
    spoken = trim_to_sentences(spoken, MAX_BRIEF_TTS_CHARS) if brief else spoken[:MAX_TTS_CHARS]
    if not spoken:
        return JSONResponse({"status": "error", "message": "Nothing to speak."}, status_code=400)
    audio, error = await synthesize_speech(spoken, gender)
    if audio:
        return Response(content=audio, media_type="audio/mpeg")
    return JSONResponse({"status": "error", "message": error}, status_code=502)

@app.get("/", response_class=HTMLResponse)
async def serve_ui():
    with open(INDEX_PATH, encoding="utf-8") as f:
        # The page remembers which build it was served from, so it can detect when it is outdated.
        return f.read().replace("__APP_BUILD__", app_build())

def app_build() -> str:
    """Identifier of the current frontend version (changes whenever index.html or a file in ui/ is edited)."""
    paths = [INDEX_PATH] + [os.path.join(UI_DIR, name) for name in os.listdir(UI_DIR)]
    return str(int(max(os.path.getmtime(path) for path in paths)))

@app.get("/api/state")
async def api_state(request: Request):
    session_id, session = get_session(request, create=False)
    skills = session["active_skills"] if session else {}
    ver_id, state = get_latest_state()
    response = JSONResponse({"version": ver_id, "state": state, "active_skills_count": len(skills),
                             "active_skills": list(skills), "app_build": app_build()})
    return set_session_cookie(response, session_id)

@app.delete("/api/skills/{name}")
async def api_remove_skill(request: Request, name: str):
    session_id, session = get_session(request, create=False)
    if session is None or name not in session["active_skills"]:
        return set_session_cookie(JSONResponse({"status": "error", "message": "No active Skill with that name."},
                                               status_code=404), session_id)
    del session["active_skills"][name]
    return set_session_cookie(JSONResponse({"status": "success", "active_skills": list(session["active_skills"])}),
                              session_id)

def upload_cap(filename: str, attachment_type: str) -> tuple[int, str]:
    if attachment_type == "skill":
        return MAX_SKILL_BYTES, "A Skill file"
    if os.path.splitext(filename.lower())[1] in IMAGE_TYPES:
        return MAX_IMAGE_BYTES, "An image"
    return MAX_TEXT_BYTES, "A text file"

async def read_capped(file: UploadFile, cap: int) -> bytes | None:
    """The file's bytes, or None when it is over the cap: refused by its declared size before reading, otherwise
    after reading at most one byte more than the cap."""
    if file.size is not None and file.size > cap:
        return None
    raw = await file.read(cap + 1)
    return None if len(raw) > cap else raw

@app.post("/api/undo")
async def api_undo():
    res = json.loads(rollback_version())
    ver_id, state = get_latest_state()
    return JSONResponse({"result": res, "version": ver_id, "state": state, "app_build": app_build()})

@app.get("/api/versions/{version_id}/export")
def api_export_version(version_id: int):
    """An approved version as one self-contained HTML page (review T21.C1); other versions are refused."""
    try:
        page = export.export_html(version_id)
    except LookupError:
        return JSONResponse({"status": "error", "message": f"Version v{version_id} does not exist."}, status_code=404)
    except export.NotApproved:
        return JSONResponse({"status": "error", "message": f"Version v{version_id} has not been approved by the client "
                                                          "(no approval ticket, or it was rejected)."}, status_code=409)
    return HTMLResponse(page, headers={"Content-Disposition": f'attachment; filename="website-v{version_id}.html"'})

@app.get("/api/health")
def api_health():
    """Liveness for the Docker healthcheck and CI (T25.S2): the app, LM Studio, the database and the voice stack.
    Answers 200 also when LM Studio is down (the app itself runs); no internal addresses in the answer."""
    try:
        info = lmstudio.get_lmstudio_models(timeout=3).get(model_state["active"])
        llm = {"reachable": True, "model_loaded": bool(info and info.get("loaded_instances"))}
    except Exception:
        llm = {"reachable": False, "model_loaded": False}
    try:
        database = {"ok": True, "version": latest_version_read_only()}   # reads only: no file, no baseline
    except Exception:
        log.exception("Health check: the site database could not be read")
        database = {"ok": False, "version": None}
    return JSONResponse({
        "status": "ok" if database["ok"] else "degraded",
        "llm": llm, "model": model_state["active"], "switching": model_state["switching"],
        "database": database, "voice": {"stt": WHISPER_MODEL_SIZE, "tts": "edge-tts"},
    }, status_code=200 if database["ok"] else 503)

@app.get("/api/models")
def api_models():
    return JSONResponse({
        "models": list_available_models(),
        "active": model_state["active"],
        "switching": model_state["switching"],
        "target": model_state["target"],
    })

@app.post("/api/model")
def api_select_model(model: str = Form(...)):
    # Sync endpoint: FastAPI runs it in a worker thread, so the long LM Studio load does not block the server.
    if model not in {model_id for model_id, _ in ALLOWED_MODELS}:
        return JSONResponse({"status": "error", "message": f"Unknown model '{model}'."}, status_code=400)
    if model_state["switching"]:
        return JSONResponse({"status": "error", "message": "Another model switch is already in progress."},
                            status_code=409)
    result = switch_model(model)
    return JSONResponse(result, status_code=200 if result["status"] == "success" else 500)

# --- Ticket panel (developer view in the demo) ---
@app.get("/api/tickets")
def api_tickets():
    tickets = list_tickets()
    open_count = sum(t["status"] in ("open", "in_progress") for t in tickets)
    return JSONResponse({"tickets": tickets, "open_count": open_count})

@app.get("/api/tickets/{ticket_ref}")
def api_ticket(ticket_ref: str):
    try:
        ticket = get_ticket(parse_ticket_id(ticket_ref))
    except ValueError as e:
        return JSONResponse({"status": "error", "message": str(e)}, status_code=400)
    if not ticket:
        return JSONResponse({"status": "error", "message": "Ticket not found."}, status_code=404)
    return JSONResponse(ticket)

@app.post("/api/tickets/{ticket_ref}/status")
def api_ticket_status(ticket_ref: str, status: str = Form(...)):
    if status not in TICKET_STATUSES:
        return JSONResponse({"status": "error", "message": f"status must be one of {list(TICKET_STATUSES)}."},
                            status_code=400)
    try:
        ticket_id = parse_ticket_id(ticket_ref)
    except ValueError as e:
        return JSONResponse({"status": "error", "message": str(e)}, status_code=400)
    if not set_ticket_status(ticket_id, status):
        return JSONResponse({"status": "error", "message": "Ticket not found."}, status_code=404)
    return JSONResponse({"status": "success", "ticket": get_ticket(ticket_id)})

@app.post("/api/redo")
async def api_redo():
    res = json.loads(redo_version())
    ver_id, state = get_latest_state()
    return JSONResponse({"result": res, "version": ver_id, "state": state, "app_build": app_build()})

@app.post("/api/chat")
async def api_chat(
    request: Request,
    message: str = Form(""),
    attachment_type: str = Form("auto"),
    voice_mode: bool = Form(False),
    file: UploadFile = File(None)
):
    address = request.client.host if request.client else "unknown"
    if not chat_limiter.allow(address):
        return JSONResponse({"reply": "Too many messages in a short time. Please wait a moment.", "tools_used": []},
                            status_code=429, headers={"Retry-After": str(chat_limiter.retry_after())})
    session_id, session = get_session(request)
    # One turn at a time per session: a second message waits, so it sees the first one's reply and changes.
    async with session["lock"]:
        return await chat_turn(session_id, session, message, attachment_type, voice_mode, file)


async def chat_turn(session_id: str, session: dict, message: str, attachment_type: str, voice_mode: bool,
                    file: UploadFile | None):
    if model_state["switching"]:
        response = JSONResponse({
            "reply": (f"The AI model is being switched to '{model_state['target']}'. "
                      "Please wait until it is loaded and try again."),
            "tools_used": []
        })
        return set_session_cookie(response, session_id)
    active_model = model_state["active"]
    active_skills = session["active_skills"]
    chat_history = session["chat_history"]
    tools_used = []
    skill_loaded = None
    attachment_flagged = False
    user_content_blocks = []

    if message.strip():
        user_content_blocks.append({"type": "text", "text": message.strip()})

    if file and file.filename:
        cap, what = upload_cap(file.filename, attachment_type)
        raw_bytes = await read_capped(file, cap)
        if raw_bytes is None:
            response = JSONResponse({"reply": f"{what} can be at most {cap // 1024:,} KB; this one is too large. "
                                              "Nothing was loaded.", "tools_used": []}, status_code=413)
            return set_session_cookie(response, session_id)
        fname = file.filename.lower()
        extension = os.path.splitext(fname)[1]

        if attachment_type != "skill" and extension in IMAGE_TYPES:
            # Scaled down first: a 4K screenshot costs many image tokens and adds no detail the model can use.
            image_bytes, mime = await run_in_threadpool(downscale_image, raw_bytes, IMAGE_TYPES[extension])
            b64 = base64.b64encode(image_bytes).decode("utf-8")
            user_content_blocks.append({
                "type": "image_url",
                "image_url": {"url": f"data:{mime};base64,{b64}"}
            })
            if not message.strip():
                user_content_blocks.insert(0, {"type": "text", "text": (
                    f"Analyze this attached screenshot ({file.filename}) and apply relevant website updates "
                    "or suggest improvements.")})
        else:
            text_content = raw_bytes.decode("utf-8", errors="ignore")
            # A Skill only when the client chose "Load as Skill": a file name decides nothing (review T21.A3).
            if attachment_type == "skill":
                active_skills[file.filename] = f"[Skill File: {file.filename}]\n{text_content}"
                skill_loaded = file.filename
                user_content_blocks.append({
                    "type": "text",
                    "text": (f"[System Note: The client attached a Skill/Guideline file '{file.filename}'. "
                             "It is now active in your system instructions. "
                             "Acknowledge the rules and apply any immediate instructions.]")
                })
            else:
                # Text in the file addressed to the assistant goes in as quoted data (concierge/attachments.py).
                block, attachment_flagged = await run_in_threadpool(attachments.document_block, file.filename,
                                                                    text_content, active_model)
                user_content_blocks.append({"type": "text", "text": block})

    if not user_content_blocks:
        response = JSONResponse({"reply": "Please enter a message or attach a file/screenshot.", "tools_used": []})
        return set_session_cookie(response, session_id)

    # Work on a copy so a failed turn never leaves a half-finished tool exchange in the session.
    turn_history = chat_history + [{"role": "user", "content": user_content_blocks}]

    try:
        # The OpenAI client is blocking; run it in a worker thread so the server stays responsive.
        decisions_log = []
        msg = await run_in_threadpool(run_llm_turn, active_model, list(active_skills.values()), turn_history,
                                      tools_used, voice_mode, decisions_log)
        for record in decisions_log:      # the sign-off gate's decisions, also when it said no (review T21.A5)
            log.info("gate %s session=%s %s", record["question_id"], session_id[:8], json.dumps(record))

        if msg.tool_calls:
            bot_reply = ("Stopped after too many consecutive tool calls. "
                         "Please check the preview and rephrase your request if needed.")
        else:
            bot_reply = msg.content or "Changes applied."
        turn_history.append({"role": "assistant", "content": bot_reply})
        strip_images_from_history(turn_history)
        chat_history[:] = trim_history(compact_history(turn_history))

    except APITimeoutError:  # a subclass of APIConnectionError, so it must come first
        bot_reply = (
            f"The model '{active_model}' did not answer within {agent.llm_client.timeout:g} seconds. "
            "Nothing was changed; please try again, or try a shorter request."
        )
    except APIConnectionError:
        bot_reply = (
            f"Cannot reach LM Studio at {LLM_BASE_URL}. Make sure LM Studio is running, "
            f"the model '{active_model}' is loaded, and the local server is started (Developer tab -> Start Server)."
        )
    except Exception:
        # The exception text stays in the server log with the session id; the user gets a plain line (T25.S12).
        log.exception("Chat turn failed, session=%s", session_id[:8])
        bot_reply = "Something went wrong on our side while working on this. Nothing was changed; please try again."
        if skill_loaded:
            bot_reply += f"\n(The Skill file '{skill_loaded}' is still active.)"

    ver_id, state = get_latest_state()
    response = JSONResponse({
        "reply": bot_reply,
        "tools_used": tools_used,
        "skill_loaded": skill_loaded,
        "attachment_flagged": attachment_flagged,
        "model": active_model,
        "app_build": app_build(),
        "version": ver_id,
        "state": state
    })
    return set_session_cookie(response, session_id)
