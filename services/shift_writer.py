"""Shift Writer - check cell, write time to table."""
import logging
from config import get_shift_cell_background_rgb
from services.sheets import SheetsService
from services.scanner import TableScanner

logger = logging.getLogger(__name__)


class ShiftWriter:
    """Writes shift times to Google Sheets."""

    def __init__(self, sheets: SheetsService, scanner: TableScanner) -> None:
        self.sheets = sheets
        self.scanner = scanner

    def get_cell_address(self, date_str: str, salon_display: str, row: int) -> str | None:
        """Form cell address: column from map + row."""
        col = self.scanner.get_column_for_date_salon(date_str, salon_display)
        if not col:
            return None
        return f"{col}{row}"

    def check_occupancy(self, cell_address: str) -> tuple[bool, str]:
        """
        Check if cell is free.
        Returns (is_occupied, current_value).
        """
        try:
            val = self.sheets.read_cell(cell_address)
            occupied = bool(val and val.strip())
            return (occupied, val or "")
        except Exception as e:
            logger.exception("check_occupancy failed: %s", e)
            raise

    def write_shift(
        self, date_str: str, salon_display: str, row: int, time_slot: str
    ) -> tuple[bool, str]:
        """
        Write time to cell.
        Returns (success, cell_address or error_message).
        """
        addr = self.get_cell_address(date_str, salon_display, row)
        if not addr:
            return (False, "Date/salon not found in map")
        try:
            occupied, current = self.check_occupancy(addr)
            if occupied:
                return (False, f"Already booked: {current}")

            bg = get_shift_cell_background_rgb(time_slot)
            if bg is not None:
                self.sheets.write_cell_with_background(addr, time_slot, bg)
            else:
                self.sheets.write_cell(addr, time_slot)
            return (True, addr)
        except Exception as e:
            logger.exception("write_shift failed: %s", e)
            return (False, "Technical error. Try later.")
