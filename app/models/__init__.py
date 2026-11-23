"""Модели продуктовой базы: пользователи, сессии, задачи, клипы, квоты.

Схема повторяет раздел 6 плана развёртывания
(docs/superpowers/plans/2026-09-14-backend-deploy-plan.md). Модули импортируются
здесь все до одного: Alembic сравнивает с базой то, что успело
зарегистрироваться в Base.metadata, и незамеченная модель выглядит в
autogenerate не как ошибка, а как «таблицу надо удалить».
"""
from models.audit import AuditLog
from models.clip import Clip
from models.clip_feedback import ClipEvent, ClipRating
from models.deletion import DeletionTask
from models.extension_request import ExtensionRequest
from models.invitation import Invitation
from models.job import Job
from models.plan import Plan
from models.pilot_feedback import PilotFeedback
from models.preset import Preset
from models.publication_item import PublicationItem
from models.run_edit_claim import RunEditClaim
from models.render_request import RenderRequest
from models.session import EmailToken, Session
from models.stream import StreamDiskReservation, StreamMoment, StreamSession
from models.usage import UsageEvent
from models.upload_intent import UploadIntent
from models.user import OAuthAccount, User

__all__ = [
    "AuditLog", "Clip", "ClipEvent", "ClipRating", "DeletionTask", "EmailToken",
    "ExtensionRequest", "Invitation", "Job", "OAuthAccount", "Plan", "Preset",
    "PilotFeedback", "PublicationItem", "RenderRequest", "RunEditClaim", "Session",
    "StreamDiskReservation", "StreamMoment", "StreamSession", "UsageEvent", "UploadIntent", "User",
]
