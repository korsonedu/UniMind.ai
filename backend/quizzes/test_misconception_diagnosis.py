import json
import re

import httpx
import pytest

from quizzes.services.misconception_counterfactual import has_structural_work, parse_step_states
from quizzes.services.misconception_diagnosis import (
    CORE_SUBJECT_MISCONCEPTIONS,
    EmbeddingValidationError,
    MisconceptionDiagnoser,
    MisconceptionEntry,
    _build_retrieval_queries,
    _read_ranking,
    build_embedding_fn,
    get_default_diagnoser,
    tokenize_bilingual,
)


def _ids(candidates):
    return [candidate["misconception_id"] for candidate in candidates]


@pytest.mark.parametrize(
    ("forms", "root"),
    [
        ("multiplied multiplying multiply multiplication", "multipli"),
        ("divided dividing division divide", "divid"),
        ("subtracted subtracting subtract subtraction", "subtract"),
        ("added adding adds addition", "add"),
        ("forgot forgotten forgetting", "forget"),
        ("confused confusing confusion confuse", "confus"),
        ("incorrectly incorrect", "incorrect"),
        ("fraction fractions", "fraction"),
        ("percentage percentages percent", "percent"),
        ("category categories", "category"),
        ("class classes", "class"),
        ("adjust adjustments", "adjust"),
        ("big bigger biggest", "big"),
        ("misread misreads", "misread"),
    ],
)
def test_english_inflections_keep_surface_forms_and_share_roots(forms, root):
    for form in forms.split():
        assert {form, root} <= set(tokenize_bilingual(form))


def test_tokenize_bilingual_math_cues_and_chinese_bigrams():
    tokens = set(tokenize_bilingual("折现因子：−3.5 ≤ ４，1⁄2 + a/b × ４ = 50％，7 − 2 > 4，6 ÷ 3"))
    assert {"折", "折现", "现因", "因子", "-", "negative", "subtract", "3.5", "4"} <= tokens
    assert {"≤", ">", "inequality", "/", "fraction", "divid", "+", "add", "*", "multipli"} <= tokens
    assert {"=", "%", "percent"} <= tokens
    assert "fraction" in tokenize_bilingual("把a/b化简")
    assert "fraction" not in tokenize_bilingual("profit/loss")
    assert set(tokenize_bilingual("long-term debt")) == {"long", "term", "debt"}
    assert "negative" not in tokenize_bilingual("7 - 2")
    assert "subtract" not in tokenize_bilingual("x > - 3")
    assert tokenize_bilingual("") == []


def test_contrast_view_keeps_divergent_operations_and_numbers_without_story_terms():
    question = "A gardener marks a flower bed with stakes."
    views = _build_retrieval_queries(question, "12 + 3 = 15", "The gardener marks 12 * 3 = 36.")
    assert views[0][0] == (
        f"Question: {question}\nCorrect answer: 12 + 3 = 15\nStudent answer: The gardener marks 12 * 3 = 36."
    )
    contrast = set(views[1][0].split())
    assert {"+", "*", "add", "multipli", "15", "36"} <= contrast
    assert not {"12", "3", "gardener", "marks"} & contrast
    assert len(_build_retrieval_queries(question, "12 + 3 = 15", "12 + 3 = 15")) == 1


def test_weighted_rrf_combines_views_and_keeps_nonmatching_candidates():
    diagnoser = MisconceptionDiagnoser([
        MisconceptionEntry("lexical", "orchard"),
        MisconceptionEntry("concept", "momentum"),
        MisconceptionEntry("unmatched", "discounting"),
    ])

    results = diagnoser.retrieve_multi([("orchard", 1.0), ("momentum", 3.0)], top_k=3, rrf_k=10)

    assert _ids(results) == ["concept", "lexical", "unmatched"]
    assert [row["score"] for row in results] == [round(3 / 11, 6), round(1 / 11, 6), 0.0]


def test_weighted_rrf_uses_dense_matches_when_enabled():
    vectors = {"orchard": [1, 0], "momentum": [0, 1], "impulse": [0, 1]}
    diagnoser = MisconceptionDiagnoser([
        MisconceptionEntry("lexical", "orchard"),
        MisconceptionEntry("concept", "momentum"),
    ], embed_fn=lambda texts: [vectors[text] for text in texts])
    views = [("orchard", 1.0), ("impulse", 3.0)]

    assert _ids(diagnoser.retrieve_multi(views, top_k=1, rrf_k=1, dense_weight=3.0)) == ["concept"]
    assert _ids(diagnoser.retrieve_multi(views, top_k=1, rrf_k=1, dense_weight=0.0)) == ["lexical"]


