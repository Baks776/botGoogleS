"""Configuration loader."""
import os
import re
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
# Один или несколько ID через запятую: 7549413362 или 7549413362,123456789
_admin_ids_str = os.getenv("ADMIN_IDS", "").strip() or os.getenv("ADMIN_ID", "").strip()
ADMIN_IDS: tuple[int, ...] = tuple(
    int(x.strip()) for x in _admin_ids_str.split(",") if x.strip().isdigit()
)

GOOGLE_CREDENTIALS_PATH = BASE_DIR / os.getenv("GOOGLE_SHEETS_CREDENTIALS_FILE", "credentials.json")
SPREADSHEET_ID = os.getenv("SPREADSHEET_ID", "")
WORKSHEET_NAME = os.getenv("WORKSHEET_NAME", "").strip()
WORKSHEET_GID = os.getenv("WORKSHEET_GID", "").strip()

# Table structure
NAME_COLUMN = os.getenv("NAME_COLUMN", "C")
NO_SHIFTS_COLUMN = os.getenv("NO_SHIFTS_COLUMN", "K")
# Колонки для статистики смен
MONTH_SHIFTS_COLUMN = os.getenv("MONTH_SHIFTS_COLUMN", "AA")
WEEK_SHIFTS_COLUMN = os.getenv("WEEK_SHIFTS_COLUMN", "AB")
# Итоговый %; если < порога — штраф -2 в K не ставится
PERCENT_TOTAL_COLUMN = os.getenv("PERCENT_TOTAL_COLUMN", "Y")
NO_SHIFTS_MIN_PERCENT_Y = float(os.getenv("NO_SHIFTS_MIN_PERCENT_Y", "36"))
PHONE_COLUMN = os.getenv("PHONE_COLUMN", "D")

# Диапазон с юзернеймами (колонка E, строки 16-200). Переопределяется через /update_users
USERS_RANGE_DEFAULT = os.getenv("USERS_RANGE", "E13:E200")
USERS_RANGE_FILE = BASE_DIR / "users_range.txt"


def _parse_users_range(r: str) -> tuple[str, int, int] | None:
    """Parse 'E13:E200' -> (column, start_row, end_row). Returns None if invalid."""
    m = re.match(r"^([A-Za-z]+)(\d+):([A-Za-z]*)(\d+)$", r.strip())
    if not m:
        return None
    col1, r1, col2, r2 = m.groups()
    col = (col2 or col1).upper()
    try:
        start, end = int(r1), int(r2)
        if start > 0 and end >= start:
            return (col, start, end)
    except ValueError:
        pass
    return None


def get_users_range() -> tuple[str, int, int]:
    """Return (column, start_row, end_row) for usernames. Reads file first, then env/default."""
    if USERS_RANGE_FILE.exists():
        try:
            raw = USERS_RANGE_FILE.read_text(encoding="utf-8").strip()
            if raw:
                parsed = _parse_users_range(raw)
                if parsed:
                    return parsed
        except OSError:
            pass
    parsed = _parse_users_range(USERS_RANGE_DEFAULT)
    return parsed or ("E", 16, 200)


def set_users_range(range_str: str) -> bool:
    """Save users range (e.g. E13:E200). Returns True if valid and saved."""
    parsed = _parse_users_range(range_str)
    if not parsed:
        return False
    try:
        USERS_RANGE_FILE.write_text(range_str.strip(), encoding="utf-8")
        return True
    except OSError:
        return False


HEADERS_RANGE = os.getenv("HEADERS_RANGE", "CV1:FM5")
# Rows to scan for shifts (employee schedule block)
SCHEDULE_DATA_ROWS = int(os.getenv("SCHEDULE_DATA_ROWS", "200"))
TIME_SLOTS_STR = os.getenv("TIME_SLOTS", "13-22,22-7,21-7,18-7,13-7,13-21,23-11")
TIME_SLOTS = [s.strip() for s in TIME_SLOTS_STR.split(",") if s.strip()]

# Заливка ячеек смен (RGB 0–1 для Google Sheets API)
_PURPLE = (1.0, 0.0, 1.0)      # #ff00ff: 13-22, 11-22, 11-23
_GREEN = (0.0, 1.0, 0.0)       # #00ff00: 13-7
_LIGHT_BLUE = (163/255, 198/255, 244/255)  # #a3c6f4: 22-7, 22-11, 21-7, 18-7

SHIFT_CELL_BACKGROUND: dict[str, tuple[float, float, float]] = {
    "13-22": _PURPLE,
    "11-22": _PURPLE,
    "11-23": _PURPLE,
    "22-7": _LIGHT_BLUE,
    "22-11": _LIGHT_BLUE,
    "21-7": _LIGHT_BLUE,
    "18-7": _LIGHT_BLUE,
    "23-11": _LIGHT_BLUE,
    "13-7": _GREEN,
}


def get_shift_cell_background_rgb(time_slot: str) -> tuple[float, float, float] | None:
    """Цвет заливки ячейки для слота или None, если без заливки."""
    return SHIFT_CELL_BACKGROUND.get(time_slot.strip())

# Salon display names (без смайликов) + варианты для поиска в заголовках
SALON_ALIASES = {
    "sokho": ("", "Сохо", "сохо"),
    "lub": ("", "Луб", "луб", "лубянка"),
    "barbie": ("", "Барби", "барби"),
    "imp": ("", "Имп", "имп", "империум"),
    "neboskvod": ("", "Небосвод", "небосвод", "небо"),
}

