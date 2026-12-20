from typing import Literal

from pydantic import BaseModel, Field


class Report(BaseModel):
    species: Literal["dog", "cat", "other"]
    area: str = Field(min_length=2, max_length=100)
    count: int = Field(ge=1, le=100)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    requested_help: Literal["shelter_kit", "bedding", "food_water", "welfare_check", "unsure"] = "unsure"
    observations: str = Field(default="", max_length=1000)
    flags: list[Literal["exposed", "wet", "no_shelter", "needs_human_review"]] = Field(default_factory=list)


class Review(BaseModel):
    status: Literal["approved", "duplicate", "invalid"]


class CaseRef(BaseModel):
    case_id: str


class Completion(BaseModel):
    notes: str = Field(min_length=1, max_length=1000)

class Coordinates(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class VolunteerProfile(Coordinates):
    display_name: str = Field(min_length=2, max_length=80)
    available: bool = True
    contact: str = Field(default="", max_length=120, pattern=r"^(|[+]?[0-9 ()-]{7,24}|[^\s@<>]+@[^\s@<>]+[.][^\s@<>]+)$")
    share_contact: bool = False

class Signup(BaseModel):
    username: str = Field(min_length=3, max_length=50, pattern=r"^[a-zA-Z0-9_.-]+$")
    email: str = Field(max_length=254, pattern=r"^[^\s@<>]+@[^\s@<>]+[.][^\s@<>]+$")
    password: str = Field(min_length=8, max_length=256)


class ConfirmSignup(BaseModel):
    username: str = Field(min_length=3, max_length=50, pattern=r"^[a-zA-Z0-9_.-]+$")
    code: str = Field(pattern=r"^[0-9]{6}$")


class EmailLogin(BaseModel):
    email: str = Field(max_length=254, pattern=r"^[^\s@<>]+@[^\s@<>]+[.][^\s@<>]+$")
    password: str = Field(min_length=1, max_length=256)
