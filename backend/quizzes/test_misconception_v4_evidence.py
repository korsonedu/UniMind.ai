"""Unit & regression tests for Eedi v4 CurriculumGraphIndex, partitioned recall, and Direct Evidence reranking."""
from quizzes.services.misconception_diagnosis import (
    CurriculumGraphIndex,
    MisconceptionDiagnoser,
    MisconceptionEntry,
)


def _sample_graph():
    construct_meta = {
        "c1": ("Math", "Number", "Fractions", "Add fractions with different denominators"),
        "c2": ("Math", "Number", "Fractions", "Subtract fractions with different denominators"),
        "c3": ("Math", "Geometry", "Perimeter", "Find the perimeter of a rectangle"),
    }
    construct_edges = {
        "c1": ["m_seen_1", "m_seen_2"],
        "c2": ["m_seen_1", "m_cooc"],
        "c3": ["m_seen_perim"],
    }
    return CurriculumGraphIndex(construct_edges, construct_meta)


def test_curriculum_graph_index_votes_cooccurrence_and_zero_leakage_exclusion():
    graph = _sample_graph()
    assert graph.seen_misconception_ids == frozenset({"m_seen_1", "m_seen_2", "m_cooc", "m_seen_perim"})

    signals = graph.query_signals(
        "Math > Number > Fractions > Add fractions with different denominators",
        subject="Math",
        topic="Number",
        subtopic="Fractions",
        exclude_title="Add fractions with different denominators",
    )
    # Exact self-construct c1 is excluded; neighbor c2 supplies votes + linked example
    assert "m_seen_1" in signals["votes"]
    assert "m_cooc" in signals["votes"]
    examples_m1 = signals["linked_examples"]["m_seen_1"]
    assert any("Subtract fractions" in ex for ex in examples_m1)
    assert all("Add fractions" not in ex for ex in examples_m1)
    # 2-hop co-occurrence connects m_seen_2 via m_seen_1
    assert signals["cooccurrence"].get("m_seen_2", 0.0) > 0.0


def test_partitioned_recall_reserves_unseen_slots_for_hyde_content():
    catalog = [
        MisconceptionEntry("m_seen_1", "Adds numerators and denominators separately", "Math", "Fractions"),
        MisconceptionEntry("m_seen_2", "Forgets to simplify final fraction", "Math", "Fractions"),
        MisconceptionEntry("m_cooc", "Subtracts smaller numerator from larger regardless of order", "Math", "Fractions"),
        MisconceptionEntry("m_seen_perim", "Calculates area instead of perimeter", "Math", "Geometry"),
        MisconceptionEntry(
            "m_unseen_power",
            "Only compares powers of ten and ignores leading coefficients",
            "Math",
            "Number",
        ),
    ]
    graph = _sample_graph()
    diag = MisconceptionDiagnoser(catalog)

    hits = diag.retrieve_multiview(
        ["Math > Number > Fractions > Compare fractions and powers of ten"],
        hypotheses=["Only compares powers of ten and ignores leading coefficients"],
        graph_index=graph,
        construct_path="Math > Number > Fractions > Compare fractions and powers of ten",
        subject="Math",
        topic="Number",
        subtopic="Fractions",
        top_k=4,
        seen_quota_ratio=0.75,
    )
    ids = [h["misconception_id"] for h in hits]
    assert len(ids) == 4
    # Dedicated unseen quota guarantees m_unseen_power enters Top-4 despite 3 seen graph neighbors
    assert "m_unseen_power" in ids
    by_id = {h["misconception_id"]: h for h in hits}
    assert by_id["m_unseen_power"]["is_seen_in_graph"] is False
    assert by_id["m_seen_1"]["is_seen_in_graph"] is True
    assert by_id["m_seen_1"]["linked_examples"]


def test_diagnose_with_llm_direct_evidence_single_pass_and_trace():
    catalog = [
        MisconceptionEntry("m_seen_1", "Adds numerators and denominators separately", "Math", "Fractions"),
        MisconceptionEntry("m_seen_2", "Forgets to simplify final fraction", "Math", "Fractions"),
        MisconceptionEntry("m_cooc", "Subtracts smaller numerator from larger regardless of order", "Math", "Fractions"),
        MisconceptionEntry("m_unseen_1", "Multiplies numerator by denominator instead of cross-multiplying", "Math", "Fractions"),
    ]
    graph = _sample_graph()
    diag = MisconceptionDiagnoser(catalog)
    prompts = []

    def fake_llm(prompt):
        prompts.append(prompt)
        return '{"reasoning": "Student added numerators and denominators directly", "ranked_ids": ["m_seen_1", "m_unseen_1"]}'

    result = diag.diagnose_with_llm(
        question="Compute 1/2 + 1/3",
        correct_answer="5/6",
        student_answer="2/5",
        llm_call=fake_llm,
        top_k=3,
        candidate_pool=4,
        error_hypotheses=["Adds numerators and denominators separately", "Multiplies numerator by denominator"],
        graph_index=graph,
        construct_path="Math > Number > Fractions > Add fractions with unlike denominators",
        subject="Math",
        topic="Number",
        subtopic="Fractions",
        deterministic_presentation=True,
    )
    # Single-pass global rerank (no bucketed calls)
    assert len(prompts) == 1
    assert "| linked examples:" in prompts[0]
    assert "Linked examples, when supplied" in prompts[0]
    assert result["candidates"][0]["misconception_id"] == "m_seen_1"
    trace = result["candidate_trace"]
    assert trace["pool_size"] == 4
    assert trace["seen_in_pool"] >= 2
    assert trace["unseen_in_pool"] >= 1
    assert trace["with_linked_examples"] >= 1
    assert trace["top_ids"][0] == "m_seen_1"
