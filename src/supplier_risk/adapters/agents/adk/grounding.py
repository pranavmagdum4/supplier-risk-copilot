"""Capture Google Search grounding metadata so sources come from Google, not model text.

The search agent's after_model_callback stores each grounding chunk under its own
state key (`grounding:<source_id>`) and appends `[src-xxxxxx]` markers to the
response text. Evidence agents cite those ids; record_evidence resolves them back
to the grounding URI, title and domain.

One key per source (not one list) so parallel search calls can't overwrite each
other's writes when ADK merges their state deltas. Ids are a hash of the URI, so
the same id always means the same URL.
"""

import hashlib
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlparse

from google.adk.agents.callback_context import CallbackContext
from google.adk.models import LlmResponse
from google.genai import types

from supplier_risk.domain.models import GroundingSource

GROUNDING_PREFIX = "grounding:"


def source_id_for(uri: str) -> str:
    return "src-" + hashlib.sha1(uri.encode()).hexdigest()[:6]


def _domain(web: types.GroundingChunkWeb) -> str | None:
    if web.domain:
        return web.domain
    # Vertex often puts the publisher's domain in `title` and a redirect link in `uri`.
    if web.title and "." in web.title and " " not in web.title.strip():
        return web.title.strip().lower()
    host = urlparse(web.uri or "").hostname
    return host if host and "vertexaisearch" not in host else None


def _line_around(text: str, start: int | None, end: int | None) -> str | None:
    """The full line(s) of `text` containing the UTF-8 byte span, so a bullet's [date] prefix comes along."""
    if end is None:
        return None
    raw = text.encode("utf-8")
    start = max(0, min(start or 0, len(raw)))
    end = max(start, min(end, len(raw)))
    line_start = raw.rfind(b"\n", 0, start) + 1
    line_end = raw.find(b"\n", end)
    return raw[line_start:line_end if line_end != -1 else len(raw)].decode("utf-8", errors="replace").strip()


def sources_from_metadata(gm: types.GroundingMetadata,
                          part_texts: list[str] | None = None) -> list[GroundingSource | None]:
    """One entry per grounding chunk (None for chunks without a web URI), index-aligned.

    Each source's snippets are the response lines Google marks as supported by that chunk.
    Search grounding returns no page text, so these lines are the closest thing to it.
    """
    out: list[GroundingSource | None] = []
    for chunk in gm.grounding_chunks or []:
        web = chunk.web
        if web is None or not web.uri:
            out.append(None)
            continue
        out.append(GroundingSource(source_id=source_id_for(web.uri), uri=web.uri,
                                   title=web.title, domain=_domain(web)))
    for sup in gm.grounding_supports or []:
        seg = sup.segment
        text = seg.text if seg else None
        part = (seg.part_index or 0) if seg else 0
        if seg and part_texts and part < len(part_texts) and part_texts[part]:
            text = _line_around(part_texts[part], seg.start_index, seg.end_index) or text
        for i in sup.grounding_chunk_indices or []:
            if text and i < len(out) and out[i] is not None and text not in out[i].snippets:
                out[i].snippets.append(text)
    return out


def _insert_markers(text: str, supports: list[types.GroundingSupport],
                    sources: list[GroundingSource | None]) -> str:
    """Insert ` [src-…]` after each supported segment. Segment offsets are UTF-8 byte offsets."""
    raw = text.encode("utf-8")
    inserts: dict[int, list[str]] = {}
    for sup in supports:
        if sup.segment is None or sup.segment.end_index is None:
            continue
        ids = [sources[i].source_id for i in sup.grounding_chunk_indices or []
               if i < len(sources) and sources[i] is not None]
        if ids:
            end = min(sup.segment.end_index, len(raw))
            inserts.setdefault(end, [])
            inserts[end] += [i for i in ids if i not in inserts[end]]
    for end in sorted(inserts, reverse=True):
        raw = raw[:end] + f" [{', '.join(inserts[end])}]".encode() + raw[end:]
    return raw.decode("utf-8", errors="replace")


def annotate_content(content: types.Content, gm: types.GroundingMetadata,
                     sources: list[GroundingSource | None]) -> types.Content:
    """Return content with citation markers on text parts and a Sources list appended."""
    by_part: dict[int, list[types.GroundingSupport]] = {}
    for sup in gm.grounding_supports or []:
        idx = (sup.segment.part_index or 0) if sup.segment else 0
        by_part.setdefault(idx, []).append(sup)

    parts = list(content.parts or [])
    text_idx = [i for i, p in enumerate(parts) if p.text and not p.thought]
    for i in text_idx:
        parts[i] = parts[i].model_copy(
            update={"text": _insert_markers(parts[i].text, by_part.get(i, []), sources)})

    unique = {s.source_id: s for s in sources if s is not None}
    listing = "\n".join(f"[{s.source_id}] {s.title or ''} ({s.domain or 'unknown domain'})"
                        for s in unique.values())
    footer = types.Part(text=f"\n\nSources (cite by id):\n{listing}")
    if text_idx:
        parts.insert(text_idx[-1] + 1, footer)
    else:
        parts.append(footer)
    return content.model_copy(update={"parts": parts})


def collect_grounding(callback_context: CallbackContext, llm_response: LlmResponse) -> LlmResponse | None:
    """after_model_callback for the search agent."""
    gm = llm_response.grounding_metadata
    if gm is None or not gm.grounding_chunks or llm_response.content is None:
        return None
    part_texts = [(p.text or "") if not p.thought else "" for p in llm_response.content.parts or []]
    sources = sources_from_metadata(gm, part_texts)
    for s in sources:
        if s is None:
            continue
        key = GROUNDING_PREFIX + s.source_id
        prior = callback_context.state.get(key) or {}
        merged = s.model_copy(update={"snippets": list(dict.fromkeys(
            [*prior.get("snippets", []), *s.snippets]))})
        callback_context.state[key] = merged.model_dump()
    return llm_response.model_copy(
        update={"content": annotate_content(llm_response.content, gm, sources)})


def sources_in_state(state: Mapping[str, Any]) -> list[GroundingSource]:
    return [GroundingSource.model_validate(v) for k, v in state.items()
            if k.startswith(GROUNDING_PREFIX)]
