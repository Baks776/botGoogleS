"""Salon Scheduler Bot - main entry point."""
import datetime
import logging
import sys

from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, filters, ContextTypes

from config import TELEGRAM_BOT_TOKEN
from services.sheets import SheetsService
from services.scanner import TableScanner
from services.user_manager import UserManager
from services.shift_writer import ShiftWriter
from services.report import ReportGenerator
from services.state import StateStore
from services.no_shifts_checker import NoShiftsChecker
from handlers.bot_handlers import (
    init_services,
    cmd_start,
    cmd_admin,
    cmd_scan_table,
    cmd_all_shifts,
    cmd_add_user,
    cmd_update_users,
    cmd_booking_restriction,
    cmd_check_no_shifts,
    callback_handler,
    handle_admin_text_reply,
)

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
    stream=sys.stdout,
)
logger = logging.getLogger(__name__)


def main() -> None:
    if not TELEGRAM_BOT_TOKEN:
        logger.error("TELEGRAM_BOT_TOKEN is not set")
        sys.exit(1)

    # Initialize services
    sheets = SheetsService()
    if not sheets.connect():
        logger.error("Failed to connect to Google Sheets")
        sys.exit(1)

    scanner = TableScanner(sheets)
    if not scanner.scan():
        logger.error("Failed to scan table structure")
        sys.exit(1)

    user_manager = UserManager(sheets)
    shift_writer = ShiftWriter(sheets, scanner)
    report_gen = ReportGenerator(sheets, scanner, user_manager)
    state_store = StateStore()
    no_shifts_checker = NoShiftsChecker(sheets, scanner)

    init_services(sheets, scanner, user_manager, shift_writer, report_gen, state_store, no_shifts_checker)

    stats = scanner.get_statistics()
    logger.info("Bot started. Dates found: %d, Salon-columns: %d", stats["dates"], stats["salons"])

    # Build application
    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()

    app.bot_data["no_shifts_checker"] = no_shifts_checker

    async def notify_admin(ctx: ContextTypes.DEFAULT_TYPE) -> None:
        from config import ADMIN_IDS
        for admin_id in ADMIN_IDS:
            try:
                await ctx.bot.send_message(
                    admin_id,
                    f"Бот запущен. Дат: {stats['dates']}, салонов: {stats['salons']}.",
                )
            except Exception as e:
                logger.warning("Could not notify admin %s: %s", admin_id, e)

    async def weekly_no_shifts_check(ctx: ContextTypes.DEFAULT_TYPE) -> None:
        """Run every Monday 12:00 MSK: -2 in column K for employees with <2 shifts in Sokho/Barbie."""
        checker = ctx.application.bot_data.get("no_shifts_checker")
        if not checker:
            logger.error("NoShiftsChecker not found in bot_data")
            return
        try:
            from config import ADMIN_IDS
            checked, penalties = checker.run_weekly_check()
            logger.info("Weekly no-shifts check: %d rows checked, %d penalties (-2) applied", checked, penalties)
            if ADMIN_IDS and penalties:
                for admin_id in ADMIN_IDS:
                    try:
                        await ctx.bot.send_message(
                            admin_id,
                            f"Нет смен: проверено {checked} сотрудников, выставлено -2: {penalties} чел.",
                        )
                    except Exception as e:
                        logger.warning("Could not notify admin %s: %s", admin_id, e)
        except Exception as e:
            logger.exception("Weekly no-shifts check failed: %s", e)

    async def monthly_aa_reset_check(ctx: ContextTypes.DEFAULT_TYPE) -> None:
        """Run daily, reset AA counters on the 1st day of month."""
        checker = ctx.application.bot_data.get("no_shifts_checker")
        if not checker:
            return
        try:
            rows, was_reset = checker.run_month_reset_if_needed()
            if was_reset:
                logger.info("Monthly AA reset: rows updated=%d", rows)
        except Exception as e:
            logger.exception("Monthly AA reset failed: %s", e)

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("scan_table", cmd_scan_table))
    app.add_handler(CommandHandler("all_shifts", cmd_all_shifts))
    app.add_handler(CommandHandler("add_user", cmd_add_user))
    app.add_handler(CommandHandler("update_users", cmd_update_users))
    app.add_handler(CommandHandler("booking_restriction", cmd_booking_restriction))
    app.add_handler(CommandHandler("admin", cmd_admin))
    app.add_handler(CommandHandler("check_no_shifts", cmd_check_no_shifts))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_admin_text_reply))
    app.add_handler(CallbackQueryHandler(callback_handler))

    try:
        job_queue = app.job_queue
        if job_queue:
            job_queue.run_once(notify_admin, when=2)
            # Понедельник 12:00 МСК: проверка "нет смен" → -2 в колонку K
            msk = datetime.timezone(datetime.timedelta(hours=3))
            monday_12_msk = datetime.time(hour=12, minute=0, tzinfo=msk)
            job_queue.run_daily(
                weekly_no_shifts_check,
                time=monday_12_msk,
                days=(0,),  # python-telegram-bot: 0 = Monday
            )
            # Ежедневная проверка: 1-го числа месяца сбрасываем AA в 0
            reset_time = datetime.time(hour=0, minute=5, tzinfo=msk)
            job_queue.run_daily(
                monthly_aa_reset_check,
                time=reset_time,
                days=(0, 1, 2, 3, 4, 5, 6),
            )
    except (AttributeError, TypeError):
        pass  # JobQueue not installed: pip install "python-telegram-bot[job-queue]"

    # Run
    logger.info("Bot is running...")
    app.run_polling(allowed_updates=["message", "callback_query"])


if __name__ == "__main__":
    main()
