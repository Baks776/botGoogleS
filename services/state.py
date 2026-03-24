"""State Machine - track user step, manage transitions."""
from enum import Enum
from dataclasses import dataclass, field
from typing import Any
import time

# Session timeout in seconds (E005)
SESSION_TIMEOUT = 600


class BotState(str, Enum):
    MAIN_MENU = "main_menu"
    DATE_SELECT = "date_select"
    SALON_SELECT = "salon_select"
    TIME_SELECT = "time_select"
    COMPLETE = "complete"


@dataclass
class UserState:
    """Current user session data."""

    user_id: int
    username: str
    row: int | None = None
    state: BotState = BotState.MAIN_MENU
    selected_date: str | None = None
    selected_salon: str | None = None
    selected_time: str | None = None
    last_activity: float = field(default_factory=time.time)

    def touch(self) -> None:
        """Update last activity timestamp."""
        self.last_activity = time.time()

    def is_expired(self) -> bool:
        """Check session timeout."""
        return (time.time() - self.last_activity) > SESSION_TIMEOUT

    def reset_booking(self) -> None:
        """Clear booking selection, back to main."""
        self.state = BotState.MAIN_MENU
        self.selected_date = None
        self.selected_salon = None
        self.selected_time = None
        self.touch()

    def to_date_select(self) -> None:
        self.state = BotState.DATE_SELECT
        self.selected_date = None
        self.selected_salon = None
        self.selected_time = None
        self.touch()

    def to_salon_select(self, date: str) -> None:
        self.state = BotState.SALON_SELECT
        self.selected_date = date
        self.selected_salon = None
        self.selected_time = None
        self.touch()

    def to_time_select(self, salon: str) -> None:
        self.state = BotState.TIME_SELECT
        self.selected_salon = salon
        self.selected_time = None
        self.touch()


class StateStore:
    """In-memory user state storage."""

    def __init__(self) -> None:
        self._states: dict[int, UserState] = {}

    def get(self, user_id: int, username: str = "") -> UserState:
        """Get or create user state."""
        if user_id not in self._states:
            self._states[user_id] = UserState(user_id=user_id, username=username)
        s = self._states[user_id]
        if username and s.username != username:
            s.username = username
        if s.is_expired():
            s.reset_booking()
        return s

    def clear(self, user_id: int) -> None:
        """Remove user state."""
        self._states.pop(user_id, None)
