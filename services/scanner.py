"""Table structure scanner - finds dates, salons, builds schedule map."""
import re
import logging
from typing import Any

from config import HEADERS_RANGE, SALON_ALIASES
from services.sheets import SheetsService

logger = logging.getLogger(__name__)

# DD.MM format
DATE_PATTERN = re.compile(r"\b(\d{1,2}\.\d{2})\b")


def _parse_headers_range(r: str) -> tuple[int, int, int, int]:
    """Parse 'AD1:FM5' -> (col_start, row_start, col_end, row_end) 0-based."""
    match = re.match(r"([A-Z]+)(\d+):([A-Z]+)(\d+)", r.upper())
    if not match:
        return (29, 0, 169, 4)  # AD1:FM5 default
    c1, r1, c2, r2 = match.groups()

    def col_to_idx(s: str) -> int:
        n = 0
        for ch in s:
            n = n * 26 + (ord(ch) - 64)
        return n - 1

    return (col_to_idx(c1), int(r1) - 1, col_to_idx(c2), int(r2) - 1)


def _col_idx_to_letter(idx: int) -> str:
    result = ""
    idx += 1
    while idx > 0:
        idx, rem = divmod(idx - 1, 26)
        result = chr(65 + rem) + result
    return result


class TableScanner:
    """Scans Google Sheets headers and builds schedule structure map."""

    def __init__(self, sheets: SheetsService) -> None:
        self.sheets = sheets
        self._schedule_map: dict[str, dict[str, str]] = {}
        self._available_dates: list[str] = []
        self._salon_names: dict[str, str] = {}

    @property
    def schedule_map(self) -> dict[str, dict[str, str]]:
        """Date -> { salon_display -> column_letter }"""
        return self._schedule_map

    @property
    def available_dates(self) -> list[str]:
        """Sorted list of dates found."""
        return self._available_dates

    def scan(self) -> bool:
        """Scan headers and build schedule map. Returns success."""
        try:
            rows = self.sheets.read_range(HEADERS_RANGE)
            if not rows:
                logger.warning("Headers range is empty")
                return False

            c1, r1, c2, r2 = _parse_headers_range(HEADERS_RANGE)
            num_cols = c2 - c1 + 1
            num_rows = min(r2 - r1 + 1, len(rows))

            # Build matrix: rows[r][c] where c is 0-based relative to range start
            matrix: list[list[str]] = []
            for rr in range(num_rows):
                row_data = rows[rr] if rr < len(rows) else []
                padded = row_data + [""] * (num_cols - len(row_data))
                matrix.append([str(cell).strip() for cell in padded[:num_cols]])

            # Row 1: day of week, Row 2: salon names, Row 3: dates (DD.MM)
            # Dates may be merged - value appears only in first column of merged range
            last_date = ""
            last_date_row = 2
            date_cols: list[tuple[int, str, str]] = []

            for col in range(num_cols):
                date_str = ""
                date_row = last_date_row
                for row in range(num_rows):
                    val = matrix[row][col] if col < len(matrix[row]) else ""
                    m = DATE_PATTERN.search(val)
                    if m:
                        date_str = m.group(1)
                        last_date = date_str
                        last_date_row = row
                        date_row = row
                        break
                if not date_str:
                    date_str = last_date
                    date_row = last_date_row

                if not date_str:
                    continue

                salon_display = ""
                for row in range(date_row - 1, -1, -1):
                    val = matrix[row][col] if col < len(matrix[row]) else ""
                    if not val:
                        continue
                    val_lower = val.lower()
                    for key, alias in SALON_ALIASES.items():
                        emoji, short = alias[0], alias[1]
                        variants = alias[2:] if len(alias) > 2 else []
                        if key in val_lower or any(v.lower() in val_lower for v in variants):
                            salon_display = f"{emoji} {short}".strip() if emoji else short
                            break
                    if salon_display:
                        break

                if date_str and salon_display:
                    abs_col = c1 + col
                    date_cols.append((abs_col, date_str, salon_display))

            # Group by date: same date can have multiple salons (adjacent columns)
            by_date: dict[str, dict[str, str]] = {}
            seen: dict[tuple[str, str], bool] = {}

            for col_idx, date_str, salon_display in date_cols:
                key = (date_str, salon_display)
                if key in seen:
                    continue
                seen[key] = True
                col_letter = _col_idx_to_letter(col_idx)
                if date_str not in by_date:
                    by_date[date_str] = {}
                by_date[date_str][salon_display] = col_letter

            self._schedule_map = dict(sorted(by_date.items()))
            self._available_dates = sorted(self._schedule_map.keys(), key=_date_sort_key)
            logger.info("Scan complete: %d dates, %d salon-columns", len(self._available_dates), len(date_cols))
            return True
        except Exception as e:
            logger.exception("Scan failed: %s", e)
            return False

    def get_salons_for_date(self, date_str: str) -> list[str]:
        """Return list of salon display names for date."""
        return list(self._schedule_map.get(date_str, {}).keys())

    def get_column_for_date_salon(self, date_str: str, salon_display: str) -> str | None:
        """Return column letter for date+salon or None."""
        return self._schedule_map.get(date_str, {}).get(salon_display)

    def get_statistics(self) -> dict[str, int]:
        """Return counts for admin report."""
        total_salons = sum(len(salons) for salons in self._schedule_map.values())
        return {"dates": len(self._available_dates), "salons": total_salons}


def _date_sort_key(d: str) -> tuple[int, int]:
    """Sort DD.MM by (month, day)."""
    parts = d.split(".")
    if len(parts) != 2:
        return (0, 0)
    try:
        day, month = int(parts[0]), int(parts[1])
        return (month, day)
    except ValueError:
        return (0, 0)
