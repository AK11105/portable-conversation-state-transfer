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

from ..agreement import NOTE_FOR_TARGET
from ..compile import SECTION_TITLES, TransferPlan
from ..events import estimate_tokens, render_transcript
from ..providers import DEFAULT_MODELS

PREAMBLE = (
    "You are continuing a task that started in another session, possibly with a different model. "
    "The continuity state below is authoritative and was extracted from that session with provenance. "
    "Follow every hard constraint. Treat settled decisions as final unless the user reopens them, and do not "
    "re-propose options listed as ruled out. Do not start work that depends on an open blocking question; say what "
    "it is waiting on instead. Artifacts are references; their content is not included unless shown."
)


def _dropped_text(plan: TransferPlan) -> str:
    """Ids of what didn't fit; unanswered assistant items only by count, since there can be many."""
    unconf = set(plan.dropped_unconfirmed)
    rest = [i for i in plan.dropped if i not in unconf]
    parts = ", ".join(rest)
    if unconf:
        n = len(unconf)
        parts += (" and " if parts else "") + f"{n} unanswered assistant item{'s' if n != 1 else ''}"
    return parts


def _has_tags(plan: TransferPlan) -> bool:

    items = [pi.entity for v in plan.sections.values() for pi in v]
    tagged = any(getattr(e, "agreement", None) not in (None, "stated") for e in items)
    return tagged or bool(plan.residue is not None and any(x.role == "assistant" for x in plan.residue.excerpts))


def _preamble(plan: TransferPlan) -> str:
    """The agreement note goes in only when the handover carries agreement tags."""
    return PREAMBLE + (" " + NOTE_FOR_TARGET if _has_tags(plan) else "")


@dataclass
class ProviderPayload:
    provider: str
    request: dict[str, Any]
    text: str  # everything the target model will read as context (text part)
    tokens: int
    degradation: dict[str, Any] = field(default_factory=dict)
    native_media: list[dict[str, Any]] = field(default_factory=list)  # originals attached for the target to read

    def media_proxy_text(self) -> str:
        """Stand-in for what the target reads from attached originals: their derived text. Used only for scoring."""
        return "\n".join(m.get("derived_text") or "" for m in self.native_media)

    def to_json(self) -> str:
        return json.dumps({"provider": self.provider, "request": self.request, "degradation": self.degradation}, indent=2, ensure_ascii=False)


def _media_derived_lines(plan: TransferPlan) -> list[str]:
    out = []
    for md in plan.media:
        a = md.artifact
        name = getattr(a, "name", a.id)
        if md.mode == "derived_text":
            conf = getattr(a, "derived_confidence", None)
            out.append(
                f"- [{a.id}|{getattr(a, 'modality', '')}|read via {getattr(a, 'derived_method', '?')}"
                f"|conf {conf if conf is not None else '?'}] {name}: {md.text.strip()}"
            )
        elif md.mode == "native":
            out.append(f"- [{a.id}|{getattr(a, 'modality', '')}] {name}: original attached to this request")
        else:
            out.append(f"- [{a.id}|{getattr(a, 'modality', '')}] {name}: content not available here ({md.reason})")
    return out


RESIDUE_TITLE = "Everything else from the conversation that the state above does not already cover (verbatim, in order)"


def _residue_lines(plan: TransferPlan, heading: str = "##") -> list[str]:
    r = plan.residue
    if r is None or not (r.excerpts or r.dropped):
        return []
    out = []
    if r.excerpts:
        out += [f"{heading} {RESIDUE_TITLE}", r.render()]
    if r.dropped:
        # what they said goes in the transfer report for the user, not here: listing it would carry it anyway
        out.append(f"{heading} Left out to fit the size limit")
        out.append(f"- {len(r.dropped)} parts of the conversation (events {', '.join(x.event_id for x in r.dropped[:40])}"
                   f"{' ...' if len(r.dropped) > 40 else ''}); ask the user if one of them matters")
    return out