# Сохо / Барби / Имп: 13-22, 13-7 всегда; 22-7 только пн, вт, ср, вс; чт, пт, сб — 22-11 (не 22-7).
# Луб: свои слоты.
# Небосвод: 21-7 всегда; чт, пт, сб — дополнительно 18-7.
_WEEKDAY_NIGHT_22_7 = (0, 1, 2, 6)  # пн, вт, ср, вс
_WEEKDAY_NIGHT_22_11 = (3, 4, 5)  # чт, пт, сб
_WEEKDAY_NEBOSKVOD_18_7 = (3, 4, 5)  # чт, пт, сб

SALON_SLOTS: dict[str, dict] = {
    "sokho": {"mode": "triple_night"},
    "barbie": {"mode": "triple_night"},
    "imp": {"mode": "triple_night"},
    "lub": {
        "slots": ["11-23", "23-11", "13-7"],
    },
    "neboskvod": {"mode": "neboskvod"},
}

# Запись смен только в пт и сб; в эти дни доступны даты на ближайшую неделю
BOOKING_WEEKDAYS = (4, 5)  # Fri=4, Sat=5
BOOKING_RESTRICTION_FILE = BASE_DIR / "booking_restriction.txt"  # "1" = вкл, "0" = выкл


def is_booking_restriction_enabled() -> bool:
    """Ограничение «только пт/сб» включено? По умолчанию да."""
    if BOOKING_RESTRICTION_FILE.exists():
        try:
            val = BOOKING_RESTRICTION_FILE.read_text(encoding="utf-8").strip()
            return val != "0"
        except OSError:
            pass
    return True


def set_booking_restriction(enabled: bool) -> None:
    """Включить или выключить ограничение записи по дням."""
    BOOKING_RESTRICTION_FILE.write_text("1" if enabled else "0", encoding="utf-8")


def is_booking_allowed() -> bool:
    """Запись разрешена: если ограничение выкл — всегда да; если вкл — только пт и сб."""
    if not is_booking_restriction_enabled():
        return True
    from datetime import datetime
    return datetime.now().weekday() in BOOKING_WEEKDAYS


def is_booking_weekday_date(date_str: str) -> bool:
    """
    Check that `date_str` (DD.MM) is a booking day (Fri/Sat).

    The sheet dates have no year; we assume current year.
    """
    from datetime import datetime

    try:
        parts = (date_str or "").split(".")
        if len(parts) != 2:
            return False
        day, month = int(parts[0]), int(parts[1])
        year = datetime.now().year
        return datetime(year, month, day).weekday() in BOOKING_WEEKDAYS
    except (ValueError, IndexError):
        return False


def filter_dates_upcoming_week(all_dates: list[str]) -> list[str]:
    """Оставить только даты на ближайшие 7 дней (включая сегодня)."""
    from datetime import datetime, timedelta
    today = datetime.now().date()
    end = today + timedelta(days=7)
    result = []
    for d_str in all_dates:
        try:
            parts = d_str.split(".")
            if len(parts) != 2:
                continue
            day, month = int(parts[0]), int(parts[1])
            year = datetime.now().year
            dt = datetime(year, month, day).date()
            if today <= dt < end:
                result.append(d_str)
        except (ValueError, IndexError):
            continue
    return sorted(result, key=lambda x: (_date_sort_key_for_filter(x)))


def _date_sort_key_for_filter(d: str) -> tuple[int, int]:
    parts = d.split(".")
    if len(parts) != 2:
        return (0, 0)
    try:
        return (int(parts[1]), int(parts[0]))  # month, day
    except ValueError:
        return (0, 0)


def _short_from_display(display: str) -> str:
    """'Сохо' or ' Сохо' -> 'сохо'."""
    s = display.strip().split()[-1] if display.strip() else display
    return (s or display).lower()


def _salon_key_from_display(display: str) -> str | None:
    """Map salon display to config key (sokho, lub, barbie, imp)."""
    short = _short_from_display(display)
    for key, alias in SALON_ALIASES.items():
        if alias[1].lower() == short or key == short:
            return key
    return None


def _weekday_for_date_str(date_str: str) -> int | None:
    from datetime import datetime

    try:
        parts = date_str.split(".")
        if len(parts) != 2:
            return None
        d, m = int(parts[0]), int(parts[1])
        y = datetime.now().year
        return datetime(y, m, d).weekday()
    except (ValueError, IndexError):
        return None


def get_slots_for_salon_date(salon_display: str, date_str: str) -> list[str]:
    """
    Слоты по салону и дате.
    Сохо/Барби/Имп: 13-22, 13-7; ночной слот — 22-7 (пн,вт,ср,вс) или 22-11 (чт,пт,сб).
    Луб: 11-23, 23-11, 13-7.
    Небосвод: 21-7; чт–сб дополнительно 18-7.
    """
    key = _salon_key_from_display(salon_display)
    if not key or key not in SALON_SLOTS:
        return TIME_SLOTS or ["13-22", "22-7", "13-7", "13-21", "23-11"]

    cfg = SALON_SLOTS[key]
    if cfg.get("mode") == "triple_night":
        result = ["13-22", "13-7"]
        wd = _weekday_for_date_str(date_str)
        if wd is None:
            return result
        if wd in _WEEKDAY_NIGHT_22_7:
            result.insert(1, "22-7")
        elif wd in _WEEKDAY_NIGHT_22_11:
            result.insert(1, "22-11")
        return result

    if cfg.get("mode") == "neboskvod":
        result = ["21-7"]
        wd = _weekday_for_date_str(date_str)
        if wd is not None and wd in _WEEKDAY_NEBOSKVOD_18_7:
            result.insert(0, "18-7")
        return result

    return list(cfg.get("slots", []))
