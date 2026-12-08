from pydantic import BaseModel, ConfigDict, Field
from typing import Any, Optional, List
from datetime import datetime
from uuid import UUID

from app.schemas.structured_output import ControversyOutput, EvidenceFields, MinutesOutput, TodoOutput


class MeetingCreate(BaseModel):
    title: str
    description: Optional[str] = None
    organizer_name: Optional[str] = None
    department: Optional[str] = None
    meeting_type: str = "general"
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    location: Optional[str] = None
    participants: Optional[str] = None
    raw_transcript: Optional[str] = None


class MeetingUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    organizer_name: Optional[str] = Field(default=None, max_length=64)
    department: Optional[str] = Field(default=None, max_length=64)
    meeting_type: Optional[str] = Field(default=None, max_length=32)
    status: Optional[str] = None
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    location: Optional[str] = None
    participants: Optional[str] = None
    raw_transcript: Optional[str] = None
    summary: Optional[str] = None
    minutes: Optional[str] = None
    keywords: Optional[str] = None


class MeetingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    description: Optional[str]
    organizer_id: Optional[int]
    organizer_name: Optional[str]
    department: Optional[str]
    meeting_type: Optional[str] = None
    status: Optional[str] = None
    start_time: Optional[datetime]
    end_time: Optional[datetime]
    duration_minutes: Optional[int]
    location: Optional[str]
    participants: Optional[str]
    raw_transcript: Optional[str] = None
    transcript_status: Optional[str] = None
    transcript_revision: int = 0
    transcript_metadata: Optional[dict[str, Any]] = None
    summary: Optional[str]
    minutes: Optional[str]
    keywords: Optional[str]
    created_at: datetime
    updated_at: datetime
    can_edit: bool = False


class MeetingConstraintOutput(EvidenceFields):
    content: str = Field(min_length=1, max_length=2000)


class MeetingDraftOutput(BaseModel):
    minutes: MinutesOutput
    todos: list[TodoOutput] = Field(max_length=50)
    constraints: list[MeetingConstraintOutput] = Field(max_length=50)
    controversies: list[ControversyOutput] = Field(max_length=50)


class MeetingDraftSave(MeetingDraftOutput):
    draft_id: UUID
    evidence_version: str = Field(pattern=r"^[a-f0-9]{64}$")
    evidence_limited: bool = False


class SavedConstraintEdit(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    content: str = Field(min_length=1, max_length=2000)


class SavedControversyEdit(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    topic: str = Field(min_length=1, max_length=2000)
    description: str = Field(default="", max_length=4000)
    resolved: bool = False


class MeetingResultEdit(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    expected_updated_at: datetime
    minutes: str = Field(min_length=1, max_length=20000)
    constraints: list[SavedConstraintEdit] = Field(max_length=50)
    controversies: list[SavedControversyEdit] = Field(max_length=50)

class SpeechRecordCreate(BaseModel):
    speaker_name: str = Field(min_length=1, max_length=64)
    content: str = Field(min_length=1)
    start_time_offset: Optional[float] = None
    end_time_offset: Optional[float] = None
    sequence: Optional[int] = None


class SpeechRecordUpdate(BaseModel):
    speaker_name: Optional[str] = None
    content: Optional[str] = None
    start_time_offset: Optional[float] = None
    end_time_offset: Optional[float] = None
    sequence: Optional[int] = None
    sentiment: Optional[str] = None
    is_key_point: Optional[int] = None


class SpeechRecordOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    meeting_id: int
    speaker_name: str
    content: str
    start_time_offset: Optional[float]
    end_time_offset: Optional[float]
    sequence: Optional[int]
    sentiment: Optional[str]
    is_key_point: Optional[int] = None
    source_type: Optional[str] = None
    source_task_id: Optional[str] = None
    security_status: Optional[str] = None
    security_reason: Optional[str] = None
    content_sha256: Optional[str] = None
    created_at: datetime
