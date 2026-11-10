"""Read-only preflight for M05 upgrade; never prints answers, prompts or source text."""

import json

from sqlalchemy import inspect, text

from atlas_api.config import get_settings
from atlas_api.database import make_engine


def report(connection) -> dict:
    if not inspect(connection).has_table("chat_turns"):
        return {"generating_turns": [], "ambiguous_legacy_answers": []}
    generating = connection.scalars(text(
        "SELECT id FROM chat_turns WHERE status = 'generating' ORDER BY id"
    )).all()
    ambiguous = connection.scalars(text("""
        SELECT current.id FROM chat_turns current WHERE current.status = 'complete'
            AND (NOT current.retrieval_metadata ? 'context_chunks'
                OR EXISTS (SELECT 1 FROM jsonb_array_elements_text(
                    current.retrieval_metadata->'context_chunks'
                ) chunk WHERE NOT EXISTS (SELECT 1 FROM source_chunks WHERE id = chunk.value::uuid))
                OR (current.retrieval_metadata->>'lineage_version' IS DISTINCT FROM '1'
                    AND NOT (current.prompt_version = 'atlas-grounded-v8'
                        AND current.retrieval_metadata ? 'direct_context_chunks')
                    AND EXISTS (SELECT 1 FROM chat_turns previous
                        WHERE previous.conversation_id = current.conversation_id
                        AND (previous.created_at, previous.id) < (current.created_at, current.id)
                        AND (previous.status = 'complete'
                            OR previous.outcome = 'evidence_removed'))))
        ORDER BY current.id
    """)).all()
    return {"generating_turns": list(map(str, generating)),
            "ambiguous_legacy_answers": list(map(str, ambiguous))}


def main() -> None:
    engine = make_engine(get_settings())
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            result = report(connection)
        print(json.dumps(result))
        if any(result.values()):
            raise SystemExit(1)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
