from datetime import datetime
from contextlib import asynccontextmanager

import secrets
import base64

import requests

import hashlib
import hmac
from urllib.parse import urlencode

from fastapi import HTTPException
from starlette.middleware.sessions import SessionMiddleware


from fastapi import FastAPI, Depends, Request, Form, Query
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from aiogram import Bot

from .db import Base, engine, get_db, SessionLocal
from . import crud, models
from .config import (
    BOT_TOKEN,
    BASE_URL,
    VK_ID_APP_ID,
    VK_ID_CLIENT_SECRET,
    VK_ID_REDIRECT_URI,
)
from .reminders import send_overdue_reminders

from typing import Optional

templates = Jinja2Templates(directory="app/templates")

STATUS_LABELS = {
    "new": "Новый",
    "contacted": "Первый контакт",
    "negotiation": "Переговоры",
    "offer": "Оффер",
    "closed": "Закрыт",
}

STATUS_BADGE = {
    "new": "secondary",
    "contacted": "info",
    "negotiation": "primary",
    "offer": "warning",
    "closed": "success",
}


def lead_status_label(code: str) -> str:
    return STATUS_LABELS.get(code, code)


def lead_status_badge(code: str) -> str:
    return STATUS_BADGE.get(code, "secondary")

def generate_code_challenge(code_verifier: str) -> str:
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")

scheduler = AsyncIOScheduler()
bot_for_reminders = Bot(token=BOT_TOKEN) if BOT_TOKEN else None


@asynccontextmanager
async def lifespan(app: FastAPI):
    # startup
    Base.metadata.create_all(bind=engine)

    # Автозапуск напоминаний каждые 10 минут (если задан токен)
    if bot_for_reminders:
        async def job():
            db = SessionLocal()
            try:
                sent = await send_overdue_reminders(bot_for_reminders, db)
                if sent:
                    print(f"[REMINDERS] sent to {sent} users")
            finally:
                db.close()

        scheduler.add_job(job, "interval", minutes=10, id="overdue_reminders", replace_existing=True)
        scheduler.start()
        print("[SCHEDULER] started")

    yield

    # shutdown
    if scheduler.running:
        scheduler.shutdown()
    if bot_for_reminders:
        await bot_for_reminders.session.close()


app = FastAPI(title="CRM Diploma", lifespan=lifespan)

app.add_middleware(
    SessionMiddleware,
    secret_key="CHANGE_ME_TO_LONG_RANDOM_SECRET_123456789",
    same_site="lax",
    https_only=False,  # для локальной разработки/нгрок ок
)


@app.middleware("http")
async def inject_current_user(request: Request, call_next):
    session = request.scope.get("session") or {}
    raw_user_id = session.get("user_id")
    tg_chat_id = session.get("tg_chat_id")

    request.state.current_user = None

    db = SessionLocal()
    try:
        user = None

        # 1) пробуем по user_id
        if raw_user_id is not None:
            try:
                user_id = int(raw_user_id)
            except (TypeError, ValueError):
                user_id = None

            if user_id is not None:
                user = db.query(models.User).filter(models.User.id == user_id).first()

        # 2) если не нашли — пробуем по tg_chat_id
        if not user and tg_chat_id:
            user = db.query(models.User).filter(models.User.tg_chat_id == str(tg_chat_id)).first()

        # 3) если нашли по tg_chat_id — синхронизируем session.user_id
        if user:
            request.state.current_user = user
            request.scope["session"]["user_id"] = int(user.id)

    finally:
        db.close()

    response = await call_next(request)
    return response





def check_telegram_auth(data: dict, bot_token: str) -> bool:
    """
    Валидация данных Telegram Login Widget.
    """
    auth_hash = data.get("hash")
    if not auth_hash:
        return False

    check_data = data.copy()
    check_data.pop("hash", None)

    data_check_arr = [f"{k}={v}" for k, v in sorted(check_data.items()) if v is not None]
    data_check_string = "\n".join(data_check_arr)

    secret_key = hashlib.sha256(bot_token.encode()).digest()
    hmac_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()

    return hmac.compare_digest(hmac_hash, auth_hash)

def get_current_user_id(request: Request) -> int | None:
    return request.session.get("user_id")


