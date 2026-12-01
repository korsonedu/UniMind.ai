"""Local regression checks for the diagnosis pipeline and its index cache."""

from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from contracts import DiagnosisInput, MisconceptionEntry
from engine import Engine
from llm_layers import LayerOutputError, generate
from provider import ProviderError
from retrieval import Retriever


def generation(reproduces=True):
    return {
        "first_error_quote": "",
        "error_derivation": "Subtract the terms to get 2.",
        "reproduces_wrong_answer": reproduces,
        "error_operation": "Subtracts terms in place of addition",
        "alternative_hypothesis": "Subtracts the denominators",
        "search_terms": ["addition", "subtraction", "terms"],
        "distinguishing_probe": "What operation did you use between the terms?",
    }


def ranking(indices, *, matches=True, rescue_query=""):
    return {
        "ranked_indices": indices,
        "catalog_match": matches,
        "confidence": "high" if matches else "low",
        "rescue_query": rescue_query,
    }


class ScriptedProvider:
    def __init__(self, *chat_outputs):
        self.chat_outputs = iter(chat_outputs)
        self.messages = []
        self.embedding_batches = []
        self.rerank_calls = []
        self.interrupt_embedding_batch = None

    def chat(self, messages):
        self.messages.append(messages)
        output = next(self.chat_outputs)
        raw = output if isinstance(output, str) else json.dumps(output)
        return raw, {"seconds": 0.01, "usage": {"total_tokens": 15}, "finish_reason": "stop"}

    def embed(self, texts):
        self.embedding_batches.append(tuple(texts))
        if len(self.embedding_batches) == self.interrupt_embedding_batch:
            raise RuntimeError("interrupted index construction")
        vectors = [list(sha256(text.encode()).digest()[:8]) for text in texts]
        return vectors, {"seconds": 0.01, "usage": {"total_tokens": 4 * len(texts)}}

    def rerank(self, query, documents, top_n):
        self.rerank_calls.append((query, tuple(documents), top_n))
        results = [(index, 1.0 / (index + 1)) for index in range(top_n)]
        return results, {"seconds": 0.01, "usage": {"total_tokens": 27}}


def catalog_of_size(size):
    return [MisconceptionEntry(str(i), f"Subtracts instead of adding, operation {i}") for i in range(size)]


def question(catalog):
    return DiagnosisInput(
        subject="Mathematics",
        construct="Addition and subtraction",
        question="What is 5 + 3?",
        images=[],
        options={"A": "8", "B": "2", "C": "15", "D": "1"},
        correct_answer="A (8)",
        student_answer="B (2)",
        catalog=catalog,
    )


