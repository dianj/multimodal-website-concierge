"""The app's clock. FROZEN_NOW fixes it, so ticket times (which reach the model through get_ticket_status) do not
change a recorded eval request (review T21.B3)."""
from datetime import datetime

from . import config


def now() -> datetime:
    """Local time, or the frozen time when FROZEN_NOW (ISO 8601) is set."""
    return datetime.fromisoformat(config.FROZEN_NOW) if config.FROZEN_NOW else datetime.now()
