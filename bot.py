import os
import sqlite3
import logging
from datetime import datetime, timedelta
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    CallbackQueryHandler, ConversationHandler, filters, ContextTypes
)

logging.basicConfig(level=logging.WARNING)
logger = logging.getLogger(__name__)

# ─── КОНФИГ ───────────────────────────────────────────────────────────────────
TOKEN = os.environ.get("BOT_TOKEN", "YOUR_BOT_TOKEN")
ALLOWED_CHAT_ID = int(os.environ.get("ALLOWED_CHAT_ID", "0"))  # ID вашей группы

# Кассы
KASSAS = ["Kaspi Trust", "Kaspi Halyk", "Halyk Bank", "Binex", "Наличные"]

# Категории расходов
CATEGORIES = ["Такси клиенту", "Такси ВКО", "Такси Астана", "Офисные расходы", "Прочее"]

# ─── СОСТОЯНИЯ ДИАЛОГА ────────────────────────────────────────────────────────
(
    ASK_TYPE,          # тип: доход или расход
    ASK_INCOME_FROM,   # от кого: ЮЛ или ФЛ
    ASK_AMOUNT,        # сумма
    ASK_CATEGORY,      # категория расхода
    ASK_DESCRIPTION,   # описание
    ASK_KASSA,         # касса (только для расходов)
) = range(6)


