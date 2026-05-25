"""
moon_baby — Data Models

Pydantic v2 models for all core entities. These are the canonical
data structures used throughout the application.

Install: pip install pydantic>=2.0
"""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from enum import Enum
from typing import Annotated, Literal, Optional, Union

from pydantic import BaseModel, Field, field_validator


# Mirrors the DB CHECK in members.email. Coarse format check — we don't pull
# in `email-validator` (Pydantic's EmailStr) because the dep would be the
# largest one in this file's transitive tree and the value is only ever
# used to address a Resend send. See ADR-0002.
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class PersonaTone(str, Enum):
    WARM_ENCOURAGING = "warm_encouraging"
    CLINICAL_PRECISE = "clinical_precise"
    FRIENDLY_CASUAL  = "friendly_casual"


class MemberRole(str, Enum):
    PARENT      = "parent"
    NANNY       = "nanny"
    GRANDPARENT = "grandparent"
    OTHER       = "other"


class EventType(str, Enum):
    FEED       = "feed"
    SLEEP      = "sleep"
    DIAPER     = "diaper"
    SUPPLEMENT = "supplement"  # migration 003


class FeedMethod(str, Enum):
    BREAST = "breast"
    BOTTLE = "bottle"
    SOLID  = "solid"


class FeedSide(str, Enum):
    LEFT  = "left"
    RIGHT = "right"
    BOTH  = "both"


class DiaperType(str, Enum):
    WET   = "wet"
    DIRTY = "dirty"
    BOTH  = "both"


class NewsletterFrequency(str, Enum):
    DAILY   = "daily"
    WEEKLY  = "weekly"
    MONTHLY = "monthly"
    NONE    = "none"


class NewsletterChannel(str, Enum):
    """
    Newsletter delivery channel for a family. Scope is newsletters only —
    detector messages, gap alerts, and memory-confirmation prompts always
    use Telegram because they need inline keyboards. See ADR-0002.
    """
    TELEGRAM = "telegram"
    EMAIL    = "email"
    BOTH     = "both"


class DailyDetail(str, Enum):
    """
    Daily-summary depth (email rendering only — Telegram stays brief).
    BRIEF = KPI cards + prose. DETAILED appends the per-type event list
    with member attribution. Migration 008.
    """
    BRIEF    = "brief"
    DETAILED = "detailed"


class FeedingMode(str, Enum):
    """
    How the baby is being fed. Captured at onboarding and used to:
    - Set context-appropriate parsing in the system prompt
    - Suggest relevant scheduled reminders (e.g. vitamin K for breastfed babies)
    - Tailor source-grounded recommendations (AAP guidance differs by feeding mode)
    """
    BREASTFEEDING_ONLY = "breastfeeding_only"
    BOTTLE_BREASTMILK  = "bottle_breastmilk"   # pumped breast milk in bottle
    COMBO              = "combo"                 # breast + formula mix
    FORMULA_ONLY       = "formula_only"


class ReminderType(str, Enum):
    """
    Pre-approved reminder types. Users select from this list — they cannot
    define arbitrary reminder logic. Structured schema, same as customization.
    """
    DAILY_SUMMARY      = "daily_summary"        # end-of-day log recap
    WEEKLY_NEWSLETTER  = "weekly_newsletter"     # full weekly digest
    MEDICATION         = "medication"            # vitamin K, vitamin D, prescriptions
    FEED_CHECK         = "feed_check"            # proactive gap alert (already in agent)
    CUSTOM             = "custom"                # future: founder-approved additions only


class ReminderFrequency(str, Enum):
    ONCE_DAILY   = "once_daily"
    TWICE_DAILY  = "twice_daily"
    WEEKLY       = "weekly"
    MONTHLY      = "monthly"


# ---------------------------------------------------------------------------
# Parsed event payloads
# These are stored as JSON in events.parsed_data
# ---------------------------------------------------------------------------

class FeedData(BaseModel):
    method:           FeedMethod
    side:             Optional[FeedSide]  = None   # only for breast
    duration_minutes: Optional[int]       = None
    volume_oz:        Optional[float]     = None   # only for bottle
    notes:            Optional[str]       = None


class SleepData(BaseModel):
    start_time:       Optional[datetime]  = None
    end_time:         Optional[datetime]  = None
    duration_minutes: Optional[int]       = None   # computed if both times known
    notes:            Optional[str]       = None


class DiaperData(BaseModel):
    diaper_type: DiaperType
    notes:       Optional[str] = None


ParsedEventData = Union[FeedData, SleepData, DiaperData]


# ---------------------------------------------------------------------------
# Core entities
# ---------------------------------------------------------------------------

def _new_id() -> str:
    return str(uuid.uuid4())


