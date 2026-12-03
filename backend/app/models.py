from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base, utcnow

# User roles
CITIZEN = "citizen"
OPERATOR = "operator"
TEAM = "team"
ROLES = (CITIZEN, OPERATOR, TEAM)

# Incident statuses
STATUS_NEW = "new"
STATUS_ASSIGNED = "assigned"
STATUS_ACCEPTED = "accepted"
STATUS_ON_SCENE = "on_scene"
STATUS_RESOLVED = "resolved"
STATUS_FALSE = "false_report"
OPEN_STATUSES = (STATUS_NEW, STATUS_ASSIGNED, STATUS_ACCEPTED, STATUS_ON_SCENE)

# Witness answers
ANSWER_YES = "yes"
ANSWER_NO = "no"
ANSWER_UNSURE = "unsure"
ANSWERS = (ANSWER_YES, ANSWER_NO, ANSWER_UNSURE)

# Team statuses
TEAM_AVAILABLE = "available"
TEAM_BUSY = "busy"


class User(Base):
    """A person who logs in: a citizen, a 112 operator or a member of a response team."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str] = mapped_column(String(100))
    role: Mapped[str] = mapped_column(String(20), index=True)
    # Hidden reputation from 0 to 100. Never shown to the citizen.
    trust: Mapped[int] = mapped_column(Integer, default=50)
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    team: Mapped["Team | None"] = relationship(back_populates="members")


# Interface languages
LANGUAGES = ("bg", "en")


class UserSettings(Base):
    """A user's own settings. A user without a row has the defaults.

    A separate table, so the users table stays as it is in existing databases.
    """

    __tablename__ = "user_settings"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    # False: the citizen is never asked to confirm incidents nearby.
    witness_questions: Mapped[bool] = mapped_column(Boolean, default=True)
    language: Mapped[str] = mapped_column(String(5), default="bg")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Team(Base):
    """A response team (ambulance, fire crew or police patrol) with its current position."""

    __tablename__ = "teams"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(20), index=True)  # medical, fire or police
    lat: Mapped[float] = mapped_column(Float)
    lng: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(20), default=TEAM_AVAILABLE)
    # Plain number, not a foreign key, to avoid a circular reference with incidents.
    current_incident_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    members: Mapped[list["User"]] = relationship(back_populates="team")


class Incident(Base):
    """One real-world event. Several citizen reports about the same event are grouped here."""

    __tablename__ = "incidents"

    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20), default=STATUS_NEW, index=True)
    lat: Mapped[float] = mapped_column(Float)
    lng: Mapped[float] = mapped_column(Float)
    people_affected: Mapped[int] = mapped_column(Integer, default=0)
    has_photo: Mapped[bool] = mapped_column(Boolean, default=False)
    reports_count: Mapped[int] = mapped_column(Integer, default=1)
    witness_yes: Mapped[int] = mapped_column(Integer, default=0)
    witness_no: Mapped[int] = mapped_column(Integer, default=0)
    witness_unsure: Mapped[int] = mapped_column(Integer, default=0)
    assigned_team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_report_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    first_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    reports: Mapped[list["Report"]] = relationship(
        back_populates="incident", order_by="Report.id"
    )
    witness_requests: Mapped[list["WitnessRequest"]] = relationship(back_populates="incident")
    events: Mapped[list["IncidentEvent"]] = relationship(
        back_populates="incident", order_by="IncidentEvent.id"
    )
    assigned_team: Mapped["Team | None"] = relationship()


class Report(Base):
    """A single signal sent by one citizen. It always belongs to an incident."""

    __tablename__ = "reports"

    id: Mapped[int] = mapped_column(primary_key=True)
    incident_id: Mapped[int] = mapped_column(ForeignKey("incidents.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    type: Mapped[str] = mapped_column(String(30))
    lat: Mapped[float] = mapped_column(Float)
    lng: Mapped[float] = mapped_column(Float)
    description: Mapped[str] = mapped_column(Text, default="")
    people_affected: Mapped[int] = mapped_column(Integer, default=0)
    photo: Mapped[str | None] = mapped_column(String(255), nullable=True)  # file name in uploads
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    incident: Mapped["Incident"] = relationship(back_populates="reports")
    user: Mapped["User"] = relationship()
    photo_check: Mapped["PhotoCheck | None"] = relationship(
        primaryjoin="foreign(Report.photo) == PhotoCheck.name", viewonly=True
    )
    photo_analysis: Mapped["PhotoAnalysis | None"] = relationship(
        primaryjoin="foreign(Report.photo) == PhotoAnalysis.name", viewonly=True
    )
    photo_origin: Mapped["PhotoOrigin | None"] = relationship(
        primaryjoin="foreign(Report.photo) == PhotoOrigin.name", viewonly=True
    )


class WitnessRequest(Base):
    """A question sent to a citizen near an incident: "Do you see this happening?"."""

    __tablename__ = "witness_requests"
    __table_args__ = (UniqueConstraint("incident_id", "user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    incident_id: Mapped[int] = mapped_column(ForeignKey("incidents.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    distance_m: Mapped[float] = mapped_column(Float)
    asked_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    answer: Mapped[str | None] = mapped_column(String(10), nullable=True)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    photo: Mapped[str | None] = mapped_column(String(255), nullable=True)

    incident: Mapped["Incident"] = relationship(back_populates="witness_requests")
    user: Mapped["User"] = relationship()
    photo_check: Mapped["PhotoCheck | None"] = relationship(
        primaryjoin="foreign(WitnessRequest.photo) == PhotoCheck.name", viewonly=True
    )
    photo_analysis: Mapped["PhotoAnalysis | None"] = relationship(
        primaryjoin="foreign(WitnessRequest.photo) == PhotoAnalysis.name", viewonly=True
    )
    photo_origin: Mapped["PhotoOrigin | None"] = relationship(
        primaryjoin="foreign(WitnessRequest.photo) == PhotoOrigin.name", viewonly=True
    )


class PhotoCheck(Base):
    """What the photo check found for one saved photo (see services/photo_check).

    The photo itself is stored without metadata; only these signals and the hash are kept.
    """

    __tablename__ = "photo_checks"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True)  # file name in uploads
    level: Mapped[str] = mapped_column(String(10))  # ok, check or warning
    reasons: Mapped[str] = mapped_column(Text, default="[]")  # JSON list of texts
    phash: Mapped[str] = mapped_column(String(16), default="")  # difference hash, 16 hex digits
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PhotoAnalysis(Base):
    """What our trained classifier saw on one saved photo (see services/photo_model).

    A hint for the operator: it never changes the urgency or rejects a report.
    """

    __tablename__ = "photo_analyses"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True)  # file name in uploads
    label: Mapped[str] = mapped_column(String(20))  # fire, accident or normal
    confidence: Mapped[float] = mapped_column(Float)  # 0 to 1
    # True / False when the photo confirms / contradicts the report type, None when not sure
    # or when this report type is not compared.
    matches: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    description: Mapped[str] = mapped_column(String(200))  # for example "снимката показва пожар"
    model: Mapped[str] = mapped_column(String(200))  # Hugging Face model id
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PhotoOrigin(Base):
    """Where one saved photo probably comes from: our real-vs-AI model combined with the photo
    check (see services/photo_origin). Only the result is kept, never the original photo.

    A hint for the operator: it never changes the urgency or rejects a report.
    """

    __tablename__ = "photo_origins"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True)  # file name in uploads
    label: Mapped[str] = mapped_column(String(20))  # the model's answer: real or ai
    confidence: Mapped[float] = mapped_column(Float)  # 0 to 1, of that answer
    level: Mapped[str] = mapped_column(String(10))  # combined level: ok, check or warning
    text: Mapped[str] = mapped_column(String(500))  # the combined line, with the reasons
    model: Mapped[str] = mapped_column(String(200))  # Hugging Face model id
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class GuideAnalysis(Base):
    """One analysis of an incident by the situation guide (see services/guide).

    situations is a JSON list of situation keys; facts is a JSON object question key -> answer
    key. Steps, flags and open questions are worked out from these, the citizen's answers
    (GuideQuestion) and the fixed list.
    """

    __tablename__ = "guide_analyses"

    id: Mapped[int] = mapped_column(primary_key=True)
    incident_id: Mapped[int] = mapped_column(ForeignKey("incidents.id"), index=True)
    report_id: Mapped[int | None] = mapped_column(ForeignKey("reports.id"), nullable=True)
    source: Mapped[str] = mapped_column(String(10))  # rules or model
    situations: Mapped[str] = mapped_column(Text, default="[]")
    facts: Mapped[str] = mapped_column(Text, default="{}")
    # Question keys that still need an answer (JSON list); for the model, the ones it picked.
    missing_questions: Mapped[str] = mapped_column(Text, default="[]")
    summary: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class GuideQuestion(Base):
    """A follow-up question the operator sent to the person who reported, and the answer."""

    __tablename__ = "guide_questions"

    id: Mapped[int] = mapped_column(primary_key=True)
    incident_id: Mapped[int] = mapped_column(ForeignKey("incidents.id"), index=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("reports.id"), index=True)
    key: Mapped[str] = mapped_column(String(50))  # question key in the list
    text: Mapped[str] = mapped_column(String(300))  # the question as sent
    asked_by: Mapped[int] = mapped_column(ForeignKey("users.id"))  # the operator
    asked_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    answer: Mapped[str | None] = mapped_column(String(20), nullable=True)  # option key
    answer_text: Mapped[str] = mapped_column(String(200), default="")
    answered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    report: Mapped["Report"] = relationship()


class GuideMessage(Base):
    """One line in the chat behind the situation guide (see services/guide_chat).

    Each report has its own chat between the person who reported, the automatic assistant and
    the 112 operator. Answers given here are also stored as GuideQuestion rows, so the analysis,
    the flags and the operator's guide view work the same way as before.
    """

    __tablename__ = "guide_messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    incident_id: Mapped[int] = mapped_column(ForeignKey("incidents.id"), index=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("reports.id"), index=True)
    role: Mapped[str] = mapped_column(String(10))  # assistant, citizen or operator
    kind: Mapped[str] = mapped_column(String(10))  # text, steps, question, answer or notice
    text: Mapped[str] = mapped_column(String(500))
    question_key: Mapped[str | None] = mapped_column(String(50), nullable=True)
    options: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON list of {key, label}
    steps: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON list of texts
    author_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    # "model" when the local language model understood (or wrote) it; None for the rules.
    understood_by: Mapped[str | None] = mapped_column(String(10), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class IncidentEvent(Base):
    """One line in an incident's history, shown to the operator."""

    __tablename__ = "incident_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    incident_id: Mapped[int] = mapped_column(ForeignKey("incidents.id"), index=True)
    text: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    incident: Mapped["Incident"] = relationship(back_populates="events")


class PushSubscription(Base):
    """A browser where a citizen allowed notifications for witness questions.

    Only the push service address and the browser's encryption keys are stored, never a location.
    """

    __tablename__ = "push_subscriptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    # One row per browser: the push service gives each browser its own address.
    endpoint: Mapped[str] = mapped_column(String(1000), unique=True)
    p256dh: Mapped[str] = mapped_column(String(200))
    auth: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
