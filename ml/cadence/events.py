"""Wire format for one behavioral capture window. Timestamps are milliseconds from the window start.

Only timing and pointer geometry cross the wire. Key identities and typed characters never do.
"""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


EVENT_SCHEMA = "browser-timing-v1"
MAX_DURATION = 60_000
Millisecond = Annotated[float, Field(ge=0, le=MAX_DURATION, allow_inf_nan=False)]
UnitFloat = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class KeyTiming(StrictModel):
    start_ms: Millisecond
    end_ms: Millisecond

    @model_validator(mode="after")
    def ordered(self):
        if self.end_ms < self.start_ms:
            raise ValueError("invalid key interval")
        return self


class Pointer(StrictModel):
    at_ms: Millisecond
    x: UnitFloat
    y: UnitFloat
    kind: Literal["move", "press"]


class Recording(StrictModel):
    schema_version: Literal["browser-timing-v1"]
    keyboard: Annotated[list[KeyTiming], Field(max_length=384)]
    pointer: Annotated[list[Pointer], Field(max_length=1024)]
    # Script-dispatched (untrusted) input events the page saw during the window.
    # A non-zero count is suspicious; zero proves nothing, the client controls it.
    untrusted_events: Annotated[int, Field(ge=0, le=100_000)] = 0

    @model_validator(mode="after")
    def ordered(self):
        starts = [event.start_ms for event in self.keyboard]
        points = [event.at_ms for event in self.pointer]
        if any(a >= b for a, b in zip(starts, starts[1:])):
            raise ValueError("keyboard starts must be strictly increasing")
        if any(a >= b for a, b in zip(points, points[1:])):
            raise ValueError("pointer timestamps must be strictly increasing")
        return self

    def span_ms(self):
        times = [key.end_ms for key in self.keyboard] + [point.at_ms for point in self.pointer]
        return max(times) if times else 0.0
