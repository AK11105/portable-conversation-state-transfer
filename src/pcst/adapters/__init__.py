"""Provider adapters (RFC 14.6): render a TransferPlan into a target-native request.

Adapters transform representation only. They never drop protected items (the planner already
decided what goes) and they always carry the degradation report, so the target knows what it
did not receive.

  anthropic  Messages API: XML-tagged state in `system`
  openai     Chat Completions / Responses: markdown state in a `developer`/`system` message
  local      OpenAI-compatible chat for Ollama, vLLM, llama.cpp: compact plain text for small contexts
  json       Raw PCS slice for agent frameworks (planner state / tool memory)
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from ..compile import SECTION_TITLES, TransferPlan
from ..events import estimate_tokens, render_transcript

PREAMBLE = (
    "You are continuing a task that started in another session, possibly with a different model. "
    "The continuity state below is authoritative and was extracted from that session with provenance. "
    "Follow every hard constraint. Treat settled decisions as final unless the user reopens them, and do not "
    "re-propose options listed as ruled out. Do not start work that depends on an open blocking question; say what "
    "it is waiting on instead. Artifacts are references; their content is not included unless shown."
)


@dataclass
class ProviderPayload:
    provider: str
    request: dict[str, Any]
    text: str  # everything the target model will read as context
    tokens: int
    degradation: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> str:
        return json.dumps({"provider": self.provider, "request": self.request, "degradation": self.degradation}, indent=2, ensure_ascii=False)


def _sections_markdown(plan: TransferPlan, heading: str = "##") -> str:
    out = []
    if plan.restrictions:
        out.append(f"{heading} Transfer restrictions")
        out.extend(f"- {r}" for r in plan.restrictions)
    for kind, items in plan.sections.items():
        out.append(f"{heading} {SECTION_TITLES[kind]}")
        out.extend(pi.text for pi in items)
    if plan.conflicts:
        out.append(f"{heading} Unresolved conflicts (ask the user)")
        out.extend(f"- {c}" for c in plan.conflicts)
    deg = plan.degradation_report()
    if deg["dropped"] or deg["truncated"] or deg["withheld_by_policy"]:
        out.append(f"{heading} Not included")
        if deg["dropped"]:
            out.append(f"- dropped for budget: {', '.join(deg['dropped'])}")
        if deg["truncated"]:
            out.append(f"- shortened: {', '.join(deg['truncated'])}")
        if deg["withheld_by_policy"]:
            out.append(f"- withheld by policy: {', '.join(deg['withheld_by_policy'])}")
    if plan.tail:
        out.append(f"{heading} Conversation excerpts (verbatim, for reference)")
        out.append(render_transcript(plan.tail))
    return "\n".join(out)


def _sections_xml(plan: TransferPlan) -> str:
    tag = {
        "goal": "goals",
        "constraint": "hard_constraints",
        "decision": "settled_decisions",
        "progress": "progress",
        "question": "open_questions",
        "dependency": "dependencies",
        "artifact": "artifacts",
        "capability": "capabilities",
        "preference": "preferences",
    }
    out = ["<continuity_state>"]
    if plan.restrictions:
        out.append("<transfer_restrictions>\n" + "\n".join(f"- {r}" for r in plan.restrictions) + "\n</transfer_restrictions>")
    for kind, items in plan.sections.items():
        out.append(f"<{tag[kind]}>\n" + "\n".join(pi.text for pi in items) + f"\n</{tag[kind]}>")
    if plan.conflicts:
        out.append("<unresolved_conflicts>\n" + "\n".join(f"- {c}" for c in plan.conflicts) + "\n</unresolved_conflicts>")
    deg = plan.degradation_report()
    if deg["dropped"] or deg["truncated"] or deg["withheld_by_policy"]:
        out.append(f"<not_included>{json.dumps({k: deg[k] for k in ('dropped', 'truncated', 'withheld_by_policy')})}</not_included>")
    if plan.tail:
        out.append("<conversation_excerpts>\n" + render_transcript(plan.tail) + "\n</conversation_excerpts>")
    out.append("</continuity_state>")
    return "\n".join(out)


def render_anthropic(plan: TransferPlan, user_message: Optional[str] = None, model: str = "claude-sonnet-5-6") -> ProviderPayload:
    system = PREAMBLE + "\n\n" + _sections_xml(plan)
    messages = [{"role": "user", "content": user_message}] if user_message else []
    req = {"model": model, "max_tokens": 1024, "system": system, "messages": messages}
    return ProviderPayload("anthropic", req, system, estimate_tokens(system), plan.degradation_report())


def render_openai(plan: TransferPlan, user_message: Optional[str] = None, model: str = "gpt-5") -> ProviderPayload:
    content = PREAMBLE + "\n\n# Continuity state\n" + _sections_markdown(plan)
    messages: list[dict[str, Any]] = [{"role": "developer", "content": content}]
    if user_message:
        messages.append({"role": "user", "content": user_message})
    req = {"model": model, "messages": messages}
    return ProviderPayload("openai", req, content, estimate_tokens(content), plan.degradation_report())


def render_local(plan: TransferPlan, user_message: Optional[str] = None, model: str = "qwen2.5:7b-instruct") -> ProviderPayload:
    short_preamble = (
        "Continue this task. Rules: obey HARD CONSTRAINTS; decisions are settled; do not reopen ruled-out options; "
        "do not do work blocked by an open question."
    )
    content = short_preamble + "\n\n" + _sections_markdown(plan, heading="###")
    messages: list[dict[str, Any]] = [{"role": "system", "content": content}]
    if user_message:
        messages.append({"role": "user", "content": user_message})
    req = {"model": model, "messages": messages, "stream": False}
    return ProviderPayload("local", req, content, estimate_tokens(content), plan.degradation_report())


def render_json(plan: TransferPlan, user_message: Optional[str] = None, model: str = "") -> ProviderPayload:
    state = {
        "intent": plan.intent,
        "restrictions": plan.restrictions,
        "sections": {k: [pi.entity.model_dump(mode="json", exclude_none=True) for pi in v] for k, v in plan.sections.items()},
        "conflicts": plan.conflicts,
        "degradation": plan.degradation_report(),
    }
    text = json.dumps(state, ensure_ascii=False)
    return ProviderPayload("json", {"state": state, "next_message": user_message}, text, estimate_tokens(text), plan.degradation_report())


ADAPTERS: dict[str, Callable[..., ProviderPayload]] = {
    "anthropic": render_anthropic,
    "openai": render_openai,
    "local": render_local,
    "ollama": render_local,
    "vllm": render_local,
    "json": render_json,
}


def render(target: str, plan: TransferPlan, user_message: Optional[str] = None, **kw: Any) -> ProviderPayload:
    try:
        fn = ADAPTERS[target]
    except KeyError:
        raise ValueError(f"no adapter for target {target!r}; available: {sorted(ADAPTERS)}") from None
    return fn(plan, user_message, **kw)
