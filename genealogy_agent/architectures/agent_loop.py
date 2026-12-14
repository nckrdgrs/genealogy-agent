"""Bounded tool-calling loop shared by tool-calling + hybrid (7b).

The model decides the next tool call; code owns everything else:

- Every planning turn consumes one LLM call from the per-task
  :class:`TaskBudget` before the endpoint is touched, so the
  SPEC §10.2 bound (default 10 LLM calls / task) caps the loop.
  Tools that themselves call the LLM (``extract_fields``,
  ``check_duplicate`` judge) consume further budget in the tool
  layer, exactly as in the pipeline.
- Tool execution goes through the guarded
  :class:`ToolRegistry` — living-person block, search budget,
  propose-only writes, audit rows. The loop adds no write path.
- Malformed tool calls, unknown tools, and invalid arguments are
  reported back to the model as tool errors (counted as failure
  modes); they never crash the task and are never guessed around.
- Termination is explicit: the model replies without a tool call
  (``model_done``), a budget bound parks the task
  (:class:`BudgetExceeded` propagates), the same identical call
  repeats (``repeated_call``), the executed-tool-call cap is hit
  (``tool_call_cap``), or the endpoint fails (``llm_error``).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from genealogy_agent.architectures.base import (
    ArchitectureContext,
    BudgetExceeded,
)
from genealogy_agent.llm.client import LLMToolCall
from genealogy_agent.research import duplicates as duplicates_module
from genealogy_agent.tools.registry import ToolError
from genealogy_agent.tree import privacy as privacy_module
from genealogy_agent.tree.distance import person_display_name
from genealogy_agent.tree.models import Hypothesis, Person, ResearchTask

logger = logging.getLogger(__name__)

__all__ = [
    "MAX_TOOL_CALLS_PER_TASK",
    "ToolLoopOutcome",
    "build_task_prompt",
    "openai_tool_schemas",
    "run_tool_loop",
]

# Hard cap on executed tool calls in one task, on top of the
# search/LLM/wall-clock budgets: one model turn can emit many
# calls, and non-budgeted tools (get_person etc.) must not loop
# forever inside a single response.
MAX_TOOL_CALLS_PER_TASK = 30

# Callback after a successful tool call: (name, args, output dict)
# -> True to stop the loop now (e.g. duplicate check handled).
ToolResultCallback = Callable[[str, dict[str, Any], dict[str, Any]], bool]


@dataclass
class ToolLoopOutcome:
    """How a tool loop ended, plus its failure-mode record."""

    termination: str  # model_done|repeated_call|tool_call_cap|llm_error|callback_stop
    reason: str = ""
    tool_calls: int = 0
    tool_errors: int = 0
    failure_modes: list[str] = field(default_factory=list)
    final_content: str = ""


def openai_tool_schemas(
    context: ArchitectureContext, allowed: tuple[str, ...]
) -> list[dict[str, Any]]:
    """Registry schemas in OpenAI function-calling shape."""
    out: list[dict[str, Any]] = []
    for schema in context.tools.tool_schemas():
        if schema["name"] not in allowed:
            continue
        out.append({
            "type": "function",
            "function": {
                "name": schema["name"],
                "description": schema["description"],
                "parameters": schema["input_schema"],
            },
        })
    return out


def _safe_name(
    context: ArchitectureContext, person: Person | None
) -> str:
    """Display name, or '' for a possibly-living person (GEN-153)."""
    if person is None or context.services.is_possibly_living(person):
        return ""
    return person_display_name(person)


def build_task_prompt(
    task: ResearchTask,
    person: Person | None,
    hypotheses: list[Hypothesis],
    context: ArchitectureContext,
    *,
    instructions: str,
) -> str:
    """The initial user turn: ids and safe facts only.

    Possibly-living people are never named (the worker already
    blocks a possibly-living task subject; a duplicate candidate
    on the other side is named only when safe).
    """
    # GEN-131: due_note / hypothesis statements are free text and
    # can name possibly-living relatives — redact every living
    # name form before anything reaches the LLM endpoint.
    persons = context.store.list_persons()
    claims_by_person = {
        p.id: context.store.list_claims(subject_id=p.id, subject_kind="person")
        for p in persons
    }
    variants_by_person: dict[str, list[str]] = {}
    for variant in context.store.list_all_name_variants():
        variants_by_person.setdefault(variant.person_id, []).append(
            variant.value_raw
        )

    def safe(text: str) -> str:
        return privacy_module.redact_living_names(
            text, persons, claims_by_person,
            cutoff_years=context.config.privacy.living_cutoff_years,
            variants_by_person=variants_by_person,
            include_living=context.config.privacy.include_living,
        )

    lines = [
        f"Task: {task.id} type={task.type} due_note={safe(task.due_note)}",
    ]
    if person is not None:
        name = _safe_name(context, person)
        lines.append(
            f"Person: {name} id={person.id}" if name
            else f"Person: id={person.id} (possibly living; redacted)"
        )
    if task.type == "duplicate_review":
        other_id = duplicates_module.parse_duplicate_note(task.due_note)
        if other_id:
            other = context.store.get_person(other_id)
            other_name = _safe_name(context, other)
            lines.append(
                f"Duplicate candidate: {other_name} id={other_id}"
                if other_name
                else f"Duplicate candidate: id={other_id}"
            )
    lines.append("Hypotheses (logged before searching):")
    for hypothesis in hypotheses:
        lines.append(
            f"- id={hypothesis.id} statement={safe(hypothesis.statement)}"
        )
    providers = [adapter.name for adapter in context.adapters]
    lines.append(f"Providers: {', '.join(providers) or 'none'}")
    budget = context.budget
    lines.append(
        f"Budget: at most {budget.max_searches} searches, "
        f"{budget.max_llm_calls} LLM calls (this conversation "
        f"included), {budget.max_task_minutes} minutes."
    )
    lines.append(instructions)
    return "\n".join(lines)


def _signature(call: LLMToolCall) -> str:
    return call.name + ":" + json.dumps(
        call.arguments or {}, sort_keys=True, default=str
    )


def run_tool_loop(
    context: ArchitectureContext,
    *,
    user_prompt: str,
    allowed_tools: tuple[str, ...],
    on_tool_result: ToolResultCallback | None = None,
    max_tool_calls: int = MAX_TOOL_CALLS_PER_TASK,
) -> ToolLoopOutcome:
    """Run the bounded loop. BudgetExceeded propagates (park)."""
    outcome = ToolLoopOutcome(termination="model_done")
    client = context.llm_client
    if client is None:
        outcome.termination = "llm_error"
        outcome.reason = "no LLM configured for tool-calling"
        outcome.failure_modes.append("no_llm_configured")
        return outcome
    tools = openai_tool_schemas(context, allowed_tools)
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": user_prompt}
    ]
    seen: dict[str, int] = {}
    last_signature = ""
    while True:
        # One planning turn = one LLM call, consumed up front so
        # an endpoint failure still counts against the bound.
        context.budget.consume_llm_call()
        try:
            response = client.complete_with_tools(
                messages, tools,
                system=context.skill.system_prompt(),
            )
        except BudgetExceeded:
            raise
        except Exception as exc:  # endpoint error: park, never guess
            outcome.termination = "llm_error"
            outcome.reason = f"LLM call failed: {exc}"
            outcome.failure_modes.append("llm_error")
            logger.warning("tool loop LLM call failed: %s", exc)
            return outcome
        outcome.final_content = response.content
        if not response.tool_calls:
            outcome.termination = "model_done"
            return outcome
        assistant: dict[str, Any] = {
            "role": "assistant",
            "content": response.content or None,
            "tool_calls": [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {
                        "name": call.name,
                        "arguments": call.raw_arguments
                        or json.dumps(call.arguments or {}),
                    },
                }
                for call in response.tool_calls
            ],
        }
        messages.append(assistant)
        for call in response.tool_calls:
            stop = _execute_call(
                context, call, allowed_tools, messages, outcome,
                seen, last_signature, on_tool_result, max_tool_calls,
            )
            last_signature = _signature(call)
            if stop:
                return outcome


def _tool_error_message(
    messages: list[dict[str, Any]],
    call: LLMToolCall,
    outcome: ToolLoopOutcome,
    category: str,
    error: str,
) -> None:
    outcome.tool_errors += 1
    outcome.failure_modes.append(category)
    messages.append({
        "role": "tool",
        "tool_call_id": call.id,
        "name": call.name or "unknown",
        "content": json.dumps({"error": error}),
    })


def _execute_call(
    context: ArchitectureContext,
    call: LLMToolCall,
    allowed_tools: tuple[str, ...],
    messages: list[dict[str, Any]],
    outcome: ToolLoopOutcome,
    seen: dict[str, int],
    last_signature: str,
    on_tool_result: ToolResultCallback | None,
    max_tool_calls: int,
) -> bool:
    """Execute one requested call. True = stop the loop now."""
    if call.arguments is None:
        _tool_error_message(
            messages, call, outcome, "malformed_tool_call",
            call.error or "malformed tool call",
        )
        return False
    if call.name not in allowed_tools:
        _tool_error_message(
            messages, call, outcome, "unknown_tool",
            f"tool {call.name!r} is not available here; "
            f"available tools: {list(allowed_tools)}",
        )
        return False
    signature = _signature(call)
    seen[signature] = seen.get(signature, 0) + 1
    if signature == last_signature or seen[signature] >= 3:
        outcome.termination = "repeated_call"
        outcome.reason = (
            f"repeated identical tool call {call.name!r}; stopping"
        )
        outcome.failure_modes.append("repeated_call")
        return True
    if outcome.tool_calls >= max_tool_calls:
        outcome.termination = "tool_call_cap"
        outcome.reason = (
            f"tool-call cap reached ({max_tool_calls}); stopping"
        )
        outcome.failure_modes.append("tool_call_cap")
        return True
    args = dict(call.arguments)
    # Audit correctness: the architecture recorded on a proposal
    # is the one actually running, whatever the model wrote.
    if call.name == "propose_claim":
        args["architecture"] = context.architecture
    outcome.tool_calls += 1
    try:
        output = context.tools.call(call.name, args)
    except BudgetExceeded:
        raise
    except ToolError as exc:
        _tool_error_message(
            messages, call, outcome, "tool_error", str(exc)
        )
        return False
    output_dict = output.model_dump()
    messages.append({
        "role": "tool",
        "tool_call_id": call.id,
        "name": call.name,
        "content": json.dumps(output_dict, default=str),
    })
    if on_tool_result is not None and on_tool_result(
        call.name, args, output_dict
    ):
        outcome.termination = "callback_stop"
        return True
    return False
