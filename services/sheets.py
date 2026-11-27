"""Google Sheets API service."""
import logging
from typing import Any, Optional

import gspread
from gspread.utils import ValueRenderOption
from google.oauth2.service_account import Credentials

from config import (
    GOOGLE_CREDENTIALS_PATH,
    SPREADSHEET_ID,
    WORKSHEET_NAME,
    WORKSHEET_GID,
)

logger = logging.getLogger(__name__)

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.readonly",
]


class SheetsService:
    """Google Sheets client wrapper."""

    def __init__(self) -> None:
        self._client: gspread.Client | None = None
        self._sheet: gspread.Worksheet | None = None

    def connect(self) -> bool:
        """Initialize connection to Google Sheets."""
        try:
            creds = Credentials.from_service_account_file(
                str(GOOGLE_CREDENTIALS_PATH), scopes=SCOPES
            )
            self._client = gspread.authorize(creds)
            spreadsheet = self._client.open_by_key(SPREADSHEET_ID)
            if WORKSHEET_GID:
                self._sheet = spreadsheet.get_worksheet_by_id(int(WORKSHEET_GID))
            elif WORKSHEET_NAME:
                self._sheet = spreadsheet.worksheet(WORKSHEET_NAME)
            else:
                self._sheet = spreadsheet.sheet1
            logger.info(
                "Connected to Google Sheets successfully (sheet=%s)",
                getattr(self._sheet, "title", "?"),
            )
            return True
        except Exception as e:
            logger.exception("Failed to connect to Google Sheets: %s", e)
            return False

    @property
    def sheet(self) -> gspread.Worksheet:
        """Get worksheet. Raises if not connected."""
        if self._sheet is None:
            raise RuntimeError("Sheets not connected. Call connect() first.")
        return self._sheet

    def read_range(
        self,
        range_name: str,
        *,
        value_render_option: Optional[ValueRenderOption] = None,
        pad_values: bool = False,
    ) -> list[list[Any]]:
        """
        Read cells from range. Returns 2D list of values.

        Для ячеек с формулами: передайте value_render_option=ValueRenderOption.unformatted,
        чтобы получить **вычисленное** число, а не текст формулы (=36+СУММ(...)).
        """
        try:
            kwargs: dict[str, Any] = {}
            if value_render_option is not None:
                kwargs["value_render_option"] = value_render_option
            if pad_values:
                kwargs["pad_values"] = True
            result = self.sheet.get(range_name, **kwargs) if kwargs else self.sheet.get(range_name)
            return result or []
        except Exception as e:
            logger.exception("Failed to read range %s: %s", range_name, e)
            raise

    def read_cell(self, cell_address: str) -> str:
        """Read single cell value."""
        try:
            cell = self.sheet.acell(cell_address)
            return (cell.value or "").strip()
        except Exception as e:
            logger.exception("Failed to read cell %s: %s", cell_address, e)
            raise

    def write_cell(self, cell_address: str, value: str) -> bool:
        """Write value to cell."""
        try:
            self.sheet.update_acell(cell_address, value)
            return True
        except Exception as e:
            logger.exception("Failed to write cell %s: %s", cell_address, e)
            raise

    def write_cell_with_background(
        self,
        cell_address: str,
        value: str,
        rgb: tuple[float, float, float],
    ) -> bool:
        """Записать значение и заливку ячейки (RGB 0–1)."""
        try:
            self.sheet.update_acell(cell_address, value)
            self.sheet.format(
                cell_address,
                {
                    "backgroundColor": {
                        "red": rgb[0],
                        "green": rgb[1],
                        "blue": rgb[2],
                    },
                },
            )
            return True
        except Exception as e:
            logger.exception("Failed to write cell with background %s: %s", cell_address, e)
            raise

    def read_column(
        self,
        column_letter: str,
        start_row: int,
        end_row: int | None = None,
        max_rows: int = 500,
    ) -> list[str]:
        """Read column values from start_row (1-based) to end_row inclusive."""
        end = end_row or (start_row + max_rows - 1)
        start = f"{column_letter}{start_row}"
        range_str = f"{start}:{column_letter}{end}"
        try:
            cells = self.sheet.get(range_str)
            return [str(row[0]).strip() if row else "" for row in cells]
        except Exception as e:
            logger.exception("Failed to read column %s: %s", column_letter, e)
            raise

    def find_next_empty_row(self, column: str, start_row: int, max_checks: int = 500) -> int:
        """Find first empty row in column. Returns 1-based row number."""
        values = self.read_column(column, start_row, end_row=start_row + max_checks - 1)
        for i, v in enumerate(values):
            if not (v or "").strip():
                return start_row + i
        return start_row + len(values)

    def write_row_cells(self, row: int, updates: dict[str, str]) -> None:
        """Write multiple cells in a row. updates: {column_letter: value}."""
        for col, val in updates.items():
            self.write_cell(f"{col}{row}", str(val))

    def read_row(self, row: int, max_col: str = "FM") -> list[str]:
        """Read entire row (1-based). Uses range to get correct column indices."""
        try:
            rng = f"A{row}:{max_col}{row}"
            cells = self.sheet.get(rng)
            if not cells:
                return []
            row_data = cells[0] if cells else []
            return [str(v).strip() if v else "" for v in row_data]
        except Exception as e:
            logger.exception("Failed to read row %s: %s", row, e)
            raise

    def update_range(
        self,
        range_name: str,
        values: list[list[Any]],
        raw: bool = False,
    ) -> None:
        """Write a 2D block in one API request (avoids per-cell quota limits)."""
        try:
            # gspread: worksheet.update(values, range_name, ...); raw=False → как ввод пользователя
            self.sheet.update(values, range_name, raw=raw)
        except Exception as e:
            logger.exception("Failed to update range %s: %s", range_name, e)
            raise

    def batch_update_cells(
        self,
        data: list[dict[str, Any]],
        raw: bool = False,
    ) -> None:
        """Несколько диапазонов в одном запросе (например только K по строкам сотрудников)."""
        try:
            self.sheet.batch_update(data, raw=raw)
        except Exception as e:
            logger.exception("Failed to batch_update: %s", e)
            raise


def column_index_to_letter(idx: int) -> str:
    """Convert 1-based column index to letter (1 -> A, 30 -> AD)."""
    result = ""
    while idx > 0:
        idx, rem = divmod(idx - 1, 26)
        result = chr(65 + rem) + result
    return result


def column_letter_to_index(letter: str) -> int:
    """Convert column letter to 0-based index (A -> 0, AD -> 29)."""
    result = 0
    for c in letter.upper():
        result = result * 26 + (ord(c) - 64)
    return result - 1
