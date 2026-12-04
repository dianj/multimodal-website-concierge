"""The eval runner's tape wiring (review T21.B3): a case recorded against the model replays to the same outcome with
no model, and a changed request makes the replay exit 1."""
import json
import sys
from pathlib import Path

from concierge import agent, config

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "evals"))

import run_evals  # noqa: E402

CASE = ["--cases", "primary-color-en"]


def run(monkeypatch, tmp_path, *args) -> int:
    monkeypatch.setattr(sys, "argv", ["run_evals.py", "--results-dir", str(tmp_path / "results"), *args])
    monkeypatch.setattr(config, "LLM_BASE_URL", config.LLM_BASE_URL)      # the runner points these at the tape
    monkeypatch.setattr(agent, "llm_client", agent.llm_client)
    monkeypatch.setattr(config, "FROZEN_NOW", None)
    try:
        run_evals.main()
    except SystemExit as exit_:
        return exit_.code
    return 0


def test_record_then_replay_a_case_without_the_model(fake_lm, tmp_path, monkeypatch):
    fake_lm.script(("update_theme_style", {"primary_color": "#14532d"}), reply="Done.")
    tape = tmp_path / "tape.json"
    assert run(monkeypatch, tmp_path, "--models", config.MODEL_NAME, *CASE, "--record", str(tape)) == 0
    data = json.loads(tape.read_text(encoding="utf-8"))
    assert data["outcomes"] == {"primary-color-en": "pass"} and len(data["responses"]) == 2
    asked = len(fake_lm.requests)

    assert run(monkeypatch, tmp_path, *CASE, "--replay", str(tape)) == 0
    assert len(fake_lm.requests) == asked                                   # the model was not asked again
    assert "✅" in (tmp_path / "results" / "latest.md").read_text(encoding="utf-8")


def test_a_replay_fails_when_the_requests_changed(fake_lm, tmp_path, monkeypatch):
    fake_lm.script(("update_theme_style", {"primary_color": "#14532d"}), reply="Done.")
    tape = tmp_path / "tape.json"
    run(monkeypatch, tmp_path, "--models", config.MODEL_NAME, *CASE, "--record", str(tape))
    monkeypatch.setattr(run_evals.CASES[0], "prompt", "Change the primary color to a dark green, please.")
    assert run(monkeypatch, tmp_path, *CASE, "--replay", str(tape)) == 1


def test_record_takes_one_model_and_one_run(tmp_path, monkeypatch):
    assert run(monkeypatch, tmp_path, "--repeat", "2", "--record", str(tmp_path / "t.json")) == 2   # usage error
