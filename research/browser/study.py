"""Study metadata is used for partitioning and labeling, never as model input."""
from collections import Counter
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import random
from typing import Literal

from pydantic import Field, model_validator

from research.browser.bundle import canonical
from research.browser.events import Recording, StrictModel

STUDY_SCHEMA = "browser-study-v1"
PARTICIPANT_PATTERN = r"^p-[a-z0-9]{8,40}$"


class StudyRow(StrictModel):
    study_schema: Literal["browser-study-v1"]
    evidence: Literal["synthetic-smoke", "browser-research"]
    attempt_id: str = Field(pattern=r"^[a-z0-9-]{12,64}$")
    typist: str = Field(pattern=PARTICIPANT_PATTERN)
    account: str = Field(pattern=PARTICIPANT_PATTERN)
    day: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    phase: Literal["enrollment", "probe"]
    task: Literal["practice-form-v1"]
    practice_rounds: Literal[2]
    input: Literal["desktop", "touchpad", "keyboard", "pointer", "touch", "autofill", "other"]
    consent: Literal[True]
    recording: Recording
    consent_version: Literal["study-consent-v2"] | None = None
    session_id: str | None = Field(default=None, pattern=r"^[0-9a-f-]{36}$")
    assignment_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{24}$")
    study_visit: int | None = Field(default=None, ge=1, le=10)
    window_index: int | None = Field(default=None, ge=1, le=500)

    @model_validator(mode="after")
    def window_metadata(self):
        if (self.session_id is None) != (self.window_index is None):
            raise ValueError("session_id and window_index belong together")
        if (self.assignment_id is None) != (self.study_visit is None):
            raise ValueError("assignment_id and study_visit belong together")
        return self


class StudyUniqueness:
    def __init__(self):
        self.attempts = set()
        self.fingerprints = set()
        self.windows = set()
        self.sessions = {}

    def add(self, row):
        if row.attempt_id in self.attempts:
            raise ValueError("duplicate study attempt")
        session = row.session_id
        association = (row.typist, row.day, row.study_visit)
        ordinal = (session, row.window_index)
        if session is not None:
            if self.sessions.get(session, association) != association:
                raise ValueError("one session cannot span multiple typists, dates or visits")
            if ordinal in self.windows:
                raise ValueError("duplicate window index in session")
        fingerprint = None
        if row.recording.keyboard or row.recording.pointer:
            fingerprint = sha256(canonical(row.recording.model_dump())).digest()
            if fingerprint in self.fingerprints:
                raise ValueError("duplicate nonempty recording")
        self.attempts.add(row.attempt_id)
        if session is not None:
            self.sessions[session] = association
            self.windows.add(ordinal)
        if fingerprint is not None:
            self.fingerprints.add(fingerprint)


def load_rows(file):
    payload = Path(file).read_bytes()
    rows = [StudyRow.model_validate_json(line) for line in payload.splitlines() if line.strip()]
    if not rows:
        raise ValueError("study is empty")
    dates = {}
    uniqueness = StudyUniqueness()
    for row in rows:
        day = date.fromisoformat(row.day)
        uniqueness.add(row)
        if row.phase == "enrollment":
            if row.typist != row.account:
                raise ValueError("enrollment requires the actual account owner")
            dates[row.account] = max(day, dates.get(row.account, day))
    for row in rows:
        if row.phase == "probe" and (row.account not in dates or date.fromisoformat(row.day) <= dates[row.account]):
            raise ValueError("probes require earlier enrollment days for the claimed account")
    if len({row.evidence for row in rows}) != 1:
        raise ValueError("synthetic and browser research recordings must be evaluated separately")
    return sorted(rows, key=lambda row: row.attempt_id), sha256(payload).hexdigest()


def assign(participants, seed):
    people = sorted(set(participants))
    if len(people) < 8:
        raise ValueError("at least 8 participants are needed to plan nonempty disjoint partitions")
    random.Random(seed).shuffle(people)
    test_count = max(2, len(people) // 5)
    validation_count = max(2, len(people) // 5)
    plan = {}
    for label, group in (
        ("test", people[:test_count]),
        ("validation", people[test_count:test_count + validation_count]),
        ("train", people[test_count + validation_count:]),
    ):
        plan.update(dict.fromkeys(group, label))
    return plan


def partition(rows, plan):
    groups = {name: [] for name in ("train", "validation", "test")}
    population = {person for row in rows for person in (row.typist, row.account)}
    if population != set(plan) or set(plan.values()) != set(groups):
        raise ValueError("split manifest must match participants and all three partitions")
    for row in rows:
        if plan[row.typist] != plan[row.account]:
            raise ValueError("typist and claimed account cross a partition boundary")
        groups[plan[row.typist]].append(row)
    for name, group in groups.items():
        counts = Counter((row.phase, row.typist == row.account) for row in group)
        if any(not counts[key] for key in (("enrollment", True), ("probe", True), ("probe", False))):
            raise ValueError(f"{name} needs enrollment, genuine probes and targeted impostors")
    return groups


def write_new(path, payload):
    with Path(path).open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, indent=2, allow_nan=False) + "\n")
