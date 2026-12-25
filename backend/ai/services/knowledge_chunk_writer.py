"""Shared retrieval-row projection for ingestion and full reindex."""
from __future__ import annotations
import json
from typing import Any, Callable
from ai.chunking.engine import Chunk, ChunkingEngine
from ai.providers.embedding import EmbeddingContract
from ai.services.knowledge_metadata import chunk_projection_metadata
from ai.services.semantic_vectors import SemanticBatch

def insert_document_chunks(
    cursor,
    columns: set[str],
    *,
    document_id: str,
    metadata: dict[str, Any],
    semantic_columns: dict[str, Any],
    chunks: list[Chunk],
    vectors: list[list[float]],
    contract: EmbeddingContract,
    embedding_info: dict[str, object],
    semantic_batch: SemanticBatch,
    now: str,
    as_json: Callable[[dict[str, Any]], Any],
    source_context: dict[str, Any] | None = None,
) -> None:
    """Write into the caller's transaction after its provider and column guards.

    Ingestion overlays source context. Reindex rebuilds from stored metadata
    alone. Never copy the semantic document_id over the physical parent key.
    """
    indexed = {key: value for key, value in semantic_columns.items() if key != "document_id" and key in columns}
    last_shape = None
    for index, (chunk, vector) in enumerate(zip(chunks, vectors)):
        section = chunk.to_dict()["section"]
        if source_context is None:
            context = {"chunk_index": index, "chunk_idx": index}
        else:
            context = {"chunk_idx": index, "chunk_index": index, **source_context}
        projection = chunk_projection_metadata({**metadata, **chunk.metadata, **context, "section": section})
        # A numeric vector needs only one float serialization. Preserve the
        # legacy JSON spacing and the compact pgvector literal byte-for-byte.
        legacy = json.dumps(vector)
        compact = legacy.replace(", ", ",") if '"' not in legacy else json.dumps(vector, separators=(",", ":"))
        chunk_values = {
            "id": chunk.chunk_id,
            "document_id": document_id,
            "content": chunk.raw_content,
            "raw_content": chunk.raw_content,
            "embedding_content": chunk.embedding_content,
            "embedding": legacy,
            "embedding_vector": compact,
            "search_text": f"{section}\n{chunk.embedding_content}",
            "retrieval_index_version": "retrieval-v1",
            "metadata_json": as_json(projection),
            "page": int(chunk.page or chunk.source_locator.get("line_start") or index + 1),
            "section": section,
            "created_at": now,
            "parent_chunk_id": chunk.parent_chunk_id,
            "chunk_role": chunk.chunk_role,
            "chunk_type": chunk.chunk_type,
            "ordinal": chunk.ordinal,
            "heading_path_json": json.dumps(list(chunk.heading_path), ensure_ascii=False),
            "token_count": chunk.token_count,
            "content_hash": chunk.content_hash,
            "source_locator_json": json.dumps(chunk.source_locator, ensure_ascii=False),
            "chunking_version": "v2",
            "is_retrieval_candidate": 1 if chunk.is_retrieval_candidate else 0,
            "oversize_reason": chunk.oversize_reason,
            "chunker_version": ChunkingEngine.chunker_version,
            "structure_types_json": json.dumps(list(chunk.structure_types), ensure_ascii=False),
            "neighbor_chunk_ids_json": json.dumps(list(chunk.neighbor_chunk_ids), ensure_ascii=False),
            "parser_version": chunk.parser_version,
            "document_version": chunk.document_version,
            "index_version": chunk.index_version,
            "embedding_mode": contract.mode,
            "embedding_contract_version": contract.contract_version,
        }
        vector_fields = {
            "chunk_index": index,
            "embedding_model": embedding_info.get("embedding_model"),
            "embedding_dimensions": len(vector),
            "embedding_version": embedding_info.get("embedding_version"),
        }
        if source_context is None:
            chunk_values.update(vector_fields)
            chunk_values.update(indexed)
        else:
            chunk_values.update(indexed)
            chunk_values.update(vector_fields)
        chunk_values.update(semantic_batch.columns_for(index, chunk.embedding_content, now=now))
        # Semantic vectors may be absent on individual rows, even in an OK
        # batch. Omit missing columns rather than substituting explicit NULL.
        shape = tuple(key for key in chunk_values if key in columns)
        if shape != last_shape:
            statement = ( f"INSERT INTO ai_document_chunk ({', '.join(shape)}) "  f"VALUES ({', '.join('?' for _ in shape)})")
            last_shape = shape
        cursor.execute(statement, [chunk_values[key] for key in shape])
