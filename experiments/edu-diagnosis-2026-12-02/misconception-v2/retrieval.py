"""Catalog embedding cache and dual-channel misconception retrieval."""

from collections import Counter, defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import fcntl
import hashlib
from itertools import islice
import json
import math
import os
from pathlib import Path
import re
import tempfile
from time import perf_counter

import numpy as np


EMBEDDING_MODEL = "Qwen/Qwen3-Embedding-8B"
_QUERY_PREFIX = (
    "Instruct: Retrieve the mathematical misconception that best matches the "
    "described student error.\nQuery: "
)
_BATCH_SIZE = 32
_CACHE_WORKERS = 4
_RRF_K = 60
_TOP_K = 64

# Preserve the tokenizer from quizzes/services/misconception_diagnosis.py.
_EN_STOPWORDS = frozenset(
    "a an and are as at be by for from has have how in is it of on or that the this to was were "
    "what when where which who with".split()
)
_LATIN_TOKEN = re.compile(r"[a-z0-9]+")
_HAN_RUN = re.compile(r"[\u4e00-\u9fff]+")


def tokenize_bilingual(text):
    low = text.lower()
    tokens = [
        word for word in _LATIN_TOKEN.findall(low)
        if len(word) > 1 and word not in _EN_STOPWORDS
    ]
    for segment in _HAN_RUN.findall(low):
        for index, character in enumerate(segment):
            tokens.append(character)
            if index + 1 < len(segment):
                tokens.append(segment[index:index + 2])
    return tokens


class _BM25:
    def __init__(self, texts):
        self.count = len(texts)
        frequencies = [Counter(tokenize_bilingual(text)) for text in texts]
        lengths = [sum(terms.values()) for terms in frequencies]
        average_length = sum(lengths) / self.count or 1.0
        length_penalties = [1.5 * (0.25 + 0.75 * size / average_length) for size in lengths]
        postings = defaultdict(list)
        for index, terms in enumerate(frequencies):
            for token, frequency in terms.items():
                weight = frequency * 2.5 / (frequency + length_penalties[index])
                postings[token].append((index, weight))

        self.postings = {}
        for token, hits in postings.items():
            idf = math.log1p((self.count - len(hits) + 0.5) / (len(hits) + 0.5))
            self.postings[token] = (
                np.array([index for index, _ in hits], dtype=np.intp),
                np.array([weight * idf for _, weight in hits], dtype=np.float64),
            )

    def scores(self, query):
        scores = np.zeros(self.count, dtype=np.float64)
        for token in sorted(set(tokenize_bilingual(query))):
            if token in self.postings:
                indexes, weights = self.postings[token]
                scores[indexes] += weights
        return scores


def _normalized(vectors, expected_rows):
    vectors = np.asarray(vectors, dtype=np.float32)
    if vectors.ndim != 2 or vectors.shape[0] != expected_rows or not vectors.shape[1]:
        raise ValueError(f"Embedding shape {vectors.shape} does not have {expected_rows} nonempty rows")
    lengths = np.linalg.norm(vectors, axis=1, keepdims=True)
    if not np.isfinite(lengths).all() or np.any(lengths == 0):
        raise ValueError("Embedding contains a non-finite or zero-length vector")
    return vectors / lengths


def _digest(value):
    serialized = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _write_batch(path, vectors, metadata):
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".npz", delete=False) as pending:
        pending_path = Path(pending.name)
        try:
            np.savez(pending, vectors=vectors, metadata=json.dumps(metadata))
            pending.flush()
            os.fsync(pending.fileno())
            os.replace(pending_path, path)
        finally:
            pending_path.unlink(missing_ok=True)


def _cache_batch(client, start, block, path, expected_dimensions):
    block_hash = _digest(block)
    reused = path.is_file()
    if reused:
        with np.load(path, allow_pickle=False) as cached:
            metadata = json.loads(cached["metadata"].item())
            if metadata["content_sha256"] != block_hash:
                raise ValueError(f"Catalog cache content SHA-256 mismatch at {path}")
            raw_vectors = cached["vectors"]
    else:
        embedded, provider_meta = client.embed([value for _, value in block])
        raw_vectors = np.asarray(embedded, dtype=np.float32)
        metadata = {
            "content_sha256": block_hash,
            "seconds": provider_meta["seconds"],
            "usage": provider_meta["usage"],
        }
    vectors = _normalized(raw_vectors, len(block))
    if expected_dimensions is not None and vectors.shape[1] != expected_dimensions:
        raise ValueError(f"Catalog embedding dimensions changed at batch {start}")
    if not reused:
        _write_batch(path, raw_vectors, metadata)
    return vectors, {"start": start, "size": len(block), "cached": reused, **metadata}


def _encode_remaining(client, missing, dimensions, completed):
    batches = iter(missing)
    with ThreadPoolExecutor(max_workers=_CACHE_WORKERS) as pool:
        in_flight = {}
        for start, block, path in islice(batches, _CACHE_WORKERS):
            future = pool.submit(_cache_batch, client, start, block, path, dimensions)
            in_flight[future] = start
        while in_flight:
            done, _ = wait(in_flight, return_when=FIRST_COMPLETED)
            for future in done:
                completed[in_flight.pop(future)] = future.result()
            for start, block, path in islice(batches, len(done)):
                future = pool.submit(_cache_batch, client, start, block, path, dimensions)
                in_flight[future] = start


