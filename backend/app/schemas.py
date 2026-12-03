"""Request and response shapes for the API."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class LoginIn(BaseModel):
    username: str = Field(min_length=3, max_length=50)
    password: str = Field(min_length=6, max_length=100)


class RegisterIn(LoginIn):
    full_name: str = Field(min_length=2, max_length=100)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    full_name: str
    role: str
    team_id: int | None


class SettingsIn(BaseModel):
    """A change to the user's settings; a field left out stays as it is."""

    witness_questions: bool | None = None
    language: Literal["bg", "en"] | None = None


class PasswordIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=100)
    # The length is checked in the endpoint, so the message is in Bulgarian.
    new_password: str = Field(min_length=1, max_length=100)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class AssignIn(BaseModel):
    team_id: int


class TeamStatusIn(BaseModel):
    status: Literal["accepted", "on_scene", "resolved"]


class PushKeys(BaseModel):
    """The browser's keys for encrypting the notification."""

    p256dh: str = Field(min_length=1, max_length=200)
    auth: str = Field(min_length=1, max_length=100)


class PushSubscriptionIn(BaseModel):
    """What the browser's pushManager.subscribe() returns (subscription.toJSON())."""

    endpoint: str = Field(min_length=1, max_length=1000)
    keys: PushKeys


class PushUnsubscribeIn(BaseModel):
    endpoint: str = Field(min_length=1, max_length=1000)


class GuideAskIn(BaseModel):
    """The operator sends one follow-up question from the guide's list."""

    key: str = Field(min_length=1, max_length=50)
    # Which report's sender gets the question; the newest report when left out.
    report_id: int | None = None


class GuideAnswerIn(BaseModel):
    """The citizen's answer to a follow-up question."""

    answer: str = Field(min_length=1, max_length=20)
    text: str = Field("", max_length=200)


class ChatIn(BaseModel):
    """A citizen's message in the guide chat: a tap on an answer, or free text."""

    question_key: str | None = Field(None, min_length=1, max_length=50)
    option: str | None = Field(None, min_length=1, max_length=20)
    text: str | None = Field(None, max_length=500)

    @model_validator(mode="after")
    def _tap_or_text(self) -> "ChatIn":
        tap = self.question_key is not None or self.option is not None
        has_text = bool(self.text and self.text.strip())
        if tap and (self.question_key is None or self.option is None):
            raise ValueError("A tap needs both question_key and option")
        if tap == has_text:
            raise ValueError("Send either question_key and option, or text")
        return self


class OperatorChatIn(BaseModel):
    """A free message from the operator to the person who sent one report."""

    report_id: int
    text: str = Field(min_length=1, max_length=300)
