from datetime import datetime
from sqlalchemy.orm import Session
from . import models

# ---------- Users ----------
def get_user_by_chat_id(db: Session, tg_chat_id: str):
    return db.query(models.User).filter(models.User.tg_chat_id == str(tg_chat_id)).first()

def create_user(db: Session, tg_chat_id: str, tg_username: str | None, name: str | None):
    user = models.User(
        tg_chat_id=str(tg_chat_id) if tg_chat_id is not None else None,
        tg_username=tg_username,
        name=name
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user

def list_leads_by_user(db: Session, user_id: int, limit: int = 100):
    return (
        db.query(models.Lead)
        .filter(models.Lead.user_id == user_id)
        .order_by(models.Lead.created_at.desc())
        .limit(limit)
        .all()
    )


# ---------- Leads ----------
def create_lead(db: Session, user_id: int, name: str, tg_username: str | None, note: str | None):
    lead = models.Lead(
        user_id=user_id,
        name=name,
        tg_username=tg_username,
        note=note or "",
        status="new",
        updated_at=datetime.now()
    )
    db.add(lead)
    db.commit()
    db.refresh(lead)
    return lead

def list_leads(db: Session, limit: int = 100):
    return db.query(models.Lead).order_by(models.Lead.created_at.desc()).limit(limit).all()

def get_lead(db: Session, lead_id: int):
    return db.query(models.Lead).filter(models.Lead.id == lead_id).first()

def update_lead_status(db: Session, lead: models.Lead, status: str):
    lead.status = status
    lead.updated_at = datetime.now()
    db.commit()
    db.refresh(lead)
    return lead

# ---------- Tasks ----------
def create_task(db: Session, lead_id: int, title: str, due_at: datetime):
    task = models.Task(
        lead_id=lead_id,
        title=title,
        due_at=due_at,
        is_done=False
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    return task

def get_overdue_tasks(db: Session):
    now = datetime.now()
    return db.query(models.Task).filter(
        models.Task.is_done == False,  # noqa
        models.Task.due_at < now
    ).all()

def mark_task_done(db: Session, task_id: int):
    task = db.query(models.Task).filter(models.Task.id == task_id).first()
    if not task:
        return None
    task.is_done = True
    task.last_reminded_at = None
    db.commit()
    db.refresh(task)
    return task


def update_lead(
    db: Session,
    lead: models.Lead,
    name: str,
    tg_username: str | None,
    status: str,
    note: str | None,
):
    lead.name = name.strip()
    lead.tg_username = (tg_username or "").replace("@", "").strip() or None
    lead.status = status
    lead.note = (note or "").strip()
    lead.updated_at = datetime.now()
    db.commit()
    db.refresh(lead)
    return lead


def delete_lead(db: Session, lead: models.Lead):
    db.delete(lead)
    db.commit()


def delete_task(db: Session, task: models.Task):
    db.delete(task)
    db.commit()


def get_task(db: Session, task_id: int):
    return db.query(models.Task).filter(models.Task.id == task_id).first()


def delete_done_tasks_for_lead(db: Session, lead_id: int):
    done_tasks = db.query(models.Task).filter(
        models.Task.lead_id == lead_id,
        models.Task.is_done == True  # noqa
    ).all()

    count = len(done_tasks)
    for t in done_tasks:
        db.delete(t)
    db.commit()
    return count

def get_first_user(db: Session):
    return db.query(models.User).order_by(models.User.id.asc()).first()


# ---------- VK ----------

def get_user_by_vk_user_id(db: Session, vk_user_id: str):
    return db.query(models.User).filter(models.User.vk_user_id == str(vk_user_id)).first()


def create_vk_user(db: Session, vk_user_id: str, name: str | None):
    user = models.User(
        tg_chat_id=None,
        tg_username=None,
        vk_user_id=str(vk_user_id),
        name=name
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user