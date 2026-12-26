import asyncio
import os
import sqlite3

from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InputMediaPhoto, KeyboardButton, Message, ReplyKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

TOKEN = os.getenv("BOT_TOKEN", "ВСТАВЬ_ТОКЕН")   # от @BotFather
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))        # твой ID, бот покажет его по /id

FIELDS = {"name": "Имя", "service": "Услуга", "district": "Место",
          "about": "Описание", "contact": "Контакт"}

DATA_DIR = "/app/data" if os.path.isdir("/app/data") else "."
db = sqlite3.connect(os.path.join(DATA_DIR, "catalog.db"))
db.row_factory = sqlite3.Row
db.execute("""CREATE TABLE IF NOT EXISTS profiles(
    user_id INTEGER PRIMARY KEY, name TEXT, service TEXT, district TEXT,
    about TEXT, contact TEXT, status TEXT, hidden INTEGER DEFAULT 0,
    version INTEGER DEFAULT 1)""")

try:
    db.execute("ALTER TABLE profiles ADD COLUMN photo TEXT")
except sqlite3.OperationalError:
    pass  # колонка уже есть

db.execute("CREATE TABLE IF NOT EXISTS admins(user_id INTEGER PRIMARY KEY)")

db.execute("CREATE TABLE IF NOT EXISTS banned(user_id INTEGER PRIMARY KEY)")

dp = Dispatcher()
dp.message.filter(F.chat.type == "private")

MENU = ReplyKeyboardMarkup(resize_keyboard=True, keyboard=[
    [KeyboardButton(text="👀 Просмотр анкет")],
    [KeyboardButton(text="👤 Моя анкета")]])


def admin_ids():
    return {ADMIN_ID} | {r["user_id"] for r in db.execute("SELECT user_id FROM admins")}


def menu(user_id):
    if user_id != ADMIN_ID:
        return MENU
    return ReplyKeyboardMarkup(resize_keyboard=True,
                               keyboard=MENU.keyboard + [[KeyboardButton(text="👑 Админы")]])


def banned(user_id):
    return db.execute("SELECT 1 FROM banned WHERE user_id=?", (user_id,)).fetchone() is not None


class Form(StatesGroup):
    new_admin = State()
    filling = State()
    editing = State()
    photo = State()


def get(user_id):
    return db.execute("SELECT * FROM profiles WHERE user_id=?", (user_id,)).fetchone()


def card(p):
    return "\n".join(f"{title}: {p[key]}" for key, title in FIELDS.items())


def clean(key, text):
    text = text.strip()[:500 if key == "about" else 60]
    if key in ("service", "district"):
        text = text.capitalize()
    return text


def buttons(items, width=1):
    kb = InlineKeyboardBuilder()
    for text, data in items:
        kb.button(text=text, callback_data=data)
    kb.adjust(width)
    return kb.as_markup()


PLACE_KB = buttons([("Район", "place:Район"), ("Улица", "place:Улица")], 2)


def value(key, text, data):
    text = clean(key, text)
    return f"{data['place_type']}: {text}" if key == "district" else text


async def ask(m, key):
    if key == "district":
        await m.answer("Где ты находишься? Выбери:", reply_markup=PLACE_KB)
    else:
        await m.answer(f"{FIELDS[key]}?")


@dp.callback_query(F.data.startswith("place:"), StateFilter(Form.filling, Form.editing))
async def place(c: CallbackQuery, state: FSMContext):
    kind = c.data.split(":")[1]
    await state.update_data(place_type=kind)
    await c.message.answer(f"{kind}: напиши только название.")
    await c.answer()


async def send_card(bot, chat_id, p, head="", tail="", markup=None):
    photos = p["photo"].split(",") if p["photo"] else []
    if len(photos) == 1:
        await bot.send_photo(chat_id, photos[0])
    elif photos:
        await bot.send_media_group(chat_id, [InputMediaPhoto(media=x) for x in photos])
    await bot.send_message(chat_id, head + card(p) + tail, reply_markup=markup)


