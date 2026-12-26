"""Typed contracts for everything the model is allowed to return.

Every model reply is parsed into one of these models before the runtime acts on
it. A reply that does not fit is rejected and repaired once, then the run falls
back to a deterministic plan instead of guessing.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator


class SchemaError(RuntimeError):
    """Raised when a model reply cannot be coerced into its contract."""


class PlanStep(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    tool: str | None = None


class Plan(BaseModel):
    objective: str = Field(min_length=3, max_length=400)
    steps: list[PlanStep] = Field(min_length=1, max_length=8)


class ToolCall(BaseModel):
    tool: str = Field(min_length=1, max_length=40)
    args: dict = Field(default_factory=dict)


class Finding(BaseModel):
    claim: str = Field(min_length=3, max_length=600)
    source_url: str | None = None
    confidence: float = 0.5

    @field_validator("confidence")
    @classmethod
    def _clamp(cls, v: float) -> float:
        return max(0.0, min(1.0, float(v)))


class Brief(BaseModel):
    title: str = Field(min_length=3, max_length=160)
    summary: str = Field(min_length=10, max_length=2000)
    findings: list[Finding] = Field(default_factory=list, max_length=12)
    open_questions: list[str] = Field(default_factory=list, max_length=8)
    approvals_needed: list[str] = Field(default_factory=list, max_length=8)


class AgentAction(BaseModel):
    """One turn of the research loop: either call a tool or hand back a brief."""

    action: Literal["tool", "final"]
    tool: str | None = None
    args: dict = Field(default_factory=dict)
    brief: Brief | None = None
    reasoning: str = ""

    @field_validator("args")
    @classmethod
    def _args_are_json(cls, v: dict) -> dict:
        for key, value in v.items():
            if not isinstance(key, str):
                raise ValueError("argument names must be strings")
            if not isinstance(value, (str, int, float, bool, list, dict, type(None))):
                raise ValueError(f"argument {key} is not JSON")
        return v


def parse_action(payload: dict) -> AgentAction:
    try:
        return AgentAction.model_validate(payload)
    except Exception as exc:  # pydantic ValidationError and friends
        raise SchemaError(str(exc)) from exc


def parse_plan(payload: dict) -> Plan:
    try:
        return Plan.model_validate(payload)
    except Exception as exc:
        raise SchemaError(str(exc)) from exc


def parse_brief(payload: dict) -> Brief:
    try:
        return Brief.model_validate(payload)
    except Exception as exc:
        raise SchemaError(str(exc)) from exc
