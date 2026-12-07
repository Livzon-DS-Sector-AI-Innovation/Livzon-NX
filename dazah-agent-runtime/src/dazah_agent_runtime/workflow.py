"""Bounded, checkpointed workflow. Deployments supply all I/O ports."""

import asyncio
import operator
from collections.abc import Awaitable, Callable
from typing import Annotated, Literal, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Send, interrupt
from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints

FaultStage = Literal["plan", "read", "respond"]
MAX_PRIMARY_STEPS = 3
MAX_SUPPLEMENTAL_STEPS = 3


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

    calls: list[Candidate] = Field(default_factory=list, max_length=MAX_PRIMARY_STEPS)
    clarification: str = Field(default="", max_length=500)
    write: ProposedWrite | None = None


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["answer", "ask", "query", "continue"] = "answer"
    gap: Literal[
        "none", "source", "scope", "identifier", "comparison", "coverage",
        "parameters", "conflict", "execution",
    ] = "none"
    call: Candidate | None = None
    rejection: Literal["tool_denied"] | None = None
    question: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=3, max_length=220,
            pattern=r"^[^\r\n]+$",
        ),
    ] | None = None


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
    query_input: dict[str, JsonValue]


class QueryAttempt(TypedDict):
    step_id: str
    operation: str
    task: str
    query_input: dict[str, JsonValue]
    outcome: dict[str, JsonValue]
    gap: str | None


class StepReview(TypedDict):
    action: str
    gap: str


class ReviewInput(TypedDict):
    evidence: list[dict[str, JsonValue]]
    attempts: list[QueryAttempt]
    pending: list[Candidate]
    remaining: int
    checks: dict[str, StepReview]


class SteeringInstruction(TypedDict):
    sequence: int
    text: str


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
    review: dict[str, JsonValue]
    supplement: dict[str, JsonValue]
    supplemental_attempts: list[QueryAttempt]
    attempts_in_order: list[str]
    step_reviews: dict[str, StepReview]
    steering: list[SteeringInstruction]
    replan: bool


PlanStep = Callable[[str], Awaitable[Plan]]
ChildStep = Callable[[str, Candidate, str, str | None], Awaitable[dict[str, JsonValue]]]
AnswerStep = Callable[[str, list[dict[str, JsonValue]]], Awaitable[str]]
FaultStep = Callable[[str, FaultStage, int, bool], Awaitable[bool]]
VerifyStep = Callable[[int], Awaitable[None]]
PlanReadyStep = Callable[[Plan, int], Awaitable[None]]
ReviewStep = Callable[[str, ReviewInput], Awaitable[Review]]
SupplementStep = Callable[
    [str, Review, ReviewInput, str], Awaitable[dict[str, JsonValue]]
]
ReviewedAnswerStep = Callable[
    [str, ReviewInput, Review], Awaitable[str]
]
SteeringStep = Callable[[int, bool, bool], Awaitable[SteeringInstruction | None]]
SteeredPlanStep = Callable[[str, int], Awaitable[Plan]]
RECOVERY_STEP_TIMEOUT = 20


class RecoverableAgentError(Exception):
    def __init__(
        self, code: str, *, retryable: bool = False,
        query_input: dict[str, JsonValue] | None = None,
    ):
        super().__init__(code)
        self.code = code
        self.retryable = retryable
        self.query_input = query_input or {}