@app.get("/", response_class=HTMLResponse)
def index(
    request: Request,
    reminders: str | None = Query(default=None),
    sent: int | None = Query(default=None),
    db: Session = Depends(get_db),
):
    user_id = get_current_user_id(request) #проверка авторизации
    if not user_id:
        return RedirectResponse(url="/login", status_code=303)

    leads = crud.list_leads_by_user(db, user_id=user_id)
    overdue_tasks = crud.get_overdue_tasks(db)
    overdue_lead_ids = {t.lead_id for t in overdue_tasks}

    total_leads = len(leads)
    active_leads = len([l for l in leads if l.status != "closed"])
    overdue_count = len(overdue_tasks)

    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "leads": leads,
            "total_leads": total_leads,
            "active_leads": active_leads,
            "overdue_count": overdue_count,
            "lead_status_label": lead_status_label,
            "lead_status_badge": lead_status_badge,
            "reminders": reminders,  
            "sent": sent,
            "overdue_lead_ids": overdue_lead_ids,   
        },
    )




@app.get("/lead/{lead_id}", response_class=HTMLResponse)
def lead_detail(lead_id: int, request: Request, db: Session = Depends(get_db)):
    lead = crud.get_lead(db, lead_id)
    if not lead:
        return HTMLResponse("Lead not found", status_code=404)

    now = datetime.now()

    return templates.TemplateResponse(
        "lead_detail.html",
        {
            "request": request,
            "lead": lead,
            "now": now,
            "lead_status_label": lead_status_label,
            "lead_status_badge": lead_status_badge,
        },
    )

@app.get("/leads/new", response_class=HTMLResponse)
def lead_new_page(request: Request):
    return templates.TemplateResponse("lead_new.html", {"request": request, "title": "Добавить лида"})


@app.post("/leads/new")
def create_lead_from_web(
    name: str = Form(...),
    tg_username: str = Form(""),
    status: str = Form("new"),
    note: str = Form(""),
    task_title: str = Form(""),
    task_due_at: str = Form(""),
    db: Session = Depends(get_db),
):
    user = crud.get_first_user(db)
    if not user:
        user = crud.create_user(
            db=db,
            tg_chat_id="web_demo_user",
            tg_username="web_demo",
            name="Web Demo User",
        )

    clean_username = (tg_username or "").replace("@", "").strip() or None

    lead = crud.create_lead(
        db=db,
        user_id=user.id,
        name=name.strip(),
        tg_username=clean_username,
        note=(note or "").strip(),
    )

    lead.status = status
    db.commit()
    db.refresh(lead)

    if (task_title or "").strip() and (task_due_at or "").strip():
        due_dt = datetime.strptime(task_due_at, "%Y-%m-%dT%H:%M")
        crud.create_task(db=db, lead_id=lead.id, title=task_title.strip(), due_at=due_dt)

    return RedirectResponse(url=f"/lead/{lead.id}", status_code=303)




@app.post("/lead/{lead_id}/status")
def change_status(lead_id: int, status: str = Form(...), db: Session = Depends(get_db)):
    lead = crud.get_lead(db, lead_id)
    if lead:
        crud.update_lead_status(db, lead, status)
    return RedirectResponse(url=f"/lead/{lead_id}", status_code=303)


@app.post("/lead/{lead_id}/task/new")
def add_task(lead_id: int, title: str = Form(...), due_at: str = Form(...), db: Session = Depends(get_db)):
    lead = crud.get_lead(db, lead_id)
    if lead:
        due_dt = datetime.fromisoformat(due_at)
        # datetime-local из браузера без timezone; считаем его локальным и
        # для демо просто сохраняем как есть (наивный datetime)
        crud.create_task(db, lead_id=lead_id, title=title, due_at=due_dt)
    return RedirectResponse(url=f"/lead/{lead_id}", status_code=303)


@app.post("/task/{task_id}/done")
def done_task(task_id: int, db: Session = Depends(get_db)):
    task = crud.mark_task_done(db, task_id)
    if not task:
        return RedirectResponse(url="/", status_code=303)
    return RedirectResponse(url=f"/lead/{task.lead_id}", status_code=303)

