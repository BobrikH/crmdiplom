import asyncio
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import (
    Message,
    ReplyKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardRemove,
)


from sqlalchemy.orm import Session

from .config import BOT_TOKEN, BASE_URL
from .db import SessionLocal
from . import crud

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN is empty. Set it in .env")

STATUS_RU = {
    "new": "Новый",
    "contacted": "Первый контакт",
    "negotiation": "Переговоры",
    "offer": "Оффер",
    "closed": "Закрыт",
}

proxy_url = "http://mPev55dD:9WLrH1Yp@154.218.28.99:64872"


dp = Dispatcher()

# Простейшее состояние "опроса" без FSM: хранение в памяти
draft_leads = {}  # chat_id -> {"step": "...", "name": "...", "username": "..."}

quick_actions_kb = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="➕ Новый лид"), KeyboardButton(text="📋 Мои лиды")]
    ],
    resize_keyboard=True
)

def ensure_user(db: Session, message: Message):
    user = crud.get_user_by_chat_id(db, str(message.chat.id))
    if not user:
        user = crud.create_user(
            db,
            tg_chat_id=str(message.chat.id),
            tg_username=message.from_user.username if message.from_user else None,
            name=message.from_user.full_name if message.from_user else None,
        )
    return user

def build_lead_created_text(lead, base_url: str = "http://127.0.0.1:8000") -> str:
    username = f"@{lead.tg_username}" if lead.tg_username else "—"
    note = (lead.note or "").strip() or "—"

    return (
        "✅ <b>Лид добавлен в CRM</b>\n\n"
        f"<b>Имя:</b> {lead.name}\n"
        f"<b>Статус:</b> Новый\n"
        f"<b>Username:</b> {username}\n"
        f"<b>Заметка:</b> {note}\n\n"
        "Что дальше:\n"
        f"• <a href='{base_url}/lead/{lead.id}'>Открыть карточку в CRM</a>\n"
        "• Добавить ещё: /newlead\n"
        "• Посмотреть мои лиды: /myleads"
    )


@dp.message(Command("start"))
async def start(message: Message):
    db: Session = SessionLocal()
    try:
        user = crud.get_user_by_chat_id(db, str(message.chat.id))
        if not user:
            user = crud.create_user(
                db,
                tg_chat_id=str(message.chat.id),
                tg_username=message.from_user.username if message.from_user else None,
                name=message.from_user.full_name if message.from_user else None,
            )
        await message.answer(
            "Привет! Я CRM-бот.\n\n"
            "Быстрое добавление:\n"
            "• просто отправьте мне контакт лида (через 📎 Контакт)\n"
            "• я попрошу заметку и добавлю в CRM\n\n"
            "Команды:\n"
            "/newlead — пошаговое добавление\n"
            "/myleads — последние лиды",
            reply_markup=quick_actions_kb
        )

    finally:
        db.close()

@dp.message(F.contact)
async def handle_contact(message: Message):
    chat_id = message.chat.id
    c = message.contact

    full_name = f"{c.first_name or ''} {c.last_name or ''}".strip()
    if not full_name:
        full_name = "Без имени"

    if chat_id not in draft_leads:
        draft_leads[chat_id] = {}

    state = draft_leads[chat_id]
    state["name"] = full_name
    state["username"] = None
    state["step"] = "quick_username"   # ВАЖНО: теперь сначала username

    await message.answer(
        f"Контакт получен ✅\n"
        f"Имя: {state['name']}\n\n"
        f"Теперь введите @username лида (или '-' если нет):",
        reply_markup=ReplyKeyboardRemove()
    )




@dp.message(Command("newlead"))
async def new_lead(message: Message):
    draft_leads[message.chat.id] = {"step": "contact_or_name"}
    await message.answer(
        "Добавим лида.\n\n"
        "Вариант 1: отправьте контакт через 📎 (скрепка) → Контакт.\n"
        "Вариант 2: просто напишите имя текстом."
    )