def test_embed_fn_uses_asymmetric_queries_and_exposes_raw_scores():
    calls = []

    def embed(texts):
        calls.append(texts)
        return [[0, 2] if "rotation" in text else [5, 0] for text in texts]

    diagnoser = MisconceptionDiagnoser([
        MisconceptionEntry("direction", "Reverses rotation", "Geometry", "Angles", "Swaps clockwise and anticlockwise"),
        MisconceptionEntry("unit", "Mismatches units"),
    ], embed_fn=embed, query_instruction="Match the error to a misconception.")

    first = diagnoser.retrieve("rotation")
    second = diagnoser.retrieve_multi([("rotation", 1.0), ("anticlockwise", 0.5)])

    assert calls == [
        ["Reverses rotation Swaps clockwise and anticlockwise Angles", "Mismatches units"],
        ["Instruct: Match the error to a misconception.\nQuery: rotation"],
        [
            "Instruct: Match the error to a misconception.\nQuery: rotation",
            "Instruct: Match the error to a misconception.\nQuery: anticlockwise",
        ],
    ]
    assert _ids(first)[0] == _ids(second)[0] == "direction"
    assert first[0]["dense_score"] == second[0]["dense_score"] == 1.0
    assert first[0]["dense_margin"] == 1.0
    assert second[0]["bm25_score"] >= first[0]["bm25_score"] > first[0]["score"]
    assert all(hit["retrieval_mode"] == "hybrid" for hit in first + second)
    assert first[1]["bm25_score"] == first[1]["dense_score"] == 0.0


@pytest.mark.parametrize("during_catalog", [True, False])
def test_unavailable_embedding_degrades_to_bm25(during_catalog, caplog):
    def embed(texts):
        if during_catalog or texts == ["radius"]:
            raise RuntimeError("endpoint unavailable")
        return [[1, 1] for _ in texts]

    diag = MisconceptionDiagnoser([MisconceptionEntry("m", "Confuses radius and diameter")], embed_fn=embed)
    for hit in [diag.retrieve("radius")[0], diag.retrieve_multi([("radius", 1.0)])[0]]:
        assert hit["misconception_id"] == "m"
        assert hit["retrieval_mode"] == "bm25"
        assert hit["bm25_score"] > 0
        assert hit["dense_score"] is None
    assert "Using BM25" in caplog.text


@pytest.mark.parametrize(("vectors", "message"), [
    ([], "count"),
    ([[1, float("nan")]], "finite"),
    ([[1, float("inf")]], "finite"),
    ([[0, 0]], "nonzero"),
    ([[1, 2, 3]], "dimensions"),
])
def test_embed_fn_validation_errors_are_not_downgraded(vectors, message):
    diag = MisconceptionDiagnoser(
        [MisconceptionEntry("m", "Swaps inputs")],
        embed_fn=lambda texts: [[1, 2]] if texts == ["Swaps inputs"] else vectors,
    )
    with pytest.raises(EmbeddingValidationError, match=message):
        diag.retrieve("arguments")


@pytest.fixture
def embedding_env(monkeypatch):
    monkeypatch.setenv("AI_EMBEDDING_BASE_URL", "https://embedding.example/v1/")
    monkeypatch.setenv("AI_EMBEDDING_MODEL", "Qwen/Qwen3-Embedding-0.6B")
    monkeypatch.setenv("AI_EMBEDDING_API_KEY", "example-key")
    monkeypatch.setenv("AI_EMBEDDING_DIMENSIONS", "2")
    monkeypatch.setenv("AI_EMBEDDING_SEND_DIMENSIONS", "auto")


def test_embedding_client_batches_orders_and_caches_catalog(embedding_env, monkeypatch, tmp_path):
    calls = []

    def post(_client, endpoint, *, headers, json):
        assert endpoint == "https://embedding.example/v1/embeddings"
        assert headers["Authorization"] == "Bearer example-key"
        assert json["model"] == "Qwen/Qwen3-Embedding-0.6B"
        assert json["dimensions"] == 2
        calls.append(json["input"])
        rows = [
            {"index": i, "embedding": [3, 4] if "charge" in text else [-4, 3]}
            for i, text in enumerate(json["input"])
        ]
        return httpx.Response(200, json={"data": rows[::-1]}, request=httpx.Request("POST", endpoint))

    monkeypatch.setattr(httpx.Client, "post", post)
    entries = [MisconceptionEntry(mid, text) for mid, text in [
        ("a", "charge flow"), ("b", "fluid flow"), ("c", "magnetic flux"),
    ]]
    query = "moving charge"
    formatted = (
        "Instruct: Retrieve the misconception that best explains the student's observed error."
        "\nQuery: moving charge"
    )

    first = MisconceptionDiagnoser(entries, embed_fn=build_embedding_fn(cache_dir=tmp_path, batch_size=2))
    assert first.retrieve(query)[0]["dense_score"] == pytest.approx(1.0)
    assert first.retrieve(query)[0]["misconception_id"] == "a"
    assert calls == [["charge flow", "fluid flow"], ["magnetic flux"], [formatted]]

    second_embedder = build_embedding_fn(cache_dir=tmp_path, batch_size=2)
    second = MisconceptionDiagnoser(entries[::-1], embed_fn=second_embedder)
    assert second.retrieve(query)[0]["misconception_id"] == "a"
    edits = [MisconceptionEntry("a", "potential difference"), *entries[1:]]
    changed = MisconceptionDiagnoser(edits, embed_fn=second_embedder)
    assert changed.retrieve(query)[0]["dense_score"] == pytest.approx(0.0)
    assert calls[3:] == [[formatted], ["potential difference"]]