@app.post("/lead/{lead_id}/edit")
def edit_lead(
    lead_id: int,
    name: str = Form(...),
    tg_username: str = Form(""),
    status: str = Form(...),
    note: str = Form(""),
    db: Session = Depends(get_db),
):
    lead = crud.get_lead(db, lead_id)
    if not lead:
        return RedirectResponse(url="/", status_code=303)

    crud.update_lead(
        db=db,
        lead=lead,
        name=name,
        tg_username=tg_username,
        status=status,
        note=note,
    )
    return RedirectResponse(url=f"/lead/{lead_id}", status_code=303)


@app.post("/lead/{lead_id}/delete")
def remove_lead(lead_id: int, db: Session = Depends(get_db)):
    lead = crud.get_lead(db, lead_id)
    if lead:
        crud.delete_lead(db, lead)
    return RedirectResponse(url="/", status_code=303)


@app.post("/task/{task_id}/delete")
def remove_task(task_id: int, db: Session = Depends(get_db)):
    task = crud.get_task(db, task_id)
    if not task:
        return RedirectResponse(url="/", status_code=303)

    lead_id = task.lead_id
    crud.delete_task(db, task)
    return RedirectResponse(url=f"/lead/{lead_id}", status_code=303)


@app.post("/lead/{lead_id}/tasks/delete-done")
def remove_done_tasks(lead_id: int, db: Session = Depends(get_db)):
    crud.delete_done_tasks_for_lead(db, lead_id)
    return RedirectResponse(url=f"/lead/{lead_id}", status_code=303)



@app.post("/debug/send-reminders")
async def debug_send_reminders():
    if not bot_for_reminders:
        return RedirectResponse(url="/?reminders=token_missing", status_code=303)

    db = SessionLocal()
    try:
        sent = await send_overdue_reminders(bot_for_reminders, db, force=True)
        return RedirectResponse(url=f"/?reminders=ok&sent={sent}", status_code=303)
    finally:
        db.close()




@app.get("/debug/overdue")
def debug_overdue(db: Session = Depends(get_db)):
    from datetime import datetime
    tasks = crud.get_overdue_tasks(db)
    data = []
    for t in tasks:
        lead = t.lead
        owner = lead.owner if lead else None
        data.append({
            "task_id": t.id,
            "title": t.title,
            "due_at": t.due_at.isoformat(),
            "now_utc": datetime.now().isoformat(),
            "lead_id": lead.id if lead else None,
            "lead_name": lead.name if lead else None,
            "user_id": owner.id if owner else None,
            "tg_chat_id": owner.tg_chat_id if owner else None,
            "is_done": t.is_done
        })
    return {"count": len(data), "items": data}

@app.get("/debug/time")
def debug_time():
    from datetime import datetime
    return {"utc_now": datetime.utcnow().isoformat(), "local_now": datetime.now().isoformat()}

@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    bot_username = "dipcrmbot"
    auth_url = str(request.url_for("telegram_callback"))  # динамически текущий домен
    return templates.TemplateResponse(
        "login.html",
        {
            "request": request,
            "bot_username": bot_username,
            "auth_url": auth_url,
        },
    )


@app.get("/auth/telegram/callback")
def telegram_callback(request: Request, db: Session = Depends(get_db)):
    data = dict(request.query_params)

    if not check_telegram_auth(data, BOT_TOKEN):
        raise HTTPException(status_code=400, detail="Invalid Telegram auth data")

    tg_id = str(data.get("id"))
    tg_username = data.get("username")
    first_name = data.get("first_name")
    last_name = data.get("last_name")
    full_name = f"{first_name or ''} {last_name or ''}".strip() or "Telegram User"

    user = crud.get_user_by_chat_id(db, tg_id)
    if not user:
        user = crud.create_user(
            db=db,
            tg_chat_id=tg_id,
            tg_username=tg_username,
            name=full_name,
        )
    else:
        user.tg_username = tg_username
        user.name = full_name
        db.commit()
        db.refresh(user)

    request.session["user_id"] = int(user.id)
    request.session["tg_chat_id"] = str(user.tg_chat_id)
    return RedirectResponse(url="/", status_code=303)

@app.get("/auth/vk")
def vk_login(request: Request):
    state = secrets.token_urlsafe(32)
    code_verifier = secrets.token_urlsafe(64)
    code_challenge = generate_code_challenge(code_verifier)

    request.session["vk_oauth_state"] = state
    request.session["vk_code_verifier"] = code_verifier

    params = {
        "response_type": "code",
        "client_id": VK_ID_APP_ID,
        "redirect_uri": VK_ID_REDIRECT_URI,
        "state": state,
        "scope": "email",
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }

    auth_url = "https://id.vk.com/authorize?" + urlencode(params)
    return RedirectResponse(url=auth_url, status_code=303)

