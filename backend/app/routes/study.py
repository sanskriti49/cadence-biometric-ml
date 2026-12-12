"""Research mode only (``BBA_RESEARCH_MODE=true``): takeover-study markers and score export.

Participant codes are pseudonyms. Exports contain window scores, timestamps and
an opaque account reference, never raw timings. See docs/ML_EVALUATION.md.
"""
from hmac import digest as hmac_digest
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends
from pydantic import Field

from backend.app.auth.dependencies import CurrentUser, get_current_user
from backend.app.errors import AppError
from backend.app.repositories.study import StudyRepository
from ml.cadence.events import StrictModel

Participant = Annotated[str, Field(pattern=r"^p-[a-z0-9]{4,32}$")]
Authenticated = Annotated[CurrentUser, Depends(get_current_user)]


class Assignment(StrictModel):
    consent: Literal[True]
    owner: Participant
    takeover_actor: Participant | None = None
    split: Literal["calibration", "test"]


class Solo(StrictModel):
    consent: Literal[True]
    pace: Literal["usual", "slow", "fast"]
    task: Literal["writing", "editing", "mixed"]


def install_study(api, settings, cadence):
    study = StudyRepository(cadence.store)

    @api.get("/study")
    def get_run(user: Authenticated):
        return study.get(user)

    @api.get("/study/solo")
    def history(user: Authenticated):
        return study.solo_history(user, cadence.policy)

    @api.post("/study/solo")
    def solo(body: Solo, user: Authenticated):
        return begin(Assignment(consent=body.consent, owner="p-solo", split="test"), user,
                     body.model_dump(exclude={"consent"}))

    @api.post("/study/start")
    def start(body: Assignment, user: Authenticated):
        return begin(body, user)

    def begin(body, user, context=None):
        if body.owner == body.takeover_actor:
            raise AppError("distinct_participants", "Use a different participant code for the takeover.", 422)
        assignment = body.model_dump(exclude={"consent"})
        if context:
            assignment["solo"] = context
        assignment["account_ref"] = hmac_digest(settings.profile_key.encode(),
                                                b"cadence-study-account:" + UUID(user.id).bytes, "sha256").hex()
        return study.start(user, assignment, cadence.policy)

    @api.post("/study/export")
    def export(user: Authenticated):
        return study.export(user)

    @api.post("/study/{operation}")
    def mark(operation: Literal["handover", "finish", "withdraw"], user: Authenticated):
        return study.mark(user, operation)
