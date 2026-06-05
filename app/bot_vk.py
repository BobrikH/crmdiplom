import asyncio
from sqlalchemy.orm import Session
from vkbottle import Bot, Keyboard, Text, KeyboardButtonColor
from vkbottle.bot import Message

from .config import VK_GROUP_TOKEN, BASE_URL
from .db import SessionLocal
from . import crud

if not VK_GROUP_TOKEN:
    raise RuntimeError("VK_GROUP_TOKEN is empty. Set it in .env")


STATUS_RU = {
    "new": "Новый",
    "contacted": "Первый контакт",
    "negotiation": "Переговоры",
    "offer": "Оффер",
    "closed": "Закрыт",
}


bot = Bot(token=VK_GROUP_TOKEN)

# Простое состояние диалога в памяти
# peer_id -> {"step": "...", "name": "...", "username": "..."}
draft_leads = {}


def quick_actions_kb():
    return (
        Keyboard(one_time=False, inline=False)
        .add(Text("➕ Новый лид"), color=KeyboardButtonColor.POSITIVE)
        .add(Text("📋 Мои лиды"), color=KeyboardButtonColor.PRIMARY)
        .row()
        .add(Text("❌ Отмена"), color=KeyboardButtonColor.NEGATIVE)
    )


def ensure_user(db: Session, message: Message):
    vk_user_id = str(message.from_id)

    user = crud.get_user_by_vk_user_id(db, vk_user_id)
    if not user:
        full_name = f"id{message.from_id}" if message.from_id else None

        user = crud.create_vk_user(
            db=db,
            vk_user_id=vk_user_id,
            name=full_name,
        )
    return user


def build_lead_created_text(lead, base_url: str = "http://crm.diplomcrmdemo.eu.cc/") -> str:
    username = f"@{lead.tg_username}" if lead.tg_username else "—"
    note = (lead.note or "").strip() or "—"

    return (
        f"✅ Лид добавлен в CRM\n\n"
        f"Имя: {lead.name}\n"
        f"Статус: Новый\n"
        f"Username: {username}\n"
        f"Заметка: {note}\n\n"
        f"Карточка: {base_url}/lead/{lead.id}\n\n"
        f"Что дальше:\n"
        f"• Нажмите «➕ Новый лид»\n"
        f"• Или «📋 Мои лиды»"
    )


@bot.on.private_message(text=["/start", "Start", "Начать"])
async def start_handler(message: Message):
    db: Session = SessionLocal()
    try:
        ensure_user(db, message)

        await message.answer(
            "Привет! Я CRM-бот для VK.\n\n"
            "Я помогу быстро добавить лида в CRM.\n\n"
            "Что умею:\n"
            "• ➕ Новый лид — пошаговое добавление\n"
            "• 📋 Мои лиды — показать последние лиды\n\n"
            "Нажмите кнопку ниже.",
            keyboard=quick_actions_kb().get_json()
        )
    finally:
        db.close()


@bot.on.private_message(text="➕ Новый лид")
async def new_lead_button(message: Message):
    draft_leads[message.peer_id] = {"step": "name"}
    await message.answer(
        "Добавим лида.\n\n"
        "Шаг 1 из 3.\n"
        "Введите имя лида:",
        keyboard=quick_actions_kb().get_json()
    )


@bot.on.private_message(text="/newlead")
async def new_lead_command(message: Message):
    draft_leads[message.peer_id] = {"step": "name"}
    await message.answer(
        "Добавим лида.\n\n"
        "Шаг 1 из 3.\n"
        "Введите имя лида:",
        keyboard=quick_actions_kb().get_json()
    )


@bot.on.private_message(text=["📋 Мои лиды", "/myleads"])
async def my_leads_handler(message: Message):
    db: Session = SessionLocal()
    try:
        user = crud.get_user_by_vk_user_id(db, str(message.from_id))
        if not user:
            await message.answer(
                "Сначала нажмите Start.",
                keyboard=quick_actions_kb().get_json()
            )
            return

        leads = [l for l in crud.list_leads(db, limit=200) if l.user_id == user.id][:10]

        if not leads:
            await message.answer(
                "У вас пока нет лидов.",
                keyboard=quick_actions_kb().get_json()
            )
            return

        lines = ["📋 Последние лиды:", ""]
        for l in leads:
            status_ru = STATUS_RU.get(l.status, l.status)
            lines.append(f"• {l.name} — {status_ru}")

        await message.answer(
            "\n".join(lines),
            keyboard=quick_actions_kb().get_json()
        )
    finally:
        db.close()


@bot.on.private_message(text="❌ Отмена")
async def cancel_handler(message: Message):
    if message.peer_id in draft_leads:
        del draft_leads[message.peer_id]

    await message.answer(
        "Действие отменено.",
        keyboard=quick_actions_kb().get_json()
    )


@bot.on.private_message()
async def lead_wizard(message: Message):
    peer_id = message.peer_id
    text = (message.text or "").strip()

    # Если нет активного сценария — игнорируем всё, кроме понятных команд
    if peer_id not in draft_leads:
        await message.answer(
            "Выберите действие:",
            keyboard=quick_actions_kb().get_json()
        )
        return

    state = draft_leads[peer_id]
    step = state.get("step")

    # Шаг 1 — имя
    if step == "name":
        if not text:
            await message.answer(
                "Введите имя лида текстом.",
                keyboard=quick_actions_kb().get_json()
                )
            return

        state["name"] = text
        state["step"] = "username"

        await message.answer(
            "Шаг 2 из 3.\n"
            "Введите @username, ссылку на профиль или '-' если нет:",
            keyboard=quick_actions_kb().get_json()
        )
        return

    # Шаг 2 — username / ссылка
    if step == "username":
        state["username"] = None if text == "-" else text.replace("@", "").strip()
        state["step"] = "note"

        await message.answer(
            "Шаг 3 из 3.\n"
            "Введите заметку по лиду или '-' если без заметки:",
            keyboard=quick_actions_kb().get_json()
        )
        return

    # Шаг 3 — заметка -> create lead
    if step == "note":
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
                keyboard=quick_actions_kb().get_json()
            )
        finally:
            db.close()

        del draft_leads[peer_id]
        return


if __name__ == "__main__":
    bot.run_forever()