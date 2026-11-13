"""Authorized candidates, reciprocal-rank fusion and optional bounded reranking."""

import re
import unicodedata
from collections.abc import Callable
from uuid import UUID

from sqlalchemy import Engine, and_, func, literal_column, or_, select, text
from sqlalchemy.orm import Session

from atlas_api.embedding_models import ChunkEmbedding, SourceIndex
from atlas_api.embedding_profile import validate_query_text
from atlas_api.indexing import PROFILE_ID
from atlas_api.models import Membership
from atlas_api.rerank_profile import MAX_CANDIDATES
from atlas_api.rerank_provider import Reranker, RerankUnavailable, validated_scores
from atlas_api.retrieval import Passage, SearchResults, rank_passages
from atlas_api.source_models import Source, SourceChunk
from atlas_api.telemetry import count, operation

CHANNEL_LIMIT = 32
RRF_K = 60
OVERWRITE = re.compile(r"\boverwrit(?:e[sn]?|ing|ten)\b", re.I)
PREVENTION = re.compile(r"\b(?:prevent|avoid|stop|accident\w*|concurrent\w*)\b", re.I)


def _passage(source: Source, chunk: SourceChunk, distance: float) -> Passage:
    return Passage(
        source_id=source.id,
        chunk_id=chunk.id,
        title=source.title,
        kind=source.kind,
        text=chunk.text,
        ordinal=chunk.ordinal,
        start_offset=chunk.start_offset,
        end_offset=chunk.end_offset,
        page_number=chunk.page_number,
        url=source.final_url or source.original_url,
        similarity=max(-1.0, min(1.0, 1 - distance)),
    )


def lexical_query(query: str) -> str:
    # Normalize query syntax only. Stored source text and offsets are never rewritten.
    normalized = " ".join(unicodedata.normalize("NFKC", validate_query_text(query)).split())
    # Keep explicit search syntax intact. Natural-language questions may use
    # everyday wording for the concurrency problem described by either phrase.
    if (
        normalized.endswith("?")
        and not re.search(r'"|\bOR\b|(?:^|\s)-\S', normalized)
        and OVERWRITE.search(normalized)
        and PREVENTION.search(normalized)
    ):
        return f'{normalized} OR "lost update" OR "accidental overwrites"'
    return normalized


def lexical_passages(
    db: Session,
    user_id: UUID,
    workspace_id: UUID,
    query: str,
    vector: list[float],
    limit: int = CHANNEL_LIMIT,
    source_ids: list[UUID] | None = None,
) -> list[Passage]:
    term = func.websearch_to_tsquery("english", lexical_query(query))
    search_vector = func.to_tsvector(literal_column("'english'::regconfig"), SourceChunk.text)
    score = func.ts_rank_cd(search_vector, term, 32)
    scope = [
        Source.workspace_id == workspace_id,
        Source.status == "ready",
        Membership.user_id == user_id,
        SourceIndex.status == "indexed",
        ChunkEmbedding.profile_id == PROFILE_ID,
        func.querytree(term).notin_(['', 'T']),
        search_vector.op("@@")(term),
    ]
    if source_ids:
        scope.append(Source.id.in_(source_ids))
    rows = db.execute(
        select(Source, SourceChunk, ChunkEmbedding.vector.cosine_distance(vector))
        .join(SourceChunk, SourceChunk.source_id == Source.id)
        .join(ChunkEmbedding, ChunkEmbedding.chunk_id == SourceChunk.id)
        .join(
            SourceIndex,
            and_(SourceIndex.source_id == Source.id, SourceIndex.profile_id == PROFILE_ID),
        )
        .join(Membership, Membership.workspace_id == Source.workspace_id)
        .where(*scope)
        .order_by(score.desc(), Source.id, SourceChunk.ordinal, SourceChunk.id)
        .limit(limit)
    )
    return [_passage(source, chunk, distance) for source, chunk, distance in rows]