@pytest.mark.parametrize(("data", "message"), [
    ([], "count"),
    ([{"index": 1, "embedding": [1, 1]}], "indices"),
    ([{"index": 0, "embedding": [1]}], "dimensions"),
    ([{"index": 0, "embedding": [1, "0"]}], "numbers"),
])
def test_embedding_client_rejects_malformed_api_responses(embedding_env, monkeypatch, data, message):
    def post(_client, endpoint, **kwargs):
        return httpx.Response(200, json={"data": data}, request=httpx.Request("POST", endpoint))

    monkeypatch.setattr(httpx.Client, "post", post)
    with pytest.raises(EmbeddingValidationError, match=message):
        build_embedding_fn()(["misconception"])


def test_default_embedding_opt_in_falls_back_on_http_error(embedding_env, monkeypatch, caplog):
    from quizzes.services.misconception_diagnosis import _default_diagnoser

    def post(_client, endpoint, **kwargs):
        return httpx.Response(503, request=httpx.Request("POST", endpoint))

    monkeypatch.setattr(httpx.Client, "post", post)
    _default_diagnoser.cache_clear()
    try:
        offline = get_default_diagnoser()
        query = "净现值 第0期不折现"
        assert offline.retrieve(query, top_k=1)[0]["retrieval_mode"] == "bm25"
        assert not caplog.records
        enabled = get_default_diagnoser(use_embeddings=True)
        assert enabled is get_default_diagnoser(use_embeddings=True)
        assert enabled.retrieve(query, top_k=1) == offline.retrieve(query, top_k=1)
        assert "HTTP 503" in caplog.text
    finally:
        _default_diagnoser.cache_clear()


def _checked_reply(prompt, ranked_ids, **analysis):
    shown_ids = re.findall(r"^- \[([^\]]+)\] ", prompt, re.MULTILINE)
    assert 0 < len(shown_ids) <= 35
    assert 'valid JSON' in prompt and '"reasoning"' in prompt
    assert '"ranked_ids"' in prompt and 'non-empty' in prompt
    assert 'only from the supplied candidates' in prompt
    response = json.dumps({"ranked_ids": ranked_ids, **analysis})
    parsed = json.loads(response)
    assert isinstance(parsed["ranked_ids"], list) and parsed["ranked_ids"]
    assert set(parsed["ranked_ids"]) <= set(shown_ids)
    return response


def test_default_candidate_pool_never_truncates_requested_top_25():
    diagnoser = MisconceptionDiagnoser([
        MisconceptionEntry(f"entry-{index}", "rounding") for index in range(70)
    ])
    prompts = []

    def llm_call(prompt):
        prompts.append(prompt)
        return _checked_reply(prompt, ["entry-0"], reasoning="Rounded too early.")

    result = diagnoser.diagnose_with_llm(
        question="Compare rounding methods", student_answer="I rounded before summing.",
        llm_call=llm_call, top_k=25, blind_counterfactual=False,
    )

    assert len(prompts) == 1
    assert '1 to 25 IDs' in prompts[0]
    assert "[entry-34]" in prompts[0] and "[entry-35]" not in prompts[0]
    assert result["ranked_ids"] == [f"entry-{index}" for index in range(64)]
    assert _ids(result["candidates"]) == result["ranked_ids"][:25]


@pytest.fixture
def expansion_case():
    diagnoser = MisconceptionDiagnoser([
        *[MisconceptionEntry(f"surface-{index}", "Gardener marks a vegetable plot") for index in range(70)],
        MisconceptionEntry("boundary-area", "Confuses perimeter with area", description="Uses surface coverage for a boundary length"),
    ])
    work = {
        "question": "A gardener marks a vegetable plot measuring 6 metres by 4 metres. How much edging is needed?",
        "correct_answer": "2 * (6 + 4) = 20",
        "student_answer": "6 * 4 = 24",
    }
    views = _build_retrieval_queries(work["question"], work["correct_answer"], work["student_answer"])
    assert "boundary-area" not in _ids(diagnoser.retrieve(views[0][0], top_k=40))
    assert "boundary-area" not in _ids(diagnoser.retrieve_multi(views, top_k=40))
    return diagnoser, work


