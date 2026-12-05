"""Team actions available to the local workbench user."""
from pydantic import BaseModel, Field

from .errors import HarnessError


class TeamInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    role_ids: list[str] = Field(default_factory=lambda: ["product-manager", "planner", "coding", "reviewer", "challenger"],
                                max_length=40)
    role_profiles: dict[str, str] = Field(default_factory=dict, max_length=5)


class AssignmentInput(BaseModel):
    from_session: str
    to_session: str
    prompt: str = Field(min_length=1, max_length=16000)
    follow_up_of: str | None = None


class TeamMessageInput(BaseModel):
    from_session: str
    to_session: str | None = None
    content: str = Field(min_length=1, max_length=8000)


class PlanSelection(BaseModel):
    plan_id: str


class RoleSelection(BaseModel):
    role_id: str = Field(min_length=1, max_length=100)


class CandidateSelection(BaseModel):
    task_id: str


def register_team_routes(app, manager):
    teams = manager.teams

    @app.get("/api/teams")
    async def list_teams(roster: bool = False):
        return teams.list(roster)

    @app.post("/api/teams")
    async def create_team(value: TeamInput):
        return teams.create(value.name, value.role_ids, value.role_profiles)

    @app.get("/api/teams/activity")
    def team_activity(workspace: str | None = None):
        return teams.activity(workspace)

    @app.get("/api/teams/{team_id}")
    async def team(team_id: str, task_id: str | None = None):
        return teams.board(team_id, task_id)

    @app.post("/api/teams/{team_id}/tasks")
    async def delegate(team_id: str, value: AssignmentInput):
        return teams.dispatch(team_id, **value.model_dump())

    @app.get("/api/teams/{team_id}/tasks/{task_id}")
    async def task(team_id: str, task_id: str):
        teams.access(team_id)
        return teams.task(team_id, task_id)

    @app.post("/api/teams/{team_id}/messages")
    async def message(team_id: str, value: TeamMessageInput):
        return teams.message(team_id, **value.model_dump())

    @app.get("/api/teams/{team_id}/members/{session_id}/chat")
    async def member_chat(team_id: str, session_id: str):
        return teams.read_chat(team_id, session_id)

    @app.post("/api/teams/{team_id}/members")
    async def add_member(team_id: str, value: RoleSelection):
        return teams.add_member(team_id, value.role_id)

    @app.post("/api/teams/{team_id}/plan/approve")
    async def approve_plan(team_id: str, value: PlanSelection):
        return await teams.approve_plan(team_id, value.plan_id)

    @app.post("/api/teams/{team_id}/release")
    async def release(team_id: str, value: CandidateSelection | None = None):
        if value:
            return await teams.release(team_id, value.task_id)
        tasks = teams.board(team_id)["tasks"]
        for record in tasks:
            if record["role_id"] == "coding" and record["status"] == "completed":
                return await teams.release(team_id, record["id"])
        raise HarnessError("coding_required", "Choose a completed Coding task to prepare a local candidate.", "team")