def _catalog_embeddings(client, entries, cache_dir):
    started = perf_counter()
    catalog_hash = _digest(entries)
    cache_key = _digest([1, EMBEDDING_MODEL, _BATCH_SIZE, catalog_hash])
    directory = Path(cache_dir) / f"catalog-{cache_key}"
    directory.mkdir(parents=True, exist_ok=True)
    completed = {}
    with (directory / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        missing = []
        dimensions = None
        for start in range(0, len(entries), _BATCH_SIZE):
            block = entries[start:start + _BATCH_SIZE]
            path = directory / f"{start:05d}.npz"
            if not path.is_file():
                missing.append((start, block, path))
                continue
            completed[start] = _cache_batch(client, start, block, path, dimensions)
            dimensions = completed[start][0].shape[1]

        # Verify that the provider accepts the first uncached request before
        # starting concurrent requests. Workers commit their batches separately.
        if missing:
            start, block, path = missing[0]
            completed[start] = _cache_batch(client, start, block, path, dimensions)
            dimensions = completed[start][0].shape[1]
            _encode_remaining(client, missing[1:], dimensions, completed)

    matrices, batches = zip(*(completed[start] for start in sorted(completed)))
    usage = Counter()
    new_usage = Counter()
    for batch in batches:
        usage.update(batch["usage"])
        if not batch["cached"]:
            new_usage.update(batch["usage"])
    cache_trace = {
        "model": EMBEDDING_MODEL,
        "catalog_sha256": catalog_hash,
        "cache_key": cache_key,
        "catalog_size": len(entries),
        "cached_entries": sum(batch["size"] for batch in batches if batch["cached"]),
        "new_entries": sum(batch["size"] for batch in batches if not batch["cached"]),
        "usage": dict(usage),
        "new_usage": dict(new_usage),
        "seconds": perf_counter() - started,
        "batches": batches,
    }
    matrix = np.concatenate(matrices, axis=0)
    matrix.flags.writeable = False
    return matrix, cache_trace


class Retriever:
    """An immutable index shared by all evaluation workers for one catalog."""

    def __init__(self, client, catalog, cache_dir):
        self._client = client
        entries = [(entry.id, entry.text) for entry in catalog]
        self._ids = [catalog_id for catalog_id, _ in entries]
        if not entries or len(set(self._ids)) != len(self._ids):
            raise ValueError("Retrieval requires a nonempty catalog with unique IDs")
        self._bm25 = _BM25([description for _, description in entries])
        self._vectors, self.catalog_cache = _catalog_embeddings(client, entries, cache_dir)

    def retrieve(self, item, l1, rescue_query="", exclude=()):
        started = perf_counter()
        context = f"{item.construct} | {item.subject}"
        keywords = ", ".join(l1["search_terms"])
        main_query = f"{l1['error_operation']}\nKeywords: {keywords}"
        alternative = l1["alternative_hypothesis"].strip()
        if rescue_query:
            views = [("rescue", rescue_query, 0.85), ("context", context, 0.15)]
        elif alternative:
            views = [
                ("hypothesis", main_query, 0.65),
                ("alternative", alternative, 0.20),
                ("context", context, 0.15),
            ]
        else:
            views = [("hypothesis", main_query, 0.85), ("context", context, 0.15)]

        excluded = set(exclude)
        eligible = np.array(
            [index for index, catalog_id in enumerate(self._ids) if catalog_id not in excluded],
            dtype=np.intp,
        )
        vectors, provider_meta = self._client.embed([_QUERY_PREFIX + query for _, query, _ in views])
        query_vectors = _normalized(vectors, len(views))
        if query_vectors.shape[1] != self._vectors.shape[1]:
            raise ValueError("Query and catalog embeddings have different dimensions")
        dense_scores = np.einsum("ij,kj->ik", query_vectors, self._vectors)
        fusion = np.zeros(len(self._ids), dtype=np.float64)
        for (_, query, weight), dense in zip(views, dense_scores):
            lexical = self._bm25.scores(query)
            # Unmatched documents have no lexical rank. This avoids giving all
            # zero-score items relevance purely because of their catalog order.
            matched = eligible[lexical[eligible] > 0]
            for scores, pool in ((dense, eligible), (lexical, matched)):
                ranked = pool[np.argsort(-scores[pool], kind="stable")]
                positions = np.arange(1, len(ranked) + 1)
                fusion[ranked] += (weight / 2) / (_RRF_K + positions)

        top = eligible[np.argsort(-fusion[eligible], kind="stable")][:_TOP_K]
        ids = [self._ids[index] for index in top]
        return ids, {
            "seconds": perf_counter() - started,
            "usage": provider_meta["usage"],
            "provider": provider_meta,
            "top64_ids": ids,
            "views": [
                {"name": name, "query": query, "weight": weight}
                for name, query, weight in views
            ],
            "excluded_ids": sorted(excluded),
        }
