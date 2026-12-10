"""Static-prefix misconception diagnosis and legacy hybrid retrieval.

Addresses the limitation of coarse 5-bucket keyword rules in wrong_question_insights.py by
indexing structured misconception catalogs (e.g., Eedi, MathDial, or curriculum misconception banks)
and matching student errors using lexical BM25, optional semantic embeddings, and optional
LLM error-diff reranking.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import cached_property
from hashlib import sha256
import json
import logging
import math
import os
import re
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .question_normalizer import normalize_objective_answer, normalize_options

logger = logging.getLogger(__name__)


_EN_STOPWORDS = frozenset(
    "a an and are as at be by for from has have how in is it of on or that the this to was were "
    "what when where which who with".split()
)
_EN_STEM_RULES: Tuple[Tuple[str, str], ...] = (
    ("ational", "ate"),
    ("tional", "tion"),
    ("isation", "ise"),
    ("ization", "ize"),
    ("fulness", "ful"),
    ("ousness", "ous"),
    ("iveness", "ive"),
    ("ising", "ise"),
    ("izing", "ize"),
    ("ying", "y"),
    ("ies", "y"),
    ("ing", ""),
    ("ied", "y"),
    ("ed", ""),
    ("es", ""),
    ("ly", ""),
    ("s", ""),
)


def stem_en_token(word: str) -> str:
    """Lightweight pure-Python English stemmer tailored for math/STEM terms."""
    if len(word) <= 3 or word.isdigit():
        return word
    for suffix, replacement in _EN_STEM_RULES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)] + replacement
    return word


def tokenize_bilingual(text: str) -> List[str]:
    """Tokenize stemmed English words + English math bigrams + Chinese unigrams/bigrams."""
    if not text:
        return []
    low = text.lower()
    tokens: List[str] = []
    # English / numeric tokens -> stemmed unigrams + adjacent bigrams
    en_stems: List[str] = []
    for w in re.findall(r"[a-z0-9]+", low):
        if len(w) > 1 and w not in _EN_STOPWORDS:
            st = stem_en_token(w)
            en_stems.append(st)
            tokens.append(st)
    for left, right in zip(en_stems, en_stems[1:]):
        tokens.append(f"{left}_{right}")
    # Chinese character sequences -> unigrams + bigrams
    for seg in re.findall(r"[\u4e00-\u9fff]+", low):
        if len(seg) == 1:
            tokens.append(seg)
        else:
            for i in range(len(seg)):
                tokens.append(seg[i])
                if i + 1 < len(seg):
                    tokens.append(seg[i : i + 2])
    return tokens


@dataclass(frozen=True)
class MisconceptionEntry:
    misconception_id: str
    name: str
    subject: str = ""
    topic: str = ""
    description: str = ""

    def index_text(self) -> str:
        parts = [self.name, self.description, self.topic, self.subject]
        return " ".join(p.strip() for p in parts if p and p.strip())


def _normalize_construct_title(text: str) -> str:
    return "".join(ch.casefold() for ch in (text or "") if ch.isalnum())


class CurriculumGraphIndex:
    """Offline/in-memory curriculum construct -> misconception graph index (v4).

    Supplies three orthogonal signals validated on the Full Eedi Graph (8,117 misconceptions):
    1. 1-hop neighbor construct voting + Topic/SubTopic sibling priors (seen labels)
    2. 2-hop sparse misconception co-occurrence expansion P(m_j | m_i)
    3. Observed `linked_examples` (up to 2 nearest training constructs per candidate) for
       single-pass Direct Evidence LLM reranking without bucketed selection loss.
    """

    def __init__(
        self,
        construct_edges: Mapping[str, Iterable[str]],
        construct_meta: Mapping[str, Sequence[str]],
        *,
        embed_fn: Optional[Callable[[List[str]], List[List[float]]]] = None,
    ):
        self._construct_ids: List[str] = sorted(str(cid) for cid in construct_meta.keys())
        self._meta: Dict[str, Tuple[str, str, str, str]] = {}
        self._paths: List[str] = []
        self._titles: List[str] = []
        self._title_keys: List[str] = []
        self._edges: Dict[str, Tuple[str, ...]] = {}
        self._seen_ids: set[str] = set()
        self._topic_counts: Dict[Tuple[str, str], Counter] = defaultdict(Counter)
        self._subtopic_counts: Dict[Tuple[str, str, str], Counter] = defaultdict(Counter)
        self._cooccurrence: Dict[str, Counter] = defaultdict(Counter)
        self._misconception_degree: Counter = Counter()

        for cid in self._construct_ids:
            raw_meta = tuple(str(x).strip() for x in construct_meta[cid])
            padded = (raw_meta + ("", "", "", ""))[:4]
            self._meta[cid] = padded
            path = " > ".join(p for p in padded if p)
            self._paths.append(path)
            title = padded[3] or path
            self._titles.append(title)
            self._title_keys.append(_normalize_construct_title(title))

            mids = tuple(sorted({str(m) for m in construct_edges.get(cid, ()) if str(m).strip()}))
            self._edges[cid] = mids
            self._seen_ids.update(mids)
            topic_key = (padded[0].casefold(), padded[1].casefold())
            subtopic_key = (padded[0].casefold(), padded[1].casefold(), padded[2].casefold())
            for mid in mids:
                self._misconception_degree[mid] += 1
                if padded[0] or padded[1]:
                    self._topic_counts[topic_key][mid] += 1
                if padded[2]:
                    self._subtopic_counts[subtopic_key][mid] += 1
            for i, left in enumerate(mids):
                for right in mids[i + 1 :]:
                    self._cooccurrence[left][right] += 1
                    self._cooccurrence[right][left] += 1

        self._title_tokens = [set(tokenize_bilingual(p)) for p in self._paths]
        self._embed_fn = embed_fn
        self._path_vecs: Optional[List[List[float]]] = None
        if self._embed_fn is not None and self._paths:
            try:
                self._path_vecs = MisconceptionDiagnoser._normalize_vecs(self._embed_fn(self._paths))
            except Exception as exc:
                logger.warning("CurriculumGraphIndex embedding init failed, using lexical neighbor similarity: %s", exc)
                self._path_vecs = None

    @property
    def seen_misconception_ids(self) -> frozenset[str]:
        return frozenset(self._seen_ids)

    def _neighbor_similarities(
        self,
        construct_path: str,
        *,
        subject: str = "",
        topic: str = "",
        subtopic: str = "",
        exclude_title: str = "",
    ) -> List[Tuple[int, float]]:
        if not self._construct_ids:
            return []
        excluded_key = _normalize_construct_title(exclude_title)
        q_text = construct_path.strip() or " > ".join(p for p in (subject, topic, subtopic) if p and p.strip())
        q_tokens = set(tokenize_bilingual(q_text))

        dense_sims: Optional[List[float]] = None
        if self._embed_fn is not None and self._path_vecs and q_text:
            try:
                q_vec = MisconceptionDiagnoser._normalize_vecs(self._embed_fn([q_text]))[0]
                dense_sims = [sum(a * b for a, b in zip(q_vec, d_vec)) for d_vec in self._path_vecs]
            except Exception as exc:
                logger.warning("CurriculumGraphIndex query embedding failed, falling back to lexical similarity: %s", exc)
                dense_sims = None

        subj_low = (subject or "").strip().casefold()
        topic_low = (topic or "").strip().casefold()
        subtopic_low = (subtopic or "").strip().casefold()

        scored: List[Tuple[int, float]] = []
        for idx, cid in enumerate(self._construct_ids):
            if excluded_key and self._title_keys[idx] == excluded_key:
                continue
            if dense_sims is not None:
                sim = dense_sims[idx]
            else:
                t_set = self._title_tokens[idx]
                union = len(q_tokens | t_set)
                sim = (len(q_tokens & t_set) / union) if union else 0.0
            m_subj, m_topic, m_subtopic, _ = self._meta[cid]
            same_topic = bool(subj_low and topic_low and m_subj.casefold() == subj_low and m_topic.casefold() == topic_low)
            same_subtopic = bool(same_topic and subtopic_low and m_subtopic.casefold() == subtopic_low)
            if same_topic:
                sim += 0.035
            if same_subtopic:
                sim += 0.045
            if sim > 0:
                scored.append((idx, sim))
        scored.sort(key=lambda pair: (-pair[1], pair[0]))
        return scored

    def query_signals(
        self,
        construct_path: str,
        *,
        subject: str = "",
        topic: str = "",
        subtopic: str = "",
        exclude_title: str = "",
        top_neighbors: int = 32,
        max_examples: int = 2,
        include_cooccurrence: bool = True,
    ) -> Dict[str, object]:
        """Compute 1-hop neighbor votes, 2-hop co-occurrence scores, and linked examples."""
        neighbors = self._neighbor_similarities(
            construct_path,
            subject=subject,
            topic=topic,
            subtopic=subtopic,
            exclude_title=exclude_title,
        )[:top_neighbors]
        votes: Dict[str, float] = defaultdict(float)
        linked_examples: Dict[str, List[str]] = {}
        if neighbors:
            top_sim = neighbors[0][1]
            for idx, sim in neighbors:
                cid = self._construct_ids[idx]
                mids = self._edges.get(cid, ())
                if not mids:
                    continue
                sharp = math.exp((sim - top_sim) / 0.045) / math.sqrt(len(mids))
                broad = math.exp((sim - top_sim) / 0.14) / math.sqrt(len(mids))
                weight = sharp + 0.35 * broad
                path = self._paths[idx]
                for mid in mids:
                    votes[mid] += weight
                    ex_list = linked_examples.setdefault(mid, [])
                    if len(ex_list) < max_examples and path not in ex_list:
                        ex_list.append(path)

        # Add topic / subtopic priors
        topic_key = ((subject or "").strip().casefold(), (topic or "").strip().casefold())
        subtopic_key = (topic_key[0], topic_key[1], (subtopic or "").strip().casefold())
        for mid, cnt in self._topic_counts.get(topic_key, {}).items():
            votes[mid] += 0.15 * math.log1p(cnt)
        for mid, cnt in self._subtopic_counts.get(subtopic_key, {}).items():
            votes[mid] += 0.30 * math.log1p(cnt)

        # Optional 2-hop sparse misconception co-occurrence expansion from top anchor predictions
        cooc_scores: Dict[str, float] = defaultdict(float)
        if include_cooccurrence and votes:
            anchors = sorted(votes.items(), key=lambda pair: (-pair[1], pair[0]))[:12]
            for anchor_mid, anchor_weight in anchors:
                deg = self._misconception_degree.get(anchor_mid, 1)
                for nbr_mid, co_cnt in self._cooccurrence.get(anchor_mid, {}).items():
                    if nbr_mid == anchor_mid:
                        continue
                    cond_prob = co_cnt / max(1, deg)
                    cooc_scores[nbr_mid] += anchor_weight * cond_prob

        return {
            "votes": dict(votes),
            "cooccurrence": dict(cooc_scores),
            "linked_examples": linked_examples,
        }


class MisconceptionDiagnoser:
    """Hybrid BM25 + optional dense embedding + optional LLM error-diff misconception diagnoser."""

    def __init__(
        self,
        catalog: Sequence[MisconceptionEntry],
        *,
        k1: float = 1.2,
        b: float = 0.75,
        embed_fn: Optional[Callable[[List[str]], List[List[float]]]] = None,
    ):
        self.catalog = list(catalog)
        self.k1 = k1
        self.b = b
        self._embed_fn = embed_fn
        self._doc_texts = [e.index_text() for e in self.catalog]
        self._tfs = [Counter(tokenize_bilingual(t)) for t in self._doc_texts]
        self._doc_lens = [sum(c.values()) for c in self._tfs]
        self._avgdl = (sum(self._doc_lens) / len(self._doc_lens)) if self._doc_lens else 1.0
        self._n = len(self.catalog)

        df = Counter()
        self._postings: Dict[str, List[Tuple[int, int]]] = defaultdict(list)
        for idx, c in enumerate(self._tfs):
            for tok, tf in c.items():
                df[tok] += 1
                self._postings[tok].append((idx, tf))
        self._idf = {
            tok: math.log((self._n - freq + 0.5) / (freq + 0.5) + 1.0)
            for tok, freq in df.items()
        }

        self._doc_vecs: Optional[List[List[float]]] = None
        if self._embed_fn is not None and self._doc_texts:
            self._doc_vecs = self._normalize_vecs(self._embed_fn(self._doc_texts))

    @staticmethod
    def _normalize_vecs(vecs: Sequence[Sequence[float]]) -> List[List[float]]:
        normed = []
        for v in vecs:
            n = math.sqrt(sum(float(x) * float(x) for x in v)) or 1.0
            normed.append([float(x) / n for x in v])
        return normed

    def _bm25_scores(self, query: str) -> List[float]:
        scores = [0.0] * self._n
        for tok in sorted(set(tokenize_bilingual(query))):
            idf = self._idf.get(tok)
            if not idf:
                continue
            for idx, tf in self._postings[tok]:
                denom = tf + self.k1 * (1.0 - self.b + self.b * self._doc_lens[idx] / self._avgdl)
                scores[idx] += idf * (tf * (self.k1 + 1.0) / denom)
        return scores

    def _dense_scores(self, query: str) -> Optional[List[float]]:
        batch = self._dense_scores_batch([query])
        return batch[0] if batch else None

    def _dense_scores_batch(self, queries: Sequence[str]) -> Optional[List[List[float]]]:
        if self._embed_fn is None or not self._doc_vecs or not queries:
            return None
        try:
            q_vecs = self._normalize_vecs(self._embed_fn(list(queries)))
        except Exception as exc:
            logger.warning("MisconceptionDiagnoser dense embedding failed, falling back to BM25: %s", exc)
            return None
        if len(q_vecs) != len(queries):
            return None
        return [
            [sum(a * b for a, b in zip(q_vec, d_vec)) for d_vec in self._doc_vecs]
            for q_vec in q_vecs
        ]

    def _format_hits(self, ranked_indices: Sequence[int], final_scores: Mapping[int, float]) -> List[Dict[str, object]]:
        return [
            {
                "misconception_id": self.catalog[idx].misconception_id,
                "name": self.catalog[idx].name,
                "subject": self.catalog[idx].subject,
                "topic": self.catalog[idx].topic,
                "score": round(float(final_scores.get(idx, 0.0)), 6),
            }
            for idx in ranked_indices
        ]

    def retrieve(
        self,
        query: str,
        *,
        top_k: int = 10,
        rrf_k: int = 60,
        bm25_weight: float = 1.0,
        dense_weight: float = 1.0,
        subject: str | None = '',
    ) -> List[Dict[str, object]]:
        """Retrieve ranked misconception candidates using BM25 or Hybrid BM25+Dense RRF."""
        if not self.catalog:
            return []
        _, scoped_indices = _catalog_scope(subject, self.catalog)
        bm25 = self._bm25_scores(query)
        bm25_order = sorted(scoped_indices, key=lambda i: (-bm25[i], i))
        dense = self._dense_scores(query)

        if dense is None:
            ranked_indices = bm25_order[:top_k]
            final_scores = {i: bm25[i] for i in ranked_indices}
        else:
            dense_order = sorted(scoped_indices, key=lambda i: (-dense[i], i))
            rrf: Dict[int, float] = defaultdict(float)
            pool = min(len(scoped_indices), max(50, top_k * 3))
            for rank, idx in enumerate(bm25_order[:pool], 1):
                if bm25[idx] > 0:
                    rrf[idx] += bm25_weight / (rrf_k + rank)
            for rank, idx in enumerate(dense_order[:pool], 1):
                rrf[idx] += dense_weight / (rrf_k + rank)
            ranked_indices = [idx for idx, _ in sorted(rrf.items(), key=lambda x: (-x[1], x[0]))[:top_k]]
            final_scores = dict(rrf)

        return self._format_hits(ranked_indices, final_scores)

    def retrieve_multiview(
        self,
        queries: Sequence[str],
        *,
        hypotheses: Sequence[str] = (),
        topic_priors: Optional[Mapping[str, float]] = None,
        graph_index: Optional[CurriculumGraphIndex] = None,
        construct_path: str = "",
        topic: str = "",
        subtopic: str = "",
        exclude_construct_title: str = "",
        seen_quota_ratio: Optional[float] = None,
        include_cooccurrence: bool = True,
        top_k: int = 25,
        subject: str | None = '',
        rrf_k: int = 30,
        bm25_weight: float = 1.2,
        dense_weight: float = 1.6,
        hypothesis_weight: float = 0.9,
        maxsim_weight: float = 1.8,
        prior_weight: float = 0.55,
        graph_weight: float = 1.6,
        cooc_weight: float = 0.45,
    ) -> List[Dict[str, object]]:
        """Multi-view hybrid retrieval fusing Stem-BM25, dense views, HyDE, and optional curriculum graph (v4)."""
        if not self.catalog:
            return []
        _, scoped_indices = _catalog_scope(subject, self.catalog)
        if not scoped_indices:
            return []
        clean_queries = [q.strip() for q in queries if isinstance(q, str) and q.strip()]
        clean_hyps = [h.strip() for h in hypotheses if isinstance(h, str) and h.strip()]
        if not clean_queries and not clean_hyps and not topic_priors and graph_index is None:
            return []

        pool = min(len(scoped_indices), max(100, top_k * 3))
        content_rrf: Dict[int, float] = defaultdict(float)

        # 1. Multi-view BM25 over query views (weighted descending by view priority)
        if clean_queries:
            bm25_sum = [0.0] * self._n
            view_weights = [1.0, 0.8, 0.5]
            for pos, q in enumerate(clean_queries):
                w = view_weights[pos] if pos < len(view_weights) else 0.5
                scores = self._bm25_scores(q)
                for idx in scoped_indices:
                    bm25_sum[idx] += w * scores[idx]
            bm_order = sorted(scoped_indices, key=lambda i: (-bm25_sum[i], i))
            for rank, idx in enumerate(bm_order[:pool], 1):
                if bm25_sum[idx] > 0:
                    content_rrf[idx] += bm25_weight / (rrf_k + rank)

        # 2. BM25 over concatenated error-space hypotheses (HyDE)
        if clean_hyps:
            hyp_bm = self._bm25_scores(" ".join(clean_hyps))
            hyp_bm_order = sorted(scoped_indices, key=lambda i: (-hyp_bm[i], i))
            for rank, idx in enumerate(hyp_bm_order[:pool], 1):
                if hyp_bm[idx] > 0:
                    content_rrf[idx] += 1.4 / (max(15, rrf_k - 5) + rank)

        # 3. Single batched dense encoding across query views + error hypotheses
        all_dense_inputs = clean_queries + clean_hyps
        dense_batch = self._dense_scores_batch(all_dense_inputs) if all_dense_inputs else None
        if dense_batch:
            n_q = len(clean_queries)
            if n_q:
                q_dense_sum = [0.0] * self._n
                for pos in range(n_q):
                    w = 0.5 if pos == n_q - 1 and n_q > 1 else 0.35
                    row = dense_batch[pos]
                    for idx in scoped_indices:
                        q_dense_sum[idx] += w * row[idx]
                q_dense_order = sorted(scoped_indices, key=lambda i: (-q_dense_sum[i], i))
                for rank, idx in enumerate(q_dense_order[:pool], 1):
                    content_rrf[idx] += dense_weight / (rrf_k + rank)

            hyp_rows = dense_batch[n_q:]
            if hyp_rows:
                # Per-hypothesis dense RRF (captures multi-facet misconceptions)
                per_hyp_pool = min(len(scoped_indices), 40)
                for row in hyp_rows:
                    h_order = sorted(scoped_indices, key=lambda i: (-row[i], i))
                    for rank, idx in enumerate(h_order[:per_hyp_pool], 1):
                        content_rrf[idx] += hypothesis_weight / (20 + rank)
                # Max-sim dense across all hypotheses
                max_sim = {idx: max(row[idx] for row in hyp_rows) for idx in scoped_indices}
                max_order = sorted(scoped_indices, key=lambda i: (-max_sim[i], i))
                for rank, idx in enumerate(max_order[:pool], 1):
                    content_rrf[idx] += maxsim_weight / (max(20, rrf_k - 5) + rank)

        rrf: Dict[int, float] = defaultdict(float, content_rrf)

        # 4. Optional curriculum-tree sibling prior (e.g. SubTopic/Topic misconception counts)
        id_to_idx = {self.catalog[idx].misconception_id: idx for idx in scoped_indices}
        if topic_priors:
            prior_items = [
                (id_to_idx[str(mid)], float(weight))
                for mid, weight in topic_priors.items()
                if str(mid) in id_to_idx and float(weight) > 0
            ]
            prior_items.sort(key=lambda pair: (-pair[1], pair[0]))
            for rank, (idx, weight) in enumerate(prior_items[: min(len(prior_items), 40)], 1):
                rrf[idx] += prior_weight * min(2.0, math.log1p(weight)) / (15 + rank)

        # 5. Optional v4 CurriculumGraphIndex (1-hop votes + 2-hop co-occurrence + partitioned seen/unseen quota)
        linked_examples_map: Dict[str, List[str]] = {}
        seen_ids: frozenset[str] = frozenset()
        if graph_index is not None:
            seen_ids = graph_index.seen_misconception_ids
            q_construct = construct_path.strip() or (clean_queries[0] if clean_queries else "")
            signals = graph_index.query_signals(
                q_construct,
                subject=subject or "",
                topic=topic,
                subtopic=subtopic,
                exclude_title=exclude_construct_title,
                include_cooccurrence=include_cooccurrence,
            )
            linked_examples_map = signals["linked_examples"]
            vote_items = [
                (id_to_idx[mid], float(w))
                for mid, w in signals["votes"].items()
                if mid in id_to_idx and float(w) > 0
            ]
            vote_items.sort(key=lambda pair: (-pair[1], pair[0]))
            for rank, (idx, _) in enumerate(vote_items[:pool], 1):
                rrf[idx] += graph_weight / (20 + rank)

            cooc_items = [
                (id_to_idx[mid], float(w))
                for mid, w in signals["cooccurrence"].items()
                if mid in id_to_idx and float(w) > 0
            ]
            cooc_items.sort(key=lambda pair: (-pair[1], pair[0]))
            for rank, (idx, _) in enumerate(cooc_items[:pool], 1):
                rrf[idx] += cooc_weight / (25 + rank)

            # Partitioned recall (v4 P0): reserve dedicated unseen slots from pure content/HyDE
            # so high-degree seen graph neighbors cannot crowd out unseen misconceptions.
            ratio = 0.72 if seen_quota_ratio is None else max(0.0, min(1.0, float(seen_quota_ratio)))
            if 0.0 < ratio < 1.0 and seen_ids:
                seen_budget = max(1, int(round(top_k * ratio)))
                unseen_budget = max(0, top_k - seen_budget)
                seen_ranked = [
                    idx for idx, _ in sorted(rrf.items(), key=lambda x: (-x[1], x[0]))
                    if self.catalog[idx].misconception_id in seen_ids
                ]
                unseen_ranked = [
                    idx for idx, _ in sorted(content_rrf.items(), key=lambda x: (-x[1], x[0]))
                    if self.catalog[idx].misconception_id not in seen_ids
                ]
                chosen: List[int] = []
                chosen_set: set[int] = set()
                for idx in seen_ranked[:seen_budget]:
                    chosen.append(idx)
                    chosen_set.add(idx)
                for idx in unseen_ranked[:unseen_budget]:
                    if idx not in chosen_set:
                        chosen.append(idx)
                        chosen_set.add(idx)
                # Backfill any remaining slots from combined RRF, then scoped catalog order
                if len(chosen) < top_k:
                    for idx, _ in sorted(rrf.items(), key=lambda x: (-x[1], x[0])):
                        if idx not in chosen_set:
                            chosen.append(idx)
                            chosen_set.add(idx)
                            if len(chosen) >= top_k:
                                break
                if len(chosen) < top_k:
                    for idx in scoped_indices:
                        if idx not in chosen_set:
                            chosen.append(idx)
                            chosen_set.add(idx)
                            if len(chosen) >= top_k:
                                break
                hits = self._format_hits(chosen[:top_k], rrf)
                for hit in hits:
                    mid = str(hit["misconception_id"])
                    hit["is_seen_in_graph"] = mid in seen_ids
                    if mid in linked_examples_map:
                        hit["linked_examples"] = list(linked_examples_map[mid])
                return hits

        if not rrf:
            fallback = scoped_indices[:top_k]
            return self._format_hits(fallback, {})
        ranked_indices = [idx for idx, _ in sorted(rrf.items(), key=lambda x: (-x[1], x[0]))[:top_k]]
        hits = self._format_hits(ranked_indices, rrf)
        if graph_index is not None:
            for hit in hits:
                mid = str(hit["misconception_id"])
                hit["is_seen_in_graph"] = mid in seen_ids
                if mid in linked_examples_map:
                    hit["linked_examples"] = list(linked_examples_map[mid])
        return hits

    def diagnose_with_llm(
        self,
        *,
        question: str,
        student_answer: str,
        correct_answer: str = "",
        llm_call: Callable[[str], str],
        top_k: int = 5,
        candidate_pool: int = 20,
        error_hypotheses: Sequence[str] = (),
        topic_priors: Optional[Mapping[str, float]] = None,
        graph_index: Optional[CurriculumGraphIndex] = None,
        construct_path: str = "",
        topic: str = "",
        subtopic: str = "",
        exclude_construct_title: str = "",
        linked_examples: Optional[Mapping[str, Sequence[str]]] = None,
        deterministic_presentation: bool = False,
        subject: str | None = '',
        fuse_stage1_rrf: bool = True,
        llm_weight: float = 2.0,
        stage1_weight: float = 1.0,
        rrf_k: int = 12,
    ) -> Dict[str, object]:
        """Two-stage diagnosis: v4 multi-view/graph retrieval -> single-pass Direct Evidence LLM reranking."""
        query = f"Question: {question}\nCorrect answer: {correct_answer}\nStudent wrong answer: {student_answer}"
        if error_hypotheses or topic_priors or graph_index is not None:
            candidates = self.retrieve_multiview(
                [query, question],
                hypotheses=error_hypotheses,
                topic_priors=topic_priors,
                graph_index=graph_index,
                construct_path=construct_path,
                topic=topic,
                subtopic=subtopic,
                exclude_construct_title=exclude_construct_title,
                top_k=candidate_pool,
                subject=subject,
            )
        else:
            candidates = self.retrieve(query, top_k=candidate_pool, subject=subject)
        if not candidates:
            return {"candidates": [], "ranked_ids": [], "reasoning": "", "candidate_trace": {"pool_size": 0}}

        # Merge explicit linked_examples with any graph-supplied linked_examples
        examples_by_id: Dict[str, List[str]] = {}
        for cand in candidates:
            mid = str(cand["misconception_id"])
            exs: List[str] = []
            for item in cand.get("linked_examples") or ():
                text = str(item).strip()
                if text and text not in exs:
                    exs.append(text)
            if linked_examples and mid in linked_examples:
                for item in linked_examples[mid]:
                    text = str(item).strip()
                    if text and text not in exs:
                        exs.append(text)
            if exs:
                examples_by_id[mid] = exs[:2]

        presented = list(candidates)
        if deterministic_presentation:
            seed_prefix = construct_path.strip() or question.strip()
            presented.sort(
                key=lambda c: sha256(f"{seed_prefix}:{c['misconception_id']}".encode("utf-8")).digest()
            )

        cand_lines_list = []
        for c in presented:
            mid = str(c["misconception_id"])
            exs = examples_by_id.get(mid)
            ex_suffix = f" | linked examples: {'; '.join(exs)}" if exs else ""
            cand_lines_list.append(f"- [{mid}] {c['name']}{ex_suffix}")
        cand_lines = "\n".join(cand_lines_list)

        hyp_block = ""
        if error_hypotheses:
            hyp_lines = "\n".join(f"- {h}" for h in error_hypotheses if str(h).strip())
            if hyp_lines:
                hyp_block = f"Expected student error patterns:\n{hyp_lines}\n\n"
        evidence_note = (
            "Linked examples, when supplied, are observed curriculum constructs where that misconception occurs; "
            "they support transfer only when the error applies to the same mathematical step and direction, "
            "and missing examples do not disqualify a candidate.\n"
            if examples_by_id
            else ""
        )
        prompt = (
            "You are a math/education misconception diagnostician.\n"
            "Analyze WHY the student produced the wrong answer compared to the correct answer, "
            "verify the exact direction of any confusion (e.g., substituting X when Y is required vs Y when X is required), "
            "then rank the most likely misconception IDs from the candidate list.\n"
            f"{evidence_note}"
            f"Question: {question}\n"
            f"Correct answer: {correct_answer}\n"
            f"Student answer: {student_answer}\n\n"
            f"{hyp_block}"
            f"Candidate misconceptions:\n{cand_lines}\n\n"
            'Return ONLY valid JSON: {"reasoning": "1 sentence error diff", '
            '"ranked_ids": ["id1", "id2", ...]} (up to ' + str(top_k) + ' IDs from candidates only).'
        )
        raw = llm_call(prompt)
        valid_ids = {c["misconception_id"] for c in candidates}
        by_id = {c["misconception_id"]: c for c in candidates}
        reasoning = ""
        llm_ranked_ids: List[str] = []
        try:
            cleaned = (raw or "").strip()
            if "```" in cleaned:
                cleaned = cleaned.split("```")[1].removeprefix("json").strip()
            parsed = json.loads(cleaned)
            reasoning = str(parsed.get("reasoning", "")).strip()
            for mid in parsed.get("ranked_ids", []):
                mid_s = str(mid)
                if mid_s in valid_ids and mid_s not in llm_ranked_ids:
                    llm_ranked_ids.append(mid_s)
        except Exception:
            pass

        if fuse_stage1_rrf and llm_ranked_ids and stage1_weight > 0 and len(llm_ranked_ids) > 1:
            fused: Dict[str, float] = defaultdict(float)
            for rank, mid in enumerate(llm_ranked_ids, 1):
                fused[mid] += llm_weight / (rrf_k + rank)
            for rank, cand in enumerate(candidates, 1):
                mid = str(cand["misconception_id"])
                if cand.get("score", 0.0) > 0:
                    fused[mid] += stage1_weight / (max(25, rrf_k * 2) + rank)
            ranked_ids = [
                mid for mid, _ in sorted(
                    fused.items(),
                    key=lambda item: (-item[1], llm_ranked_ids.index(item[0]) if item[0] in llm_ranked_ids else 10**6),
                )
            ]
        else:
            ranked_ids = list(llm_ranked_ids)

        # Append remaining hybrid candidates to preserve recall beyond top_k
        for c in candidates:
            mid = str(c["misconception_id"])
            if mid not in ranked_ids:
                ranked_ids.append(mid)
        ordered = [by_id[mid] for mid in ranked_ids[:top_k]]
        seen_in_pool = sum(1 for c in candidates if c.get("is_seen_in_graph") is True)
        unseen_in_pool = sum(1 for c in candidates if c.get("is_seen_in_graph") is False)
        return {
            "reasoning": reasoning,
            "ranked_ids": ranked_ids,
            "candidates": ordered,
            "candidate_trace": {
                "pool_size": len(candidates),
                "seen_in_pool": seen_in_pool,
                "unseen_in_pool": unseen_in_pool,
                "with_linked_examples": len(examples_by_id),
                "top_ids": ranked_ids[:top_k],
            },
        }


# Built-in fine-grained misconception catalog covering UniMind's core curriculum subjects
# (Finance 431, High School Math, High School Physics, General Algebra/Arithmetic).
CORE_SUBJECT_MISCONCEPTIONS: Tuple[MisconceptionEntry, ...] = (
    # ── Finance 431 ──
    MisconceptionEntry(
        "fin_cashflow_t0_discount",
        "把第0期初始现金流误当成第1期进行折现，或在NPV计算中遗漏期初投入的负号",
        "金融431", "现金流折现与NPV",
        "净现值 折现 第0期 时间轴 期初投资 现金流时点",
    ),
    MisconceptionEntry(
        "fin_duration_convexity_sign",
        "混淆麦考利久期与修正久期，或忽略利率上升时债券价格下跌的反向关系与凸性二阶项",
        "金融431", "债券久期与凸性",
        "久期 修正久期 凸性 利率变动 债券价格 票息 折现因子",
    ),
    MisconceptionEntry(
        "fin_capm_beta_risk",
        "混淆系统性风险(β)与总风险(标准差σ)，在CAPM中错误使用标准差替代贝塔系数",
        "金融431", "CAPM与资产定价",
        "CAPM 贝塔 系统性风险 非系统性风险 期望收益率 市场风险溢价",
    ),
    MisconceptionEntry(
        "fin_wacc_tax_shield",
        "计算WACC加权平均资本成本时忘记对债务成本乘以(1-T)税盾，或误用账面价值替代市场价值权重",
        "金融431", "资本成本与WACC",
        "WACC 加权平均资本成本 税盾 债务成本 股权成本 市值权重",
    ),
    MisconceptionEntry(
        "fin_mm_leverage_value",
        "混淆无税MM定理与有税MM定理，错误认为财务杠杆在无税条件下能提升公司总价值",
        "金融431", "资本结构与MM定理",
        "MM定理 财务杠杆 资本结构 破产成本 权衡理论 税盾现值",
    ),
    MisconceptionEntry(
        "fin_money_multiplier",
        "计算货币乘数时遗漏超额准备金率或现金漏损率，误用简单存款乘数1/rd",
        "金融431", "货币供给与货币乘数",
        "货币乘数 基础货币 法定准备金率 超额准备金 现金漏损率",
    ),
    MisconceptionEntry(
        "fin_ppp_irp_parity",
        "混淆购买力平价(PPP)与利率平价(IRP)的升贴水方向，把高利率货币误判为远期升水",
        "金融431", "国际金融与汇率平价",
        "购买力平价 利率平价 远期汇率 升水 贴水 汇率决定",
    ),
    # ── High School Math ──
    MisconceptionEntry(
        "math_domain_neglected",
        "求解函数单调性、极值或对数/分式方程时忽略定义域限制，导致增根或区间错误",
        "高中数学", "函数与定义域",
        "定义域 对数真数大于零 分母不为零 单调区间 增根",
    ),
    MisconceptionEntry(
        "math_derivative_extremum",
        "误把导数为零(f'(x0)=0)当成极值点的充分条件，未检验左右两侧导数变号",
        "高中数学", "导数与极值",
        "导数 极值点 驻点 变号 单调性 充分必要条件",
    ),
    MisconceptionEntry(
        "math_inequality_sign_flip",
        "不等式两边同乘或同除负数时忘记改变不等号方向，或未对含参系数分类讨论正负",
        "高中数学", "不等式与代数变形",
        "不等号方向 负数 含参分类讨论 inequality sign flip negative",
    ),
    MisconceptionEntry(
        "math_sequence_n1_check",
        "由前n项和Sn求通项an=Sn-S(n-1)时忘记单独验证n=1的情况",
        "高中数学", "数列通项与求和",
        "数列 通项公式 前n项和 Sn n=1 分段验证",
    ),
    MisconceptionEntry(
        "math_probability_independence",
        "混淆互斥事件与相互独立事件，误将P(A∪B)=P(A)+P(B)用于非互斥事件或误用乘法公式",
        "高中数学", "概率与统计",
        "互斥 独立事件 条件概率 全概率 贝叶斯 排列组合",
    ),
    MisconceptionEntry(
        "math_vector_angle_projection",
        "混淆向量数量积正负与夹角钝锐角关系，漏掉反向共线(180°)或同向共线(0°)的边界情形",
        "高中数学", "平面与空间向量",
        "向量 数量积 夹角 投影 钝角 共线 空间几何",
    ),
    # ── High School Physics ──
    MisconceptionEntry(
        "phys_force_motion_aristotle",
        "误以为物体维持匀速直线运动需要外力作用，或混淆速度方向与加速度/合外力方向",
        "高中物理", "牛顿运动定律",
        "牛顿定律 合外力 加速度 匀速 惯性 受力分析",
    ),
    MisconceptionEntry(
        "phys_friction_direction_max",
        "误把动摩擦因数直接用于静摩擦力计算，或误认为摩擦力方向总与物体运动方向相反",
        "高中物理", "摩擦力与受力分析",
        "静摩擦力 滑动摩擦力 相对运动趋势 受力分析",
    ),
    MisconceptionEntry(
        "phys_conservation_condition",
        "忽略动量守恒或机械能守恒的适用条件，在有外力做功或非弹性碰撞时误套守恒公式",
        "高中物理", "动量与能量守恒",
        "动量守恒 机械能守恒 动能定理 非弹性碰撞 摩擦生热",
    ),
    MisconceptionEntry(
        "phys_em_lenz_direction",
        "应用楞次定律或左手/右手定则时混淆磁场方向与磁通量变化方向，导致感应电流或安培力方向反向",
        "高中物理", "电磁感应与磁场",
        "楞次定律 磁通量 感应电流 安培力 洛伦兹力 左手定则 右手定则",
    ),
    # ── General Algebra / Arithmetic ──
    MisconceptionEntry(
        "gen_order_of_operations",
        "违反四则运算优先级(先乘除后加减/括号优先)，按从左到右顺序直接计算",
        "通用数学", "运算顺序",
        "运算顺序 括号 乘除 加减 order of operations PEMDAS BODMAS",
    ),
    MisconceptionEntry(
        "gen_fraction_add_denom",
        "分数相加减时未先通分，直接把分子与分子、分母与分母分别相加",
        "通用数学", "分数运算",
        "分数 通分 分子 分母 fraction numerator denominator",
    ),
    MisconceptionEntry(
        "gen_sign_distribution",
        "去括号或移项时漏改负号，或展开(a+b)^2时遗漏交叉项2ab",
        "通用数学", "代数展开与符号",
        "去括号 移项 负号 完全平方 分配律 distribute negative sign",
    ),
)

_DEFAULT_DIAGNOSER: Optional[MisconceptionDiagnoser] = None
_DEFAULT_EMBED_DIAGNOSER: Optional[MisconceptionDiagnoser] = None


def build_production_embed_fn(*, timeout: float = 15.0, batch_size: int = 16) -> Optional[Callable[[List[str]], List[List[float]]]]:
    """Return a batched embedding callable backed by the configured local/online Qwen3-Embedding service.

    Returns None when embeddings are not configured, and individual calls raise cleanly so
    MisconceptionDiagnoser gracefully degrades to Stem-BM25 without failing user requests.
    """
    from ai_engine import config as ai_config

    base_url = (getattr(ai_config, "EMBEDDING_BASE_URL", "") or "").strip()
    if not base_url:
        return None

    def _embed(texts: List[str]) -> List[List[float]]:
        if not texts:
            return []
        import httpx
        from knowledge_builder.embedding_client import _embeddings_endpoint, _should_send_dimensions, _validated_matrix

        endpoint = _embeddings_endpoint(ai_config.EMBEDDING_BASE_URL)
        expected_dim = int(getattr(ai_config, "EMBEDDING_DIMENSIONS", 0) or 0)
        headers = {"Content-Type": "application/json"}
        api_key = (getattr(ai_config, "EMBEDDING_API_KEY", "") or "").strip()
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        step = max(1, int(batch_size))
        rows: List[List[float]] = []
        for start in range(0, len(texts), step):
            chunk = texts[start : start + step]
            body: Dict[str, object] = {"model": ai_config.EMBEDDING_MODEL, "input": chunk}
            if _should_send_dimensions(ai_config.EMBEDDING_MODEL, expected_dim):
                body["dimensions"] = expected_dim
            resp = httpx.post(endpoint, json=body, headers=headers, timeout=timeout)
            resp.raise_for_status()
            matrix = _validated_matrix(resp.json(), len(chunk), expected_dim)
            rows.extend(matrix.tolist())
        return rows

    return _embed


def get_default_diagnoser(*, use_embeddings: Optional[bool] = None) -> MisconceptionDiagnoser:
    """Return cached bilingual Stem-BM25 (and optional Qwen3-Embedding) diagnoser over core catalog."""
    global _DEFAULT_DIAGNOSER, _DEFAULT_EMBED_DIAGNOSER
    if use_embeddings is None:
        use_embeddings = os.getenv("AI_MISCONCEPTION_EMBEDDINGS_ENABLED", "0").strip().lower() in {"1", "true", "yes", "on"}
    if use_embeddings:
        if _DEFAULT_EMBED_DIAGNOSER is None:
            embed_fn = build_production_embed_fn()
            if embed_fn is not None:
                try:
                    _DEFAULT_EMBED_DIAGNOSER = MisconceptionDiagnoser(CORE_SUBJECT_MISCONCEPTIONS, embed_fn=embed_fn)
                except Exception as exc:
                    logger.warning("Default misconception embedding init failed, using BM25: %s", exc)
        if _DEFAULT_EMBED_DIAGNOSER is not None:
            return _DEFAULT_EMBED_DIAGNOSER
    if _DEFAULT_DIAGNOSER is None:
        _DEFAULT_DIAGNOSER = MisconceptionDiagnoser(CORE_SUBJECT_MISCONCEPTIONS)
    return _DEFAULT_DIAGNOSER


DIAGNOSIS_SYSTEM_INSTRUCTION = """You diagnose one incorrect answer at a time.
1. Solve the question, then identify the first concrete error that explains the submitted answer. Describe the correct and incorrect steps in error_derivation and summarize the mistaken operation in one generalizable sentence in error_operation.
2. For worked answers, copy the first erroneous step verbatim from the student's submission as first_error_quote. Use an empty string when the submission contains no quotable error. For an incorrect choice without work, treat the error as a hypothesis. Give a plausible alternative_hypothesis and a one-sentence distinguishing_probe that would help tell the two paths apart.
3. Scan the entire numbered catalog. Return ranked_indices as unique integers drawn from 1 through the number of entries, most likely first. Set catalog_match to true only if the top entry describes the concrete error. When no entry fits, set catalog_match to false and preserve error_derivation and error_operation in your own words. Give confidence as high, medium, or low and explain the best match in reason_for_top1.
4. Return a JSON object with the fields named above. Use the question's language for explanations and probes. Use plain-text Unicode math and avoid LaTeX backslashes in JSON strings.
""".strip()

_STEM_CALCULATION_SUBJECTS = frozenset({'高中数学', '初中数学', '高中物理', '初中物理', '数学', '物理'})
_GENERAL_MATH_SUBJECT = '通用数学'
_DIAGNOSIS_OPERATION = 'quizzes.misconception_diagnosis'
_MAX_RANKED_INDICES = 25


def _scoped_subjects(subject: str) -> tuple[str, ...]:
    if subject in _STEM_CALCULATION_SUBJECTS:
        return subject, _GENERAL_MATH_SUBJECT
    return (subject,) if subject else ()


def _catalog_scope(subject: str | None, catalog: Sequence[MisconceptionEntry]) -> tuple[str, list[int]]:
    subject = (subject or '').strip()
    indices = [
        index
        for scoped in _scoped_subjects(subject)
        for index, entry in enumerate(catalog)
        if entry.subject == scoped
    ]
    return (subject, indices) if indices else ('all', list(range(len(catalog))))


@dataclass(frozen=True)
class StaticCatalogPrefix:
    scope_key: str
    entries: tuple[MisconceptionEntry, ...]
    catalog_text: str
    system_message: str
    catalog_sha256: str
    prefix_sha256: str

    @cached_property
    def entries_by_code(self) -> dict[str, MisconceptionEntry]:
        return {entry.misconception_id: entry for entry in self.entries}


def load_active_catalog(subject: str | None = None) -> tuple[MisconceptionEntry, ...]:
    from django.apps import apps

    if not apps.ready:
        return CORE_SUBJECT_MISCONCEPTIONS

    from quizzes.models import MisconceptionCatalog

    active_rows = MisconceptionCatalog.objects.filter(is_active=True).values_list(
        'code', 'name', 'subject', 'topic', 'description',
    )
    subjects = _scoped_subjects((subject or '').strip())
    try:
        rows = list(active_rows.filter(subject__in=subjects)) if subjects else []
        if not rows:
            rows = list(active_rows)
        if not rows and not MisconceptionCatalog.objects.exists():
            return CORE_SUBJECT_MISCONCEPTIONS
    except (RuntimeError, AssertionError) as exc:
        from django.test.testcases import DatabaseOperationForbidden

        # Django and pytest-django report database access from DB-free tests differently.
        if isinstance(exc, DatabaseOperationForbidden) or str(exc).startswith('Database access not allowed'):
            return CORE_SUBJECT_MISCONCEPTIONS
        raise
    return tuple(MisconceptionEntry(*row) for row in rows)


def build_static_catalog_prefix(
    subject: str | None = '', *, catalog: Sequence[MisconceptionEntry] | None = None,
) -> StaticCatalogPrefix:
    all_entries = sorted(
        load_active_catalog(subject) if catalog is None else catalog,
        key=lambda entry: (entry.subject, entry.misconception_id),
    )
    scope_key, indices = _catalog_scope(subject, all_entries)
    entries = tuple(all_entries[index] for index in indices)

    catalog_lines = [f'Misconception catalog (scope: {scope_key}, {len(entries)} entries):']
    for index, entry in enumerate(entries, 1):
        topic = f' ({entry.topic})' if entry.topic else ''
        catalog_lines.append(f'[{index}] {entry.name}{topic}')
    catalog_text = '\n'.join(catalog_lines)
    system_message = f'{catalog_text}\n\n{DIAGNOSIS_SYSTEM_INSTRUCTION}'
    return StaticCatalogPrefix(
        scope_key=scope_key,
        entries=entries,
        catalog_text=catalog_text,
        system_message=system_message,
        catalog_sha256=sha256(catalog_text.encode('utf-8')).hexdigest(),
        prefix_sha256=sha256(system_message.encode('utf-8')).hexdigest(),
    )


def normalize_diagnosis_options(options) -> dict[str, str]:
    if isinstance(options, list):
        choices = {}
        for key, raw in zip('ABCD', options):
            text = '' if raw is None else str(raw).strip()
            label = re.fullmatch(r'([A-Da-d])\s*[.)、:：-]\s*(.*)', text, flags=re.DOTALL)
            if label:
                key, text = label.group(1).upper(), label.group(2).strip()
            choices[key] = text
        options = choices
    elif isinstance(options, dict):
        options = {key: '' if raw is None else str(raw) for key, raw in options.items()}
    return normalize_options(options)


def normalize_diagnosis_answer(answer, options: dict[str, str]) -> str:
    text = '' if answer is None else str(answer).strip()
    if not text or text.upper() in {'A', 'B', 'C', 'D'}:
        return text.upper()
    for key, choice in options.items():
        if text == choice:
            return key
    return normalize_objective_answer(text, options)


class DirectPrefixMisconceptionDiagnoser:
    """Diagnose one error against the full catalog for its subject in a single call."""

    def __init__(self, *, llm_call: Callable[[list[dict[str, str]]], str] | None = None):
        self.llm_call = llm_call

    def diagnose_single_error(
        self, *, question: str, subject: str | None = '', topic: str = '', q_type: str = 'objective',
        options=None, correct_answer: str = '', student_answer: str = '', student_work: str = '',
        feedback: str = '', analysis: str = '', prefix: StaticCatalogPrefix | None = None,
    ) -> dict[str, object]:
        subject = (subject or '').strip()
        if prefix is None:
            prefix = build_static_catalog_prefix(subject)
        worked = q_type == 'subjective' or any(text.strip() for text in (student_work, feedback, analysis) if text)
        evidence_level = 'verified_work' if worked else 'suspected_choice'
        submitted_work = student_work or (student_answer if q_type == 'subjective' else '') or ''
        lines = [f'Subject: {subject}', f'Topic: {topic}', f'Question: {question}']
        if q_type == 'objective':
            choices = normalize_diagnosis_options(options)
            correct_key = normalize_diagnosis_answer(correct_answer, choices)
            wrong_key = normalize_diagnosis_answer(student_answer, choices)
            lines.extend(f'{key}: {value}' for key, value in choices.items())
            lines.extend([f'Correct option: {correct_key}', f"Student's selected wrong option: {wrong_key}"])
        else:
            lines.extend([f'Correct answer: {correct_answer}', f'Student answer: {student_answer}'])
        if worked:
            lines.extend([
                f'Student work: {submitted_work}',
                f'Grading feedback: {feedback}',
                f'Grading analysis: {analysis}',
                'Quote the first incorrect step as first_error_quote from the student submission.',
            ])
        else:
            lines.append('Give an alternative_hypothesis and ask one distinguishing_probe question.')
        lines.extend([
            f'Evidence level: {evidence_level}',
            f'Return ranked_indices with at most {min(_MAX_RANKED_INDICES, len(prefix.entries))} entries.',
        ])
        messages = [
            {'role': 'system', 'content': prefix.system_message},
            {'role': 'user', 'content': '\n'.join(lines)},
        ]
        if self.llm_call is None:
            raw, model_used = self._call_engine(messages)
        else:
            raw, model_used = self.llm_call(messages), ''
        diagnosis = self._parse_response(raw, prefix, subject, topic, submitted_work)
        if not diagnosis['error_operation']:
            raise ValueError('Misconception diagnosis requires error_operation')
        if evidence_level == 'suspected_choice' and not diagnosis['distinguishing_probe']:
            raise ValueError('Choice misconception diagnosis requires distinguishing_probe')
        return dict(diagnosis, evidence_level=evidence_level, model_used=model_used)

    @staticmethod
    def _call_engine(messages: list[dict[str, str]]) -> tuple[str, str]:
        from ai_engine.config import get_model_for_task
        from ai_engine.service import AIEngine

        response = AIEngine.call_ai(
            messages=messages,
            operation=_DIAGNOSIS_OPERATION,
            max_tokens=16384,
            raise_on_error=True,
            _response_format={'type': 'json_object'},
        )
        choices = (response or {}).get('choices') or []
        content = choices[0].get('message', {}).get('content') if choices else None
        if not isinstance(content, str) or not content.strip():
            raise ValueError('Misconception diagnosis returned no JSON content')
        model_used = response.get('model') or get_model_for_task(_DIAGNOSIS_OPERATION)['model']
        return content, model_used

    @staticmethod
    def _parse_response(
        raw: str, prefix: StaticCatalogPrefix, subject: str, topic: str, submitted_work: str,
    ) -> dict[str, object]:
        if not isinstance(raw, str):
            raise ValueError('Misconception diagnosis must be JSON text')
        cleaned = raw.strip()
        fence = re.fullmatch(r'```(?:json)?\s*(.*?)\s*```', cleaned, flags=re.IGNORECASE | re.DOTALL)
        parsed = json.loads(fence.group(1) if fence else cleaned)
        if not isinstance(parsed, dict):
            raise ValueError('Misconception diagnosis must be a JSON object')

        def text_field(key):
            value = parsed.get(key)
            return value.strip() if isinstance(value, str) else ''

        indices = parsed.get('ranked_indices')
        ranked_indices = []
        if isinstance(indices, list):
            valid = dict.fromkeys(
                index for index in indices if type(index) is int and 1 <= index <= len(prefix.entries)
            )
            ranked_indices = list(valid)[:_MAX_RANKED_INDICES]
        ranked = [prefix.entries[index - 1] for index in ranked_indices]
        catalog_match = parsed.get('catalog_match') is True and bool(ranked)
        top = ranked[0] if catalog_match else None
        confidence = text_field('confidence').lower()
        quote = text_field('first_error_quote')
        return {
            'misconception_code': top.misconception_id if top else '',
            'misconception_name': top.name if top else '',
            'subject': top.subject if top else subject,
            'topic': top.topic if top else topic,
            'ranked_indices': ranked_indices,
            'ranked_codes': [entry.misconception_id for entry in ranked],
            'error_derivation': text_field('error_derivation'),
            'error_operation': text_field('error_operation'),
            'alternative_hypothesis': text_field('alternative_hypothesis'),
            'distinguishing_probe': text_field('distinguishing_probe'),
            'first_error_quote': quote if quote in submitted_work else '',
            'reason_for_top1': text_field('reason_for_top1'),
            'catalog_match': catalog_match,
            'confidence': confidence if confidence in {'high', 'medium', 'low'} else 'low',
            'catalog_fingerprint': prefix.catalog_sha256,
        }


def diagnose_single_error(*, llm_call=None, **kwargs) -> dict[str, object]:
    return DirectPrefixMisconceptionDiagnoser(llm_call=llm_call).diagnose_single_error(**kwargs)


def get_or_compute_distractor_diagnosis(question, option_key, *, llm_call=None, force_refresh=False):
    from quizzes.services import misconception_persistence

    return misconception_persistence.get_or_compute_distractor_diagnosis(
        question, option_key, llm_call=llm_call, force_refresh=force_refresh,
    )


def diagnose_exam_result_and_persist(exam_result_id, *, llm_call=None):
    from quizzes.services import misconception_persistence

    return misconception_persistence.diagnose_exam_result_and_persist(exam_result_id, llm_call=llm_call)


def batch_precompute_distractor_diagnoses(queryset_or_ids, *, llm_call=None):
    from quizzes.services import misconception_persistence

    return misconception_persistence.batch_precompute_distractor_diagnoses(queryset_or_ids, llm_call=llm_call)
