from collections import defaultdict
from datetime import datetime, timedelta
from sqlalchemy.orm import Session

from . import models

REMINDER_REPEAT_HOURS = 3
MAX_TASKS_IN_MESSAGE = 5


def _human_overdue(delta: timedelta) -> str:
    """
    Преобразует timedelta в короткий формат:
    2ч 10м / 1д 3ч / 40м
    """
    total_minutes = int(delta.total_seconds() // 60)
    if total_minutes < 1:
        return "меньше минуты"

    days = total_minutes // (60 * 24)
    rem = total_minutes % (60 * 24)
    hours = rem // 60
    minutes = rem % 60

    parts = []
    if days > 0:
        parts.append(f"{days}д")
    if hours > 0:
        parts.append(f"{hours}ч")
    if minutes > 0 and days == 0:  # минуты показываем, когда не слишком длинно
        parts.append(f"{minutes}м")
    return " ".join(parts) if parts else "меньше минуты"


def _human_due_date(due_at: datetime, now: datetime) -> str:
    """
    Короткая подпись времени срока: сегодня/вчера/дата.
    """
    due_date = due_at.date()
    now_date = now.date()

    if due_date == now_date:
        return f"сегодня {due_at.strftime('%H:%M')}"
    if due_date == (now_date - timedelta(days=1)):
        return f"вчера {due_at.strftime('%H:%M')}"
    return due_at.strftime("%d.%m %H:%M")


def get_tasks_to_remind(db: Session, force: bool = False):
    now = datetime.now()

    overdue_open_tasks = (
        db.query(models.Task)
        .join(models.Lead, models.Task.lead_id == models.Lead.id)
        .filter(models.Task.is_done == False, models.Task.due_at < now)  # noqa
        .all()
    )

    if force:
        return overdue_open_tasks

    result = []
    for t in overdue_open_tasks:
        if t.last_reminded_at is None:
            result.append(t)
            continue

        if now - t.last_reminded_at >= timedelta(hours=REMINDER_REPEAT_HOURS):
            result.append(t)

    return result



def _build_pretty_message(tasks: list[models.Task], now: datetime) -> str:
    """
    Формирует короткое читаемое сообщение.
    """
    # сортируем: самые просроченные выше
    tasks_sorted = sorted(tasks, key=lambda x: x.due_at)

    lines = []
    total = len(tasks_sorted)

    lines.append("⏰ <b>Просроченные задачи</b>")
    lines.append(f"У вас: <b>{total}</b> просроченных")
    lines.append("")

    for t in tasks_sorted[:MAX_TASKS_IN_MESSAGE]:
        lead_name = t.lead.name if t.lead and t.lead.name else "Без имени"
        overdue_delta = now - t.due_at
        overdue_human = _human_overdue(overdue_delta)
        due_human = _human_due_date(t.due_at, now)

        title = (t.title or "").strip()
        if len(title) > 60:
            title = title[:57] + "..."

        lines.append(f"• <b>{title}</b> — {lead_name}")
        lines.append(f"  Срок: {due_human} (просрочено на {overdue_human})")
        lines.append("")

    hidden = total - MAX_TASKS_IN_MESSAGE
    if hidden > 0:
        lines.append(f"И ещё: {hidden}")

    lines.append("")
    lines.append("Закройте задачи в CRM, чтобы перестать получать напоминания.")

    return "\n".join(lines)


async def send_overdue_reminders(bot, db: Session, force: bool = False):
    now = datetime.now()
    tasks_to_remind = get_tasks_to_remind(db, force=force)

    if not tasks_to_remind:
        return 0

    grouped = defaultdict(list)
    for task in tasks_to_remind:
        user_id = task.lead.user_id
        grouped[user_id].append(task)

    sent_count = 0

    for user_id, tasks in grouped.items():
        user = db.query(models.User).filter(models.User.id == user_id).first()
        if not user or not user.tg_chat_id:
            continue

        text = _build_pretty_message(tasks, now)

        try:
            await bot.send_message(
                chat_id=int(user.tg_chat_id),
                text=text,
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
            sent_count += 1

            for t in tasks:
                t.last_reminded_at = now

        except Exception as e:
            print(f"[REMINDER ERROR] user_id={user_id}: {e}")

    db.commit()
    return sent_count