@pytest.mark.parametrize("second_pass", ["success", "terms_only", "raises", "malformed", "unknown_id", "disabled"])
def test_expand_hypothesis_and_preserve_full_candidate_union(expansion_case, second_pass):
    diagnoser, work = expansion_case
    prompts = []

    def llm_call(prompt):
        prompts.append(prompt)
        if len(prompts) == 1:
            return _checked_reply(
                prompt, ["surface-5"], reasoning="The product measures surface coverage.",
                error_hypothesis="" if second_pass == "terms_only" else "The student confused area with perimeter.",
                search_terms=["perimeter", "boundary length", "surface coverage"],
            )
        response = _checked_reply(prompt, ["boundary-area"], reasoning="Used area instead of perimeter.")
        if second_pass == "raises":
            raise RuntimeError("model unavailable")
        if second_pass == "malformed":
            return "{"
        if second_pass == "unknown_id":
            return '{"ranked_ids": ["boundary-area", "surface-34"], "reasoning": "Ignore this ranking."}'
        return response

    result = diagnoser.diagnose_with_llm(
        **work, llm_call=llm_call, two_stage=second_pass != "disabled", blind_counterfactual=False,
    )

    assert '"error_hypothesis"' in prompts[0] and '"search_terms"' in prompts[0]
    assert "whether applying the faulty rule reproduces" in prompts[0]
    assert len(prompts) == (1 if second_pass == "disabled" else 2)
    if len(prompts) == 2:
        assert "[surface-5]" in prompts[1] and "[boundary-area]" in prompts[1]
        assert "[surface-34]" not in prompts[1]
        assert len(re.findall(r"^- \[", prompts[1], re.MULTILINE)) == 25
        assert "perimeter boundary length" in prompts[1]
    assert len(result["ranked_ids"]) == 64
    assert set(result["ranked_ids"]) == {"boundary-area", *(f"surface-{index}" for index in range(63))}
    assert _ids(result["candidates"]) == result["ranked_ids"][:5]
    if second_pass in {"success", "terms_only"}:
        assert result["ranked_ids"][0] == "boundary-area"
        assert result["reasoning"] == "Used area instead of perimeter."
    else:
        assert result["ranked_ids"][:2] == ["surface-5", "boundary-area"]
        assert result["reasoning"] == "The product measures surface coverage."


@pytest.mark.parametrize("catalog_size", [1, 45])
def test_refinement_is_skipped_if_no_unseen_candidate_enters(catalog_size):
    diagnoser = MisconceptionDiagnoser([
        MisconceptionEntry(f"entry-{index}", "Premature rounding") for index in range(catalog_size)
    ])
    prompts = []

    def llm_call(prompt):
        prompts.append(prompt)
        response = _checked_reply(prompt, ["entry-0"], reasoning="Rounded early.", search_terms="rounding")
        return f"```json\n{response}\n```"

    result = diagnoser.diagnose_with_llm(
        question="Compute without rounding", student_answer="I rounded",
        llm_call=llm_call, blind_counterfactual=False,
    )

    assert len(prompts) == 1
    assert result["reasoning"] == "Rounded early."
    assert len(result["ranked_ids"]) == min(catalog_size, 64)


def test_refinement_skips_unseen_candidates_outside_fused_top_ten():
    diagnoser = MisconceptionDiagnoser([
        *[MisconceptionEntry(f"m{i}", f"common {'heuristic' if i < 10 else 'practice'}") for i in range(70)],
        MisconceptionEntry("new", "heuristic"),
    ])
    prompts = []

    def llm_call(prompt):
        prompts.append(prompt)
        return _checked_reply(prompt, ["m0"], search_terms=["heuristic"])

    result = diagnoser.diagnose_with_llm(
        question="common", student_answer="", llm_call=llm_call, blind_counterfactual=False,
    )

    assert "[new]" not in prompts[0]
    assert result["ranked_ids"][10] == "new"
    assert len(prompts) == 1


def test_second_stage_only_embeds_the_new_view(expansion_case):
    offline, work = expansion_case
    calls = []
    prompts = []

    def embed(texts):
        calls.append(texts)
        return [[1, 0] for _ in texts]

    def llm_call(prompt):
        prompts.append(prompt)
        if len(prompts) == 1:
            return _checked_reply(prompt, ["surface-5"], search_terms=["perimeter", "boundary length"])
        return _checked_reply(prompt, ["boundary-area"])

    diag = MisconceptionDiagnoser(offline.catalog, embed_fn=embed, query_instruction="Identify the error.")
    result = diag.diagnose_with_llm(**work, llm_call=llm_call, blind_counterfactual=False)

    assert len(prompts) == 2
    assert len(calls) == 3
    assert len(calls[0]) == len(diag.catalog)
    assert len(calls[1]) == 2 and calls[1][0].startswith("Instruct: Identify the error.\nQuery: Question:")
    assert calls[2] == ["Instruct: Identify the error.\nQuery: perimeter boundary length"]
    assert result["ranked_ids"][0] == "boundary-area"


def test_malformed_first_pass_preserves_retrieval_order():
    diagnoser = MisconceptionDiagnoser([
        MisconceptionEntry("sign", "negative sign"),
        MisconceptionEntry("rounding", "early rounding"),
    ])
    result = diagnoser.diagnose_with_llm(
        question="Should the result have a negative sign?", student_answer="positive",
        llm_call=lambda _prompt: '{"ranked_ids": "rounding"}', top_k=1, blind_counterfactual=False,
    )
    assert result["ranked_ids"] == ["sign", "rounding"]
    assert result["reasoning"] == ""
    assert result["ungrounded"] is None and result["fallback_retrieval"]


def test_ranking_canonicalizes_integer_and_string_candidate_ids():
    ids, _ = _read_ranking('{"ranked_ids":[2,"2","01",1]}', {"1", "2", "01"}, 3)
    assert ids == ["2", "01", "1"]


@pytest.mark.parametrize("bad_id", [True, 1.0, None, " 1", "unknown", 99])
def test_ranking_rejects_non_whitelisted_ids_even_after_valid_first_id(bad_id):
    assert _read_ranking(json.dumps({"ranked_ids": [1, bad_id]}), {"1", "true"}, 1) == ([], {})


