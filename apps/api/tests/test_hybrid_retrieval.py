"""Real PostgreSQL FTS and authorization; inference is an explicit deterministic double."""
# ruff: noqa: F811 -- pytest fixture imports are intentionally reused as test arguments.

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from sqlalchemy import delete, event, select, text
from sqlalchemy.orm import Session
from test_semantic_search import (
    Encoder,
    query,
    ready_source,
    search_stack,  # noqa: F401 -- integration fixture
    unit,
)
from test_source_ingestion import context  # noqa: F401 -- transitive fixture

from atlas_api import indexing
from atlas_api.hybrid_retrieval import (
    candidates,
    fuse,
    lexical_passages,
    lexical_query,
    rerank,
    retrieve,
)
from atlas_api.models import Membership
from atlas_api.rag_context import is_overview, resolve_selection, select_context
from atlas_api.rerank_provider import RerankUnavailable
from atlas_api.retrieval import Passage, SearchResults
from atlas_api.source_models import Source, SourceChunk


def passage(index: int) -> Passage:
    return Passage(
        source_id=uuid4(),
        chunk_id=uuid4(),
        title="Example",
        kind="url",
        text=f"Example {index}.",
        ordinal=index,
        start_offset=0,
        end_offset=10,
        page_number=None,
        url="https://example.org",
        similarity=0.7,
    )


def test_rrf_deduplicates_channel_votes_and_preserves_source_identity():
    first, second, third = [passage(i) for i in range(3)]
    ranked = fuse([first, second, second], [second, third])
    assert [p.chunk_id for p in ranked] == [second.chunk_id, first.chunk_id, third.chunk_id]
    assert ranked[0].text == second.text and ranked[0].source_id == second.source_id
    assert ranked[0].similarity == second.similarity
    assert "ranking_score" not in ranked[0].model_dump()
    assert fuse([], []) == []
    assert fuse([first], [])[0].chunk_id == first.chunk_id
    assert fuse([], [first])[0].chunk_id == first.chunk_id
    assert fuse([first, first, second], []) == fuse([first, second], [])
    assert fuse([first, second], [second, first]) == fuse([first, second], [second, first])


class Scores:
    def score(self, query, texts):
        return [1.0 if "exact" in text else 0.0 for text in texts]


def test_reranking_preserves_text_and_has_observable_safe_fallback(caplog):
    first, second = passage(0), passage(1).model_copy(update={"text": "An exact result."})
    initial = SearchResults(
        items=fuse([first, second], []), indexed_sources=1, incomplete_sources=0
    )
    result = rerank("exact", initial, Scores())
    assert result.rerank_status == "applied"
    assert result.items[0].chunk_id == second.chunk_id
    assert result.items[0].text == second.text

    class Unavailable:
        def score(self, query, texts):
            raise RerankUnavailable("timeout")

    fallback = rerank("a private question", initial, Unavailable())
    assert fallback.items == initial.items and fallback.rerank_status == "timeout"
    assert "timeout" in caplog.text and "private question" not in caplog.text
    assert second.text not in caplog.text


@pytest.mark.parametrize(
    "text",
    [
        "ETag",
        "If-None-Match",
        "Cache-Control",
        "304",
        "HTTP/3",
        '"weak comparison"',
        "  If-None-Match\u00a0 ",
        "ＥＴａｇ",
    ],
)
def test_postgres_fts_technical_identifiers_and_phrases(search_stack, text):
    client, engine, delivery, workspace = search_stack
    source = ready_source(
        engine,
        workspace,
        [
            "ETag If-None-Match uses weak comparison. Cache-Control accompanies 304 over HTTP/3.",
            "Weak recommendations and comparison tables are unrelated to the requested phrase.",
        ],
        kind="url",
    )
    indexing.reconcile(engine, delivery)
    indexing.process(engine, Encoder(), source, 1)
    with Session(engine) as db:
        user_id = db.scalar(select(Membership.user_id).where(Membership.workspace_id == workspace))
        found = lexical_passages(db, user_id, workspace, text, unit(0))
    assert found and found[0].ordinal == 0 and found[0].source_id == source
    if text.startswith('"'):
        assert len(found) == 1


