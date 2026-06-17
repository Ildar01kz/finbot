import os
import sqlite3
import json
import logging
from datetime import datetime, timedelta
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, filters, ContextTypes

logging.basicConfig(level=logging.WARNING)

TOKEN = os.environ.get("BOT_TOKEN", "YOUR_BOT_TOKEN")
ALLOWED_CHAT_ID = int(os.environ.get("ALLOWED_CHAT_ID", "0"))

KASSAS      = ["Kaspi Trust", "Kaspi Halyk", "Halyk Bank", "Binex", "Наличные"]
CATEGORIES  = ["Такси клиенту", "Такси ВКО", "Такси Астана", "Офисные расходы", "Прочее"]

# ── БД ────────────────────────────────────────────────────────────────────────
def init_db():
    conn = sqlite3.connect("finance.db")
    c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id INTEGER, user_name TEXT, type TEXT,
        source TEXT, amount REAL, description TEXT, created_at TEXT
    )""")
    # Хранение состояния диалога между сообщениями
    c.execute("""CREATE TABLE IF NOT EXISTS sessions (
        user_id INTEGER PRIMARY KEY,
        state TEXT,
        data TEXT
    )""")
    conn.commit(); conn.close()

def get_session(user_id):
    conn = sqlite3.connect("finance.db")
    c = conn.cursor()
    c.execute("SELECT state, data FROM sessions WHERE user_id=?", (user_id,))
    row = c.fetchone(); conn.close()
    if row:
        return row[0], json.loads(row[1])
    return None, {}

def set_session(user_id, state, data):
    conn = sqlite3.connect("finance.db")
    c = conn.cursor()
    c.execute("INSERT OR REPLACE INTO sessions (user_id, state, data) VALUES (?,?,?)",
              (user_id, state, json.dumps(data, ensure_ascii=False)))
    conn.commit(); conn.close()

def clear_session(user_id):
    conn = sqlite3.connect("finance.db")
    c = conn.cursor()
    c.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
    conn.commit(); conn.close()

def save_tx(chat_id, user_name, t_type, source, amount, description):
    conn = sqlite3.connect("finance.db")
    c = conn.cursor()
    c.execute("""INSERT INTO transactions
        (chat_id, user_name, type, source, amount, description, created_at)
        VALUES (?,?,?,?,?,?,?)""",
        (chat_id, user_name, t_type, source, amount, description,
         datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    conn.commit(); conn.close()

def get_txs(chat_id, days):
    conn = sqlite3.connect("finance.db")
    c = conn.cursor()
    since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d 00:00:00")
    c.execute("""SELECT type, source, amount, description, created_at, user_name
        FROM transactions WHERE chat_id=? AND created_at>=? ORDER BY created_at""",
        (chat_id, since))
    rows = c.fetchall(); conn.close(); return rows

def get_last(chat_id, limit=5):
    conn = sqlite3.connect("finance.db")
    c = conn.cursor()
    c.execute("""SELECT id, type, source, amount, description, created_at, user_name
        FROM transactions WHERE chat_id=? ORDER BY created_at DESC LIMIT ?""",
        (chat_id, limit))
    rows = c.fetchall(); conn.close(); return rows

def delete_tx(t_id):
    conn = sqlite3.connect("finance.db")
    c = conn.cursor()
    c.execute("DELETE FROM transactions WHERE id=?", (t_id,))
    conn.commit(); conn.close()

# ── УТИЛИТЫ ───────────────────────────────────────────────────────────────────
def fmt(amount):
    return f"{amount:,.0f} ₸".replace(",", " ")

def check_access(update):
    if ALLOWED_CHAT_ID != 0 and update.effective_chat.id != ALLOWED_CHAT_ID:
        return False
    return True

def kb(buttons):
    """Создать клавиатуру: buttons = [[(text, data), ...], ...]"""
    return InlineKeyboardMarkup([[InlineKeyboardButton(t, callback_data=d) for t,d in row] for row in buttons])

# ── ОТЧЁТ ─────────────────────────────────────────────────────────────────────
def build_report(chat_id, days, label):
    rows = get_txs(chat_id, days)
    inc_ul, inc_fl, exps = [], [], {}
    for t_type, source, amount, desc, created_at, user_name in rows:
        d = created_at[5:10]
        entry = f"  • {desc} — {fmt(amount)} ({d})"
        if t_type == "income":
            (inc_ul if source == "ЮЛ" else inc_fl).append(entry)
        else:
            exps.setdefault(source, []).append(entry)

    tot_ul  = sum(r[2] for r in rows if r[0]=="income" and r[1]=="ЮЛ")
    tot_fl  = sum(r[2] for r in rows if r[0]=="income" and r[1]=="ФЛ")
    tot_in  = tot_ul + tot_fl
    tot_exp = sum(r[2] for r in rows if r[0]=="expense")
    bal     = tot_in - tot_exp

    L = [f"📊 *Отчёт за {label}*", f"_{datetime.now().strftime('%d.%m.%Y')}_", ""]
    L.append("💰 *ПОСТУПЛЕНИЯ*")
    if inc_ul:
        L.append("▫️ От юр. лиц:"); L.extend(inc_ul); L.append(f"  Итого ЮЛ: *{fmt(tot_ul)}*")
    else:
        L.append("▫️ От юр. лиц: —")
    L.append("")
    if inc_fl:
        L.append("▫️ Продажи физ. лицам:"); L.extend(inc_fl); L.append(f"  Итого ФЛ: *{fmt(tot_fl)}*")
    else:
        L.append("▫️ Продажи физ. лицам: —")
    L += ["", f"💵 *ИТОГО ПОСТУПЛЕНИЙ: {fmt(tot_in)}*", "━━━━━━━━━━━━━━━━━━", "", "💸 *РАСХОДЫ*"]
    if exps:
        for kassa, items in exps.items():
            kt = sum(r[2] for r in rows if r[0]=="expense" and r[1]==kassa)
            L.append(f"▫️ {kassa}:"); L.extend(items); L.append(f"  Итого: *{fmt(kt)}*"); L.append("")
    else:
        L.append("Расходов нет")
    L.append(f"💸 *ИТОГО РАСХОДОВ: {fmt(tot_exp)}*")
    L.append("━━━━━━━━━━━━━━━━━━")
    L.append(f"{'✅' if bal>=0 else '🔴'} *БАЛАНС: {fmt(bal)}*")
    return "\n".join(L)

# ── КОМАНДЫ ───────────────────────────────────────────────────────────────────
async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not check_access(update): return
    await update.message.reply_text(
        "👋 *Финансовый бот*\n\n"
        "➕ /add — добавить запись\n"
        "📊 /today — отчёт за сегодня\n"
        "📊 /week — отчёт за неделю\n"
        "📊 /month — отчёт за месяц\n"
        "📋 /last — последние 5 записей\n"
        "🗑 /undo — удалить последнюю запись",
        parse_mode="Markdown")

async def cmd_today(update, ctx):
    if not check_access(update): return
    await update.message.reply_text(build_report(update.effective_chat.id, 1, "сегодня"), parse_mode="Markdown")

async def cmd_week(update, ctx):
    if not check_access(update): return
    await update.message.reply_text(build_report(update.effective_chat.id, 7, "неделю"), parse_mode="Markdown")

async def cmd_month(update, ctx):
    if not check_access(update): return
    await update.message.reply_text(build_report(update.effective_chat.id, 30, "месяц"), parse_mode="Markdown")

async def cmd_last(update, ctx):
    if not check_access(update): return
    rows = get_last(update.effective_chat.id)
    if not rows:
        await update.message.reply_text("Записей пока нет."); return
    lines = ["📋 *Последние записи:*\n"]
    for t_id, t_type, source, amount, desc, created_at, user_name in rows:
        icon = "💰" if t_type=="income" else "💸"
        lines.append(f"{icon} {desc} | {fmt(amount)} | {source} | {created_at[5:10]} ({user_name})")
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")

async def cmd_undo(update, ctx):
    if not check_access(update): return
    rows = get_last(update.effective_chat.id, 1)
    if not rows:
        await update.message.reply_text("Нечего удалять."); return
    t_id, t_type, source, amount, desc, *_ = rows[0]
    icon = "💰" if t_type=="income" else "💸"
    await update.message.reply_text(
        f"Удалить запись?\n{icon} {desc} — {fmt(amount)} ({source})",
        reply_markup=kb([[("✅ Да, удалить", f"del_{t_id}"), ("❌ Отмена", "del_cancel")]]))

# ── ДОБАВЛЕНИЕ ЗАПИСИ (состояние в БД) ────────────────────────────────────────
async def cmd_add(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not check_access(update): return
    user_id = update.effective_user.id
    clear_session(user_id)
    set_session(user_id, "ASK_TYPE", {"chat_id": update.effective_chat.id})
    await update.message.reply_text(
        "Что добавляем?",
        reply_markup=kb([[("💰 Поступление", "type_income"), ("💸 Расход", "type_expense")]]))

async def on_callback(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    user_id = update.effective_user.id
    state, sess = get_session(user_id)

    # Удаление записи
    if data.startswith("del_"):
        if data == "del_cancel":
            await query.edit_message_text("Отменено.")
        else:
            delete_tx(int(data.split("_")[1]))
            await query.edit_message_text("🗑 Запись удалена.")
        return

    # Выбор типа
    if data.startswith("type_") and state == "ASK_TYPE":
        t_type = data.split("_")[1]
        sess["type"] = t_type
        if t_type == "income":
            set_session(user_id, "ASK_FROM", sess)
            await query.edit_message_text("От кого поступление?",
                reply_markup=kb([[("🏢 Юр. лицо", "from_ЮЛ"), ("👤 Физ. лицо", "from_ФЛ")]]))
        else:
            set_session(user_id, "ASK_AMOUNT", sess)
            await query.edit_message_text("Введи сумму расхода (только цифры):")
        return

    # Выбор источника дохода
    if data.startswith("from_") and state == "ASK_FROM":
        sess["source"] = data.replace("from_", "")
        set_session(user_id, "ASK_AMOUNT", sess)
        await query.edit_message_text("Введи сумму (только цифры):")
        return

    # Выбор категории расхода
    if data.startswith("cat_") and state == "ASK_CATEGORY":
        sess["category"] = data.replace("cat_", "")
        set_session(user_id, "ASK_DESCRIPTION", sess)
        await query.edit_message_text(
            f"Категория: *{sess['category']}*\n\nКомментарий (или напиши «-» чтобы пропустить):",
            parse_mode="Markdown")
        return

    # Выбор кассы
    if data.startswith("kassa_") and state == "ASK_KASSA":
        sess["source"] = data.replace("kassa_", "")
        save_tx(sess["chat_id"], update.effective_user.first_name,
                sess["type"], sess["source"], sess["amount"], sess["description"])
        clear_session(user_id)
        await query.edit_message_text(
            f"💸 Записано!\n*{sess['description']}* — {fmt(sess['amount'])} [{sess['source']}]",
            parse_mode="Markdown")
        return

async def on_message(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not check_access(update): return
    user_id = update.effective_user.id
    state, sess = get_session(user_id)
    text = update.message.text.strip()

    if state == "ASK_AMOUNT":
        clean = text.replace(" ", "").replace(",", ".").replace("₸", "")
        try:
            amount = float(clean)
            if amount <= 0: raise ValueError
        except ValueError:
            await update.message.reply_text("❌ Введи корректную сумму (например: 15000):")
            return
        sess["amount"] = amount
        if sess.get("type") == "expense":
            set_session(user_id, "ASK_CATEGORY", sess)
            buttons = [[( cat, f"cat_{cat}")] for cat in CATEGORIES]
            await update.message.reply_text("Категория расхода:",
                reply_markup=kb(buttons))
        else:
            set_session(user_id, "ASK_DESCRIPTION", sess)
            await update.message.reply_text("Описание (от кого / за что):")
        return

    if state == "ASK_DESCRIPTION":
        category = sess.get("category", "")
        if sess.get("type") == "expense":
            sess["description"] = category if text == "-" else f"{category} — {text}"
            set_session(user_id, "ASK_KASSA", sess)
            buttons = [[(k, f"kassa_{k}")] for k in KASSAS]
            await update.message.reply_text("Из какой кассы?", reply_markup=kb(buttons))
        else:
            sess["description"] = text
            save_tx(sess["chat_id"], update.effective_user.first_name,
                    sess["type"], sess["source"], sess["amount"], sess["description"])
            clear_session(user_id)
            await update.message.reply_text(
                f"💰 Записано!\n*{sess['description']}* — {fmt(sess['amount'])} [{sess['source']}]",
                parse_mode="Markdown")
        return

# ── ЗАПУСК ────────────────────────────────────────────────────────────────────
def main():
    init_db()
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("add",   cmd_add))
    app.add_handler(CommandHandler("today", cmd_today))
    app.add_handler(CommandHandler("week",  cmd_week))
    app.add_handler(CommandHandler("month", cmd_month))
    app.add_handler(CommandHandler("last",  cmd_last))
    app.add_handler(CommandHandler("undo",  cmd_undo))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_message))
    print("🤖 Бот запущен...")
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
