"""Inline keyboards for bot."""
from datetime import datetime
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from config import TIME_SLOTS, get_slots_for_salon_date, is_booking_restriction_enabled

WEEKDAYS = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")


def _day_name(date_str: str) -> str:
    """Get weekday for DD.MM (uses current year)."""
    try:
        parts = date_str.split(".")
        if len(parts) != 2:
            return ""
        d, m = int(parts[0]), int(parts[1])
        y = datetime.now().year
        dt = datetime(y, m, d)
        return WEEKDAYS[dt.weekday()]
    except (ValueError, IndexError):
        return ""


def main_menu_keyboard(is_admin: bool = False) -> InlineKeyboardMarkup:
    """Главное меню. is_admin — показать кнопку админ-панели."""
    rows = [
        [InlineKeyboardButton("Записать смену", callback_data="book")],
        [InlineKeyboardButton("Мои смены", callback_data="my_shifts")],
        [InlineKeyboardButton("Справка", callback_data="help")],
    ]
    if is_admin:
        rows.append([InlineKeyboardButton("Админ-панель", callback_data="admin")])
    return InlineKeyboardMarkup(rows)


def admin_menu_keyboard() -> InlineKeyboardMarkup:
    """Меню админ-панели."""
    restriction_label = "Ограничение пт/сб: вкл" if is_booking_restriction_enabled() else "Ограничение пт/сб: выкл"
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("Сканировать таблицу", callback_data="admin:scan")],
        [InlineKeyboardButton("Все смены", callback_data="admin:all_shifts")],
        [InlineKeyboardButton("Диапазон юзеров", callback_data="admin:update_users")],
        [InlineKeyboardButton(restriction_label, callback_data="admin:restriction")],
        [InlineKeyboardButton("Проверка «нет смен»", callback_data="admin:no_shifts")],
        [InlineKeyboardButton("Добавить юзера", callback_data="admin:add_user")],
        [InlineKeyboardButton("Назад", callback_data="admin:back")],
    ])


def cancel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("Отмена", callback_data="cancel")],
    ])


def back_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("Назад", callback_data="back")],
    ])


def dates_keyboard(dates: list[str]) -> InlineKeyboardMarkup:
    """Выбор даты: DD.MM (день недели)."""
    rows = []
    for d in dates:
        label = _day_name(d)
        btn_text = f"{d}" + (f" ({label})" if label else "")
        rows.append([InlineKeyboardButton(btn_text, callback_data=f"date:{d}")])
    rows.append([InlineKeyboardButton("Отмена", callback_data="cancel")])
    return InlineKeyboardMarkup(rows)


def salons_keyboard(salons: list[str]) -> InlineKeyboardMarkup:
    """Выбор салона."""
    rows = [[InlineKeyboardButton(s, callback_data=f"salon:{i}")] for i, s in enumerate(salons)]
    rows.append([InlineKeyboardButton("Назад", callback_data="back")])
    return InlineKeyboardMarkup(rows)


def times_keyboard(salon_display: str | None = None, date_str: str | None = None) -> InlineKeyboardMarkup:
    """Выбор времени смены."""
    if salon_display and date_str:
        slots = get_slots_for_salon_date(salon_display, date_str)
    else:
        slots = TIME_SLOTS or ["13-22", "22-7", "13-7", "13-21", "23-11"]
    rows = [[InlineKeyboardButton(t, callback_data=f"time:{t}")] for t in slots]
    rows.append([InlineKeyboardButton("Назад", callback_data="back")])
    return InlineKeyboardMarkup(rows)
