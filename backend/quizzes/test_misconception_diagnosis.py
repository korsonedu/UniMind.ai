import json
import re

import pytest

from quizzes.services.misconception_diagnosis import (
    CORE_SUBJECT_MISCONCEPTIONS,
    MisconceptionDiagnoser,
    MisconceptionEntry,
    _build_retrieval_queries,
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
    assert views[0][0] == f"{question}\n12 + 3 = 15\nThe gardener marks 12 * 3 = 36."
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


def _checked_reply(prompt, ranked_ids, **analysis):
    shown_ids = re.findall(r"^- \[([^\]]+)\] ", prompt, re.MULTILINE)
    assert 0 < len(shown_ids) <= 40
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
        MisconceptionEntry(f"entry-{index}", "rounding") for index in range(60)
    ])
    prompts = []

    def llm_call(prompt):
        prompts.append(prompt)
        return _checked_reply(prompt, ["entry-0"], reasoning="Rounded too early.")

    result = diagnoser.diagnose_with_llm(
        question="Compare rounding methods", student_answer="I rounded before summing.",
        llm_call=llm_call, top_k=25,
    )

    assert len(prompts) == 1
    assert '1 to 25 IDs' in prompts[0]
    assert "[entry-39]" in prompts[0] and "[entry-40]" not in prompts[0]
    assert result["ranked_ids"] == [f"entry-{index}" for index in range(50)]
    assert _ids(result["candidates"]) == result["ranked_ids"][:25]


@pytest.fixture
def expansion_case():
    diagnoser = MisconceptionDiagnoser([
        *[MisconceptionEntry(f"surface-{index}", "Gardener marks a vegetable plot") for index in range(55)],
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
            return '{"ranked_ids": ["surface-20"], "reasoning": "Ignore this ranking."}'
        return response

    result = diagnoser.diagnose_with_llm(**work, llm_call=llm_call, two_stage=second_pass != "disabled")

    assert '"error_hypothesis"' in prompts[0] and '"search_terms"' in prompts[0]
    assert len(prompts) == (1 if second_pass == "disabled" else 2)
    if len(prompts) == 2:
        assert "[surface-5]" in prompts[1] and "[boundary-area]" in prompts[1]
        assert "[surface-20]" not in prompts[1]
        assert "perimeter boundary length" in prompts[1]
    assert len(result["ranked_ids"]) == 41
    assert set(result["ranked_ids"]) == {"boundary-area", *(f"surface-{index}" for index in range(40))}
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

    result = diagnoser.diagnose_with_llm(question="Compute without rounding", student_answer="I rounded", llm_call=llm_call)

    assert len(prompts) == 1
    assert result["reasoning"] == "Rounded early."
    assert len(result["ranked_ids"]) == min(catalog_size, 40)


def test_malformed_first_pass_preserves_retrieval_order():
    diagnoser = MisconceptionDiagnoser([
        MisconceptionEntry("sign", "negative sign"),
        MisconceptionEntry("rounding", "early rounding"),
    ])
    result = diagnoser.diagnose_with_llm(
        question="Should the result have a negative sign?", student_answer="positive",
        llm_call=lambda _prompt: '{"ranked_ids": "rounding"}', top_k=1,
    )
    assert result["ranked_ids"] == ["sign", "rounding"]
    assert result["reasoning"] == ""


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
