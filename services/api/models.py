from typing import Literal

from pydantic import BaseModel, Field


class Report(BaseModel):
    species: Literal["dog", "cat", "other"]
    area: str = Field(min_length=2, max_length=100)
    count: int = Field(ge=1, le=100)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    observations: str = Field(default="", max_length=1000)
    flags: list[Literal["exposed", "wet", "no_shelter", "needs_human_review"]] = Field(default_factory=list)


class Review(BaseModel):
    status: Literal["approved", "duplicate", "invalid"]


class CaseRef(BaseModel):
    case_id: str


class Completion(BaseModel):
    notes: str = Field(min_length=1, max_length=1000)
