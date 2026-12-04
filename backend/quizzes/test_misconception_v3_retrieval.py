"""Unit & regression tests for Eedi v3 misconception retrieval & rank calibration upgrades."""
from quizzes.services.misconception_diagnosis import (
    MisconceptionDiagnoser,
    MisconceptionEntry,
    build_production_embed_fn,
    get_default_diagnoser,
    stem_en_token,
    tokenize_bilingual,
)


def test_stem_en_token_and_bilingual_bigrams():
    assert stem_en_token("fractions") == stem_en_token("fraction")
    assert stem_en_token("multiplying") == "multiply"
    assert stem_en_token("integers") == "integer"
    assert stem_en_token("decimals") == "decimal"
    assert stem_en_token("1234") == "1234"

    tokens = tokenize_bilingual("Adding fractions without common denominators 通分")
    assert "fraction" in tokens
    assert "common_denominator" in tokens
    assert "通分" in tokens


def test_stem_bigram_bm25_matches_inflected_math_terms():
    catalog = [
        MisconceptionEntry("m1", "When adding fraction terms, forgets common denominator", "Math", "Fractions"),
        MisconceptionEntry("m2", "Confuses perimeter and area of rectangles", "Math", "Geometry"),
        MisconceptionEntry("m3", "Ignores place value of a digit in an integer", "Math", "Place Value"),
    ]
    diag = MisconceptionDiagnoser(catalog)
    # Inflected plural/gerund query ("adding fractions with different denominators") matches singular catalog entry
    hits = diag.retrieve("multiplying and adding fractions with different denominators", top_k=3)
    assert hits[0]["misconception_id"] == "m1"

    hits_pv = diag.retrieve("Recognise the place values of digits in integers", top_k=3)
    assert hits_pv[0]["misconception_id"] == "m3"


def test_retrieve_multiview_fuses_hypotheses_dense_maxsim_and_curriculum_priors():
    catalog = [
        MisconceptionEntry("m_add_frac", "Adds numerators and denominators separately", "Math", "Fractions"),
        MisconceptionEntry("m_cos_sin", "Uses sin when cos is required", "Math", "Trig"),
        MisconceptionEntry("m_sin_cos", "Uses cos when sin is required", "Math", "Trig"),
        MisconceptionEntry("m_perim", "Calculates area when asked for perimeter", "Math", "Perimeter"),
    ]

    # Toy deterministic 3D embedding: [fraction_err, trig_cos_err, perimeter_err]
    def fake_embed(texts):
        vecs = []
        for t in texts:
            low = t.lower()
            if "numerator" in low or "fraction" in low or "denominator" in low:
                vecs.append([1.0, 0.0, 0.0])
            elif "sin when cos" in low or "cosine ratio" in low:
                vecs.append([0.0, 1.0, 0.0])
            elif "perimeter" in low or "area" in low:
                vecs.append([0.0, 0.0, 1.0])
            else:
                vecs.append([0.1, 0.1, 0.1])
        return vecs

    diag = MisconceptionDiagnoser(catalog, embed_fn=fake_embed)

    # Error-space hypothesis bridges skill query -> exact misconception via dense max-sim + BM25
    hits = diag.retrieve_multiview(
        ["Right-angled triangle cosine ratio"],
        hypotheses=["Student uses sin when cos is required on adjacent over hypotenuse"],
        top_k=3,
    )
    assert hits[0]["misconception_id"] == "m_cos_sin"

    # Curriculum-tree sibling prior lifts shared topic misconception when lexical signal is sparse
    prior_hits = diag.retrieve_multiview(
        ["Unseen rectilinear shape exercise"],
        topic_priors={"m_perim": 6.0},
        top_k=3,
    )
    assert prior_hits[0]["misconception_id"] == "m_perim"


def test_diagnose_with_llm_supports_hypotheses_and_stage1_rrf_calibration():
    catalog = [
        MisconceptionEntry("m1", "Uses sin when cos is required", "Math", "Trig"),
        MisconceptionEntry("m2", "Uses cos when sin is required", "Math", "Trig"),
        MisconceptionEntry("m3", "Does not know Pythagoras theorem", "Math", "Trig"),
    ]
    diag = MisconceptionDiagnoser(catalog)
    seen_prompts = []

    def fake_llm(prompt):
        seen_prompts.append(prompt)
        return '{"reasoning": "Used sin instead of cos", "ranked_ids": ["m1", "m2"]}'

    res = diag.diagnose_with_llm(
        question="Find the adjacent side using cosine",
        correct_answer="cos(30) = adj/hyp",
        student_answer="sin(30) = adj/hyp",
        llm_call=fake_llm,
        top_k=3,
        candidate_pool=3,
        error_hypotheses=["Uses sin when cos is required"],
    )
    assert res["candidates"][0]["misconception_id"] == "m1"
    assert "Expected student error patterns" in seen_prompts[0]
    assert "exact direction of any confusion" in seen_prompts[0]


def test_dense_embedding_failure_gracefully_degrades_to_bm25(monkeypatch):
    catalog = [
        MisconceptionEntry("m1", "Adds numerators and denominators separately", "Math", "Fractions"),
        MisconceptionEntry("m2", "Confuses perimeter and area", "Math", "Geometry"),
    ]
    calls = {"n": 0}

    def flaky_embed(texts):
        calls["n"] += 1
        if calls["n"] == 1:
            return [[1.0, 0.0], [0.0, 1.0]]
        raise RuntimeError("embedding server unreachable")

    diag = MisconceptionDiagnoser(catalog, embed_fn=flaky_embed)
    hits = diag.retrieve_multiview(["adding fractions numerators denominators"], top_k=2)
    assert hits[0]["misconception_id"] == "m1"
    assert hits[0]["score"] > 0

    # Production adapter returns None if EMBEDDING_BASE_URL is blank
    from ai_engine import config as ai_config

    monkeypatch.setattr(ai_config, "EMBEDDING_BASE_URL", "")
    assert build_production_embed_fn() is None
    assert get_default_diagnoser(use_embeddings=False) is not None