def _sections_markdown(plan: TransferPlan, heading: str = "##") -> str:
    out = []
    if plan.restrictions:
        out.append(f"{heading} Transfer restrictions")
        out.extend(f"- {r}" for r in plan.restrictions)
    for kind, items in plan.sections.items():
        if kind == "unconfirmed":
            continue
        out.append(f"{heading} {SECTION_TITLES[kind]}")
        out.extend(pi.text for pi in items)
    media_lines = _media_derived_lines(plan)
    if media_lines:
        out.append(f"{heading} Media contents (originals, or text read from them)")
        out.extend(media_lines)
    if plan.sections.get("unconfirmed"):  # after what the user shared, as in the plan
        out.append(f"{heading} {SECTION_TITLES['unconfirmed']}")
        out.extend(pi.text for pi in plan.sections["unconfirmed"])
    if plan.conflicts:
        out.append(f"{heading} Unresolved conflicts (ask the user)")
        out.extend(f"- {c}" for c in plan.conflicts)
    deg = plan.degradation_report()
    if deg["dropped"] or deg["truncated"] or deg["withheld_by_policy"]:
        out.append(f"{heading} Not included")
        if deg["dropped"]:
            out.append(f"- dropped for budget: {_dropped_text(plan)}")
        if deg["truncated"]:
            out.append(f"- shortened: {', '.join(deg['truncated'])}")
        if deg["withheld_by_policy"]:
            out.append(f"- withheld by policy: {', '.join(deg['withheld_by_policy'])}")
    if plan.tail:
        out.append(f"{heading} Conversation excerpts (verbatim, for reference)")
        out.append(render_transcript(plan.tail))
    out += _residue_lines(plan, heading)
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
        "fact": "facts",
        "attempt": "tried_and_failed",
        "contested": "contested_items",
        "unconfirmed": "unconfirmed_items",
        "rejected": "rejected_by_user",
    }
    out = ["<continuity_state>"]
    if plan.restrictions:
        out.append("<transfer_restrictions>\n" + "\n".join(f"- {r}" for r in plan.restrictions) + "\n</transfer_restrictions>")
    for kind, items in plan.sections.items():
        if kind != "unconfirmed":
            out.append(f"<{tag[kind]}>\n" + "\n".join(pi.text for pi in items) + f"\n</{tag[kind]}>")
    media_lines = _media_derived_lines(plan)
    if media_lines:
        out.append("<media>\n" + "\n".join(media_lines) + "\n</media>")
    if plan.sections.get("unconfirmed"):
        items = plan.sections["unconfirmed"]
        out.append("<unconfirmed_items>\n" + "\n".join(pi.text for pi in items) + "\n</unconfirmed_items>")
    if plan.conflicts:
        out.append("<unresolved_conflicts>\n" + "\n".join(f"- {c}" for c in plan.conflicts) + "\n</unresolved_conflicts>")
    deg = plan.degradation_report()
    if deg["dropped"] or deg["truncated"] or deg["withheld_by_policy"]:
        shown = {k: deg[k] for k in ("dropped", "truncated", "withheld_by_policy")}
        shown["dropped"] = _dropped_text(plan)
        out.append(f"<not_included>{json.dumps(shown)}</not_included>")
    if plan.tail:
        out.append("<conversation_excerpts>\n" + render_transcript(plan.tail) + "\n</conversation_excerpts>")
    if plan.residue is not None and (plan.residue.excerpts or plan.residue.dropped):
        out.append("<rest_of_conversation note=\"verbatim, in order; what the state above does not already cover\">\n"
                   + plan.residue.render() + "\n</rest_of_conversation>")
        if plan.residue.dropped:
            ids = [x.event_id for x in plan.residue.dropped]
            out.append(f"<left_out_for_budget parts=\"{len(ids)}\">events {', '.join(ids[:40])}{' ...' if len(ids) > 40 else ''}; "
                       "ask the user if one of them matters</left_out_for_budget>")
    out.append("</continuity_state>")
    return "\n".join(out)


def _native(plan: TransferPlan, media_store: Any) -> list[dict[str, Any]]:
    out = []
    for md in plan.media:
        if md.mode != "native":
            continue
        a = md.artifact
        item = {"artifact": a.id, "name": getattr(a, "name", a.id), "modality": getattr(a, "modality", None),
                "mime": getattr(a, "mime", None), "uri": getattr(a, "uri", None), "derived_text": getattr(a, "derived_text", None),
                "tokens": md.tokens, "b64": None}
        sha = getattr(a, "checksum", None)
        if media_store is not None and sha and media_store.has(sha):
            import base64

            item["b64"] = base64.b64encode(media_store.get(sha)).decode()
        out.append(item)
    return out


def _anthropic_block(m: dict[str, Any]) -> Optional[dict[str, Any]]:
    src = ({"type": "base64", "media_type": m["mime"], "data": m["b64"]} if m["b64"] else {"type": "url", "url": m["uri"]})
    if m["modality"] == "image":
        return {"type": "image", "source": src}
    if m["modality"] == "document" and (m["mime"] == "application/pdf" or not m["b64"]):
        return {"type": "document", "source": src, "title": m["name"]}
    return None


def _openai_part(m: dict[str, Any]) -> Optional[dict[str, Any]]:
    data_url = f"data:{m['mime']};base64,{m['b64']}" if m["b64"] else m["uri"]
    if m["modality"] == "image":
        return {"type": "image_url", "image_url": {"url": data_url}}
    if m["modality"] == "audio" and m["b64"] and m["mime"] in ("audio/wav", "audio/mpeg"):
        return {"type": "input_audio", "input_audio": {"data": m["b64"], "format": "wav" if m["mime"] == "audio/wav" else "mp3"}}
    if m["modality"] == "document" and m["b64"]:
        return {"type": "file", "file": {"filename": m["name"], "file_data": data_url}}
    return None


