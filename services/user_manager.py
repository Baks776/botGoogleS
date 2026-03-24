"""User Manager - identify employee, find row in table."""
import logging
from config import get_users_range
from services.sheets import SheetsService

logger = logging.getLogger(__name__)


def _normalize_username(username: str | None) -> str:
    """Ensure @prefix. valera_real -> @valera_real."""
    if not username:
        return ""
    s = str(username).strip()
    if not s.startswith("@"):
        s = "@" + s
    return s.lower()


class UserManager:
    """Finds employees in the table by Telegram username."""

    def __init__(self, sheets: SheetsService) -> None:
        self.sheets = sheets

    def find_employee_row(self, username: str | None) -> int | None:
        """
        Search @username in users range (e.g. E13:E200).
        Returns 1-based row number or None if not found.
        """
        normalized = _normalize_username(username)
        if not normalized:
            return None

        col, start_row, end_row = get_users_range()
        max_rows = end_row - start_row + 1

        try:
            col_values = self.sheets.read_column(
                col, start_row, end_row=end_row, max_rows=max_rows
            )
            for i, cell in enumerate(col_values):
                cell_norm = _normalize_username(cell)
                if cell_norm and cell_norm == normalized:
                    return start_row + i
            return None
        except Exception as e:
            logger.exception("find_employee_row failed: %s", e)
            raise

    def is_employee(self, username: str | None) -> bool:
        """Check if user exists in table."""
        return self.find_employee_row(username) is not None