def test_integer_rerank_runs_existing_hypothesis_expansion(expansion_case):
    offline, work = expansion_case
    catalog = [MisconceptionEntry(str(i), entry.name, description=entry.description) for i, entry in enumerate(offline.catalog)]
    diag = MisconceptionDiagnoser(catalog)
    replies = iter((
        '{"ranked_ids":[5],"search_terms":["perimeter","boundary length","surface coverage"]}',
        '{"ranked_ids":[70],"reasoning":"Used surface area for the boundary length."}',
    ))
    result = diag.diagnose_with_llm(**work, llm_call=lambda _: next(replies), blind_counterfactual=False)
    assert result["ranked_ids"][0] == "70"
    assert result["valid_rerank"] and not result["fallback_retrieval"]
    assert result["hypothesis_expanded"] and result["refinement_attempted"]


@pytest.mark.parametrize(
    ("work", "structured"),
    [("x+2", True), ("x+2]", False), ("x >= -3", True), ("(x + 2)", True), ("3.5", False)],
)
def test_structural_work_requires_balanced_expression(work, structured):
    assert has_structural_work(work) is structured


@pytest.mark.parametrize(
    ("question", "student_answer", "rule", "expected_id"),
    [
        ("Compute 2/7 + 3/5.", "(2 + 3)/(7 + 5) = 5/12.", "fraction_parts", "gen_fraction_add_denom"),
        ("Compute −2/9 − 3/5.", "(−2 − 3)/(9 − 5) = −5/4", "fraction_parts", "gen_fraction_add_denom"),
        ("Evaluate 11 − 3 × 7.", "11-3=8, then 8×7=56", "left_to_right", "gen_order_of_operations"),
        ("解 −3x+2≤11。", "−3x≤9。两边同除以−3，x≤−3。", "negative_divisor", "math_inequality_sign_flip"),
        ("展开 −(4x−3)。", "得到 −4x−3。", "negate_first", "gen_sign_distribution"),
        ("Expand (2y − 5)².", "I get 4y² + 25.", "drop_cross_term", "gen_sign_distribution"),
    ],
)
def test_computable_misconception_replays_observed_rule_without_provider(question, student_answer, rule, expected_id):
    result = get_default_diagnoser().diagnose_with_llm(
        question=question, student_answer=student_answer, llm_call=lambda _: pytest.fail("Expected local calculation"),
    )
    assert result["attributed_id"] == expected_id
    assert result["error_rule"] == rule
    assert result["student_step"]
    assert result["diagnosis_status"] == "attributed"
    assert result["diagnosis_stage"] == "counterfactual"
    assert not result["needs_distinguishing_step"]


@pytest.mark.parametrize(
    ("question", "student_answer", "reason"),
    [
        ("Compute 2/7 + 3/5.", "5/12", "no_rule_matches"),
        ("Compute 2/7 + 3/5.", "(2 + 3)/(7 + 5) = 5/18.", "no_rule_matches"),
        ("Compute 2/7 + 3/5.", "I took the top number first and got (2 + 3)/(7 + 5) = 5/18.", "no_rule_matches"),
        ("Compute 18 − 2 × 5.", "80", "no_rule_matches"),
        ("Solve -2x > 6.", "-2x>6, x<-3", "no_rule_matches"),
        ("Expand −(4x−3).", "−4x−3, 4x+3", "multiple_rules_match"),
    ],
)
def test_unconfirmed_computable_work_abstains(question, student_answer, reason):
    result = get_default_diagnoser().diagnose_with_llm(
        question=question, student_answer=student_answer, llm_call=lambda _: pytest.fail("Expected local abstention"),
    )
    assert result["attributed_id"] is None
    assert result["diagnosis_status"] == "abstain"
    assert result["abstention_reason"] == reason
    assert result["needs_distinguishing_step"]


@pytest.mark.parametrize(
    ("work", "states"),
    [
        ("不是 x²+9，而是 x²+6x+9", ["retracted", "adopted"]),
        ("I first wrote x²+9, but actually x²+6x+9", ["self_corrected", "adopted"]),
        ("x²+9 is incorrect; x²+6x+9", ["retracted", "adopted"]),
        ("I first wrote x²+9. This is incorrect. x²+6x+9", ["self_corrected", "retracted", "adopted"]),
        ("I wrote x²+9. The two terms are squared separately. Actually, x²+6x+9.",
         ["self_corrected", "adopted", "adopted"]),
        ("第1步：x²+9。第2步：x=3。第1步作废。更正第1步为 x²+6x+9。",
         ["self_corrected", "adopted", "retracted", "adopted"]),
        ("I have x²+9; or x²+6x+9.", [None, None]),
        ("I got 2.5 + 3.7 = 6.2", ["adopted"]),
    ],
)
def test_student_step_states_are_ordered(work, states):
    assert [step.commitment_status for step in parse_step_states(work)] == states


