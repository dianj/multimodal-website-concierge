"""Review T21.C1: an approved version leaves the app as one self-contained HTML file (the preview's renderer)."""
import json
import re

import httpx
import pytest

from concierge import tickets, tools


@pytest.fixture()
def client(app_url):
    with httpx.Client(base_url=app_url, timeout=30) as c:
        yield c


def approve_latest() -> int:
    """An approval ticket for the latest version (the gate and the agent loop have their own tests)."""
    code = json.loads(tickets.create_approval_ticket("Client approved the site"))["ticket_id"]
    return tickets.get_ticket(tickets.parse_ticket_id(code))["version_id"]


def test_a_version_without_an_approval_cannot_be_exported(client):
    response = client.get("/api/versions/1/export")
    assert response.status_code == 409
    assert "approved" in response.json()["message"]


def test_an_unknown_version_is_404(client):
    assert client.get("/api/versions/999/export").status_code == 404


def test_an_approved_version_downloads_as_one_html_file(client):
    tools.update_text_content("hero", "title", "Fresh bread every morning")
    version = approve_latest()
    response = client.get(f"/api/versions/{version}/export")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert f'filename="website-v{version}.html"' in response.headers["content-disposition"]
    page = response.text
    assert "Fresh bread every morning" in page
    assert "function renderSite" in page and ".site-section" in page     # renderer and styles inlined
    assert not re.search(r"""(src|href)=["']/""", page) and "/api/" not in page   # nothing loaded from the app


def test_a_later_version_is_not_covered_by_an_earlier_approval(client):
    version = approve_latest()
    tools.update_text_content("hero", "title", "Changed after the approval")
    assert client.get(f"/api/versions/{version}/export").status_code == 200
    assert client.get(f"/api/versions/{version + 1}/export").status_code == 409


def test_a_rejected_approval_does_not_allow_an_export(client):
    version = approve_latest()
    tickets.set_ticket_status(1, "rejected")
    assert client.get(f"/api/versions/{version}/export").status_code == 409


def test_site_text_cannot_close_the_state_script(client):
    """The state is embedded as JSON inside a <script> element: '</script>' in a text field must not end it."""
    tools.update_text_content("hero", "title", "</script><script>alert(1)</script>")
    version = approve_latest()
    page = client.get(f"/api/versions/{version}/export").text
    assert "<script>alert(1)" not in page
    state_json = re.search(r'<script type="application/json" id="siteState">(.*?)</script>', page, re.S).group(1)
    assert json.loads(state_json)["sections"]["hero"]["title"] == "</script><script>alert(1)</script>"