@dp.message(Command("myleads"))
async def my_leads(message: Message):
    db: Session = SessionLocal()
    try:
        user = crud.get_user_by_chat_id(db, str(message.chat.id))
        if not user:
            await message.answer("Сначала нажмите /start")
            return
        leads = [l for l in crud.list_leads(db, limit=200) if l.user_id == user.id][:5]
        if not leads:
            await message.answer("У вас пока нет лидов.")
            return
        text = "Последние лиды:\n" + "\n".join([f"#{l.id} {l.name} [{STATUS_RU.get(l.status, l.status)}]" for l in leads])
        await message.answer(text)
    finally:
        db.close()

@dp.message(F.text == "➕ Новый лид")
async def quick_newlead_button(message: Message):
    # просто переиспользуем текущий flow
    draft_leads[message.chat.id] = {"step": "contact_or_name"}
    await message.answer(
        "Добавим лида.\n"
        "Отправьте контакт через 📎 → Контакт или введите имя текстом.",
        reply_markup=ReplyKeyboardRemove()
    )

@dp.message(F.text == "📋 Мои лиды")
async def quick_myleads_button(message: Message):
    db: Session = SessionLocal()
    try:
        user = crud.get_user_by_chat_id(db, str(message.chat.id))
        if not user:
            await message.answer("Сначала нажмите /start")
            return

        leads = [l for l in crud.list_leads(db, limit=200) if l.user_id == user.id][:10]
        if not leads:
            await message.answer("У вас пока нет лидов.")
            return

        lines = ["📋 <b>Последние лиды:</b>", ""]
        for l in leads:
            status_ru = STATUS_RU.get(l.status, l.status)
            lines.append(f"• {l.name} — <i>{status_ru}</i>")
        await message.answer("\n".join(lines), parse_mode="HTML")

    finally:
        db.close()


@dp.message(F.text)
async def lead_wizard(message: Message):
    chat_id = message.chat.id
    if chat_id not in draft_leads:
        return

    state = draft_leads[chat_id]
    step = state["step"]
    text = (message.text or "").strip()

    # Быстрый flow после отправки контакта без /newlead:
    # 1) username
    if step == "quick_username":
        state["username"] = None if text == "-" else text.replace("@", "")
        state["step"] = "quick_note"
        await message.answer("Введите заметку по лиду (или '-' если без заметки):")
        return

    # 2) note -> create lead
    if step == "quick_note":
        note = "" if text == "-" else text

        db: Session = SessionLocal()
        try:
            user = ensure_user(db, message)

            lead = crud.create_lead(
                db=db,
                user_id=user.id,
                name=state["name"],
                tg_username=state.get("username"),
                note=note,
            )

            msg = build_lead_created_text(lead, BASE_URL)
            await message.answer(
                msg,
                parse_mode="HTML",
                disable_web_page_preview=True,
                reply_markup=quick_actions_kb,
            )
        finally:
            db.close()

        del draft_leads[chat_id]
        return

    # Обычный flow /newlead:
    # 1) имя (или контакт уже передан и имя есть)
    if step == "contact_or_name":
        state["name"] = text
        state["step"] = "username"
        await message.answer(
            "Введите @username лида (или '-' если нет):",
            reply_markup=ReplyKeyboardRemove()
        )
        return

    # 2) username
    if step == "username":
        state["username"] = None if text == "-" else text.replace("@", "")
        state["step"] = "note"
        await message.answer("Введите заметку о лиде:")
        return

    # 3) note -> create lead
    if step == "note":
        note = "" if text == "-" else text

        db: Session = SessionLocal()
        try:
            user = crud.get_user_by_chat_id(db, str(chat_id))
            if not user:
                await message.answer("Сначала нажмите /start")
                del draft_leads[chat_id]
                return

            lead = crud.create_lead(
                db=db,
                user_id=user.id,
                name=state["name"],
                tg_username=state.get("username"),
                note=note,
            )

            msg = build_lead_created_text(lead, BASE_URL)
            await message.answer(
                msg,
                parse_mode="HTML",
                disable_web_page_preview=True,
                reply_markup=quick_actions_kb,
            )
        finally:
            db.close()

        del draft_leads[chat_id]
        return



async def main():
    session = AiohttpSession(proxy=proxy_url)
    bot = Bot(token=BOT_TOKEN, session=session)

    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()

if __name__ == "__main__":
    asyncio.run(main())
