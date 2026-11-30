"""Bounded, checkpointed workflow. Deployments supply all I/O ports."""

import asyncio
import operator
from collections.abc import Awaitable, Callable
from typing import Annotated, Literal, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Send, interrupt
from pydantic import BaseModel, ConfigDict, Field, JsonValue

FaultStage = Literal["plan", "read", "respond"]


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation: str = Field(min_length=1, max_length=120)
    arguments: dict[str, JsonValue] = Field(default_factory=dict, max_length=30)
    task: str = Field(default="", max_length=500)
    page_key: str | None = Field(default=None, max_length=160)


class ProposedWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation: str = Field(min_length=1, max_length=120)
    arguments: dict[str, JsonValue] = Field(max_length=30)
    page_key: str | None = Field(default=None, max_length=160)


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    calls: list[Candidate] = Field(default_factory=list, max_length=3)
    clarification: str = Field(default="", max_length=500)
    write: ProposedWrite | None = None


class ChildAssignment(TypedDict):
    message: str
    candidate: dict[str, JsonValue]
    child_id: str
    verifying: bool
    previous_fault: str | None


class ChildOutcome(TypedDict, total=False):
    evidence: dict[str, JsonValue]
    fault: str
    retryable: bool


class State(TypedDict, total=False):
    message: str
    plan: dict[str, JsonValue]
    evidence: list[dict[str, JsonValue]]
    response: str
    error: str
    attempts: int
    fault_stage: FaultStage
    fault_cycle: int
    verifying: bool
    decision: str
    receipt: dict[str, JsonValue]
    plan_revision: int
    children: Annotated[dict[str, ChildOutcome], operator.or_]


PlanStep = Callable[[str], Awaitable[Plan]]
ChildStep = Callable[[str, Candidate, str, str | None], Awaitable[dict[str, JsonValue]]]
AnswerStep = Callable[[str, list[dict[str, JsonValue]]], Awaitable[str]]
FaultStep = Callable[[str, FaultStage, int, bool], Awaitable[bool]]
VerifyStep = Callable[[int], Awaitable[None]]
RECOVERY_STEP_TIMEOUT = 20


class RecoverableAgentError(Exception):
    def __init__(self, code: str, *, retryable: bool = False):
        super().__init__(code)
        self.code = code
        self.retryable = retryable


