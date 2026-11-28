"""Small KB retriever: Weaviate + OpenAI embeddings when configured, safe local fallback otherwise."""
from __future__ import annotations

import json
import math
import os
import re
import uuid
from functools import lru_cache
from typing import Any


STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "but", "by", "can", "could",
    "do", "does", "for", "from", "have", "how", "i", "in", "is", "it", "its", "me",
    "my", "of", "on", "or", "please", "since", "the", "then", "this", "to", "up",
    "very", "was", "were", "what", "when", "where", "with", "would", "you", "your",
    "keeps", "keep", "every", "again", "also", "issue", "help", "fix", "kal", "se", "mera",
    "bahut", "chal", "raha", "hai", "not", "working", "calls", "stopped", "stop", "slowly",
    "redacted", "employee", "id", "old", "email",
}

SYNONYMS = {
    "disconnecting": "disconnect", "disconnects": "disconnect", "disconnected": "disconnect",
    "drops": "disconnect", "dropping": "disconnect", "drop": "disconnect",
    "syncing": "sync", "synced": "sync", "syncs": "sync",
    "macbook": "mac", "macos": "mac", "microphone": "mic", "mics": "mic",
    "locked": "lock", "lockout": "lock", "unlocked": "lock",
    "spilled": "liquid", "spill": "liquid", "coffee": "liquid",
    "printers": "printer", "outages": "outage", "software": "software",
    "laptops": "laptop", "computers": "computer", "teams": "teams",
}


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[a-zA-Z0-9]+", (text or "").lower())
    result = set()
    for word in words:
        word = SYNONYMS.get(word, word)
        if len(word) > 1 and word not in STOPWORDS:
            result.add(word)
    return result


def lexical_score(query: str, article: dict[str, Any]) -> float:
    """Transparent local score, used when cloud retrieval is not available."""
    query_tokens = _tokens(query)
    if not query_tokens:
        return 0.0
    title_tokens = _tokens(article.get("title", ""))
    body_tokens = _tokens(article.get("answer", ""))
    # Title matches are stronger; body matches supply broader context.
    matched = query_tokens & (title_tokens | body_tokens)
    title_matches = query_tokens & title_tokens
    coverage = len(matched) / len(query_tokens)
    title_bonus = min(0.20, 0.10 * len(title_matches))
    return round(min(1.0, coverage + title_bonus), 3)


def local_retrieve(query: str, knowledge_base: list[dict[str, Any]]) -> dict[str, Any]:
    ranked = sorted(
        ((lexical_score(query, article), article) for article in knowledge_base),
        key=lambda item: item[0],
        reverse=True,
    )
    score, article = ranked[0] if ranked else (0.0, None)
    return {"article": article, "score": score, "backend": "local keyword retrieval", "status": "Local fallback", "embedding_tokens": 0}


def _make_openai_client(api_key: str):
    from openai import OpenAI
    return OpenAI(api_key=api_key, timeout=20.0, max_retries=1)


@lru_cache(maxsize=4)
def _embed_articles(kb_json: str, api_key: str, model: str) -> tuple[tuple[float, ...], ...]:
    """Batch-embed static KB articles once per process. No employee content is passed here."""
    from openai import OpenAI
    articles = json.loads(kb_json)
    texts = [f"{item['title']}\n{item['category']}\n{item['answer']}" for item in articles]
    response = OpenAI(api_key=api_key, timeout=20.0, max_retries=1).embeddings.create(model=model, input=texts)
    return tuple(tuple(row.embedding) for row in response.data)


def _embed_query(query: str, api_key: str, model: str) -> tuple[list[float], int]:
    # query must already have passed mask_secrets() in app.py
    client = _make_openai_client(api_key)
    response = client.embeddings.create(model=model, input=[query])
    usage = getattr(response, "usage", None)
    return response.data[0].embedding, int(getattr(usage, "prompt_tokens", 0) or 0)