async def to_admin(bot, user_id):
    p = get(user_id)
    v = p["version"]
    markup = buttons([("✅ Одобрить", f"mod:ok:{user_id}:{v}"),
                      ("❌ Отклонить", f"mod:no:{user_id}:{v}"),
                      ("🚫 Заблокировать", f"ban:{user_id}")], 2)
    for admin in admin_ids():
        try:
            await send_card(bot, admin, p, "На проверку:\n\n", markup=markup)
        except TelegramAPIError as e:
            print("Не смог отправить админу", admin, e)


@dp.message(Command("start", "cancel"))
async def start(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("Каталог услуг. Выбирай в меню.", reply_markup=menu(m.from_user.id))


@dp.message(Command("id"))
async def my_id(m: Message):
    await m.answer(str(m.from_user.id))


@dp.message(Command("blocked"))
async def blocked_list(m: Message):
    if m.from_user.id not in admin_ids():
        return
    rows = db.execute("SELECT user_id FROM banned").fetchall()
    if not rows:
        await m.answer("Заблокированных нет.")
        return
    await m.answer("Заблокированные, нажми для разблокировки:", reply_markup=buttons(
        [(str(r["user_id"]), f"unban:{r['user_id']}") for r in rows[:90]]))


@dp.message(F.text == "👑 Админы", F.from_user.id == ADMIN_ID)
async def admins(m: Message, state: FSMContext):
    await state.clear()
    items = [("➕ Добавить", "adm:add")]
    items += [(f"❌ Убрать {i}", f"adm:del:{i}") for i in admin_ids() - {ADMIN_ID}]
    await m.answer("Управление админами:", reply_markup=buttons(items))


@dp.callback_query(F.data.startswith("adm:"), F.from_user.id == ADMIN_ID)
async def admin_action(c: CallbackQuery, state: FSMContext):
    parts = c.data.split(":")
    if parts[1] == "add":
        await state.set_state(Form.new_admin)
        await c.message.answer("Пришли числовой ID. Человек узнает его в боте командой /id.")
    else:
        db.execute("DELETE FROM admins WHERE user_id=?", (int(parts[2]),))
        db.commit()
        await c.message.answer("Админ убран.")
    await c.answer()


@dp.message(Form.new_admin, F.text.regexp(r"^\d{5,15}$"), F.from_user.id == ADMIN_ID)
async def add_admin(m: Message, state: FSMContext):
    db.execute("INSERT OR IGNORE INTO admins VALUES(?)", (int(m.text),))
    db.commit()
    await state.clear()
    await m.answer("Админ добавлен.")


@dp.message(Form.new_admin)
async def bad_admin_id(m: Message):
    await m.answer("Нужны только цифры. Отмена: /cancel")


@dp.message(F.text == "👤 Моя анкета")
async def my_profile(m: Message, state: FSMContext):
    await state.clear()
    p = get(m.from_user.id)
    if banned(m.from_user.id):
        await m.answer("Твоя анкета заблокирована администратором.",
                       reply_markup=buttons([("Удалить мои данные", "del")]) if p else None)
        return
    if not p:
        await m.answer(
            "Анкету увидят пользователи бота. Нажимая кнопку, ты соглашаешься "
            "на хранение и показ этих данных. Удалить можно в любой момент.",
            reply_markup=buttons([("Согласен, создать", "new")]))
        return
    status = {"pending": "на проверке", "ok": "одобрена", "no": "отклонена"}[p["status"]]
    if p["hidden"]:
        status += ", скрыта"
    items = [(f"Изменить: {t}", f"edit:{k}") for k, t in FIELDS.items()]
    items += [("Показать" if p["hidden"] else "Скрыть", "hide"), ("Удалить", "del")]
    items.insert(-2, ("Изменить: Фото", "edit:photo"))
    await send_card(m.bot, m.chat.id, p, tail=f"\n\nСтатус: {status}", markup=buttons(items))


@dp.message(F.text == "👀 Просмотр анкет")
async def search(m: Message, state: FSMContext):
    await state.clear()
    rows = db.execute("SELECT MIN(user_id) id, service FROM profiles "
                      "WHERE status='ok' AND hidden=0 GROUP BY service").fetchall()
    if not rows:
        await m.answer("Пока нет анкет.")
        return
    await m.answer("Какая услуга?", reply_markup=buttons(
        [(r["service"], f"s:{r['id']}") for r in rows[:50]], 2))


@dp.callback_query(F.data.startswith("s:"))
async def pick_district(c: CallbackQuery):
    base = get(int(c.data.split(":")[1]))
    if base:
        rows = db.execute("SELECT MIN(user_id) id, district FROM profiles "
                          "WHERE status='ok' AND hidden=0 AND service=? GROUP BY district",
                          (base["service"],)).fetchall()
        await c.message.answer("Где искать?", reply_markup=buttons(
            [(r["district"], f"d:{base['user_id']}:{r['id']}") for r in rows[:50]], 2))
    await c.answer()


@dp.callback_query(F.data.startswith("d:"))
async def show(c: CallbackQuery):
    _, s_id, d_id = c.data.split(":")
    s, d = get(int(s_id)), get(int(d_id))
    if s and d:
        rows = db.execute("SELECT * FROM profiles WHERE status='ok' AND hidden=0 "
                          "AND service=? AND district=? ORDER BY RANDOM() LIMIT 10",
                          (s["service"], d["district"])).fetchall()
        for p in rows:
            kb = None
            if c.from_user.id in admin_ids():
                kb = buttons([("🚫 Заблокировать", f"ban:{p['user_id']}")])
            await send_card(c.bot, c.message.chat.id, p, markup=kb)
    await c.answer()


@dp.callback_query(F.data == "new")
async def new(c: CallbackQuery, state: FSMContext):
    await state.set_state(Form.filling)
    await state.set_data({})
    await c.message.answer("Как тебя зовут? (отмена: /cancel)")
    await c.answer()


@dp.message(Form.filling, F.text)
async def filling(m: Message, state: FSMContext, bot: Bot):
    data = await state.get_data()
    keys = list(FIELDS)
    key = next(k for k in keys if k not in data)
    if key == "district" and "place_type" not in data:
        await ask(m, key)
        return
    data[key] = value(key, m.text, data)
    left = [k for k in keys if k not in data]
    if left:
        await state.set_data(data)
        await ask(m, left[0])
        return
    await state.set_state(Form.photo)
    await state.set_data(data)
    await m.answer("Пришли до 3 фото (не файлом) или нажми /skip.")


async def save(m: Message, state: FSMContext, bot: Bot, data):
    await state.clear()
    if banned(m.from_user.id):
        await m.answer("Твоя анкета заблокирована.")
        return
    photo = ",".join(data.get("photos", [])) or None
    if data.get("edit"):
        if not get(m.from_user.id):
            return
        db.execute("UPDATE profiles SET photo=?, status='pending', version=version+1 "
                   "WHERE user_id=?", (photo, m.from_user.id))
    else:
        db.execute("INSERT OR REPLACE INTO profiles(user_id,name,service,district,about,"
                   "contact,photo,status) VALUES(?,?,?,?,?,?,?,'pending')",
                   (m.from_user.id, *(data[k] for k in FIELDS), photo))
    db.commit()
    await m.answer("Отправил на проверку.", reply_markup=menu(m.from_user.id))
    await to_admin(bot, m.from_user.id)


@dp.message(Form.photo, F.photo)
async def add_photo(m: Message, state: FSMContext, bot: Bot):
    data = await state.get_data()
    photos = data.get("photos", []) + [m.photo[-1].file_id]
    data["photos"] = photos
    if len(photos) >= 3:
        await save(m, state, bot, data)
        return
    await state.set_data(data)
    await m.answer(f"Принято {len(photos)} из 3. Пришли ещё или нажми /done.")


@dp.message(Form.photo, Command("done", "skip"))
async def finish_photos(m: Message, state: FSMContext, bot: Bot):
    await save(m, state, bot, await state.get_data())


@dp.callback_query(F.data == "edit:photo")
async def edit_photo(c: CallbackQuery, state: FSMContext):
    await state.set_state(Form.photo)
    await state.set_data({"edit": True})
    await c.message.answer("Пришли до 3 новых фото, они заменят старые. /done сохранит, /skip без фото уберёт все.")
    await c.answer()


@dp.callback_query(F.data.startswith("edit:"))
async def edit(c: CallbackQuery, state: FSMContext):
    key = c.data.split(":")[1]
    await state.set_state(Form.editing)
    await state.set_data({"key": key})
    if key == "district":
        await ask(c.message, key)
    else:
        await c.message.answer(f"Новое значение, поле «{FIELDS[key]}»:")
    await c.answer()


@dp.message(Form.editing, F.text)
async def editing(m: Message, state: FSMContext, bot: Bot):
    data = await state.get_data()
    key = data["key"]
    if key == "district" and "place_type" not in data:
        await ask(m, key)
        return
    await state.clear()
    if key not in FIELDS or not get(m.from_user.id) or banned(m.from_user.id):
        return
    db.execute(f"UPDATE profiles SET {key}=?, status='pending', version=version+1 WHERE user_id=?",
               (value(key, m.text, data), m.from_user.id))
    db.commit()
    await m.answer("Изменил, отправил на проверку.")
    await to_admin(bot, m.from_user.id)


@dp.callback_query(F.data.in_({"hide", "del"}))
async def hide_or_delete(c: CallbackQuery, state: FSMContext):
    await state.clear()
    if c.data == "del":
        db.execute("DELETE FROM profiles WHERE user_id=?", (c.from_user.id,))
        text = "Анкета удалена."
    else:
        db.execute("UPDATE profiles SET hidden=1-hidden WHERE user_id=?", (c.from_user.id,))
        text = "Готово. Проверь статус в «Моя анкета»."
    db.commit()
    await c.message.answer(text)
    await c.answer()


@dp.callback_query(F.data.startswith("mod:"))
async def moderate(c: CallbackQuery, bot: Bot):
    if c.from_user.id not in admin_ids():
        await c.answer("Нет доступа")
        return
    _, verdict, user_id, version = c.data.split(":")
    done = db.execute("UPDATE profiles SET status=? WHERE user_id=? AND version=? AND status='pending'",
                      (verdict, int(user_id), int(version))).rowcount
    db.commit()
    await c.message.edit_reply_markup(reply_markup=None)
    if not done:
        await c.answer("Уже проверена, изменена или удалена")
        return
    await c.answer("Готово")
    await bot.send_message(int(user_id),
                           "Анкета одобрена ✅" if verdict == "ok" else "Анкета отклонена ❌")


@dp.callback_query(F.data.startswith("ban:") | F.data.startswith("unban:"))
async def ban(c: CallbackQuery, bot: Bot):
    if c.from_user.id not in admin_ids():
        await c.answer("Нет доступа")
        return
    action, user_id = c.data.split(":")
    user_id = int(user_id)
    if action == "ban":
        db.execute("INSERT OR IGNORE INTO banned VALUES(?)", (user_id,))
        db.execute("UPDATE profiles SET status='blocked' WHERE user_id=?", (user_id,))
        db.commit()
        await c.message.answer(f"Заблокирован {user_id}.",
                               reply_markup=buttons([("Разблокировать", f"unban:{user_id}")]))
    else:
        db.execute("DELETE FROM banned WHERE user_id=?", (user_id,))
        db.execute("UPDATE profiles SET status='pending', version=version+1 WHERE user_id=?",
                   (user_id,))
        db.commit()
        await c.message.answer("Разблокирован.")
        if get(user_id):
            await to_admin(bot, user_id)
    await c.answer()


async def main():
    await dp.start_polling(Bot(TOKEN))


if __name__ == "__main__":
    asyncio.run(main())
