from sqlalchemy import Column, Integer, String, DateTime, Boolean, ForeignKey, Text
from sqlalchemy.orm import relationship
from datetime import datetime
from .db import Base

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    tg_chat_id = Column(String, unique=True, index=True, nullable=True)
    tg_username = Column(String, nullable=True)
    name = Column(String, nullable=True)

    vk_user_id = Column(String, unique=True, index=True, nullable=True)

    leads = relationship("Lead", back_populates="owner")


class Lead(Base):
    __tablename__ = "leads"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)

    name = Column(String, nullable=False)
    tg_username = Column(String, nullable=True, index=True)
    status = Column(String, default="new", nullable=False)  # new/contacted/negotiation/offer/closed
    note = Column(Text, default="", nullable=True)

    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now)

    owner = relationship("User", back_populates="leads")
    tasks = relationship("Task", back_populates="lead", cascade="all, delete-orphan")


class Task(Base):
    __tablename__ = "tasks"

    id = Column(Integer, primary_key=True, index=True)
    lead_id = Column(Integer, ForeignKey("leads.id"), nullable=False)

    title = Column(String, nullable=False)
    due_at = Column(DateTime, nullable=False)
    is_done = Column(Boolean, default=False)

    created_at = Column(DateTime, default=datetime.now)
    last_reminded_at = Column(DateTime, nullable=True)


    lead = relationship("Lead", back_populates="tasks")
