"""Review T21.C2: every version and ticket belongs to one site (site_id), so one database can hold several clients'
sites without one client's edits, undo or tickets reaching another's."""
import json
import os
import sqlite3

from concierge import config, db, export, tickets, tools


def test_the_default_site_comes_from_the_config():
    assert db.current_site() == config.SITE_ID == os.environ.get("SITE_ID", "default")


def test_each_site_starts_from_its_own_baseline_and_keeps_its_own_edits():
    tools.update_text_content("hero", "title", "Bakery Sofia")
    with db.using_site("florist-plovdiv"):
        version, state = db.get_latest_state()
        assert state["sections"]["hero"]["title"] != "Bakery Sofia"
        tools.update_text_content("hero", "title", "Florist Plovdiv")
    assert db.get_latest_state()[1]["sections"]["hero"]["title"] == "Bakery Sofia"
    with db.using_site("florist-plovdiv"):
        assert db.get_latest_state()[1]["sections"]["hero"]["title"] == "Florist Plovdiv"


def test_undo_and_redo_stay_inside_one_site():
    tools.update_text_content("hero", "title", "Bakery Sofia")
    with db.using_site("florist-plovdiv"):
        tools.update_text_content("hero", "title", "Florist Plovdiv")
        assert json.loads(tools.rollback_version())["status"] == "success"
        assert json.loads(tools.rollback_version())["status"] == "error"     # its own baseline, not the bakery's
    assert db.get_latest_state()[1]["sections"]["hero"]["title"] == "Bakery Sofia"
    assert json.loads(tools.redo_version())["status"] == "error"             # the florist's undo is not ours to redo


def test_a_version_of_another_site_cannot_be_read():
    with db.using_site("florist-plovdiv"):
        tools.update_text_content("hero", "title", "Florist Plovdiv")
        florist_version = db.get_latest_state()[0]
    assert db.get_state(florist_version) is None


def test_tickets_and_exports_stay_inside_one_site():
    with db.using_site("florist-plovdiv"):
        code = json.loads(tickets.create_approval_ticket("Approved"))["ticket_id"]
        florist_ticket = tickets.parse_ticket_id(code)
        florist_version = tickets.get_ticket(florist_ticket)["version_id"]
        assert export.export_html(florist_version)
    assert tickets.list_tickets() == []
    assert tickets.get_ticket(florist_ticket) is None
    assert tickets.set_ticket_status(florist_ticket, "rejected") is False
    assert json.loads(tickets.create_approval_ticket("Approved"))["status"] == "ticket_created"   # our first one


def test_an_old_database_without_site_ids_becomes_the_default_site(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE site_versions (version_id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT, "
                 "change_summary TEXT, state_json TEXT)")
    conn.execute("CREATE TABLE change_tickets (ticket_id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, "
                 "version_id INTEGER, ticket_markdown TEXT)")
    state = db.get_latest_state()[1]
    state["sections"]["hero"]["title"] = "Saved before site ids"
    conn.execute("INSERT INTO site_versions (timestamp, change_summary, state_json) VALUES ('t', 's', ?)",
                 (json.dumps(state),))
    conn.commit()
    conn.close()
    monkeypatch.setattr(config, "DB_PATH", str(path))
    db.init_db()
    assert db.get_latest_state()[1]["sections"]["hero"]["title"] == "Saved before site ids"
    with db.using_site("florist-plovdiv"):
        assert db.get_latest_state()[1]["sections"]["hero"]["title"] != "Saved before site ids"