def build_graph(
    *,
    plan: PlanStep,
    read: ChildStep,
    answer: AnswerStep,
    report_fault: FaultStep,
    verify_recovery: VerifyStep,
    saver: BaseCheckpointSaver[int],
    plan_ready: PlanReadyStep | None = None,
    review: ReviewStep | None = None,
    supplement: SupplementStep | None = None,
    reviewed_answer: ReviewedAnswerStep | None = None,
    steering_boundary: SteeringStep | None = None,
    steered_plan: SteeredPlanStep | None = None,
) -> CompiledStateGraph[State, None, State, State]:
    def request_text(state: State) -> str:
        if not (instructions := state.get("steering")):
            return state["message"]
        text = "\n".join(f"{index}. {item['text']}" for index, item in enumerate(
            instructions, start=1,
        ))
        return (
            f"{state['message']}\n\n本次任务的补充只读要求（较新的补充优先）\n{text}"
        )

    async def apply_steering(
        state: State, *, open_window: bool = False, close_window: bool = False,
    ) -> State:
        if steering_boundary is None or steered_plan is None:
            return {}
        previous = state.get("steering", [])
        sequence = previous[-1]["sequence"] if previous else 0
        instruction = await steering_boundary(sequence, open_window, close_window)
        if instruction is None:
            return {}
        # Child results use plan revision IDs. Only the new plan's children feed
        # evidence, and supplemental results have no plan revision of their own.
        return {
            "steering": [*previous, instruction], "replan": True,
            "evidence": [], "attempts_in_order": [], "supplemental_attempts": [],
            "step_reviews": {}, "review": {}, "supplement": {},
        }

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
        instructions = state.get("steering", [])
        try:
            async with asyncio.timeout(
                RECOVERY_STEP_TIMEOUT if state.get("verifying") else None
            ):
                if instructions and steered_plan is not None:
                    result = await steered_plan(
                        request_text(state), instructions[-1]["sequence"],
                    )
                    if result.write is not None:
                        raise RecoverableAgentError("business_write_denied")
                else:
                    result = await plan(state["message"])
        except RecoverableAgentError as exc:
            return {
                "replan": False, "attempts": attempts,
                **issue("plan", exc.code, exc.retryable),
            }
        except TimeoutError:
            return {
                "replan": False, "attempts": attempts,
                **issue("plan", "recovery_timeout", True),
            }
        return {
            **await verified(state, "plan"),
            "attempts": attempts,
            "plan": result.model_dump(mode="json"),
            "plan_revision": state.get("plan_revision", 0) + 1,
            "replan": False,
            "error": "",
            "decision": "",
        }

    async def dispatch_reads(state: State) -> State:
        # Keep the existing read node name for in-flight checkpoints.
        planned = Plan.model_validate(state["plan"])
        if plan_ready and planned.calls and not state.get("children"):
            await plan_ready(planned, state.get("plan_revision", 0))
        return await apply_steering(
            state, open_window=bool(planned.calls) and planned.write is None,
        )

    def planned_calls(state: State) -> list[tuple[str, Candidate]]:
        revision = state.get("plan_revision", 0)
        calls = Plan.model_validate(state["plan"]).calls
        return [
            (f"{revision}-{index}", call) for index, call in enumerate(calls, start=1)
        ]

    def pending_calls(state: State) -> list[tuple[str, Candidate]]:
        children = state.get("children", {})
        return [
            (step_id, call) for step_id, call in planned_calls(state)
            if "evidence" not in children.get(step_id, {}) and (
                review is None or state.get("verifying") or step_id not in children
            )
        ]

    def child_assignments(state: State) -> list[Send] | Literal["collect", "plan"]:
        if state.get("replan"):
            return "plan"
        children = state.get("children", {})
        pending = pending_calls(state)
        if review is not None:
            pending = pending[:1]
        return [
            Send("child", ChildAssignment(
                message=request_text(state),
                candidate=call.model_dump(mode="json"),
                child_id=child_id,
                verifying=state.get("verifying", False),
                previous_fault=children.get(child_id, {}).get("fault"),
            ))
            for child_id, call in pending
        ] or "collect"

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
            outcome = {
                "fault": exc.code, "retryable": exc.retryable,
                "query_input": exc.query_input,
            }
        except TimeoutError:
            outcome = {"fault": "recovery_timeout", "retryable": True}
        return {"children": {child_id: outcome}}

    async def collect_reads(state: State) -> State:
        children = state.get("children", {})
        evidence = []
        faults = []
        ordered = list(state.get("attempts_in_order", []))
        for step_id, _ in planned_calls(state):
            outcome = children.get(step_id)
            if outcome is None:
                continue
            if step_id not in ordered:
                ordered.append(step_id)
            if "evidence" in outcome:
                evidence.append(outcome["evidence"])
            else:
                faults.append(outcome)
        if review is not None and not state.get("verifying"):
            for fault in faults:
                if fault["fault"] in {"access_revoked", "grant_changed"}:
                    raise RecoverableAgentError(fault["fault"])
            if update := await apply_steering(state):
                return update
            return {"evidence": evidence, "attempts_in_order": ordered}
        if faults:
            fault = next(
                (item for item in faults if not item.get("retryable")), faults[0]
            )
            return {
                "evidence": evidence,
                **issue("read", fault["fault"], fault.get("retryable", False)),
            }
        verification = await verified(state, "read")
        if update := await apply_steering(state):
            return {**verification, **update}
        return {"evidence": evidence, "attempts_in_order": ordered, **verification}

    def review_input(state: State) -> ReviewInput:
        supplemental = state.get("supplemental_attempts", [])
        attempts = {item["step_id"]: item for item in supplemental}
        children = state.get("children", {})
        for step_id, call in planned_calls(state):
            if (child := children.get(step_id)) is None:
                continue
            result = child.get("evidence") or {"fault": child["fault"]}
            inputs = result.get("query_input", child.get("query_input", {}))
            attempts[step_id] = QueryAttempt(
                step_id=step_id, operation=call.operation, task=call.task,
                query_input=inputs if isinstance(inputs, dict) else {}, outcome=result,
                gap=None,
            )
        ordered = [
            attempts.pop(key)
            for key in state.get("attempts_in_order", []) if key in attempts
        ]
        ordered.extend(attempts.values())
        evidence = [
            step["outcome"] for step in ordered if "fault" not in step["outcome"]
        ]
        if not ordered:
            evidence = state.get("evidence", [])
        if (extra := state.get("supplement")) and "fault" not in extra:
            evidence = [*evidence, extra]
        return ReviewInput(
            evidence=evidence, attempts=ordered,
            pending=[call for _, call in pending_calls(state)],
            remaining=MAX_SUPPLEMENTAL_STEPS - len(supplemental),
            checks=state.get("step_reviews", {}),
        )

    async def review_evidence(state: State) -> State:
        if review is None:
            return {}
        if update := await apply_steering(state):
            return update
        context = review_input(state)
        decision = await review(request_text(state), context)
        if (decision.action == "query" and context["remaining"] <= 0) or (
            decision.action == "continue" and not context["pending"]
        ):
            gap = decision.gap if decision.gap != "none" else "coverage"
            decision = Review(gap=gap)
        if (
            decision.action == "answer" and decision.gap == "none"
            and not context["evidence"]
        ):
            decision = Review(gap="execution")
        updates: State = {"review": decision.model_dump(mode="json")}
        if context["attempts"]:
            last_step = context["attempts"][-1]["step_id"]
            updates["step_reviews"] = {
                **context["checks"],
                last_step: {"action": decision.action, "gap": decision.gap},
            }
        return updates

    async def supplemental_read(state: State) -> State:
        if supplement is None:
            return {}
        if update := await apply_steering(state):
            return update
        decision = Review.model_validate(state["review"])
        context = review_input(state)
        if decision.call is None or context["remaining"] <= 0:
            return {}
        sequence = len(state.get("supplemental_attempts", [])) + 1
        step_id = (
            f"supplement-{state['plan_revision']}-{sequence}"
            if state.get("steering") else f"supplement-{sequence}"
        )
        result = await supplement(request_text(state), decision, context, step_id)
        inputs = result.get("query_input")
        step = QueryAttempt(
            step_id=step_id, operation=decision.call.operation, task=decision.call.task,
            query_input=inputs if isinstance(inputs, dict) else {}, outcome=result,
            gap=decision.gap,
        )
        return {
            "supplemental_attempts": [*state.get("supplemental_attempts", []), step],
            "attempts_in_order": [*state.get("attempts_in_order", []), step_id],
        }

    async def respond(state: State) -> State:
        if update := await apply_steering(state, close_window=True):
            return update
        clarification = Plan.model_validate(state["plan"]).clarification
        if clarification:
            return {"response": clarification}
        try:
            async with asyncio.timeout(
                RECOVERY_STEP_TIMEOUT if state.get("verifying") else None
            ):
                if reviewed_answer is not None and state.get("review"):
                    context = review_input(state)
                    response_evidence = context["evidence"]
                    response = await reviewed_answer(
                        request_text(state), context,
                        Review.model_validate(state["review"]),
                    )
                else:
                    response_evidence = review_input(state)["evidence"]
                    response = await answer(request_text(state), response_evidence)
        except RecoverableAgentError as exc:
            return issue("respond", exc.code, exc.retryable)
        except TimeoutError:
            return issue("respond", "recovery_timeout", True)
        return {"response": response, "evidence": response_evidence,
                **await verified(state, "respond")}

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

    def after_read(state: State) -> Literal["plan", "recover", "review", "respond"]:
        if state.get("replan"):
            return "plan"
        if state.get("error"):
            return "recover"
        children = state.get("children", {})
        has_results = any(step_id in children for step_id, _ in planned_calls(state))
        return "review" if review is not None and has_results else "respond"

    def after_review(state: State) -> Literal["plan", "supplement", "read", "respond"]:
        if state.get("replan"):
            return "plan"
        decision = Review.model_validate(state["review"])
        if supplement is not None and decision.action == "query":
            return "supplement"
        if decision.action == "continue":
            return "read"
        return "respond"

    def after_supplement(state: State) -> Literal["plan", "review"]:
        return "plan" if state.get("replan") else "review"

    def after_response(state: State) -> Literal["plan", "recover", "__end__"]:
        if state.get("replan"):
            return "plan"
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
    graph.add_node("review", review_evidence)
    graph.add_node("supplement", supplemental_read)
    graph.add_node("respond", respond)
    graph.add_node("recover", recover)
    graph.add_node("wait", wait_for_input)
    graph.add_node("retry", retry_step)
    graph.add_edge(START, "plan")
    graph.add_conditional_edges("plan", after_plan)
    graph.add_conditional_edges("read", child_assignments, ["child", "collect", "plan"])
    graph.add_edge("child", "collect")
    graph.add_conditional_edges("collect", after_read)
    graph.add_conditional_edges("review", after_review)
    graph.add_conditional_edges("supplement", after_supplement)
    graph.add_conditional_edges("respond", after_response)
    graph.add_conditional_edges("recover", after_recovery)
    graph.add_conditional_edges("wait", after_input)
    graph.add_conditional_edges("retry", retry_stage)
    return graph.compile(checkpointer=saver)