@pytest.mark.parametrize("text", ["the and or", "   ", '"', ":*()!&|", "'; DROP TABLE users; --"])
def test_malformed_lexical_input_is_safe_and_stopwords_do_not_match(search_stack, text):
    _, engine, _, workspace = search_stack
    with Session(engine) as db:
        user_id = db.scalar(select(Membership.user_id).where(Membership.workspace_id == workspace))
        assert lexical_passages(db, user_id, workspace, text, unit(0)) == []


def test_selection_and_deletion_during_reranking_cannot_leak_stale_passages(search_stack):
    client, engine, delivery, workspace = search_stack
    selected = ready_source(engine, workspace, ["ETag exact technical evidence."])
    other = ready_source(engine, workspace, ["ETag evidence from an unselected document."])
    indexing.reconcile(engine, delivery)
    for source in [selected, other]:
        indexing.process(engine, Encoder(), source, 1)
    with Session(engine) as db:
        user_id = db.scalar(select(Membership.user_id).where(Membership.workspace_id == workspace))
        found = candidates(db, user_id, workspace, "ETag", unit(0), [selected])
    assert {item.source_id for item in found.items} == {selected}
    response = query(client, workspace, query="ETag", source_ids=[str(selected)])
    assert {item["source_id"] for item in response.json()["items"]} == {str(selected)}
    assert response.headers["X-Atlas-Retrieval"] == "hybrid"
    assert response.headers["X-Atlas-Rerank"] == "not_configured"

    class DeleteDuringScore:
        def score(self, query, texts):
            assert texts == ["ETag exact technical evidence."]
            with Session(engine) as db, db.begin():
                db.execute(delete(Source).where(Source.id == selected))
            return [1.0]

    client.app.state.reranker = DeleteDuringScore()
    response = query(client, workspace, query="ETag", source_ids=[str(selected)])
    assert response.status_code == 200 and response.json()["items"] == []


def test_session_revoked_during_reranking_is_checked_before_response(search_stack):
    client, engine, delivery, workspace = search_stack
    source = ready_source(engine, workspace, ["ETag exact technical evidence."])
    indexing.reconcile(engine, delivery)
    indexing.process(engine, Encoder(), source, 1)

    class RevokeDuringScore:
        def score(self, query, texts):
            with Session(engine) as db, db.begin():
                db.execute(delete(Membership).where(Membership.workspace_id == workspace))
            return [1.0]

    client.app.state.reranker = RevokeDuringScore()
    assert query(client, workspace, query="ETag").status_code == 404