def render_anthropic(
    plan: TransferPlan, user_message: Optional[str] = None, model: str = DEFAULT_MODELS["anthropic"], media_store: Any = None
) -> ProviderPayload:
    system = _preamble(plan) + "\n\n" + _sections_xml(plan)
    native = _native(plan, media_store)
    content: list[dict[str, Any]] = []
    for m in native:
        block = _anthropic_block(m)
        if block:
            content += [{"type": "text", "text": f"[{m['artifact']}] {m['name']}"}, block]
    messages: list[dict[str, Any]] = []
    if content or user_message:
        if user_message:
            content.append({"type": "text", "text": user_message})
        messages = [{"role": "user", "content": content if native else user_message}]
    # thinking counts against max_tokens on current Claude models, so leave room beyond the visible reply
    req = {"model": model, "max_tokens": 4096, "system": system, "messages": messages}
    tokens = estimate_tokens(system) + sum(m["tokens"] for m in native)
    return ProviderPayload("anthropic", req, system, tokens, plan.degradation_report(), native)


def _openai_messages(content: str, sys_role: str, plan_native: list[dict[str, Any]], user_message: Optional[str]) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = [{"role": sys_role, "content": content}]
    parts: list[dict[str, Any]] = []
    for m in plan_native:
        p = _openai_part(m)
        if p:
            parts += [{"type": "text", "text": f"[{m['artifact']}] {m['name']}"}, p]
    if parts:
        if user_message:
            parts.append({"type": "text", "text": user_message})
        messages.append({"role": "user", "content": parts})
    elif user_message:
        messages.append({"role": "user", "content": user_message})
    return messages


def render_openai(plan: TransferPlan, user_message: Optional[str] = None, model: str = DEFAULT_MODELS["openai"], media_store: Any = None) -> ProviderPayload:
    content = _preamble(plan) + "\n\n# Continuity state\n" + _sections_markdown(plan)
    native = _native(plan, media_store)
    req = {"model": model, "messages": _openai_messages(content, "developer", native, user_message)}
    tokens = estimate_tokens(content) + sum(m["tokens"] for m in native)
    return ProviderPayload("openai", req, content, tokens, plan.degradation_report(), native)


def render_local(
    plan: TransferPlan, user_message: Optional[str] = None, model: str = DEFAULT_MODELS["local"], media_store: Any = None,
    style: str = "sections", events: Any = None,
) -> ProviderPayload:
    short_preamble = (
        "Continue this task. Rules: obey HARD CONSTRAINTS; decisions are settled; do not reopen ruled-out options; "
        "do not do work blocked by an open question."
    ) + (" Untagged items are the user's words. [unconfirmed] and [contested]: ask the user before relying on them. "
         "[rejected]: never propose again." if _has_tags(plan) else "")

    if style.startswith(("brief", "chat")):
        from ..brief import brief_text

        content = brief_text(plan, style, events=events)
    else:
        content = short_preamble + "\n\n" + _sections_markdown(plan, heading="###")
    native = _native(plan, media_store)  # only if the local model was declared image-capable (e.g. a VLM)
    req = {"model": model, "messages": _openai_messages(content, "system", native, user_message), "stream": False}
    tokens = estimate_tokens(content) + sum(m["tokens"] for m in native)
    return ProviderPayload("local", req, content, tokens, plan.degradation_report(), native)


def render_json(plan: TransferPlan, user_message: Optional[str] = None, model: str = "", media_store: Any = None) -> ProviderPayload:
    state = {
        "intent": plan.intent,
        "restrictions": plan.restrictions,
        "sections": {k: [pi.entity.model_dump(mode="json", exclude_none=True) for pi in v] for k, v in plan.sections.items()},
        "conflicts": plan.conflicts,
        "rest_of_conversation": [{"event": x.event_id, "role": x.role, "text": x.text, "repeats": x.repeats, "why": x.why}
                                 for x in (plan.residue.excerpts if plan.residue is not None else [])],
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


def _sanitize(obj: Any, skip: Optional[str] = None) -> Any:
    """Scrub secrets and remove injected instructions from every string in a request, except the user's own new
    message (`skip`), which is theirs to send. Base64 media payloads are left alone."""
    from ..governance import sanitize_outgoing

    if isinstance(obj, str):
        return obj if obj == skip or len(obj) > 200_000 else sanitize_outgoing(obj)[0]
    if isinstance(obj, list):
        return [_sanitize(x, skip) for x in obj]
    if isinstance(obj, dict):
        return {k: (v if k in ("data", "b64", "url", "file_data", "media_type", "type", "model", "role") else _sanitize(v, skip))
                for k, v in obj.items()}
    return obj


def render(target: str, plan: TransferPlan, user_message: Optional[str] = None, **kw: Any) -> ProviderPayload:
    """Every payload leaves through here, so secrets are scrubbed and injected instructions removed from all of it:
    state lines, verbatim turns added by +fill or tail, media text, and the provider request."""
    from ..governance import sanitize_outgoing

    try:
        fn = ADAPTERS[target]
    except KeyError:
        raise ValueError(f"no adapter for target {target!r}; available: {sorted(ADAPTERS)}") from None
    payload = fn(plan, user_message, **kw)
    payload.text = sanitize_outgoing(payload.text)[0]
    payload.request = _sanitize(payload.request, skip=user_message)
    return payload