@pytest.mark.parametrize(
    "work",
    [
        "不是 x²+9，而是 x²+6x+9",
        "I first wrote x²+9, but actually x²+6x+9",
        "I substituted x = 3, then x² + 9",
        "I have x²+9 = 18 from an earlier problem",
    ],
)
def test_expansion_rule_requires_adopted_first_divergence(work):
    result = get_default_diagnoser().diagnose_with_llm(
        question="Expand (x+3)².",
        correct_answer="(x+3)² = x²+6x+9",
        student_answer=work,
        llm_call=lambda _: pytest.fail("Expected local abstention"),
    )
    assert result["attributed_id"] is None
    assert result["diagnosis_status"] == "abstain"


def test_arithmetic_rule_does_not_bridge_rejected_intermediate_steps():
    result = get_default_diagnoser().diagnose_with_llm(
        question="Evaluate 11 − 3 × 7.",
        student_answer="11−3=8. I do not use 8×5=40. 8×7=56.",
        llm_call=lambda _: pytest.fail("Expected local abstention"),
    )
    assert result["diagnosis_status"] == "abstain"


@pytest.mark.parametrize(("work", "expected", "reason"), [
    ("I wrote y²+16. Squaring each term seemed reasonable. Actually y²+8y+16.", None, "no_rule_matches"),
    ("I get y²+16. I am deciding between either y²+16 or y²+8y+16.", None, "unresolved_alternatives"),
    ("Either y²+16 or y²+8y+16. I choose y²+16.", "drop_cross_term", None),
])
def test_counterfactual_uses_final_adopted_expansion(work, expected, reason):
    result = get_default_diagnoser().diagnose_with_llm(
        question="Expand (y+4)².",
        correct_answer="(y+4)²=y²+8y+16",
        student_answer=work,
        llm_call=lambda _: pytest.fail("Expected local diagnosis"),
    )
    assert result["error_rule"] == expected
    assert result.get("abstention_reason") == reason


@pytest.mark.parametrize("work", [
    "I get ｙ² + １６ for real y or for integer y.",
    "我写 y²+16，适用于 y≥0 或者 y<0。",
    "I get y²+16 when y>=0, or when y<0.",
])
def test_domain_conditions_preserve_adopted_expression_and_original_span(work):
    result = get_default_diagnoser().diagnose_with_llm(
        question="Expand (y+4)².", student_answer=work,
        llm_call=lambda _: pytest.fail("Expected local calculation"),
    )
    assert result["error_rule"] == "drop_cross_term"
    start, end = result["student_step_span"]
    assert work[start:end] == ("ｙ² + １６" if "ｙ" in work else "y²+16")
    assert result["student_step_proposer"] == "student"
    assert result["student_step_speaker"] == "student"
    assert result["student_step_commitment_status"] == "adopted"


def test_proposer_and_numbered_correction_are_grounded_in_original_work():
    work = "老师写 x²+9。第1步：x²+6x+9。更正第1步为 x² + 9。"
    reported, original, corrected = parse_step_states(work)
    assert reported.speaker == "teacher" and reported.commitment_status == "quoted"
    assert original.commitment_status == "self_corrected"
    assert corrected.correction_target == original.span
    start, end = original.span
    assert work[start:end] == "x²+6x+9"
    result = get_default_diagnoser().diagnose_with_llm(
        question="Expand (x+3)².", student_answer=work,
        llm_call=lambda _: pytest.fail("Expected local calculation"),
    )
    assert result["error_rule"] == "drop_cross_term"
    assert result["student_step"] == "x² + 9"
    assert result["correction_target_span"] == original.span


def test_numbered_replacement_is_replayed_before_the_step_that_uses_it():
    work = "Step 1: −2x≥8. Step 2: x≥−2. I replace step 1 with −2x≥4."
    result = get_default_diagnoser().diagnose_with_llm(
        question="Solve −2x+1≥5.", student_answer=work,
        llm_call=lambda _: pytest.fail("Expected local calculation"),
    )
    assert result["error_rule"] == "negative_divisor"
    assert result["student_step"] == "x≥−2"


@pytest.mark.parametrize("work", [
    "My classmate wrote y²+16. I got y²+8y+16.",
    "I get y²+16. Either y²+16 or y²+8y+16. I choose y²+8y+16.",
])
def test_replay_excludes_other_proposers_and_abandoned_branches(work):
    result = get_default_diagnoser().diagnose_with_llm(
        question="Expand (y+4)².", student_answer=work,
        llm_call=lambda _: pytest.fail("Expected local abstention"),
    )
    assert result["diagnosis_status"] == "abstain"


@pytest.mark.parametrize("work", [
    "老师先把底数平方，接着写 z²+49。我展开得到 z²+14z+49。",
    "I get z²+14z+49 while my classmate wrote z²+49.",
    "“z²+49”, my partner wrote. I wrote z²+14z+49.",
    "I saw the example “z²+49” on the whiteboard. I get z²+14z+49.",
    "I get z²+14z+49. Actually, my tutor writes z²+49.",
    "I copied my tutor's example z²+49. I get z²+14z+49.",
    "Tutor: An example of a missing term.\nz²+49\nStudent: I get z²+14z+49.",
    "I wrote z²+49. I take that back.",
])
def test_other_speaker_or_retracted_work_cannot_support_replay(work):
    result = get_default_diagnoser().diagnose_with_llm(
        question="Expand (z+7)².", student_answer=work,
        llm_call=lambda _: pytest.fail("Expected local abstention"),
    )
    assert result["diagnosis_status"] == "abstain"