@pytest.mark.parametrize(
    "question,broad",
    [
        ("Identify three genuinely useful or surprising insights from RFC 9110.", True),
        (
            "Identify three important insights from RFC 9110. Explain each insight, "
            "why it matters, and cite its source.",
            True,
        ),
        ("Summarize the main ideas of this document. Explain their practical significance.", True),
        ("Provide five important findings from the uploaded PDF, with citations.", True),
        ("Give an overview of RFC 9110 in bullet points.", True),
        ("Explain RFC 9110's ETag behavior.", False),
        ("Identify three insights specifically about conditional requests.", False),
        ("Give an overview of RFC 9110. Focus only on ETags.", False),
        ("Give an overview of RFC 9110. Specifically, focus on ETags.", False),
        ("Give an overview of RFC 9110. Specifically, explain why each point matters.", True),
        ("Identify three insights from RFC 9110, explain each one, and cite the source.", True),
        ("Summarize the main ideas of this document about conditional requests.", False),
        ("Summarize this document.", True),
        ("Summarize cache validation.", False),
        ("Explain three useful insights from RFC 9110 and why they matter.", True),
        ("Explain an interesting part of ETag validation.", False),
        ("Give an overview of RFC 9110's conditional requests.", False),
        ("Summarize RFC 9110 section 13.", False),
        ("Summarize RFC 9110, section 13.", False),
        ("Summarize this document’s key findings.", True),
        ("Give an overview of this document's main ideas about cache validation.", False),
        ("Give an overview of RFC 9110", True),
        ("Can I get an overview of RFC 9110?", True),
        ("Give an overview of RFC 9110 using bullet points.", True),
        ("Summarize RFC 9110's main ideas", True),
        ("Please provide an overview of RFC‑9110.", True),
        ("SUMMARIZE RFC 9110’S MAIN IDEAS!", True),
        ("Give an overview of this document's main ideas", True),
        ("What are the main ideas in the uploaded PDF?", True),
        ("Could you summarize it in plain English?", True),
        ("Summarize the main ideas.", True),
        ("Give three insights in plain English.", True),
        ("Please outline RFC-9110.", True),
        ("Overview: RFC 9110, in plain English.", True),
        ("Summarize RFC 9110 in three bullet points.", True),
        ("What are this document's main ideas in bullet points?", True),
        ("Summarize RFC 9110 for beginners.", True),
        ("Summarize its main ideas.", True),
        ('Give an overview of “RFC 9110”.', True),
        ("Explain RFC 9110's conditional requests", False),
        ("Give an overview of RFC 9110's ETag behavior", False),
        ("Give an overview of RFC 9110’s ETag behavior.", False),
        ("Give an overview of this document's main ideas related to ETags", False),
        ("Summarize the document's section on conditional requests", False),
        ("Summarize it, focusing on cache validation.", False),
        ("What are its main ideas concerning conditional requests?", False),
        ('Give an overview of "conditional requests".', False),
        ("Overview: ETags.", False),
        ("Give an overview of RFC 9110 for cache validation.", False),
        ("Summarize RFC 9110 in the context of ETags.", False),
        ("Give an overview of RFC 9110 in bullet points, related to ETags.", False),
        ("What are this document's main ideas in bullet points related to ETags?", False),
        ("Give an overview of If-None-Match.", False),
        ("Summarize the If-None-Match behavior in RFC 9110.", False),
        ("Give three insights about cache validation.", False),
        ("Summarize all uploaded sources.", True),
        ("Can you summarize these sources?", True),
        ("What is the X-Insights header used for?", False),
        ("Why is the safe method definition interesting?", False),
    ],
)
def test_overview_intent_keeps_specific_topics_on_the_retrieval_path(question, broad):
    assert is_overview(question) is broad


def test_overview_recognizes_an_indexed_title_without_accepting_topic_suffixes():
    titles = ["RFC 9110 (HTTP Semantics)", "HTTP Field Guide"]
    assert is_overview("Summarize HTTP Field Guide.", titles)
    assert is_overview("Give an overview of “HTTP Field Guide”.", titles)
    assert is_overview("Summarize the HTTP Field Guide.", titles)
    assert not is_overview('Give an overview of "HTTP Field Guide", limited to caching.', titles)
    assert is_overview("Give an overview of RFC 9110 (HTTP Semantics).", titles)
    assert not is_overview("Summarize HTTP Field Guide with a focus on ETags.", titles)
    assert not is_overview("Give an overview of RFC 9110 (conditional requests).", titles)


@pytest.mark.parametrize(("question", "broad"), [
    ("Give an overview of ‘Field Guide.pdf’ in bullet points, and only focus on ETags.", False),
    ("Give an overview of ‘Field Guide.pdf’ in bullet points", True),
    ("Give an overview of ‘Field Guide.pdf’ in bullet points related to ETags.", False),
])
def test_overview_formatting_preserves_explicit_topic_scope(question, broad):
    assert is_overview(question, ["Field Guide.pdf"]) is broad


