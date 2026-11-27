"""Main bot handlers - start, booking flow, my shifts, admin."""
import logging
from telegram import Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from config import (
    ADMIN_IDS,
    NAME_COLUMN,
    PHONE_COLUMN,
    get_slots_for_salon_date,
    get_users_range,
    set_users_range,
    is_booking_allowed,
    is_booking_restriction_enabled,
    set_booking_restriction,
    filter_dates_upcoming_week,
)
from handlers.keyboards import (
    main_menu_keyboard,
    admin_menu_keyboard,
    cancel_keyboard,
    back_keyboard,
    dates_keyboard,
    salons_keyboard,
    times_keyboard,
)
from services.state import BotState, StateStore
from services.sheets import SheetsService
from services.scanner import TableScanner
from services.user_manager import UserManager
from services.shift_writer import ShiftWriter
from services.report import ReportGenerator
from services.no_shifts_checker import NoShiftsChecker

logger = logging.getLogger(__name__)

# Shared services (injected at startup)
_sheets: SheetsService | None = None
_scanner: TableScanner | None = None
_user_manager: UserManager | None = None
_shift_writer: ShiftWriter | None = None
_report_gen: ReportGenerator | None = None
_state_store: StateStore | None = None
_no_shifts_checker: NoShiftsChecker | None = None


def init_services(
    sheets: SheetsService,
    scanner: TableScanner,
    user_manager: UserManager,
    shift_writer: ShiftWriter,
    report_gen: ReportGenerator,
    state_store: StateStore,
    no_shifts_checker: NoShiftsChecker | None = None,
) -> None:
    """Inject services for handlers."""
    global _sheets, _scanner, _user_manager, _shift_writer, _report_gen, _state_store, _no_shifts_checker
    _sheets = sheets
    _scanner = scanner
    _user_manager = user_manager
    _shift_writer = shift_writer
    _report_gen = report_gen
    _state_store = state_store
    _no_shifts_checker = no_shifts_checker


def _username(update: Update) -> str:
    u = update.effective_user
    if u and u.username:
        return "@" + u.username
    return ""


def _is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


def _get_booking_dates() -> list[str]:
    """Даты для записи: при включённом ограничении — ближайшая неделя, иначе — все."""
    all_dates = _scanner.available_dates
    if is_booking_restriction_enabled():
        return filter_dates_upcoming_week(all_dates)
    return all_dates


# --- Messages ---

NOT_IN_TABLE = (
    "вы не являетесь пользователем\n\n"
)

MAIN_MENU_TEXT = "Меню. Выберите действие:"

HELP_TEXT = (
    "*Справка*\n\n"
    "• *Записать смену* — выбрать дату, салон и время (доступно только в пятницу и субботу).\n"
    "• *Мои смены* — просмотр ваших записанных смен.\n\n"
    "При вопросах обращайтесь к администратору."
)

BOOKING_DISABLED = (
    "Запись смен доступна только в пятницу и субботу.\n"
    "В эти дни можно записаться на ближайшую неделю."
)

ADMIN_PANEL_TEXT = "Админ-панель. Выберите действие:"


async def _safe_edit_message_text(query, text: str, **kwargs) -> None:
    """edit_message_text, игнорируя 'Message is not modified'."""
    try:
        await query.edit_message_text(text, **kwargs)
    except BadRequest as e:
        if "Message is not modified" not in str(e):
            raise


# --- Handlers ---


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /start - identify user, show menu or error."""
    user_id = update.effective_user.id if update.effective_user else 0
    username = _username(update)

    row = _user_manager.find_employee_row(username)
    if row is None:
        await update.message.reply_text(
            NOT_IN_TABLE.format(username=username or "(no username)"),
        )
        return

    state = _state_store.get(user_id, username)
    state.row = row
    state.reset_booking()

    await update.message.reply_text(
        MAIN_MENU_TEXT,
        reply_markup=main_menu_keyboard(is_admin=_is_admin(user_id)),
    )


async def cmd_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Админ-панель — меню со всеми админ-командами."""
    user_id = update.effective_user.id if update.effective_user else 0
    if not _is_admin(user_id):
        await update.message.reply_text("Доступ запрещён.")
        return

    await update.message.reply_text(
        ADMIN_PANEL_TEXT,
        reply_markup=admin_menu_keyboard(),
    )


