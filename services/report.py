"""Report Generator - format shift lists, employee shifts."""
import re
import logging
from dataclasses import dataclass
from config import HEADERS_RANGE, SCHEDULE_DATA_ROWS, get_users_range
from services.sheets import SheetsService, column_letter_to_index
from services.scanner import TableScanner
from services.user_manager import UserManager

logger = logging.getLogger(__name__)

TELEGRAM_MAX_MESSAGE_LENGTH = 4000


def _parse_schedule_col_range() -> tuple[str, str]:
    """Parse HEADERS_RANGE (e.g. AD1:FM5) -> (col_start, col_end)."""
    match = re.match(r"([A-Z]+)\d+:([A-Z]+)\d+", HEADERS_RANGE.upper())
    if match:
        return match.group(1), match.group(2)
    return ("AD", "FM")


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


@dataclass
class ShiftRecord:
    date: str
    salon: str
    time: str


class ReportGenerator:
    """Generates shift reports for employees."""

    def __init__(
        self,
        sheets: SheetsService,
        scanner: TableScanner,
        user_manager: UserManager,
    ) -> None:
        self.sheets = sheets
        self.scanner = scanner
        self.user_manager = user_manager

    def collect_employee_shifts(self, username: str | None) -> list[ShiftRecord]:
        """
        Find employee row, read row, for each date+salon in map check value.
        Return list of ShiftRecord sorted by date.
        """
        row = self.user_manager.find_employee_row(username)
        if not row:
            return []

        try:
            row_values = self.sheets.read_row(row)
        except Exception as e:
            logger.exception("Failed to read row %s: %s", row, e)
            return []

        shifts: list[ShiftRecord] = []
        schedule_map = self.scanner.schedule_map

        for date_str, salons in schedule_map.items():
            for salon_display, col_letter in salons.items():
                col_idx = column_letter_to_index(col_letter)
                val = (row_values[col_idx] if col_idx < len(row_values) else "").strip()
                if val:
                    shifts.append(
                        ShiftRecord(date=date_str, salon=salon_display, time=val)
                    )

        # Sort by date
        def sort_key(s: ShiftRecord) -> tuple[int, int]:
            parts = s.date.split(".")
            if len(parts) != 2:
                return (0, 0)
            try:
                return (int(parts[1]), int(parts[0]))
            except ValueError:
                return (0, 0)

        shifts.sort(key=sort_key)
        return shifts

    def employee_has_shift_on_date(self, username: str | None, date_str: str) -> bool:
        """У сотрудника уже есть любая смена на эту дату (ограничение: одна смена в день)."""
        for s in self.collect_employee_shifts(username):
            if s.date == date_str:
                return True
        return False

    def format_my_shifts(self, username: str | None) -> str:
        """Форматирование «Мои смены»."""
        shifts = self.collect_employee_shifts(username)
        if not shifts:
            return "Ваши смены:\n\nНет записанных смен."

        lines = ["Ваши смены:\n"]
        for s in shifts:
            lines.append(f"{s.date} | {s.salon} | {s.time}")
        lines.append(f"\nВсего: {len(shifts)} смен")
        return "\n".join(lines)

    def collect_all_shifts(self) -> dict[str, dict[str, dict[str, int]]]:
        """
        Read schedule block and aggregate shifts by date and salon.
        Returns: date_str -> salon_display -> { time_slot -> count }
        """
        schedule_map = self.scanner.schedule_map
        if not schedule_map:
            return {}

        col_start, col_end = _parse_schedule_col_range()
        col_start_idx = column_letter_to_index(col_start)
        _, users_start, users_end = get_users_range()
        end_row = min(users_end, users_start + SCHEDULE_DATA_ROWS - 1)
        range_str = f"{col_start}{users_start}:{col_end}{end_row}"

        try:
            rows = self.sheets.read_range(range_str)
        except Exception as e:
            logger.exception("Failed to read schedule block: %s", e)
            return {}

        # Build column index -> (date_str, salon_display) for schedule_map columns
        col_to_date_salon: dict[int, tuple[str, str]] = {}
        for date_str, salons in schedule_map.items():
            for salon_display, col_letter in salons.items():
                abs_idx = column_letter_to_index(col_letter)
                rel_idx = abs_idx - col_start_idx
                if 0 <= rel_idx:
                    col_to_date_salon[rel_idx] = (date_str, salon_display)

        result: dict[str, dict[str, dict[str, int]]] = {}

        for row_data in rows:
            for rel_idx, (date_str, salon_display) in col_to_date_salon.items():
                val = (
                    (row_data[rel_idx] if rel_idx < len(row_data) else "")
                    .strip()
                )
                if not val:
                    continue
                if date_str not in result:
                    result[date_str] = {}
                if salon_display not in result[date_str]:
                    result[date_str][salon_display] = {}
                result[date_str][salon_display][val] = (
                    result[date_str][salon_display].get(val, 0) + 1
                )

        return result

    def format_all_shifts(self) -> list[str]:
        """
        Format all shifts as ASCII tables in code blocks.
        Returns list of message chunks, each under TELEGRAM_MAX_MESSAGE_LENGTH.
        """
        data = self.collect_all_shifts()
        if not data:
            return ["📊 Нет данных о сменах. Запустите /scan_table."]

        COL_WIDTH = 10
        SALONS_PER_TABLE = 3

        def short_name(display: str) -> str:
            """Sokho from '🏢 Sokho' or Barbie from '💄 Barbie'."""
            parts = display.split(maxsplit=1)
            return parts[1] if len(parts) > 1 else display

        def build_table(date_str: str, chunk: list[str]) -> str:
            columns = [
                [f"{t}: {c}" for t, c in sorted(data[date_str][s].items())]
                for s in chunk
            ]
            max_rows = max(len(c) for c in columns)
            header = " | ".join(short_name(s).ljust(COL_WIDTH) for s in chunk)
            sep = "-" * COL_WIDTH + ("+" + "-" * COL_WIDTH) * (len(chunk) - 1)
            table_lines = [header, sep]
            for r in range(max_rows):
                row = " | ".join(
                    (col[r] if r < len(col) else "").ljust(COL_WIDTH)
                    for col in columns
                )
                table_lines.append(row)
            return "```\n" + "\n".join(table_lines) + "\n```"

        chunks: list[str] = []
        current = "Смены по датам"

        for date_str in sorted(data.keys(), key=_date_sort_key):
            salons = list(data[date_str].keys())
            salon_chunks = [
                salons[i : i + SALONS_PER_TABLE]
                for i in range(0, len(salons), SALONS_PER_TABLE)
            ]
            for i, sc in enumerate(salon_chunks):
                date_header = f"\n\n{date_str}\n" if i == 0 else "\n"
                block = date_header + build_table(date_str, sc)
                if len(current) + len(block) > TELEGRAM_MAX_MESSAGE_LENGTH:
                    chunks.append(current)
                    # Always include date in continuation for context
                    current = "Смены (продолжение)\n\n" + date_str + "\n" + build_table(date_str, sc)
                else:
                    current += block

        if current:
            chunks.append(current)
        return chunks