@app.get("/auth/vk/callback")
def vk_callback(
    request: Request,
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    device_id: str | None = Query(default=None),
    db: Session = Depends(get_db),
):
    session_state = request.session.get("vk_oauth_state")
    code_verifier = request.session.get("vk_code_verifier")

    if not code:
        raise HTTPException(status_code=400, detail="VK code is missing")

    if not state or state != session_state:
        raise HTTPException(status_code=400, detail="Invalid VK state")

    if not code_verifier:
        raise HTTPException(status_code=400, detail="VK code_verifier is missing in session")

    token_response = requests.post(
        "https://id.vk.com/oauth2/auth",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "client_id": VK_ID_APP_ID,
            "client_secret": VK_ID_CLIENT_SECRET,
            "redirect_uri": VK_ID_REDIRECT_URI,
            "code_verifier": code_verifier,
            "device_id": device_id or "",
        },
        timeout=15,
    )

    token_data = token_response.json()

    if token_response.status_code != 200:
        raise HTTPException(
            status_code=400,
            detail=f"VK token exchange failed: {token_data}"
        )

    access_token = token_data.get("access_token")
    user_id = token_data.get("user_id")

    if not access_token:
        raise HTTPException(
            status_code=400,
            detail=f"VK token response is invalid: {token_data}"
        )

    profile_response = requests.get(
        "https://id.vk.com/oauth2/user_info",
        params={
            "client_id": VK_ID_APP_ID,
            "access_token": access_token,
        },
        timeout=15,
    )

    profile_data = profile_response.json()

    if profile_response.status_code != 200:
        raise HTTPException(
            status_code=400,
            detail=f"Failed to get VK profile: {profile_data}"
        )

    # Подстраховка под разные форматы ответа
    user_info = (
        profile_data.get("user")
        or profile_data.get("user_info")
        or profile_data.get("response")
        or {}
    )

    first_name = user_info.get("first_name", "")
    last_name = user_info.get("last_name", "")
    full_name = f"{first_name} {last_name}".strip()

    if not full_name:
        full_name = f"VK User {user_id or 'unknown'}"

    # Если user_id не пришёл в token response, пробуем взять из profile
    if not user_id:
        user_id = (
            user_info.get("user_id")
            or user_info.get("id")
            or user_info.get("sub")
        )

    if not user_id:
        raise HTTPException(
            status_code=400,
            detail=f"VK user_id not found: {profile_data}"
        )

    user = crud.get_user_by_vk_user_id(db, str(user_id))
    if not user:
        user = crud.create_vk_user(
            db=db,
            vk_user_id=str(user_id),
            name=full_name,
        )
    else:
        user.name = full_name
        db.commit()
        db.refresh(user)

    request.session["user_id"] = int(user.id)
    request.session["vk_user_id"] = str(user_id)

    request.session.pop("vk_oauth_state", None)
    request.session.pop("vk_code_verifier", None)

    return RedirectResponse(url="/", status_code=303)

@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    response = RedirectResponse(url="/login?logged_out=1", status_code=303)
    # на всякий случай удалим cookie сессии приложения
    response.delete_cookie("session")
    return response


@app.get("/dev-login")
def dev_login(request: Request, db: Session = Depends(get_db)):
    user = crud.get_first_user(db)
    if not user:
        user = crud.create_user(db, tg_chat_id="dev_user", tg_username="dev", name="Dev User")
    request.session["user_id"] = user.id
    return RedirectResponse(url="/", status_code=303)

@app.get("/debug/session")
def debug_session(request: Request):
    return {"session": request.scope.get("session") or {}}

@app.get("/debug/current-user")
def debug_current_user(request: Request):
    u = getattr(request.state, "current_user", None)
    if not u:
        return {"current_user": None}
    return {
        "id": u.id,
        "name": u.name,
        "tg_username": u.tg_username,
        "tg_chat_id": u.tg_chat_id,
    }

@app.get("/debug/db-path")
def debug_db_path():
    from .db import DB_FILE
    return {"db_file": str(DB_FILE)}