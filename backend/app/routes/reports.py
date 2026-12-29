"""Tell the admins about a wrong lock, and the inbox where they answer.

Admins are the usernames in ``BBA_ADMIN_USERNAMES``. They read reports with an
ordinary signed-in session, protected by their own rhythm and passkey. With no
admin set, nobody would read a report, so none can be sent.
"""
import logging
from typing import Annotated, Literal

from fastapi import Depends, Query, Request
from pydantic import Field, model_validator

from backend.app.auth.dependencies import CurrentUser, get_current_user
from backend.app.errors import AppError
from backend.app.repositories.reports import ReportRepository
from ml.cadence.events import StrictModel

logger = logging.getLogger(__name__)
Authenticated = Annotated[CurrentUser, Depends(get_current_user)]
Text = Annotated[str, Field(max_length=1000, pattern=r"^[^\x00]*$")]
ReportId = Annotated[int, Field(ge=1, le=2**63 - 1)]

BROWSERS = (("Edg", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"), ("Safari/", "Safari"))
SYSTEMS = (("Windows", "Windows"), ("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"),
           ("Mac OS X", "Mac"), ("CrOS", "ChromeOS"), ("Linux", "Linux"))


class Report(StrictModel):
    kind: Literal["wrong_lock", "missed", "other"]
    cause: Literal["nothing", "keyboard", "mouse", "tired"] | None = None
    message: Text = ""

    @model_validator(mode="after")
    def says_something(self):
        self.message = self.message.strip()
        if self.kind == "other" and not self.message:
            raise ValueError("describe the problem")
        if self.kind != "wrong_lock":
            self.cause = None
        return self


class Answer(StrictModel):
    reply: Text = ""


def browser_name(user_agent):
    """'Chrome on Windows'. The full user agent string is not kept."""
    def first(names):
        return next((label for mark, label in names if mark in user_agent), None)
    browser, system = first(BROWSERS), first(SYSTEMS)
    return f"{browser or 'Unknown browser'} on {system or 'an unknown system'}"


def install_reports(api, settings, cadence):
    reports = ReportRepository(cadence.store)
    store = cadence.store

    def is_admin(user):
        return user.username in settings.admin_usernames

    def require_admin(user: Authenticated):
        if not is_admin(user):
            raise AppError("not_found", "Not found.", 404)
        return user

    Admin = Annotated[CurrentUser, Depends(require_admin)]

    @api.post("/reports", status_code=201)
    def send(body: Report, user: Authenticated, request: Request):
        if not settings.admin_usernames:
            raise AppError("reports_off", "Reports are turned off here.", 404)
        store.rate(user, "report", 6, 3600)
        report_id = reports.send(user, body.kind, body.cause, body.message,
                                 browser_name(request.headers.get("user-agent", "")))
        logger.info("report_received kind=%s", body.kind)
        return {"id": str(report_id)}

    @api.get("/reports")
    def own(user: Authenticated):
        return reports.own(user)

    @api.post("/reports/seen")
    def seen(user: Authenticated):
        reports.mark_seen(user)
        return {"seen": True}

    @api.get("/reports/inbox")
    def inbox(user: Admin, state: Literal["open", "done"] = "open",
              before: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
              limit: Annotated[int, Query(ge=1, le=50)] = 20):
        return reports.inbox(user, state == "done", before, limit)

    @api.post("/reports/{report_id}/answer")
    def answer(report_id: ReportId, body: Answer, user: Admin):
        reports.answer(user, report_id, body.reply.strip())
        return {"answered": True}

    def summary(user):
        if not settings.admin_usernames:
            return None
        admin = is_admin(user)
        return {"admin": admin, **reports.counts(user, admin)}

    return summary
