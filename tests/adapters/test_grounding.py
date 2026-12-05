"""Grounding capture: source ids, citation markers and snippets from Google's grounding metadata."""

from google.genai import types

from supplier_risk.adapters.agents.adk.grounding import annotate_content, source_id_for, sources_from_metadata
from tests.support.fakes import REDIRECT, SEARCH_LINES, SRC, search_script


def test_markers_use_utf8_byte_offsets():
    text = "Grève au port — délais. Second fact."
    first = "Grève au port — délais."
    gm = types.GroundingMetadata(
        grounding_chunks=[
            types.GroundingChunk(web=types.GroundingChunkWeb(uri=REDIRECT, title="lemonde.fr")),
            types.GroundingChunk(web=types.GroundingChunkWeb(uri="https://b.example/x", title="B")),
        ],
        grounding_supports=[
            types.GroundingSupport(segment=types.Segment(end_index=len(first.encode())), grounding_chunk_indices=[0]),
            types.GroundingSupport(segment=types.Segment(end_index=len(text.encode())), grounding_chunk_indices=[1]),
        ],
    )
    sources = sources_from_metadata(gm)
    assert sources[0].snippets == [] and sources[1].snippets == []  # these supports carry no segment text
    out = annotate_content(types.Content(role="model", parts=[types.Part(text=text)]), gm, sources)
    joined = "".join(p.text for p in out.parts)
    assert joined.startswith(f"{first} [{SRC}] Second fact. [{source_id_for('https://b.example/x')}]")
    assert f"[{SRC}] lemonde.fr (lemonde.fr)" in joined
    assert sources[1].domain == "b.example"


def test_snippet_is_the_whole_bullet_line_including_date_label():
    resp = search_script(None)
    sources = sources_from_metadata(resp.grounding_metadata, [resp.content.parts[0].text])
    assert sources[0].snippets == SEARCH_LINES  # segments skip the prefix; snippets put it back