@lru_cache(maxsize=3)
def _get_weaviate_collection(url: str, api_key: str):
    import weaviate
    from weaviate.classes.config import Configure, DataType, Property, VectorDistances
    from weaviate.classes.init import Auth

    client = weaviate.connect_to_weaviate_cloud(
        cluster_url=url,
        auth_credentials=Auth.api_key(api_key),
    )
    name = "ITHelpdeskKB"
    if not client.collections.exists(name):
        client.collections.create(
            name=name,
            vector_config=Configure.Vectors.self_provided(
                vector_index_config=Configure.VectorIndex.hnsw(distance_metric=VectorDistances.COSINE)
            ),
            properties=[
                Property(name="article_id", data_type=DataType.TEXT),
                Property(name="title", data_type=DataType.TEXT),
                Property(name="category", data_type=DataType.TEXT),
                Property(name="answer", data_type=DataType.TEXT),
            ],
        )
    return client, client.collections.get(name)


def _sync_weaviate_articles(collection, articles: list[dict[str, Any]], vectors: tuple[tuple[float, ...], ...]):
    """Idempotently insert or replace the eight static KB objects."""
    for article, vector in zip(articles, vectors):
        object_id = uuid.uuid5(uuid.NAMESPACE_URL, f"helpdesk-kb:{article['id']}")
        properties = {
            "article_id": article["id"],
            "title": article["title"],
            "category": article["category"],
            "answer": article["answer"],
        }
        existing = collection.query.fetch_object_by_id(object_id)
        if existing is None:
            collection.data.insert(properties=properties, vector=list(vector), uuid=object_id)
        else:
            collection.data.replace(uuid=object_id, properties=properties, vector=list(vector))


def retrieve(query: str, knowledge_base: list[dict[str, Any]], min_confidence: float) -> dict[str, Any]:
    """Try Weaviate first. Any cloud/API failure degrades to local retrieval, never to guessing."""
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    weaviate_url = os.getenv("WEAVIATE_URL", "").strip()
    weaviate_key = os.getenv("WEAVIATE_API_KEY", "").strip()
    embedding_model = os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")

    if api_key and weaviate_url and weaviate_key:
        embedding_tokens = 0
        try:
            kb_json = json.dumps(knowledge_base, sort_keys=True)
            article_vectors = _embed_articles(kb_json, api_key, embedding_model)
            query_vector, embedding_tokens = _embed_query(query, api_key, embedding_model)
            client, collection = _get_weaviate_collection(weaviate_url, weaviate_key)
            _sync_weaviate_articles(collection, knowledge_base, article_vectors)
            from weaviate.classes.query import MetadataQuery
            result = collection.query.near_vector(
                near_vector=query_vector,
                limit=1,
                return_metadata=MetadataQuery(distance=True),
            )
            if result.objects:
                found = result.objects[0]
                distance = found.metadata.distance if found.metadata else None
                score = max(0.0, min(1.0, 1.0 - float(distance))) if distance is not None else 0.0
                props = found.properties
                matched = next((item for item in knowledge_base if item["id"] == props.get("article_id")), None)
                if matched:
                    return {
                        "article": matched,
                        "score": round(score, 3),
                        "backend": "Weaviate Cloud (OpenAI embeddings)",
                        "status": "Connected",
                        "embedding_tokens": embedding_tokens,
                    }
            return {"article": None, "score": 0.0, "backend": "Weaviate Cloud", "status": "No match", "embedding_tokens": embedding_tokens}
        except Exception as exc:
            # Do not display exception text; it can contain provider or request details.
            fallback = local_retrieve(query, knowledge_base)
            fallback["status"] = f"Cloud unavailable; using local fallback ({type(exc).__name__})"
            fallback["embedding_tokens"] = embedding_tokens
            return fallback

    fallback = local_retrieve(query, knowledge_base)
    missing = []
    if not api_key:
        missing.append("OPENAI_API_KEY")
    if not weaviate_url or not weaviate_key:
        missing.append("WEAVIATE_URL / WEAVIATE_API_KEY")
    fallback["status"] = "Local fallback · missing " + ", ".join(missing)
    return fallback