class DiagnosisRegression(unittest.TestCase):
    def test_rescue_uses_new_candidates_and_preserves_the_complete_top25(self):
        provider = ScriptedProvider(
            generation(),
            ranking(list(range(1, 16)), matches=False, rescue_query="reverses the sign of an addend"),
            ranking(list(range(15, 0, -1))),
        )
        catalog = catalog_of_size(80)
        image = "data:image/png;base64,AA=="
        item = replace(question(catalog), images=[image])
        with TemporaryDirectory() as cache:
            engine = Engine(provider, Retriever(provider, catalog, Path(cache)), catalog)
            result = engine.diagnose(item)

        traces = result.stage_traces
        rejected = traces["l4"]["ids"]
        rescued = traces["rescue"]["l4"]["ids"]
        self.assertEqual(len(rejected), 15)
        self.assertEqual(len(rescued), 15)
        self.assertTrue(set(rejected).isdisjoint(traces["rescue"]["l2"]["ids"]))
        self.assertEqual(len(result.ranked_ids), 25)
        self.assertEqual(len(set(result.ranked_ids)), 25)
        self.assertEqual(result.ranked_ids[:15], rescued)
        self.assertEqual(result.top1_id, rescued[0])
        self.assertTrue(result.catalog_match)
        self.assertTrue(result.rescue_triggered)
        self.assertEqual(len(provider.messages), 3)
        self.assertEqual([len(documents) for _, documents, _ in provider.rerank_calls], [64, 64])
        for messages in provider.messages:
            user_content = messages[1]["content"]
            self.assertEqual(user_content[1], {"type": "image_url", "image_url": {"url": image}})
            for label, text in item.options.items():
                self.assertIn(f"{label}. {text}", user_content[0]["text"])

    def test_unmatched_rescue_terminates_when_the_small_catalog_is_exhausted(self):
        provider = ScriptedProvider(
            generation(),
            ranking(list(range(1, 16)), matches=False, rescue_query="distinguishes operands"),
            ranking(list(range(1, 6)), matches=False, rescue_query="never use this query"),
        )
        catalog = catalog_of_size(20)
        with TemporaryDirectory() as cache:
            engine = Engine(provider, Retriever(provider, catalog, Path(cache)), catalog)
            result = engine.diagnose(question(catalog))

        self.assertTrue(result.rescue_triggered)
        self.assertFalse(result.catalog_match)
        self.assertEqual(len(result.ranked_ids), 20)
        self.assertEqual(set(result.ranked_ids), {entry.id for entry in catalog})
        self.assertEqual(len(provider.messages), 3)
        self.assertEqual([len(documents) for _, documents, _ in provider.rerank_calls], [20, 5])

    def test_generation_retries_once_for_either_structural_or_arithmetic_failure(self):
        item = question(catalog_of_size(25))
        for first_output in ("{broken", generation(False)):
            with self.subTest(first_output=first_output):
                provider = ScriptedProvider(first_output, generation())
                output, trace = generate(provider, item)
                self.assertTrue(output["reproduces_wrong_answer"])
                self.assertTrue(trace["retried"])
                self.assertTrue(trace["retry_recovered"])
                self.assertEqual(len(provider.messages), 2)

        provider = ScriptedProvider("{broken", "{still broken")
        with self.assertRaises(LayerOutputError) as raised:
            generate(provider, item)
        self.assertEqual(len(provider.messages), 2)
        self.assertTrue(all(attempt["parse_error"] for attempt in raised.exception.trace["attempts"]))

    def test_reranker_retries_once_then_passes_retrieval_order_to_l4(self):
        provider = ScriptedProvider(generation(), ranking(list(range(1, 16))))
        catalog = catalog_of_size(64)
        with TemporaryDirectory() as cache:
            engine = Engine(provider, Retriever(provider, catalog, Path(cache)), catalog)
            error = ProviderError("rerank unavailable", {"usage": {}, "seconds": 0.01}, transient=True)
            with patch.object(provider, "rerank", side_effect=error) as rerank:
                with patch("engine.sleep") as backoff:
                    result = engine.diagnose(question(catalog))
            self.assertEqual(rerank.call_count, 2)
            backoff.assert_called_once()

        traces = result.stage_traces
        self.assertTrue(traces["l3"]["fallback"])
        self.assertEqual(traces["l3"]["ids"], traces["l2"]["ids"][:25])
        self.assertEqual(result.ranked_ids, traces["l2"]["ids"][:25])

    def test_catalog_cache_resumes_after_a_completed_batch(self):
        catalog = catalog_of_size(60)
        first_provider = ScriptedProvider()
        first_provider.interrupt_embedding_batch = 2
        resumed_provider = ScriptedProvider()
        warm_provider = ScriptedProvider()
        with TemporaryDirectory() as cache:
            cache_dir = Path(cache)
            with self.assertRaisesRegex(RuntimeError, "interrupted index construction"):
                Retriever(first_provider, catalog, cache_dir)
            resumed = Retriever(resumed_provider, catalog, cache_dir).catalog_cache
            warm = Retriever(warm_provider, catalog, cache_dir).catalog_cache

        first_batch = set(first_provider.embedding_batches[0])
        resumed_texts = [text for batch in resumed_provider.embedding_batches for text in batch]
        self.assertTrue(first_batch)
        self.assertTrue(resumed_texts)
        self.assertTrue(first_batch.isdisjoint(resumed_texts))
        self.assertEqual(len(first_batch) + len(resumed_texts), len(catalog))
        self.assertEqual(resumed["cached_entries"], len(first_batch))
        self.assertEqual(resumed["new_entries"], len(resumed_texts))
        self.assertEqual(warm["usage"]["total_tokens"], len(catalog) * 4)
        self.assertEqual(warm_provider.embedding_batches, [])

    def test_catalog_cache_rejects_a_batch_with_the_wrong_content_hash(self):
        import numpy as np

        catalog = catalog_of_size(10)
        provider = ScriptedProvider()
        with TemporaryDirectory() as cache:
            cache_dir = Path(cache)
            Retriever(provider, catalog, cache_dir)
            batch = next(cache_dir.rglob("*.npz"))
            with np.load(batch, allow_pickle=False) as checkpoint:
                vectors = checkpoint["vectors"]
                metadata = json.loads(checkpoint["metadata"].item())
            metadata["content_sha256"] = "wrong"
            np.savez(batch, vectors=vectors, metadata=json.dumps(metadata))
            with self.assertRaisesRegex(ValueError, "(?i)sha-256 mismatch"):
                Retriever(provider, catalog, cache_dir)
        self.assertEqual(len(provider.embedding_batches), 1)


if __name__ == "__main__":
    unittest.main()
