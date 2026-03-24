"""No-shifts checker - weekly penalty for employees with <2 shifts in Sokho/Barbie."""
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from gspread.utils import ValueRenderOption

from config import (
    NO_SHIFTS_COLUMN,
    MONTH_SHIFTS_COLUMN,
    WEEK_SHIFTS_COLUMN,
    NO_SHIFTS_MIN_PERCENT_Y,
    PERCENT_TOTAL_COLUMN,
    get_users_range,
)
from services.sheets import SheetsService, column_letter_to_index
from services.scanner import TableScanner

logger = logging.getLogger(__name__)

# Salons to count: Сохо (Sokho) and Барби (Barbie)
SOKHO_BARBIE_KEYWORDS = ("sokho", "сохо", "barbie", "барби")

# Right edge of schedule block (same as read_row in sheets)
SCHEDULE_MAX_COL = "FM"
STATE_FILE = Path(__file__).resolve().parent.parent / "monthly_shift_state.json"


def _is_sokho_or_barbie(salon_display: str) -> bool:
    """Check if salon is Sokho or Barbie."""
    if not salon_display:
        return False
    lower = salon_display.lower()
    return any(kw in lower for kw in SOKHO_BARBIE_KEYWORDS)


def _get_current_week_dates() -> list[str]:
    """
    Return DD.MM date strings for Mon–Sun текущей недели (пн–вс).

    Пример: понедельник 23.03.26 → 23.03 … 29.03
    """
    msk = timezone(timedelta(hours=3))
    today = datetime.now(msk).date()
    monday = today - timedelta(days=today.weekday())
    return [(monday + timedelta(days=i)).strftime("%d.%m") for i in range(7)]


def _pad_row(row: list, width: int) -> list[str]:
    """Приводит ячейки к строкам (числа из API после формул — float/int)."""
    out: list[str] = []
    for c in row:
        if c is None:
            out.append("")
        elif isinstance(c, (int, float)):
            out.append(str(c))
        else:
            out.append(str(c).strip())
    while len(out) < width:
        out.append("")
    return out[:width]


def _parse_percent_y(raw: Any) -> float | None:
    """
    Процент из колонки Y: число, «44,5», «36%».
    Для текста формулы (=36+СУММ(...)) число из строки не берём — только если API вернул число.
    """
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    s = str(raw).strip()
    if not s:
        return None
    # Если пришла строка формулы — не вытаскивать «36» из =36+СУММ(...)
    if s.startswith("="):
        return None
    s = s.replace("%", "").replace(" ", "").replace(",", ".")
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def _count_sokho_barbie_in_row(
    row_values: list[str],
    date_strings: list[str],
    schedule_map: dict[str, dict[str, str]],
) -> int:
    count = 0
    for date_str in date_strings:
        for salon_display, col_letter in schedule_map.get(date_str, {}).items():
            if not _is_sokho_or_barbie(salon_display):
                continue
            col_idx = column_letter_to_index(col_letter)
            val = (row_values[col_idx] if col_idx < len(row_values) else "").strip()
            if val:
                count += 1
    return count


def _count_all_shifts_in_row(
    row_values: list[str],
    date_strings: list[str],
    schedule_map: dict[str, dict[str, str]],
) -> int:
    """Count all booked shifts across all salons for given dates."""
    count = 0
    for date_str in date_strings:
        for _, col_letter in schedule_map.get(date_str, {}).items():
            col_idx = column_letter_to_index(col_letter)
            val = (row_values[col_idx] if col_idx < len(row_values) else "").strip()
            if val:
                count += 1
    return count


def _parse_int(raw: Any, default: int = 0) -> int:
    if raw is None:
        return default
    if isinstance(raw, (int, float)):
        return int(raw)
    s = str(raw).strip()
    if not s:
        return default
    m = re.search(r"-?\d+", s)
    return int(m.group(0)) if m else default


def _current_month_key() -> str:
    msk = timezone(timedelta(hours=3))
    now = datetime.now(msk)
    return f"{now.year:04d}-{now.month:02d}"


