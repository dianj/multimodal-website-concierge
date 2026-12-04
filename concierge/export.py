"""An approved site version as one self-contained HTML file (review T21.C1).

The page carries the same renderer and styles as the live preview (ui/site.js, ui/site.css) and the version's JSON
state, so what the client approved is exactly what is exported. It loads nothing from the app.
"""
import json
import os
from html import escape

from . import db
from .config import UI_DIR

# Characters that could end the <script> element the state sits in, written as JSON unicode escapes instead.
_SCRIPT_SAFE = {"<": "\\u003c", ">": "\\u003e", "&": "\\u0026"}


class NotApproved(Exception):
    """The version has no approval ticket, or its approval ticket was rejected."""


def is_approved(version_id: int) -> bool:
    conn = db.connect()
    try:
        row = conn.execute("SELECT 1 FROM change_tickets WHERE type = 'approval' AND version_id = ? AND site_id = ? "
                           "AND status != 'rejected' LIMIT 1", (version_id, db.current_site())).fetchone()
    finally:
        conn.close()
    return row is not None


def _ui_file(name: str) -> str:
    with open(os.path.join(UI_DIR, name), encoding="utf-8") as f:
        return f.read()


def state_script_json(state: dict) -> str:
    """The state as JSON that cannot end the <script> element it sits in."""
    text = json.dumps(state, ensure_ascii=False)
    for char, escaped in _SCRIPT_SAFE.items():
        text = text.replace(char, escaped)
    return text


def export_html(version_id: int) -> str:
    """The page for an approved version. LookupError when the version does not exist, NotApproved when it is not
    approved."""
    state = db.get_state(version_id)
    if state is None:
        raise LookupError(version_id)
    if not is_approved(version_id):
        raise NotApproved(version_id)
    title = escape(str(state.get("sections", {}).get("hero", {}).get("title") or "Website"))
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
body {{ margin: 0; font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }}
* {{ box-sizing: border-box; margin: 0; padding: 0; }}  /* the preview's reset, so the page looks the same */
{_ui_file("site.css")}
.site-container {{ max-width: none; box-shadow: none; min-height: 100vh; border-radius: 0 !important; }}
</style>
</head>
<body>
<!-- Approved site version v{version_id}, exported by the website concierge. -->
<div id="siteRoot" class="site-container"></div>
<script type="application/json" id="siteState">{state_script_json(state)}</script>
<script>
{_ui_file("site.js")}
renderSite(JSON.parse(document.getElementById('siteState').textContent));
</script>
</body>
</html>
"""