@pytest.mark.parametrize(("question", "identifier", "mechanism", "condition", "result"), [
    (
        "Under what conditions does a server return 304 Not Modified when processing "
        "If-None-Match?",
        "If-None-Match",
        "The If-None-Match field makes the method conditional on the selected entity tag.",
        "Recipients compare the entity tags in If-None-Match using weak comparison.",
        "An If-None-Match tag matching the selected representation makes the condition false.\n\n"
        "For a false If-None-Match condition, GET and HEAD yield 304; other methods yield 412.",
    ),
    (
        "When does the scheduler pause a job while evaluating Burst-Limit?",
        "Burst-Limit",
        "The Burst-Limit policy applies to each tenant's rolling dispatch window.",
        "The Burst-Limit threshold is compared with the number of jobs already dispatched.",
        "Burst-Limit is exceeded if the dispatch count reaches the configured threshold.\n\n"
        "The scheduler pauses the job until the window resets when Burst-Limit is exceeded.",
    ),
])
def test_conditional_context_keeps_comparison_and_result_below_top_ranked_background(
    question, identifier, mechanism, condition, result,
):
    source_id = uuid4()
    backgrounds = [
        "An operator can display recent response codes in the status panel.",
        "A stalled process can record a message with diagnostic details.",
        "The protocol reference describes each response in numeric order.",
        "The console stores recent execution events for later analysis.",
    ]
    texts = [f"See {identifier} for the related policy. " + (background + " ") * 13
             for background in backgrounds]
    texts.extend([f"{mechanism}\n\n{condition}", result])
    candidates = [
        passage(index).model_copy(update={
            "source_id": source_id, "text": text, "ranking_score": 1 / (index + 1),
        })
        for index, text in enumerate(texts)
    ]
    selected = select_context(candidates, question, max_bytes=4000)
    by_id = {item.chunk_id: item for item in selected}
    assert all(by_id.get(item.chunk_id) == item for item in candidates[-2:])
    assert sum(len(item.text.encode()) + len(item.title.encode()) + 160
               for item in selected) <= 4000

    comparison, outcome = candidates[-2:]
    unrelated = comparison.model_copy(update={"source_id": uuid4(), "chunk_id": uuid4()})
    evidence = [comparison, outcome, candidates[0], unrelated]
    assert resolve_selection('{"evidence_ids":["S2"]}', evidence, question=question) == [
        comparison, outcome,
    ]
    assert resolve_selection('{"evidence_ids":[]}', evidence, question=question) == []


def test_expression_index_is_usable_and_tracks_replaced_text_transactionally(search_stack):
    _, engine, delivery, workspace = search_stack
    source = ready_source(engine, workspace, ["ETag identifies the old representation."])
    indexing.reconcile(engine, delivery)
    indexing.process(engine, Encoder(), source, 1)
    with Session(engine) as db, db.begin():
        db.execute(text("SET LOCAL enable_seqscan=off"))
        plan = "\n".join(
            db.scalars(
                text(
                    "EXPLAIN SELECT id FROM source_chunks WHERE "
                    "to_tsvector('english'::regconfig,text) @@ "
                    "websearch_to_tsquery('english', :query)"
                ),
                {"query": "ETag"},
            )
        )
        assert "ix_source_chunks_search" in plan
        chunk = db.scalar(select(SourceChunk).where(SourceChunk.source_id == source))
        chunk.text = "Cache-Control describes the new representation policy."
    with Session(engine) as db:
        user_id = db.scalar(select(Membership.user_id).where(Membership.workspace_id == workspace))
        assert lexical_passages(db, user_id, workspace, "ETag", unit(0)) == []
        assert (
            lexical_passages(db, user_id, workspace, "Cache-Control", unit(0))[0].source_id
            == source
        )


def test_adjacent_chat_evidence_is_scored_before_selection_with_real_identity(search_stack):
    _, engine, delivery, workspace = search_stack
    texts = [f"Generic observations from record {i}." for i in range(40)]
    texts[20] = "ETag is the exact search target."
    texts[21] = "The adjacent passage explains weak comparison in more detail."
    source = ready_source(engine, workspace, texts)
    indexing.reconcile(engine, delivery)
    generation = 1
    while generation is not None:
        generation = indexing.process(engine, Encoder(), source, generation)
    with Session(engine) as db:
        user_id = db.scalar(select(Membership.user_id).where(Membership.workspace_id == workspace))

    class PreferNeighbor:
        def score(self, query, passages):
            assert len(passages) <= 24
            assert texts[21] in passages
            return [2.0 if value == texts[21] else 0.0 for value in passages]

    result = retrieve(engine, user_id, workspace, "ETag", unit(0), PreferNeighbor(), adjacent=True)
    first = result.items[0]
    assert first.text == texts[21] and first.source_id == source and first.ordinal == 21
    assert first.similarity == pytest.approx(0)