def _current_week_key() -> str:
    msk = timezone(timedelta(hours=3))
    today = datetime.now(msk).date()
    monday = today - timedelta(days=today.weekday())
    return monday.isoformat()


def _get_current_month_dates(schedule_map: dict[str, dict[str, str]]) -> list[str]:
    """
    Return DD.MM dates from schedule_map that belong to the current month (MSK).
    If the month isn't fully present in table, counts only available dates.
    """
    msk = timezone(timedelta(hours=3))
    current_month = datetime.now(msk).month
    result: list[str] = []
    for d in schedule_map.keys():
        parts = d.split(".")
        if len(parts) != 2:
            continue
        try:
            month = int(parts[1])
        except ValueError:
            continue
        if month == current_month:
            result.append(d)
    return result


class NoShiftsChecker:
    """Checks employees for <2 shifts in Sokho/Barbie per week and sets -2 in column K."""

    def __init__(self, sheets: SheetsService, scanner: TableScanner) -> None:
        self.sheets = sheets
        self.scanner = scanner

    def get_all_employee_rows(self) -> list[int]:
        """Return 1-based row numbers for rows with non-empty username in users range."""
        rows: list[int] = []
        try:
            col, start_row, end_row = get_users_range()
            max_rows = end_row - start_row + 1
            values = self.sheets.read_column(col, start_row, end_row=end_row, max_rows=max_rows)
            for i, cell in enumerate(values):
                if cell and str(cell).strip():
                    rows.append(start_row + i)
        except Exception as e:
            logger.exception("get_all_employee_rows failed: %s", e)
        return rows

    def _load_state(self) -> dict[str, str]:
        if not STATE_FILE.exists():
            return {}
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_state(self, data: dict[str, str]) -> None:
        try:
            STATE_FILE.write_text(
                json.dumps(data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as e:
            logger.warning("Failed to save state file: %s", e)

    def run_month_reset_if_needed(self) -> tuple[int, bool]:
        """
        Reset AA counters on the 1st day of month (MSK), once per month.
        Returns (rows_updated, was_reset).
        """
        msk = timezone(timedelta(hours=3))
        today = datetime.now(msk).date()
        month_key = f"{today.year:04d}-{today.month:02d}"
        state = self._load_state()
        if today.day != 1 or state.get("last_reset_month") == month_key:
            return (0, False)

        rows = self.get_all_employee_rows()
        if not rows:
            state["last_reset_month"] = month_key
            state["accum_month"] = month_key
            state["last_applied_week"] = ""
            self._save_state(state)
            return (0, True)

        updates = [
            {"range": f"{MONTH_SHIFTS_COLUMN}{r}", "values": [["0"]]}
            for r in rows
        ]
        self.sheets.batch_update_cells(updates, raw=False)

        state["last_reset_month"] = month_key
        state["accum_month"] = month_key
        state["last_applied_week"] = ""
        self._save_state(state)
        logger.info("Monthly AA reset done: month=%s rows=%d", month_key, len(rows))
        return (len(rows), True)

    def run_weekly_check(self) -> tuple[int, int]:
        """
        Run weekly no-shifts check.
        1 read (блок A:FM) + 1 batch_update (ячейки K/AA/AB у строк сотрудников).

        Строки без username в F не трогаем.
        У сотрудника с ≥2 смен в Сохо/Барби — K очищается.
        Штраф -2 если смен в Сохо/Барби < 2 (0 или 1) и в столбце Y итоговый % ≥ NO_SHIFTS_MIN_PERCENT_Y (36);
        если % в Y < 36 — K оставляем пустым (без -2).

        Returns (rows_checked, penalties_applied).
        """
        if not self.scanner.scan():
            logger.warning("No-shifts check: scan failed, using cached map")

        week_dates = _get_current_week_dates()
        month_dates = _get_current_month_dates(self.scanner.schedule_map)
        month_key = _current_month_key()
        week_key = _current_week_key()
        state = self._load_state()
        is_same_week_rerun = (
            state.get("accum_month") == month_key
            and state.get("last_applied_week") == week_key
        )
        employee_rows = self.get_all_employee_rows()
        if not employee_rows:
            return 0, 0

        _, start_row, _ = get_users_range()
        max_row = max(employee_rows)
        employee_set = set(employee_rows)
        schedule_map = self.scanner.schedule_map

        width = column_letter_to_index(SCHEDULE_MAX_COL) + 1
        y_idx = column_letter_to_index(PERCENT_TOTAL_COLUMN)

        range_a1 = f"A{start_row}:{SCHEDULE_MAX_COL}{max_row}"
        try:
            # UNFORMATTED: для Y с формулой приходит вычисленное число, а не "=36+СУММ(...)"
            matrix = (
                self.sheets.read_range(
                    range_a1,
                    value_render_option=ValueRenderOption.unformatted,
                    pad_values=True,
                )
                or []
            )
        except Exception as e:
            logger.exception("Failed to read block %s: %s", range_a1, e)
            raise

        n_rows_expected = max_row - start_row + 1
        while len(matrix) < n_rows_expected:
            matrix.append([])

        batch_data: list[dict] = []
        penalties = 0

        for i in range(n_rows_expected):
            row_1based = start_row + i
            if row_1based not in employee_set:
                continue

            row_raw = matrix[i] if i < len(matrix) else []
            # Y до pad: float из формулы приходит из API как число
            y_raw = row_raw[y_idx] if y_idx < len(row_raw) else None
            y_pct = _parse_percent_y(y_raw)
            row_data = _pad_row(row_raw, width)
            count = _count_sokho_barbie_in_row(row_data, week_dates, schedule_map)
            week_total = _count_all_shifts_in_row(row_data, week_dates, schedule_map)
            month_from_table = _count_all_shifts_in_row(row_data, month_dates, schedule_map)

            cell_range = f"{NO_SHIFTS_COLUMN}{row_1based}"
            week_cell = f"{WEEK_SHIFTS_COLUMN}{row_1based}"
            month_cell = f"{MONTH_SHIFTS_COLUMN}{row_1based}"

            # Всегда обновляем счетчики недели/месяца
            batch_data.append({"range": week_cell, "values": [[str(week_total)]]})
            aa_idx = column_letter_to_index(MONTH_SHIFTS_COLUMN)
            current_aa = _parse_int(row_raw[aa_idx] if aa_idx < len(row_raw) else 0, default=0)
            if is_same_week_rerun:
                # Не удваиваем месяц, если это повторный запуск той же недели
                month_total = max(current_aa, month_from_table)
            else:
                if state.get("accum_month") == month_key:
                    month_total = max(current_aa + week_total, month_from_table)
                else:
                    # Новый месяц (или нет state): стартуем заново
                    month_total = max(week_total, month_from_table)
            batch_data.append({"range": month_cell, "values": [[str(month_total)]]})

            if count >= 2:
                # смен достаточно — очищаем K (убрать старый -2)
                batch_data.append({"range": cell_range, "values": [[""]]})
            elif week_total == 0:
                # вообще нет смен на неделе — K оставляем пустым (не ставим -2)
                batch_data.append({"range": cell_range, "values": [[""]]})
            elif y_pct is not None and y_pct < NO_SHIFTS_MIN_PERCENT_Y:
                # итоговый % в Y < 36 — штраф -2 не ставим, K пустым
                batch_data.append({"range": cell_range, "values": [[""]]})
            else:
                # меньше 2 смен в Сохо/Барби, но есть другие смены; Y >= 36
                batch_data.append({"range": cell_range, "values": [["-2"]]})
                penalties += 1

        if batch_data:
            self.sheets.batch_update_cells(batch_data, raw=False)
            state["accum_month"] = month_key
            state["last_applied_week"] = week_key
            self._save_state(state)

        logger.info(
            "No-shifts check: week %s, month_dates %d, employees %d, penalties %d, updates %d (1 read + 1 batch write)",
            week_dates,
            len(month_dates),
            len(employee_rows),
            penalties,
            len(batch_data),
        )

        return len(employee_rows), penalties
