"""Run the four diagnosis layers against one catalog, without access to gold labels."""

from __future__ import annotations

from time import perf_counter, sleep

from contracts import DiagnosisResult
from llm_layers import LayerOutputError, generate, listwise
from provider import ProviderError


LISTWISE_LIMIT = 15
FINAL_LIMIT = 25
QUESTION_LIMIT = 600


def _answer_text(item, answer: str) -> str:
    if item.options is not None and answer in item.options:
        return f"{answer}. {item.options[answer]}"
    return answer


def _rerank_query(item, l1: dict, rescue_query: str) -> str:
    lines = [f"Student error operation: {rescue_query or l1['error_operation']}"]
    if not rescue_query:
        lines.extend((
            f"Alternative error: {l1['alternative_hypothesis']}",
            f"Key terms: {', '.join(l1['search_terms'])}",
        ))
    lines.append(
        f"Topic: {item.construct} | Question: {item.question[:QUESTION_LIMIT]} | "
        f"Correct: {_answer_text(item, item.correct_answer)} | "
        f"Student wrong answer: {_answer_text(item, item.student_answer)}"
    )
    return "\n".join(lines)


def _merge_rankings(*rankings: list[str]) -> list[str]:
    return list(dict.fromkeys(entry_id for ranking in rankings for entry_id in ranking))[:FINAL_LIMIT]


def _usage(attempts: list[dict]) -> dict:
    totals = {}
    for attempt in attempts:
        for key, value in (attempt.get("usage") or {}).items():
            if type(value) in (int, float):
                totals[key] = totals.get(key, 0) + value
    return totals


class Engine:
    def __init__(self, client, retriever, catalog):
        self.client = client
        self.retriever = retriever
        self.catalog = tuple(catalog)
        self.entries = {entry.id: entry for entry in self.catalog}
        if not self.entries or len(self.entries) != len(self.catalog):
            raise ValueError("catalog must contain at least one entry with unique IDs")

    def _rerank(self, item, l1: dict, ids: list[str], rescue_query: str) -> dict:
        started = perf_counter()
        query = _rerank_query(item, l1, rescue_query)
        documents = [self.entries[entry_id].text for entry_id in ids]
        top_n = min(FINAL_LIMIT, len(ids))
        attempts = []
        ranked = None
        for attempt_number in range(2):
            try:
                ranked, metadata = self.client.rerank(query, documents, top_n)
            except ProviderError as error:
                attempts.append({**error.metadata, "error": str(error)})
                if attempt_number == 0:
                    sleep(error.retry_after if error.retry_after is not None else 1.0)
            else:
                attempts.append({**metadata, "error": None})
                break
        if ranked is None:
            ranked_ids = ids[:top_n]
            scores = [None] * top_n
        else:
            ranked_ids = [ids[index] for index, _ in ranked]
            scores = [score for _, score in ranked]
        return {
            "ids": ranked_ids,
            "scores": scores,
            "seconds": perf_counter() - started,
            "usage": _usage(attempts),
            "attempts": attempts,
            "fallback": ranked is None,
            "query": query,
        }

    def _review(self, item, l1: dict, trace: dict, *, rescue_query: str = "", exclude=()) -> dict:
        try:
            l2_ids, l2_trace = self.retriever.retrieve(item, l1, rescue_query=rescue_query, exclude=exclude)
        except ProviderError as error:
            trace["l2"] = {**error.metadata, "error": str(error)}
            raise
        trace["l2"] = {**l2_trace, "ids": l2_ids}
        if not l2_ids or len(set(l2_ids)) != len(l2_ids) or set(exclude).intersection(l2_ids):
            raise ValueError("retriever returned no candidates, duplicate IDs, or excluded IDs")

        trace["l3"] = self._rerank(item, l1, l2_ids, rescue_query)
        l3_ids = trace["l3"]["ids"]
        candidate_ids = l3_ids[:LISTWISE_LIMIT]
        candidates = [self.entries[entry_id] for entry_id in candidate_ids]
        can_rescue = not rescue_query and len(self.catalog) > len(candidates)
        trace["l4"] = {"candidate_ids": candidate_ids}
        try:
            reviewed, l4_trace = listwise(self.client, item, l1, candidates, can_rescue)
        except LayerOutputError as error:
            trace["l4"].update(error.trace)
            raise
        except ProviderError as error:
            trace["l4"]["attempts"] = [{**error.metadata, "error": str(error)}]
            raise
        reviewed_ids = [candidate_ids[index - 1] for index in reviewed["ranked_indices"]]
        ranked_ids = _merge_rankings(reviewed_ids, l3_ids)
        trace["l4"].update(l4_trace)
        trace["l4"].update(
            ids=reviewed_ids,
            ranked_ids=ranked_ids,
            catalog_match=reviewed["catalog_match"],
            confidence=reviewed["confidence"],
            rescue_query=reviewed["rescue_query"],
        )
        return trace["l4"]

    def diagnose(self, item) -> DiagnosisResult:
        if tuple(item.catalog) != self.catalog:
            raise ValueError("diagnosis input and retriever must use the same catalog")
        stage_traces = {"rescue": None}
        try:
            return self._diagnose(item, stage_traces)
        except (LayerOutputError, ProviderError) as error:
            error.stage_traces = stage_traces
            raise

    def _diagnose(self, item, stage_traces: dict) -> DiagnosisResult:
        try:
            l1, l1_trace = generate(self.client, item)
        except LayerOutputError as error:
            stage_traces["l1"] = error.trace
            raise
        except ProviderError as error:
            stage_traces["l1"] = {"attempts": [{**error.metadata, "error": str(error)}]}
            raise
        stage_traces["l1"] = {**l1_trace, "output": l1}
        first = self._review(item, l1, stage_traces)
        first_ids = first["ranked_ids"]
        accepted = first
        ranked_ids = first_ids
        rescue_query = first["rescue_query"].strip()
        can_rescue = len(self.catalog) > len(first["candidate_ids"])
        if can_rescue and not first["catalog_match"] and rescue_query:
            rescue = {"query": rescue_query, "excluded_ids": first["candidate_ids"]}
            stage_traces["rescue"] = rescue
            second = self._review(item, l1, rescue, rescue_query=rescue_query, exclude=rescue["excluded_ids"])
            if second["catalog_match"]:
                accepted = second
                ranked_ids = _merge_rankings(second["ids"], first_ids)
            rescue["adopted"] = second["catalog_match"]
            rescue["final_source"] = "rescue_review" if rescue["adopted"] else "initial_review"

        if len(ranked_ids) != min(FINAL_LIMIT, len(self.catalog)):
            raise ValueError("insufficient candidates to fill the final ranking")
        return DiagnosisResult(
            ranked_ids=ranked_ids,
            top1_id=ranked_ids[0],
            catalog_match=accepted["catalog_match"],
            confidence=accepted["confidence"],
            error_derivation=l1["error_derivation"],
            reproduces_wrong_answer=l1["reproduces_wrong_answer"],
            error_operation=l1["error_operation"],
            alternative_hypothesis=l1["alternative_hypothesis"],
            first_error_quote=l1["first_error_quote"],
            distinguishing_probe=l1["distinguishing_probe"],
            rescue_triggered=stage_traces["rescue"] is not None,
            l1_retried=l1_trace["retried"],
            stage_traces=stage_traces,
        )