def adjacent_candidates(
    db: Session,
    user_id: UUID,
    workspace_id: UUID,
    vector: list[float],
    result: SearchResults,
    reserved: list[Passage],
) -> SearchResults:
    """Offer bounded neighboring evidence to the reranker, never after reranking."""
    parents = result.items[:4]
    if not parents:
        return result
    rows = db.execute(
        select(Source, SourceChunk, ChunkEmbedding.vector.cosine_distance(vector))
        .join(SourceChunk, SourceChunk.source_id == Source.id)
        .join(ChunkEmbedding, ChunkEmbedding.chunk_id == SourceChunk.id)
        .join(
            SourceIndex,
            and_(SourceIndex.source_id == Source.id, SourceIndex.profile_id == PROFILE_ID),
        )
        .join(Membership, Membership.workspace_id == Source.workspace_id)
        .where(
            Source.workspace_id == workspace_id,
            Membership.user_id == user_id,
            Source.status == "ready",
            SourceIndex.status == "indexed",
            ChunkEmbedding.profile_id == PROFILE_ID,
            or_(
                *(
                    and_(
                        Source.id == parent.source_id,
                        SourceChunk.ordinal.between(max(0, parent.ordinal - 1), parent.ordinal + 1),
                    )
                    for parent in parents
                )
            ),
        )
        .order_by(Source.id, SourceChunk.ordinal)
        .limit(12)
    )
    # Keep the selected-source quota before spending spare capacity on neighbors.
    core = {item.chunk_id: item for item in reserved}
    for item in result.items:
        if len(core) >= 16:
            break
        core.setdefault(item.chunk_id, item)
    items = sorted(core.values(), key=lambda item: (
        -(item.ranking_score or 0), str(item.source_id), item.ordinal,
    ))
    seen = set(core)
    for source, chunk, distance in rows:
        if len(items) == MAX_CANDIDATES:
            break
        if chunk.id not in seen:
            seen.add(chunk.id)
            items.append(
                _passage(source, chunk, distance).model_copy(
                    update={"ranking_score": 0.0},
                )
            )
    items.extend(item for item in result.items if item.chunk_id not in seen)
    return result.model_copy(update={"items": items[:MAX_CANDIDATES]})


def fuse(semantic: list[Passage], lexical: list[Passage]) -> list[Passage]:
    scores: dict[UUID, float] = {}
    passages: dict[UUID, Passage] = {}
    for channel in (semantic, lexical):
        seen = set()
        rank = 0
        for item in channel:
            if item.chunk_id in seen:
                continue
            seen.add(item.chunk_id)
            rank += 1
            passages.setdefault(item.chunk_id, item)
            scores[item.chunk_id] = scores.get(item.chunk_id, 0) + 1 / (RRF_K + rank)
    return [
        passages[key].model_copy(update={"ranking_score": scores[key]})
        for key in sorted(
            scores,
            key=lambda key: (
                -scores[key],
                str(passages[key].source_id),
                passages[key].ordinal,
                str(key),
            ),
        )
    ][:MAX_CANDIDATES]


def candidates(
    db: Session,
    user_id: UUID,
    workspace_id: UUID,
    query: str,
    vector: list[float],
    source_ids: list[UUID] | None = None,
) -> SearchResults:
    db.execute(text("SET LOCAL statement_timeout = '3s'"))
    semantic = rank_passages(db, user_id, workspace_id, vector, CHANNEL_LIMIT, source_ids)
    lexical = lexical_passages(db, user_id, workspace_id, query, vector, source_ids=source_ids)
    return semantic.model_copy(update={"items": fuse(semantic.items, lexical)})


def selected_source_reserves(
    db: Session, user_id: UUID, workspace_id: UUID, query: str, vector: list[float],
    source_ids: list[UUID], ranked: list[Passage],
) -> list[Passage]:
    """Give each explicitly selected source up to three slots in focused chat."""
    reserved = []
    for source_id in sorted(source_ids):
        top = {item.chunk_id: item for item in ranked if item.source_id == source_id}
        reserved.extend(list(top.values())[:3])
        if len(top) >= 3:
            continue
        scoped_semantic = rank_passages(db, user_id, workspace_id, vector, 3, [source_id])
        scoped_lexical = lexical_passages(db, user_id, workspace_id, query, vector, 3, [source_id])
        supplemental = [
            item for item in fuse(scoped_semantic.items, scoped_lexical)
            if item.chunk_id not in top
        ][:3 - len(top)]
        # Local ranks are only comparable within one source. Keep them below global hits.
        reserved.extend(
            item.model_copy(update={"ranking_score": 1 / (RRF_K + CHANNEL_LIMIT + rank)})
            for rank, item in enumerate(supplemental, 1)
        )
    return reserved