class Family(BaseModel):
    """
    The privacy boundary. All event and conversation data is scoped to family_id.
    One family = one baby + all caregivers.
    """
    family_id:            str               = Field(default_factory=_new_id)
    baby_name:            str
    baby_dob:             date
    agent_name:           str               = "Luna"
    persona_tone:         PersonaTone       = PersonaTone.WARM_ENCOURAGING
    preferred_sources:    list[str]         = Field(default_factory=lambda: ["AAP"])
    newsletter_frequency: NewsletterFrequency = NewsletterFrequency.WEEKLY
    newsletter_channel:   NewsletterChannel = NewsletterChannel.TELEGRAM
    daily_detail:         DailyDetail       = DailyDetail.BRIEF
    alert_threshold_hours: int              = 2
    feeding_mode:         FeedingMode       = FeedingMode.BREASTFEEDING_ONLY
    created_at:           datetime          = Field(default_factory=datetime.utcnow)
    updated_at:           datetime          = Field(default_factory=datetime.utcnow)

    @property
    def baby_age_weeks(self) -> int:
        return (date.today() - self.baby_dob).days // 7

    @property
    def baby_age_months(self) -> int:
        return self.baby_age_weeks // 4

    @field_validator("preferred_sources")
    @classmethod
    def sources_must_be_allowlisted(cls, v: list[str]) -> list[str]:
        ALLOWED = {"AAP", "TakeCareofBabies", "CDC"}
        invalid = [s for s in v if s not in ALLOWED]
        if invalid:
            raise ValueError(f"Unknown sources: {invalid}. Allowed: {ALLOWED}")
        return v


class Member(BaseModel):
    """
    An individual caregiver within a family. Each member has their own
    Telegram chat_id and conversation thread, but shares the family event store.

    Note: google_oauth_token is intentionally excluded from this model.
    It is stored encrypted in the DB and retrieved only when needed — never
    serialized to JSON or included in API responses.
    """
    member_id:  str        = Field(default_factory=_new_id)
    family_id:  str
    chat_id:    str                         # Telegram chat_id; the routing key
    name:       str
    email:      Optional[str] = None        # newsletter recipient; see ADR-0002
    role:       MemberRole = MemberRole.PARENT
    active:     bool       = True
    created_at: datetime   = Field(default_factory=datetime.utcnow)

    @field_validator("email")
    @classmethod
    def _normalize_and_validate_email(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        v = v.strip().lower()
        if not v:
            return None
        if not _EMAIL_RE.match(v):
            raise ValueError(f"Invalid email format: {v!r}")
        return v


class Event(BaseModel):
    """
    A logged baby event. Written to the family's shared event store with
    attribution to the specific member who logged it.
    """
    event_id:             str             = Field(default_factory=_new_id)
    family_id:            str
    logged_by_member_id:  str
    event_type:           EventType
    event_timestamp:      datetime        # when the event happened
    raw_transcript:       Optional[str]   = None  # purge after 90 days
    parsed_data:          ParsedEventData
    created_at:           datetime        = Field(default_factory=datetime.utcnow)


class ConversationMessage(BaseModel):
    """
    A single message in a member's conversation thread with the agent.
    Each member has their own thread; the agent reads from the shared
    event store for context — not from other members' conversations.
    """
    message_id: str                        = Field(default_factory=_new_id)
    family_id:  str
    member_id:  str
    role:       Literal["user", "assistant"]
    content:    str
    created_at: datetime                   = Field(default_factory=datetime.utcnow)


class ScheduledReminder(BaseModel):
    """
    A user-configured recurring reminder. Chosen from ReminderType enum —
    users never write custom cron logic. The dispatcher reads active reminders
    and fires them via the appropriate channel (Telegram message, email, etc.)
    """
    reminder_id:  str             = Field(default_factory=_new_id)
    family_id:    str
    reminder_type: ReminderType
    name:         str             # Human-readable: "Vitamin K drops", "Weekly digest"
    frequency:    ReminderFrequency
    time_of_day:  Optional[str]   = None  # "20:00" — HH:MM 24h
    day_of_week:  Optional[str]   = None  # "sunday" — for weekly reminders
    active:       bool            = True
    notes:        Optional[str]   = None  # "0.5ml oral drops with evening feed"
    created_at:   datetime        = Field(default_factory=datetime.utcnow)


class Newsletter(BaseModel):
    newsletter_id: str               = Field(default_factory=_new_id)
    family_id:     str
    frequency:     NewsletterFrequency
    period_start:  date
    period_end:    date
    content:       str               # generated markdown
    sent_at:       Optional[datetime] = None
    created_at:    datetime          = Field(default_factory=datetime.utcnow)


# ---------------------------------------------------------------------------
# API request / response models
# ---------------------------------------------------------------------------

class IncomingMessage(BaseModel):
    """
    Payload received by POST /message from the Telegram webhook.
    The chat_id is used to look up the member and family.
    """
    chat_id:             str
    text:                str
    telegram_message_id: Optional[int] = None


class AgentResponse(BaseModel):
    """
    Response returned by the agent handler back to the Telegram sender.
    """
    reply:        str
    event_logged: Optional[Event]  = None
    gap_alert:    Optional[str]    = None   # set if time-since-last-feed exceeded threshold


class ProvisionRequest(BaseModel):
    """
    Used by the provisioning script to create a new family + first member.
    """
    # Family fields
    baby_name:            str
    baby_dob:             date
    agent_name:           str              = "Luna"
    persona_tone:         PersonaTone      = PersonaTone.WARM_ENCOURAGING
    preferred_sources:    list[str]        = Field(default_factory=lambda: ["AAP"])
    newsletter_frequency: NewsletterFrequency = NewsletterFrequency.WEEKLY
    newsletter_channel:   NewsletterChannel = NewsletterChannel.TELEGRAM
    daily_detail:         DailyDetail       = DailyDetail.BRIEF
    alert_threshold_hours: int             = 2

    # Primary member fields
    member_name: str
    member_chat_id: str
    member_email: Optional[str] = None
    member_role: MemberRole = MemberRole.PARENT
