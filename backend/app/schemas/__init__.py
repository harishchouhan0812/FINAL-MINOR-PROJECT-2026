from pydantic import BaseModel, EmailStr, Field


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8)
    full_name: str
    student_code: str
    department_id: int
    semester: int
    career_path_id: int | None = None


class InsightStatusRequest(BaseModel):
    status: str


class InsightChallengeRequest(BaseModel):
    reason: str = Field(min_length=8)


class GoalCreateRequest(BaseModel):
    title: str
    description: str | None = None
    deadline: str | None = None
    insight_id: int | None = None
    subject_id: int | None = None
    metric_type: str | None = None
    baseline_value: float | None = None
    target_value: float | None = None
    target_unit: str | None = None
    tasks: list[str] = []


class GoalUpdateRequest(BaseModel):
    title: str | None = None
    description: str | None = None
    status: str | None = None
    deadline: str | None = None
    target_value: float | None = None


class MentorChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class DiagnosticStartRequest(BaseModel):
    subject_id: int
    topic_id: int | None = None


class DiagnosticSubmitRequest(BaseModel):
    attempt_id: int
    answers: dict[int, str]


class SkillItem(BaseModel):
    skill_name: str = Field(min_length=1, max_length=120)
    self_level: int = Field(default=1, ge=1, le=5)


class ProfileUpdateRequest(BaseModel):
    bio: str | None = Field(default=None, max_length=1000)
    personal_goals_text: str | None = Field(default=None, max_length=2000)
    career_path_id: int | None = None
    semester: int | None = Field(default=None, ge=1, le=8)
    skills: list[SkillItem] | None = None