def test_negative_only_and_stopword_searches_do_not_vote_for_unrelated_indexed_text(search_stack):
    _, engine, delivery, workspace = search_stack
    source = ready_source(engine, workspace, ["Completely unrelated evidence."])
    indexing.reconcile(engine, delivery)
    indexing.process(engine, Encoder(), source, 1)
    with Session(engine) as db:
        user_id = db.scalar(select(Membership.user_id).where(Membership.workspace_id == workspace))
        for query in ["-ETag", "the and or"]:
            assert lexical_passages(db, user_id, workspace, query, unit(0)) == []


def test_candidate_channels_share_one_snapshot_during_index_publication(search_stack):
    client, engine, delivery, workspace = search_stack
    source = ready_source(engine, workspace, ["ETag transactional indexing evidence."])
    indexing.reconcile(engine, delivery)
    indexed = False

    def finish_index(_connection, _cursor, statement, _params, _context, _many):
        nonlocal indexed
        if not indexed and "websearch_to_tsquery" in statement:
            indexed = True
            indexing.process(engine, Encoder(), source, 1)

    event.listen(engine, "before_cursor_execute", finish_index)
    try:
        first = query(client, workspace, query="ETag").json()
    finally:
        event.remove(engine, "before_cursor_execute", finish_index)
    assert indexed and first == {"items": [], "indexed_sources": 0, "incomplete_sources": 1}
    assert query(client, workspace, query="ETag").json()["indexed_sources"] == 1


def test_focused_retrieval_reserves_candidates_for_small_selected_source(search_stack):
    _, engine, delivery, workspace = search_stack
    large = ready_source(engine, workspace, [
        f"Coastal lab schedule {i}: the lab opens at 08:00 on weekdays."
        for i in range(40)
    ])
    small = ready_source(engine, workspace, [
        "The second schedule says the laboratory opens at 09:00 on weekdays.",
    ])
    indexing.reconcile(engine, delivery)
    for source in (large, small):
        generation = 1
        while generation is not None:
            generation = indexing.process(engine, Encoder(), source, generation)
    with Session(engine) as db:
        user_id = db.scalar(select(Membership.user_id).where(Membership.workspace_id == workspace))

    class CheckCoverage:
        def score(self, query, texts):
            assert len(texts) <= 24
            assert any("09:00" in passage for passage in texts)
            return [float("09:00" in passage) for passage in texts]

    def focused():
        return retrieve(
            engine, user_id, workspace, "Coastal lab schedule", unit(0),
            CheckCoverage(), 24, [large, small], adjacent=True,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: focused(), range(2)))
    for result in results:
        assert result.items[0].source_id == small
        assert {item.source_id for item in result.items} == {large, small}

    unselected = retrieve(engine, user_id, workspace, "Coastal lab schedule", unit(0), Scores())
    assert {item.source_id for item in unselected.items} == {large}

    class DeleteThenFail(CheckCoverage):
        def score(self, query, texts):
            super().score(query, texts)
            with Session(engine) as db, db.begin():
                db.execute(delete(Source).where(Source.id == small))
            raise RerankUnavailable("invalid_response")

    fallback = retrieve(
        engine, user_id, workspace, "Coastal lab schedule", unit(0),
        DeleteThenFail(), 24, [large, small], adjacent=True,
    )
    assert fallback.rerank_status == "invalid_response"
    assert {item.source_id for item in fallback.items} == {large}


def test_overwrite_paraphrase_retrieves_lost_update_passage(search_stack):
    _, engine, delivery, workspace = search_stack
    source = ready_source(engine, workspace, [
        "A paint editor changes an illustration.",
        "Concurrent requests can prevent the lost update problem using preconditions.",
    ])
    indexing.reconcile(engine, delivery)
    indexing.process(engine, Encoder(), source, 1)
    with Session(engine) as db:
        user_id = db.scalar(select(Membership.user_id).where(Membership.workspace_id == workspace))
        query = "How can one editor stop a second editor from accidentally overwriting their work?"
        result = candidates(db, user_id, workspace, query, unit(0))
    assert result.items[0].ordinal == 1


@pytest.mark.parametrize("query", [
    'How do I prevent "accidental overwrites"?',
    "How do I prevent overwrites OR data loss?",
    "How do I prevent overwrites -files?",
    "How do I overwrite this file?",
])
def test_overwrite_expansion_preserves_explicit_syntax_and_other_intents(query):
    assert lexical_query(query) == query
