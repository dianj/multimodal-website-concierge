"""Review T21.B3 / T25.S10: record the model's HTTP answers once, replay them without LM Studio (CI without a GPU)."""
import json
import sys
from pathlib import Path

import httpx

from concierge import agent, clock, config, db, tickets

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "evals"))

from replay import ModelTape  # noqa: E402

BODY = {"model": "m", "messages": [{"role": "user", "content": "hi"}]}


def turn(text: str) -> tuple[str, list, dict]:
    tools: list = []
    history = [{"role": "user", "content": [{"type": "text", "text": text}]}]
    msg = agent.run_llm_turn(config.MODEL_NAME, [], history, tools)
    return msg.content, tools, db.get_latest_state()[1]


def fresh_site():
    Path(config.DB_PATH).unlink(missing_ok=True)
    db.init_db()


def test_an_agent_turn_replays_to_the_same_outcome_without_the_model(fake_lm, tmp_path, monkeypatch):
    fake_lm.script(("update_text_content", {"section_id": "hero", "field": "title", "new_value": "Recorded"}),
                   reply="Title updated.")
    tape_file = tmp_path / "tape.json"
    with ModelTape("record", tape_file, upstream=fake_lm.base_url) as tape:
        monkeypatch.setattr(agent, "llm_client", agent.llm_client.with_options(base_url=tape.base_url))
        live = turn("Change the title to Recorded")
    requests_while_recording = len(fake_lm.requests)

    fresh_site()
    with ModelTape("replay", tape_file) as tape:
        monkeypatch.setattr(agent, "llm_client", agent.llm_client.with_options(base_url=tape.base_url,
                                                                               max_retries=0))
        replayed = turn("Change the title to Recorded")
    assert tape.misses == [] and len(fake_lm.requests) == requests_while_recording == 2   # tool round + reply
    assert replayed == live and replayed[2]["sections"]["hero"]["title"] == "Recorded"


def test_a_changed_request_is_a_miss(fake_lm, tmp_path):
    fake_lm.script(reply="Hello.")
    tape_file = tmp_path / "tape.json"
    with ModelTape("record", tape_file, upstream=fake_lm.base_url) as tape:
        assert httpx.post(f"{tape.base_url}/chat/completions", json=BODY, timeout=10).status_code == 200
    with ModelTape("replay", tape_file) as tape:
        changed = httpx.post(f"{tape.base_url}/chat/completions", json={**BODY, "temperature": 1}, timeout=10)
    assert changed.status_code == 500 and tape.misses == [{"name": "chat", "model": "m"}]


def test_a_frozen_clock_makes_ticket_times_repeatable(monkeypatch):
    """Ticket times reach the model through get_ticket_status: recorded requests must not change with the clock."""
    assert abs((clock.now() - clock.datetime.now()).total_seconds()) < 5       # not frozen by default
    monkeypatch.setattr(config, "FROZEN_NOW", "2026-12-04T10:00:00")
    tickets.create_support_ticket("Newsletter form", "Add a newsletter form.", "No tool can add forms.")
    ticket = json.loads(tickets.get_ticket_status("CR-0001"))["ticket"]
    assert ticket["created_at"] == ticket["updated_at"] == "2026-12-04T10:00:00"
    assert "2026-12-04 10:00" in tickets.get_ticket(1)["ticket_markdown"]


def test_the_same_request_twice_replays_both_answers_in_order(fake_lm, tmp_path):
    """Two eval cases can open with the same request and the model may answer it differently each time; each case's
    next request is built on its own answer. One answer per key let the second overwrite the first (found in the
    restaurant's recording, T22 Sprint 2; this copy had the same code)."""
    fake_lm.script(reply="First answer.")
    fake_lm.script(reply="Second answer.")
    tape_file = tmp_path / "tape.json"

    def ask(tape) -> str:
        answer = httpx.post(f"{tape.base_url}/chat/completions", json=BODY, timeout=10).json()
        return answer["choices"][0]["message"]["content"]

    with ModelTape("record", tape_file, upstream=fake_lm.base_url) as tape:
        recorded = [ask(tape), ask(tape)]
    with ModelTape("replay", tape_file) as tape:
        replayed = [ask(tape), ask(tape)]
        third = httpx.post(f"{tape.base_url}/chat/completions", json=BODY, timeout=10)
    assert recorded == replayed == ["First answer.", "Second answer."]
    assert b"\r\n" not in tape_file.read_bytes()                     # the repository keeps LF line endings
    assert third.status_code == 500 and len(tape.misses) == 1     # asked more often than recorded