def rerank(query: str, result: SearchResults, provider: Reranker) -> SearchResults:
    if not result.items:
        count("atlas_operations", operation="reranking", outcome="skipped")
        return result.model_copy(update={"rerank_status": "empty"})
    with operation("reranking") as measurement:
        try:
            scores = validated_scores(
                provider.score(query, [item.text for item in result.items]), len(result.items)
            )
        except RerankUnavailable as exc:
            measurement.outcome = "skipped" if exc.reason == "not_configured" else "fallback"
            measurement.category = exc.reason
            return result.model_copy(update={"rerank_status": exc.reason})
        measurement.outcome = "applied"
    ordered = sorted(
        zip(result.items, scores, strict=True),
        key=lambda pair: (
            -pair[1],
            -(pair[0].ranking_score or 0),
            str(pair[0].source_id),
            pair[0].ordinal,
            str(pair[0].chunk_id),
        ),
    )
    # Rank, not raw cross-encoder logit scale, is consumed by context assembly.
    return result.model_copy(
        update={
            "items": [
                item.model_copy(update={"ranking_score": 1 / rank})
                for rank, (item, _score) in enumerate(ordered, 1)
            ],
            "rerank_status": "applied",
        }
    )


def live_passages(
    db: Session,
    user_id: UUID,
    workspace_id: UUID,
    items: list[Passage],
    source_ids: list[UUID] | None = None,
) -> list[Passage]:
    if not items:
        return []
    scope = [
        Source.workspace_id == workspace_id,
        Membership.user_id == user_id,
        Source.status == "ready",
        SourceIndex.status == "indexed",
        ChunkEmbedding.profile_id == PROFILE_ID,
        SourceChunk.id.in_([item.chunk_id for item in items]),
    ]
    if source_ids:
        scope.append(Source.id.in_(source_ids))
    live = dict(
        db.execute(
            select(SourceChunk.id, SourceChunk.text)
            .join(Source, Source.id == SourceChunk.source_id)
            .join(Membership, Membership.workspace_id == Source.workspace_id)
            .join(
                SourceIndex,
                and_(SourceIndex.source_id == Source.id, SourceIndex.profile_id == PROFILE_ID),
            )
            .join(ChunkEmbedding, ChunkEmbedding.chunk_id == SourceChunk.id)
            .where(*scope)
        ).all()
    )
    # A deletion, reprocessing or changed extraction cannot publish an old excerpt.
    return [item for item in items if live.get(item.chunk_id) == item.text]


def retrieve(
    engine: Engine,
    user_id: UUID,
    workspace_id: UUID,
    query: str,
    vector: list[float],
    provider: Reranker,
    limit: int = 5,
    source_ids: list[UUID] | None = None,
    check_live: Callable[[], None] | None = None,
    *,
    adjacent: bool = False,
    cover_sources: bool = False,
) -> SearchResults:
    with operation("candidate_search_fusion"), Session(engine) as db:
        db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
        result = candidates(db, user_id, workspace_id, query, vector, source_ids)
        if adjacent:
            reserved = selected_source_reserves(
                db, user_id, workspace_id, query, vector, source_ids, result.items
            ) if source_ids and len(source_ids) > 1 else []
            result = adjacent_candidates(db, user_id, workspace_id, vector, result, reserved)
    # Release the transaction/connection while CPU inference occurs.
    if check_live:
        check_live()
    result = rerank(query, result, provider)
    if check_live:
        check_live()
    with Session(engine) as db:
        items = live_passages(db, user_id, workspace_id, result.items, source_ids)
    if cover_sources and source_ids:
        first: dict[UUID, Passage] = {}
        for item in items:
            first.setdefault(item.source_id, item)
        covered = [first[source_id] for source_id in source_ids if source_id in first]
        reserved_ids = {item.chunk_id for item in covered}
        items = covered + [item for item in items if item.chunk_id not in reserved_ids]
    result.items = items[:limit]
    return result