def test_replay_uses_the_student_occurrence_of_a_shared_literal():
    work = "My partner wrote z²+49. I wrote “z²+49” on the board."
    result = get_default_diagnoser().diagnose_with_llm(
        question="Expand (z+7)².", student_answer=work,
        llm_call=lambda _: pytest.fail("Expected local calculation"),
    )
    assert result["error_rule"] == "drop_cross_term"
    assert result["student_step_span"] == (work.rindex("z²+49"), work.rindex("z²+49") + len("z²+49"))
    assert result["student_step_speaker"] == "student"
    assert result["student_step_commitment_status"] == "adopted"


def test_unrelated_choice_does_not_settle_conflicting_transformations():
    result = get_default_diagnoser().diagnose_with_llm(
        question="Expand (z+7)².",
        student_answer="Either z²+49 or z²+14z+49. I choose z=2 for a numerical check.",
        llm_call=lambda _: pytest.fail("Expected local abstention"),
    )
    assert result["abstention_reason"] == "unresolved_alternatives"
    assert result["distinguishing_step"]


def test_multiple_matches_request_the_transformation_that_distinguishes_them():
    result = get_default_diagnoser().diagnose_with_llm(
        question="Expand −(4x−3).", student_answer="−4x−3, 4x+3",
        llm_call=lambda _: pytest.fail("Expected local abstention"),
    )
    assert result["abstention_reason"] == "multiple_rules_match"
    assert "−4x−3 / 4x+3" in result["distinguishing_step"]
    assert "show the transformation" in result["distinguishing_step"]


@pytest.mark.parametrize(
    ("response", "status", "expected"),
    [
        ({"attributed_id": "inertia", "student_step": "Without force the moving object must stop",
          "correct_step": "Without force velocity stays constant"}, "attributed", "inertia"),
        ({"attributed_id": "inertia", "student_step": "An invented student premise",
          "correct_step": "Without force velocity stays constant"}, "abstain", None),
        ({"attributed_id": "inertia", "student_step": "Without force the moving object must stop",
          "correct_step": "An invented reference premise"}, "abstain", None),
        ({"attributed_id": None}, "abstain", None),
        ({"attributed_id": "unknown"}, "parse_error", None),
    ],
)
def test_conceptual_diagnosis_requires_first_divergence_evidence(response, status, expected, caplog):
    diagnoser = MisconceptionDiagnoser([MisconceptionEntry("inertia", "Constant velocity requires force", conceptual=True)])
    with caplog.at_level("INFO"):
        result = diagnoser.diagnose_with_llm(
            question="Predict the motion on a frictionless surface.",
            correct_answer="Without force velocity stays constant.",
            student_answer="Without force the moving object must stop.",
            llm_call=lambda _: json.dumps(response),
        )
    assert result["attributed_id"] == expected
    assert result["diagnosis_status"] == status
    assert f"stage=conceptual_evidence status={status}" in caplog.text


def test_conceptual_provider_error_is_logged_separately(caplog):
    diagnoser = MisconceptionDiagnoser([MisconceptionEntry("inertia", "Constant velocity requires force", conceptual=True)])

    def model(_prompt):
        raise RuntimeError("upstream unavailable")

    result = diagnoser.diagnose_with_llm(
        question="What happens after the push?",
        student_answer="The object stops because there is no force.",
        correct_answer="The object keeps going at the same speed by inertia.",
        llm_call=model,
    )
    assert result["diagnosis_status"] == "provider_error"
    assert result["error_type"] == "RuntimeError"
    assert result["attributed_id"] is None
    assert "abstention_reason" not in result
    assert "stage=conceptual_evidence status=provider_error" in caplog.text


def test_conceptual_quote_cannot_use_self_corrected_work():
    diag = MisconceptionDiagnoser([MisconceptionEntry("inertia", "Constant velocity requires force", conceptual=True)])

    def model(prompt):
        assert "Without force the moving object must stop" not in prompt
        return json.dumps({
            "attributed_id": "inertia",
            "student_step": "Without force the moving object must stop",
            "correct_step": "Without force velocity stays constant",
        })

    result = diag.diagnose_with_llm(
        question="Predict the motion on a frictionless surface.",
        correct_answer="Without force velocity stays constant.",
        student_answer="Without force the moving object must stop. Actually the velocity stays constant.",
        llm_call=model,
    )
    assert result["diagnosis_status"] == "abstain"


def test_conceptual_quote_does_not_leak_another_speakers_claim():
    diag = MisconceptionDiagnoser([MisconceptionEntry("inertia", "Constant velocity requires force", conceptual=True)])
    quoted = "Without force the moving object must stop"
    reference = "Without force velocity stays constant"
    work = f'I saw the example “{quoted}” on the board. I concluded that the object continues at the same speed.'

    def model(prompt):
        assert quoted not in prompt
        return json.dumps({"attributed_id": "inertia", "student_step": quoted, "correct_step": reference})

    result = diag.diagnose_with_llm(
        question="Predict the motion on a frictionless surface.", correct_answer=reference,
        student_answer=work, llm_call=model,
    )
    assert result["diagnosis_status"] == "abstain"