# ─── БАЗА ДАННЫХ ──────────────────────────────────────────────────────────────
def init_db():
    conn = sqlite3.connect("finance.db")
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER,
            user_name TEXT,
            type TEXT,          -- 'income' или 'expense'
            source TEXT,        -- 'ЮЛ', 'ФЛ' (для дохода) или название кассы (для расхода)
            amount REAL,
            description TEXT,
            created_at TEXT
        )
    """)
    conn.commit()
    conn.close()


def save_transaction(chat_id, user_name, t_type, source, amount, description):
    conn = sqlite3.connect("finance.db")
    c = conn.cursor()
    c.execute("""
        INSERT INTO transactions (chat_id, user_name, type, source, amount, description, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (chat_id, user_name, t_type, source, amount, description,
          datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    conn.commit()
    conn.close()


def get_transactions(chat_id, days=7):
    conn = sqlite3.connect("finance.db")
    c = conn.cursor()
    since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d 00:00:00")
    c.execute("""
        SELECT type, source, amount, description, created_at, user_name
        FROM transactions
        WHERE chat_id = ? AND created_at >= ?
        ORDER BY created_at ASC
    """, (chat_id, since))
    rows = c.fetchall()
    conn.close()
    return rows


def get_last_transactions(chat_id, limit=5):
    conn = sqlite3.connect("finance.db")
    c = conn.cursor()
    c.execute("""
        SELECT id, type, source, amount, description, created_at, user_name
        FROM transactions
        WHERE chat_id = ?
        ORDER BY created_at DESC
        LIMIT ?
    """, (chat_id, limit))
    rows = c.fetchall()
    conn.close()
    return rows


def delete_transaction(t_id):
    conn = sqlite3.connect("finance.db")
    c = conn.cursor()
    c.execute("DELETE FROM transactions WHERE id = ?", (t_id,))
    conn.commit()
    conn.close()


# ─── ПРОВЕРКА ДОСТУПА ─────────────────────────────────────────────────────────
def check_access(update: Update) -> bool:
    chat_id = update.effective_chat.id
    if ALLOWED_CHAT_ID != 0 and chat_id != ALLOWED_CHAT_ID:
        return False
    return True


# ─── ФОРМАТИРОВАНИЕ СУММЫ ─────────────────────────────────────────────────────
def fmt(amount):
    return f"{amount:,.0f} ₸".replace(",", " ")


# ─── ГЕНЕРАЦИЯ ОТЧЁТА ─────────────────────────────────────────────────────────
def build_report(chat_id, days=7, label="неделю"):
    rows = get_transactions(chat_id, days)

    income_ul = []
    income_fl = []
    expenses = {}  # kassa -> list

    for t_type, source, amount, desc, created_at, user_name in rows:
        date_str = created_at[5:10]  # MM-DD
        if t_type == "income":
            entry = f"  • {desc} — {fmt(amount)} ({date_str})"
            if source == "ЮЛ":
                income_ul.append(entry)
            else:
                income_fl.append(entry)
        else:
            if source not in expenses:
                expenses[source] = []
            expenses[source].append(f"  • {desc} — {fmt(amount)} ({date_str})")

    total_ul = sum(r[2] for r in rows if r[0] == "income" and r[1] == "ЮЛ")
    total_fl = sum(r[2] for r in rows if r[0] == "income" and r[1] == "ФЛ")
    total_income = total_ul + total_fl
    total_expense = sum(r[2] for r in rows if r[0] == "expense")
    balance = total_income - total_expense

    lines = []
    lines.append(f"📊 *Отчёт за {label}*")
    lines.append(f"_{datetime.now().strftime('%d.%m.%Y')}_")
    lines.append("")

    # ПОСТУПЛЕНИЯ
    lines.append("💰 *ПОСТУПЛЕНИЯ*")
    if income_ul:
        lines.append("▫️ От юр. лиц:")
        lines.extend(income_ul)
        lines.append(f"  Итого ЮЛ: *{fmt(total_ul)}*")
    else:
        lines.append("▫️ От юр. лиц: —")

    lines.append("")
    if income_fl:
        lines.append("▫️ Продажи физ. лицам:")
        lines.extend(income_fl)
        lines.append(f"  Итого ФЛ: *{fmt(total_fl)}*")
    else:
        lines.append("▫️ Продажи физ. лицам: —")

    lines.append("")
    lines.append(f"💵 *ИТОГО ПОСТУПЛЕНИЙ: {fmt(total_income)}*")
    lines.append("━━━━━━━━━━━━━━━━━━")

    # РАСХОДЫ
    lines.append("")
    lines.append("💸 *РАСХОДЫ*")
    if expenses:
        for kassa, items in expenses.items():
            kassa_total = sum(
                r[2] for r in rows if r[0] == "expense" and r[1] == kassa
            )
            lines.append(f"▫️ {kassa}:")
            lines.extend(items)
            lines.append(f"  Итого: *{fmt(kassa_total)}*")
            lines.append("")
    else:
        lines.append("Расходов нет")

    lines.append(f"💸 *ИТОГО РАСХОДОВ: {fmt(total_expense)}*")
    lines.append("━━━━━━━━━━━━━━━━━━")

    # БАЛАНС
    bal_icon = "✅" if balance >= 0 else "🔴"
    lines.append(f"{bal_icon} *БАЛАНС: {fmt(balance)}*")

    return "\n".join(lines)


# ─── КОМАНДЫ ──────────────────────────────────────────────────────────────────
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not check_access(update):
        return
    text = (
        "👋 *Финансовый бот*\n\n"
        "Команды:\n"
        "➕ /add — добавить запись\n"
        "📊 /today — отчёт за сегодня\n"
        "📊 /week — отчёт за неделю\n"
        "📊 /month — отчёт за месяц\n"
        "🗑 /undo — удалить последнюю запись\n"
        "📋 /last — последние 5 записей\n"
        "❓ /help — помощь"
    )
    await update.message.reply_text(text, parse_mode="Markdown")


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not check_access(update):
        return
    text = (
        "📖 *Как пользоваться*\n\n"
        "1️⃣ Напиши /add\n"
        "2️⃣ Выбери тип: доход или расход\n"
        "3️⃣ Укажи сумму\n"
        "4️⃣ Напиши описание\n\n"
        "Для расхода дополнительно выбираешь кассу.\n\n"
        "📊 Отчёты: /today /week /month\n"
        "🗑 Отменить последнее: /undo"
    )
    await update.message.reply_text(text, parse_mode="Markdown")


async def report_today(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not check_access(update):
        return
    text = build_report(update.effective_chat.id, days=1, label="сегодня")
    await update.message.reply_text(text, parse_mode="Markdown")


async def report_week(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not check_access(update):
        return
    text = build_report(update.effective_chat.id, days=7, label="неделю")
    await update.message.reply_text(text, parse_mode="Markdown")


async def report_month(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not check_access(update):
        return
    text = build_report(update.effective_chat.id, days=30, label="месяц")
    await update.message.reply_text(text, parse_mode="Markdown")


async def last_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not check_access(update):
        return
    rows = get_last_transactions(update.effective_chat.id, 5)
    if not rows:
        await update.message.reply_text("Записей пока нет.")
        return
    lines = ["📋 *Последние записи:*\n"]
    for t_id, t_type, source, amount, desc, created_at, user_name in rows:
        icon = "💰" if t_type == "income" else "💸"
        date_str = created_at[5:10]
        lines.append(f"{icon} {desc} | {fmt(amount)} | {source} | {date_str} ({user_name})")
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


async def undo_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not check_access(update):
        return
    rows = get_last_transactions(update.effective_chat.id, 1)
    if not rows:
        await update.message.reply_text("Нечего удалять.")
        return
    t_id, t_type, source, amount, desc, created_at, user_name = rows[0]
    icon = "💰" if t_type == "income" else "💸"
    keyboard = [[
        InlineKeyboardButton("✅ Да, удалить", callback_data=f"del_{t_id}"),
        InlineKeyboardButton("❌ Отмена", callback_data="del_cancel"),
    ]]
    text = f"Удалить запись?\n{icon} {desc} — {fmt(amount)} ({source})"
    await update.message.reply_text(
        text,
        reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def undo_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if query.data.startswith("del_") and query.data != "del_cancel":
        t_id = int(query.data.split("_")[1])
        delete_transaction(t_id)
        await query.edit_message_text("🗑 Запись удалена.")
    else:
        await query.edit_message_text("Отменено.")


# ─── ДИАЛОГ ДОБАВЛЕНИЯ ЗАПИСИ ─────────────────────────────────────────────────
async def add_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not check_access(update):
        return ConversationHandler.END
    keyboard = [[
        InlineKeyboardButton("💰 Поступление", callback_data="type_income"),
        InlineKeyboardButton("💸 Расход", callback_data="type_expense"),
    ]]
    await update.message.reply_text(
        "Что добавляем?",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )
    return ASK_TYPE


async def ask_type(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    t_type = query.data.split("_")[1]
    context.user_data["type"] = t_type

    if t_type == "income":
        keyboard = [[
            InlineKeyboardButton("🏢 Юр. лицо", callback_data="from_ЮЛ"),
            InlineKeyboardButton("👤 Физ. лицо", callback_data="from_ФЛ"),
        ]]
        await query.edit_message_text("От кого поступление?", reply_markup=InlineKeyboardMarkup(keyboard))
        return ASK_INCOME_FROM
    else:
        await query.edit_message_text("Введи сумму расхода (только цифры):")
        return ASK_AMOUNT


async def ask_income_from(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    source = query.data.split("_")[1]
    context.user_data["source"] = source
    await query.edit_message_text("Введи сумму (только цифры):")
    return ASK_AMOUNT


async def ask_amount(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.replace(" ", "").replace(",", ".").replace("₸", "")
    try:
        amount = float(text)
        if amount <= 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("❌ Введи корректную сумму (например: 15000):")
        return ASK_AMOUNT

    context.user_data["amount"] = amount

    if context.user_data["type"] == "expense":
        buttons = [[InlineKeyboardButton(cat, callback_data=f"cat_{cat}")] for cat in CATEGORIES]
        await update.message.reply_text(
            "Категория расхода:",
            reply_markup=InlineKeyboardMarkup(buttons)
        )
        return ASK_CATEGORY
    else:
        await update.message.reply_text("Описание (от кого / за что):")
        return ASK_DESCRIPTION


async def ask_category(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    category = query.data.replace("cat_", "")
    context.user_data["category"] = category
    await query.edit_message_text(f"Категория: *{category}*\n\nКомментарий (необязательно, или напиши «-»):", parse_mode="Markdown")
    return ASK_DESCRIPTION


async def ask_description(update: Update, context: ContextTypes.DEFAULT_TYPE):
    raw = update.message.text.strip()
    category = context.user_data.get("category", "")

    if context.user_data["type"] == "expense":
        # Объединяем категорию + комментарий
        if raw == "-" or raw == "":
            context.user_data["description"] = category
        else:
            context.user_data["description"] = f"{category} — {raw}"
        buttons = [[InlineKeyboardButton(k, callback_data=f"kassa_{k}")] for k in KASSAS]
        await update.message.reply_text(
            "Из какой кассы?",
            reply_markup=InlineKeyboardMarkup(buttons)
        )
        return ASK_KASSA
    else:
        context.user_data["description"] = raw
        _save_and_confirm(update, context)
        return ConversationHandler.END


async def ask_kassa(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    kassa = query.data.replace("kassa_", "")
    context.user_data["source"] = kassa
    _save_and_confirm_callback(query, context)
    return ConversationHandler.END


def _save_and_confirm(update, context):
    d = context.user_data
    save_transaction(
        chat_id=update.effective_chat.id,
        user_name=update.effective_user.first_name,
        t_type=d["type"],
        source=d["source"],
        amount=d["amount"],
        description=d["description"],
    )
    icon = "💰" if d["type"] == "income" else "💸"
    import asyncio
    asyncio.create_task(
        update.message.reply_text(
            f"{icon} Записано!\n*{d['description']}* — {fmt(d['amount'])} [{d['source']}]",
            parse_mode="Markdown"
        )
    )


def _save_and_confirm_callback(query, context):
    d = context.user_data
    chat_id = query.message.chat_id
    save_transaction(
        chat_id=chat_id,
        user_name=query.from_user.first_name,
        t_type=d["type"],
        source=d["source"],
        amount=d["amount"],
        description=d["description"],
    )
    icon = "💰" if d["type"] == "income" else "💸"
    import asyncio
    asyncio.create_task(
        query.edit_message_text(
            f"{icon} Записано!\n*{d['description']}* — {fmt(d['amount'])} [{d['source']}]",
            parse_mode="Markdown"
        )
    )


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Отменено.")
    return ConversationHandler.END


# ─── MAIN ─────────────────────────────────────────────────────────────────────
def main():
    init_db()
    app = Application.builder().token(TOKEN).build()

    # Диалог добавления
    conv = ConversationHandler(
        entry_points=[CommandHandler("add", add_start)],
        states={
            ASK_TYPE:        [CallbackQueryHandler(ask_type, pattern="^type_")],
            ASK_INCOME_FROM: [CallbackQueryHandler(ask_income_from, pattern="^from_")],
            ASK_AMOUNT:      [MessageHandler(filters.TEXT & ~filters.COMMAND, ask_amount)],
            ASK_CATEGORY:    [CallbackQueryHandler(ask_category, pattern="^cat_")],
            ASK_DESCRIPTION: [MessageHandler(filters.TEXT & ~filters.COMMAND, ask_description)],
            ASK_KASSA:       [CallbackQueryHandler(ask_kassa, pattern="^kassa_")],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
    )

    app.add_handler(conv)
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("today", report_today))
    app.add_handler(CommandHandler("week", report_week))
    app.add_handler(CommandHandler("month", report_month))
    app.add_handler(CommandHandler("last", last_cmd))
    app.add_handler(CommandHandler("undo", undo_cmd))
    app.add_handler(CallbackQueryHandler(undo_callback, pattern="^del_"))

    print("🤖 Бот запущен...")
    app.run_polling()


if __name__ == "__main__":
    main()