def build_graph(
    *,
    plan: PlanStep,
    read: ChildStep,
    answer: AnswerStep,
    report_fault: FaultStep,
    verify_recovery: VerifyStep,
    saver: BaseCheckpointSaver[int],
) -> CompiledStateGraph[State, None, State, State]:
    def issue(stage: FaultStage, code: str, retryable: bool) -> State:
        return {
            "error": code,
            "fault_stage": stage,
            "decision": "retry" if retryable else "pause",
        }

    async def verified(state: State, stage: FaultStage) -> State:
        if state.get("verifying") and state.get("fault_stage") == stage:
            await verify_recovery(state["fault_cycle"])
            return {"verifying": False}
        return {}

    async def prepare(state: State) -> State:
        attempts = state.get("attempts", 0) + 1
        try:
            async with asyncio.timeout(
                RECOVERY_STEP_TIMEOUT if state.get("verifying") else None
            ):
                result = await plan(state["message"])
        except RecoverableAgentError as exc:
            return {"attempts": attempts, **issue("plan", exc.code, exc.retryable)}
        except TimeoutError:
            return {"attempts": attempts, **issue("plan", "recovery_timeout", True)}
        return {
            **await verified(state, "plan"),
            "attempts": attempts,
            "plan": result.model_dump(mode="json"),
            "plan_revision": state.get("plan_revision", 0) + 1,
            "error": "",
            "decision": "",
        }

    def dispatch_reads(state: State) -> State:
        # Keep the existing read node name for in-flight checkpoints.
        return {}

    def child_assignments(state: State) -> list[Send] | Literal["collect"]:
        calls = Plan.model_validate(state["plan"]).calls
        revision = state.get("plan_revision", 0)
        children = state.get("children", {})
        tasks = []
        for index, call in enumerate(calls, start=1):
            child_id = f"{revision}-{index}"
            previous = children.get(child_id, {})
            if "evidence" in previous:
                continue
            tasks.append(Send("child", ChildAssignment(
                message=state["message"],
                candidate=call.model_dump(mode="json"),
                child_id=child_id,
                verifying=state.get("verifying", False),
                previous_fault=previous.get("fault"),
            )))
        return tasks or "collect"

    async def execute_child(state: ChildAssignment) -> State:
        child_id = state["child_id"]
        try:
            async with asyncio.timeout(
                RECOVERY_STEP_TIMEOUT if state.get("verifying") else None
            ):
                outcome: ChildOutcome = {"evidence": await read(
                    state["message"], Candidate.model_validate(state["candidate"]),
                    child_id, state.get("previous_fault"),
                )}
        except RecoverableAgentError as exc:
            outcome = {"fault": exc.code, "retryable": exc.retryable}
        except TimeoutError:
            outcome = {"fault": "recovery_timeout", "retryable": True}
        return {"children": {child_id: outcome}}

    async def collect_reads(state: State) -> State:
        calls = Plan.model_validate(state["plan"]).calls
        children = state.get("children", {})
        revision = state.get("plan_revision", 0)
        evidence = []
        faults = []
        for index in range(1, len(calls) + 1):
            outcome = children[f"{revision}-{index}"]
            if "evidence" in outcome:
                evidence.append(outcome["evidence"])
            else:
                faults.append(outcome)
        if faults:
            fault = next(
                (item for item in faults if not item.get("retryable")), faults[0]
            )
            return {
                "evidence": evidence,
                **issue("read", fault["fault"], fault.get("retryable", False)),
            }
        return {"evidence": evidence, **await verified(state, "read")}

    async def respond(state: State) -> State:
        clarification = Plan.model_validate(state["plan"]).clarification
        if clarification:
            return {"response": clarification}
        try:
            async with asyncio.timeout(
                RECOVERY_STEP_TIMEOUT if state.get("verifying") else None
            ):
                response = await answer(state["message"], state.get("evidence", []))
        except RecoverableAgentError as exc:
            return issue("respond", exc.code, exc.retryable)
        except TimeoutError:
            return issue("respond", "recovery_timeout", True)
        return {"response": response, **await verified(state, "respond")}

    async def recover(state: State) -> State:
        cycle = state.get("fault_cycle", 0) + 1
        retry = await report_fault(
            state["error"], state.get("fault_stage", "plan"), cycle,
            state["decision"] == "retry",
        )
        return {"fault_cycle": cycle, "decision": "retry" if retry else "pause"}

    def wait_for_input(state: State) -> State:
        decision = interrupt({"kind": "recovery", "reason": state["error"]})
        if decision == "retry":
            return {"decision": "retry"}
        return {"decision": "cancel"}

    def retry_step(state: State) -> State:
        return {"error": "", "verifying": bool(state.get("fault_cycle"))}

    def after_plan(state: State) -> Literal["recover", "respond", "read", "__end__"]:
        if state.get("error"):
            return "recover"
        planned = Plan.model_validate(state["plan"])
        if planned.write is not None:
            return "__end__"
        return "respond" if planned.clarification else "read"

    def after_read(state: State) -> Literal["recover", "respond"]:
        return "recover" if state.get("error") else "respond"

    def after_response(state: State) -> Literal["recover", "__end__"]:
        return "recover" if state.get("error") else "__end__"

    def after_recovery(state: State) -> Literal["retry", "wait"]:
        return "retry" if state["decision"] == "retry" else "wait"

    def after_input(state: State) -> Literal["retry", "__end__"]:
        return "retry" if state["decision"] == "retry" else "__end__"

    def retry_stage(state: State) -> FaultStage:
        return state.get("fault_stage", "plan")

    graph: StateGraph[State, None, State, State] = StateGraph(State)
    graph.add_node("plan", prepare)
    graph.add_node("read", dispatch_reads)
    graph.add_node("child", execute_child, input_schema=ChildAssignment)
    graph.add_node("collect", collect_reads)
    graph.add_node("respond", respond)
    graph.add_node("recover", recover)
    graph.add_node("wait", wait_for_input)
    graph.add_node("retry", retry_step)
    graph.add_edge(START, "plan")
    graph.add_conditional_edges("plan", after_plan)
    graph.add_conditional_edges("read", child_assignments, ["child", "collect"])
    graph.add_edge("child", "collect")
    graph.add_conditional_edges("collect", after_read)
    graph.add_conditional_edges("respond", after_response)
    graph.add_conditional_edges("recover", after_recovery)
    graph.add_conditional_edges("wait", after_input)
    graph.add_conditional_edges("retry", retry_stage)
    return graph.compile(checkpointer=saver)