@pytest.mark.parametrize(
    ("question", "correct", "answer", "expected_id"),
    [
        ("怎样算项目的净现值？", "期初投资记在第0期，不折现。", "把初始现金流放到下一期再折现。", "fin_cashflow_t0_discount"),
        ("两边都除以负数，不等号该怎么写？", "方向要改变。", "不等号方向保持原样。", "math_inequality_sign_flip"),
        ("冰面上的物体受力为零时怎样运动？", "由于惯性，物体继续做匀速直线运动。", "没有合外力就会停下来。", "phys_force_motion_aristotle"),
    ],
)
def test_core_chinese_catalog_retrieves_relevant_misconception(question, correct, answer, expected_id):
    diagnoser = get_default_diagnoser()
    assert tuple(diagnoser.catalog) == CORE_SUBJECT_MISCONCEPTIONS
    assert _ids(diagnoser.retrieve(f"{question}\n{correct}\n{answer}", top_k=1)) == [expected_id]
    assert _ids(diagnoser.retrieve_multi(_build_retrieval_queries(question, correct, answer), top_k=1)) == [expected_id]


@pytest.mark.django_db
@pytest.mark.parametrize(("first_cosine", "second_cosine", "attributed"), [
    (0.50, 0.10, False),
    (0.79, 0.78, False),
    (0.79, 0.65, True),
    (0.91, 0.90, True),
])
def test_wrong_question_retrieval_uses_saved_work_and_requires_raw_evidence(
    user, monkeypatch, first_cosine, second_cosine, attributed,
):
    from quizzes.models import ExamQuestionResult, Question, QuizExam, UserQuestionStatus
    from quizzes.services import misconception_diagnosis, wrong_question_insights

    question = Question.objects.create(text="Revised question", correct_answer="C")
    exam = QuizExam.objects.create(user=user, status="completed")
    ExamQuestionResult.objects.create(
        exam=exam, question=question, is_correct=False, score=0, max_score=10,
        question_snapshot={"text": "Select the darker patch.", "correct_answer": "B"},
        user_answer="I chose option A.", feedback="Read the legend carefully.", analysis="Compare those shades.",
    )
    UserQuestionStatus.objects.create(user=user, question=question, wrong_count=1)

    calls = []

    def embed(texts):
        calls.append(texts)
        vectors = {
            "Premature rounding": [first_cosine, (1 - first_cosine ** 2) ** 0.5],
            "Inverse operation": [second_cosine, (1 - second_cosine ** 2) ** 0.5],
        }
        return [vectors.get(text, [1, 0]) for text in texts]

    diagnoser = MisconceptionDiagnoser([
        MisconceptionEntry("rounding", "Premature rounding"),
        MisconceptionEntry("inverse", "Inverse operation"),
    ], embed_fn=embed)

    def get_diagnoser(*, use_embeddings):
        assert use_embeddings
        return diagnoser

    monkeypatch.setenv("AI_MISCONCEPTION_USE_EMBEDDINGS", "true")
    monkeypatch.setattr(misconception_diagnosis, "get_default_diagnoser", get_diagnoser)
    result = wrong_question_insights.build_wrong_question_insights(user)

    query, = calls[1]
    assert query.splitlines()[1:] == [
        "Question: Select the darker patch.",
        "Correct answer: B",
        "Student answer: I chose option A.",
        "Feedback: Read the legend carefully.",
        "Explanation: Compare those shades.",
    ]
    hit = diagnoser.retrieve(query, top_k=1)[0]
    assert hit["score"] > 0 and hit["bm25_score"] == 0 and hit["retrieval_mode"] == "hybrid"
    assert _ids(result["misconception_breakdown"]) == (["rounding"] if attributed else [])


@pytest.mark.django_db
def test_wrong_question_report_falls_back_once_when_embedding_endpoint_is_unavailable(user, monkeypatch):
    from quizzes.models import Question, UserQuestionStatus
    from quizzes.services import misconception_diagnosis, wrong_question_insights

    question_texts = [
        "把初始现金流放到第1期才计入，计算净现值时忽略第0期期初投资",
        "混淆麦考利久期与修正久期，认为利率上升时债券价格会上涨",
    ]
    for text in question_texts:
        question = Question.objects.create(text=text)
        UserQuestionStatus.objects.create(user=user, question=question, wrong_count=1)

    attempts = []

    def unavailable(texts):
        attempts.append(texts)
        raise RuntimeError("endpoint unavailable")

    enabled = MisconceptionDiagnoser(CORE_SUBJECT_MISCONCEPTIONS, embed_fn=unavailable)
    monkeypatch.setenv("AI_MISCONCEPTION_USE_EMBEDDINGS", "true")
    monkeypatch.setattr(
        misconception_diagnosis, "get_default_diagnoser",
        lambda *, use_embeddings=False: enabled if use_embeddings else get_default_diagnoser(),
    )
    result = wrong_question_insights.build_wrong_question_insights(user)

    assert len(attempts) == 1
    assert set(_ids(result["misconception_breakdown"])) == {"fin_cashflow_t0_discount", "fin_duration_convexity_sign"}