async def cmd_booking_restriction(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Admin: вкл/выкл ограничение «запись только в пт и сб». Использование: /booking_restriction on|off"""
    user_id = update.effective_user.id if update.effective_user else 0
    if not _is_admin(user_id):
        await update.message.reply_text("Доступ запрещён.")
        return

    args = (context.args or []) if context.args else []
    if not args:
        status = "включено" if is_booking_restriction_enabled() else "выключено"
        await update.message.reply_text(
            f"Ограничение записи (только пт и сб): {status}.\n\n"
            "Использование: /booking_restriction on | /booking_restriction off"
        )
        return

    arg = args[0].lower()
    if arg in ("on", "вкл", "1", "да"):
        set_booking_restriction(True)
        await update.message.reply_text("Ограничение включено. Запись смен только в пятницу и субботу.")
    elif arg in ("off", "выкл", "0", "нет"):
        set_booking_restriction(False)
        await update.message.reply_text("Ограничение выключено. Запись смен доступна в любой день.")
    else:
        await update.message.reply_text(
            "Использование: /booking_restriction on | /booking_restriction off"
        )


async def cmd_update_users(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Admin: запрос диапазона ячеек с пользователями."""
    user_id = update.effective_user.id if update.effective_user else 0
    if not _is_admin(user_id):
        await update.message.reply_text("Доступ запрещён.")
        return

    context.user_data["awaiting_users_range"] = True
    await update.message.reply_text(
        "Введите диапазон ячеек со всеми пользователями.\n"
        "Образец сообщения: A1:A10"
    )


async def handle_admin_text_reply(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Обработка ответов админа: диапазон юзеров или добавление юзера."""
    user_id = update.effective_user.id if update.effective_user else 0
    if not _is_admin(user_id):
        return

    if context.user_data.pop("awaiting_users_range", False):
        text = (update.message.text or "").strip().rstrip("\\")
        if set_users_range(text):
            await update.message.reply_text("Готово")
        else:
            await update.message.reply_text("Неверный формат. Введите диапазон, например: E16:E200")
        return

    if context.user_data.pop("awaiting_add_user", False):
        text = (update.message.text or "").strip()
        parts = text.split(maxsplit=2)
        if len(parts) < 2:
            await update.message.reply_text("Неверный формат. Введите: @username Имя [Телефон]")
            return
        username = parts[0] if parts[0].startswith("@") else "@" + parts[0]
        name = parts[1]
        phone = parts[2] if len(parts) > 2 else ""

        if _user_manager.find_employee_row(username):
            await update.message.reply_text(f"Пользователь {username} уже в таблице.")
            return
        try:
            emp_col, start_row, end_row = get_users_range()
            next_row = _sheets.find_next_empty_row(
                emp_col, start_row, max_checks=end_row - start_row + 1
            )
            _sheets.write_row_cells(next_row, {
                emp_col: username,
                NAME_COLUMN: name,
                PHONE_COLUMN: phone,
            })
            await update.message.reply_text(f"Добавлен {username} в строку {next_row}.")
        except Exception as e:
            logger.exception("add_user failed: %s", e)
            await update.message.reply_text("Ошибка при добавлении.")
        return


async def cmd_add_user(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Admin: добавить пользователя. Использование: /add_user @username Имя [Телефон]"""
    user_id = update.effective_user.id if update.effective_user else 0
    if not _is_admin(user_id):
        await update.message.reply_text("Доступ запрещён.")
        return

    args = (context.args or []) if context.args else []
    if len(args) < 2:
        await update.message.reply_text(
            "Использование: /add_user @username Имя [Телефон]\n"
            "Пример: /add_user @valera_real Валера +79991234567"
        )
        return

    username = args[0] if args[0].startswith("@") else "@" + args[0]
    name = args[1]
    phone = args[2] if len(args) > 2 else ""

    if _user_manager.find_employee_row(username):
        await update.message.reply_text(f"Пользователь {username} уже в таблице.")
        return

    try:
        emp_col, start_row, end_row = get_users_range()
        next_row = _sheets.find_next_empty_row(
            emp_col, start_row, max_checks=end_row - start_row + 1
        )
        _sheets.write_row_cells(next_row, {
            emp_col: username,
            NAME_COLUMN: name,
            PHONE_COLUMN: phone,
        })
        await update.message.reply_text(f"Добавлен {username} в строку {next_row}.")
    except Exception as e:
        logger.exception("add_user failed: %s", e)
        await update.message.reply_text("Ошибка при добавлении.")


async def cmd_all_shifts(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Admin: сводка по сменам."""
    user_id = update.effective_user.id if update.effective_user else 0
    if not _is_admin(user_id):
        await update.message.reply_text("Доступ запрещён.")
        return

    msg = await update.message.reply_text("Собираю данные...")
    try:
        if not _scanner.schedule_map:
            _scanner.scan()
        chunks = _report_gen.format_all_shifts()
        await msg.edit_text(chunks[0])
        for chunk in chunks[1:]:
            await update.message.reply_text(chunk)
    except Exception as e:
        logger.exception("all_shifts failed: %s", e)
        await msg.edit_text(f"Ошибка: {e}")


async def cmd_check_no_shifts(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Admin: ручной запуск проверки «нет смен»."""
    user_id = update.effective_user.id if update.effective_user else 0
    if not _is_admin(user_id):
        await update.message.reply_text("Доступ запрещён.")
        return

    if not _no_shifts_checker:
        await update.message.reply_text("Проверка недоступна.")
        return

    try:
        await update.message.reply_text("Запуск проверки «нет смен»...")
        checked, penalties = _no_shifts_checker.run_weekly_check()
        await update.message.reply_text(
            f"Проверка завершена.\n\n"
            f"Проверено сотрудников: {checked}\n"
            f"Выставлено -2 в колонку K: {penalties} чел."
        )
    except Exception as e:
        logger.exception("check_no_shifts failed: %s", e)
        await update.message.reply_text(f"Ошибка: {e}")


async def cmd_scan_table(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Admin: пересканировать таблицу."""
    user_id = update.effective_user.id if update.effective_user else 0
    if not _is_admin(user_id):
        await update.message.reply_text("Доступ запрещён.")
        return

    ok = _scanner.scan()
    if not ok:
        await update.message.reply_text("Ошибка сканирования. Проверьте логи.")
        return

    stats = _scanner.get_statistics()
    dates_str = ", ".join(_scanner.available_dates)
    await update.message.reply_text(
        f"Таблица отсканирована.\n\n"
        f"Даты: {stats['dates']}\n"
        f"Салоны: {stats['salons']}\n\n"
        f"Даты: {dates_str}"
    )


async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle all inline button callbacks."""
    query = update.callback_query
    await query.answer()

    user_id = update.effective_user.id if update.effective_user else 0
    username = _username(update)
    data = query.data or ""

    state = _state_store.get(user_id, username)

    # Check if user in table (for booking-related actions; skip for help and admin)
    if data not in ("help",) and not data.startswith("admin") and state.row is None:
        row = _user_manager.find_employee_row(username)
        if row is None:
            await query.edit_message_text(
                NOT_IN_TABLE.format(username=username or "(no username)"),
            )
            return
        state.row = row

    # Admin panel
    if data == "admin":
        await _handle_admin_panel(query)
        return
    if data.startswith("admin:"):
        await _handle_admin_action(query, data, context)
        return

    # Route by data
    if data == "book":
        await _handle_book_start(query)
    elif data == "my_shifts":
        await _handle_my_shifts(query)
    elif data == "help":
        await query.edit_message_text(HELP_TEXT, parse_mode="Markdown")
        await query.edit_message_reply_markup(main_menu_keyboard(is_admin=_is_admin(query.from_user.id if query else 0)))
    elif data == "cancel":
        await _handle_cancel(query)
    elif data == "back":
        await _handle_back(query)
    elif data.startswith("date:"):
        await _handle_date_select(query, data[5:])
    elif data.startswith("salon:"):
        await _handle_salon_select(query, data[6:])
    elif data.startswith("time:"):
        await _handle_time_select(query, data[5:])
    else:
        await query.edit_message_text(MAIN_MENU_TEXT, reply_markup=main_menu_keyboard(is_admin=_is_admin(query.from_user.id if query else 0)))


async def _handle_admin_panel(query) -> None:
    """Показать админ-панель."""
    if not _is_admin(query.from_user.id):
        await query.edit_message_text("Доступ запрещён.")
        return
    await _safe_edit_message_text(
        query,
        ADMIN_PANEL_TEXT,
        reply_markup=admin_menu_keyboard(),
    )


async def _handle_admin_action(query, data: str, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Обработка действий админ-панели."""
    if not _is_admin(query.from_user.id):
        await query.edit_message_text("Доступ запрещён.")
        return

    action = data[6:]  # "admin:scan" -> "scan"
    admin_kb = lambda: admin_menu_keyboard()

    if action == "back":
        # Возврат: если админ в таблице — в главное меню, иначе закрыть админку
        row = _user_manager.find_employee_row(_username_from_query(query))
        if row is not None:
            state = _state_store.get(query.from_user.id, _username_from_query(query))
            state.row = row
            await _safe_edit_message_text(
                query, MAIN_MENU_TEXT, reply_markup=main_menu_keyboard(is_admin=True)
            )
        else:
            await _safe_edit_message_text(
                query, "Админ-панель закрыта. /admin — открыть снова."
            )
        return

    if action == "scan":
        ok = _scanner.scan()
        if not ok:
            await query.edit_message_text("Ошибка сканирования. Проверьте логи.", reply_markup=admin_kb())
            return
        stats = _scanner.get_statistics()
        dates_str = ", ".join(_scanner.available_dates)
        await query.edit_message_text(
            f"Таблица отсканирована.\n\nДаты: {stats['dates']}\nСалоны: {stats['salons']}\n\nДаты: {dates_str}",
            reply_markup=admin_kb(),
        )
        return

    if action == "all_shifts":
        await query.edit_message_text("Собираю данные...", reply_markup=admin_kb())
        try:
            if not _scanner.schedule_map:
                _scanner.scan()
            chunks = _report_gen.format_all_shifts()
            await query.edit_message_text(chunks[0], reply_markup=admin_kb())
            for chunk in chunks[1:]:
                await query.message.reply_text(chunk)
        except Exception as e:
            logger.exception("all_shifts failed: %s", e)
            await query.edit_message_text(f"Ошибка: {e}", reply_markup=admin_kb())
        return

    if action == "update_users":
        context.user_data["awaiting_users_range"] = True
        await query.edit_message_text(
            "Введите диапазон ячеек со всеми пользователями.\nОбразец: E16:E200\n\nОтправьте сообщение в чат.",
            reply_markup=admin_kb(),
        )
        return

    if action == "restriction":
        set_booking_restriction(not is_booking_restriction_enabled())
        status = "включено" if is_booking_restriction_enabled() else "выключено"
        await query.edit_message_text(
            f"Ограничение записи: {status}.",
            reply_markup=admin_menu_keyboard(),
        )
        return

    if action == "no_shifts":
        if not _no_shifts_checker:
            await query.edit_message_text("Проверка недоступна.", reply_markup=admin_kb())
            return
        try:
            await query.edit_message_text("Запуск проверки...", reply_markup=admin_kb())
            checked, penalties = _no_shifts_checker.run_weekly_check()
            await query.edit_message_text(
                f"Проверка завершена.\nПроверено: {checked}\nВыставлено -2: {penalties} чел.",
                reply_markup=admin_kb(),
            )
        except Exception as e:
            logger.exception("check_no_shifts failed: %s", e)
            await query.edit_message_text(f"Ошибка: {e}", reply_markup=admin_kb())
        return

    if action == "add_user":
        context.user_data["awaiting_add_user"] = True
        await query.edit_message_text(
            "Введите данные в формате:\n@username Имя [Телефон]\n\nПример: @valera_real Валера +79991234567",
            reply_markup=admin_kb(),
        )
        return

    await _safe_edit_message_text(query, ADMIN_PANEL_TEXT, reply_markup=admin_kb())


async def _handle_my_shifts(query) -> None:
    """Show user's shifts."""
    username = _username_from_query(query)
    text = _report_gen.format_my_shifts(username)
    await query.edit_message_text(text, reply_markup=main_menu_keyboard(is_admin=_is_admin(query.from_user.id if query else 0)))


async def _handle_book_start(query) -> None:
    """Показать выбор даты. Запись только в пт и сб."""
    state = _state_store.get(query.from_user.id, _username_from_query(query))

    if not is_booking_allowed():
        await query.edit_message_text(
            BOOKING_DISABLED,
            reply_markup=main_menu_keyboard(is_admin=_is_admin(query.from_user.id if query else 0)),
        )
        return

    state.to_date_select()
    dates = _get_booking_dates()

    if not dates:
        await query.edit_message_text(
            "Нет доступных дат на ближайшую неделю. Обратитесь к администратору.",
            reply_markup=main_menu_keyboard(is_admin=_is_admin(query.from_user.id if query else 0)),
        )
        state.reset_booking()
        return

    await query.edit_message_text(
        "Выберите дату:",
        reply_markup=dates_keyboard(dates),
    )


def _username_from_query(query) -> str:
    u = query.from_user
    return ("@" + u.username) if u and u.username else ""


async def _handle_cancel(query) -> None:
    """Cancel and return to main menu."""
    state = _state_store.get(query.from_user.id, _username_from_query(query))
    state.reset_booking()
    await query.edit_message_text(MAIN_MENU_TEXT, reply_markup=main_menu_keyboard(is_admin=_is_admin(query.from_user.id if query else 0)))


async def _handle_back(query) -> None:
    """Go back one step."""
    state = _state_store.get(query.from_user.id, _username_from_query(query))

    if state.state == BotState.SALON_SELECT:
        state.to_date_select()
        dates = _get_booking_dates()
        await query.edit_message_text(
            "Выберите дату:",
            reply_markup=dates_keyboard(dates),
        )
    elif state.state == BotState.TIME_SELECT:
        state.to_salon_select(state.selected_date or "")
        salons = _scanner.get_salons_for_date(state.selected_date or "")
        await query.edit_message_text(
            "Выберите салон:",
            reply_markup=salons_keyboard(salons),
        )
    else:
        await query.edit_message_text(MAIN_MENU_TEXT, reply_markup=main_menu_keyboard(is_admin=_is_admin(query.from_user.id if query else 0)))
        state.reset_booking()


async def _handle_date_select(query, date_str: str) -> None:
    """Пользователь выбрал дату — показать салоны."""
    state = _state_store.get(query.from_user.id, _username_from_query(query))
    username = _username_from_query(query)

    if _report_gen.employee_has_shift_on_date(username, date_str):
        await query.edit_message_text(
            "На эту дату у вас уже записана смена. Можно только одна смена в день. Выберите другую дату.",
            reply_markup=dates_keyboard(_get_booking_dates()),
        )
        return
    state.to_salon_select(date_str)

    salons = _scanner.get_salons_for_date(date_str)
    if not salons:
        await query.edit_message_text(
            "Нет салонов на эту дату. Выберите другую дату.",
            reply_markup=dates_keyboard(_get_booking_dates()),
        )
        return

    await query.edit_message_text(
        "Выберите салон:",
        reply_markup=salons_keyboard(salons),
    )


async def _handle_salon_select(query, salon_idx_str: str) -> None:
    """User selected salon -> check occupancy, show times or occupied message."""
    state = _state_store.get(query.from_user.id, _username_from_query(query))
    if not state.selected_date or state.row is None:
        await query.edit_message_text(MAIN_MENU_TEXT, reply_markup=main_menu_keyboard(is_admin=_is_admin(query.from_user.id if query else 0)))
        return

    salons = _scanner.get_salons_for_date(state.selected_date)
    try:
        idx = int(salon_idx_str)
        salon_display = salons[idx] if 0 <= idx < len(salons) else None
    except (ValueError, IndexError):
        salon_display = None

    if not salon_display:
        await query.edit_message_text(
            "Неверный салон. Попробуйте снова.",
            reply_markup=salons_keyboard(salons),
        )
        return

    username = _username_from_query(query)
    if _report_gen.employee_has_shift_on_date(username, state.selected_date):
        await query.edit_message_text(
            "На эту дату у вас уже записана смена. Можно только одна смена в день. Выберите другую дату.",
            reply_markup=dates_keyboard(_get_booking_dates()),
        )
        state.to_date_select()
        return

    addr = _shift_writer.get_cell_address(state.selected_date, salon_display, state.row)
    if not addr:
        await query.edit_message_text(
            "Дата/салон не найдены. Админ: выполните /scan_table",
            reply_markup=main_menu_keyboard(is_admin=_is_admin(query.from_user.id if query else 0)),
        )
        state.reset_booking()
        return

    occupied, current_val = _shift_writer.check_occupancy(addr)
    if occupied:
        await query.edit_message_text(
            f"Уже записано: {current_val}\n\nВыберите другую дату или салон.",
            reply_markup=dates_keyboard(_get_booking_dates()),
        )
        state.to_date_select()
        return

    state.to_time_select(salon_display)
    await query.edit_message_text(
        "Выберите время смены:",
        reply_markup=times_keyboard(salon_display, state.selected_date),
    )


async def _handle_time_select(query, time_slot: str) -> None:
    """User selected time -> write to sheet, show success."""
    state = _state_store.get(query.from_user.id, _username_from_query(query))
    if not state.selected_date or not state.selected_salon or state.row is None:
        await query.edit_message_text(MAIN_MENU_TEXT, reply_markup=main_menu_keyboard(is_admin=_is_admin(query.from_user.id if query else 0)))
        return

    slots = get_slots_for_salon_date(state.selected_salon, state.selected_date)
    if time_slot not in slots:
        await query.edit_message_text(
            "Неверное время. Выберите снова:",
            reply_markup=times_keyboard(state.selected_salon, state.selected_date),
        )
        return

    success, result = _shift_writer.write_shift(
        state.selected_date,
        state.selected_salon,
        state.row,
        time_slot,
    )

    if success:
        await query.edit_message_text(
            f"Смена записана.\n\n"
            f"Дата: {state.selected_date}\n"
            f"Салон: {state.selected_salon}\n"
            f"Время: {time_slot}",
            reply_markup=main_menu_keyboard(is_admin=_is_admin(query.from_user.id if query else 0)),
        )
    else:
        await query.edit_message_text(
            f"{result}\n\nПопробуйте снова или обратитесь к администратору.",
            reply_markup=main_menu_keyboard(is_admin=_is_admin(query.from_user.id if query else 0)),
        )

    state.reset_booking()
