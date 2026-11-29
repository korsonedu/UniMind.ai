"""Bilingual misconception retrieval and optional cognitive error-diff diagnosis."""

from collections import Counter, defaultdict
from dataclasses import dataclass
import json
import math
import re
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple
from unicodedata import normalize


_EN_STOPWORDS = frozenset(
    "a an and are as at be by for from has have how in is it of on or that the this to was were "
    "what when where which who with".split()
)
_EN_ROOTS = {
    "addition": "add",
    "confuse": "confus",
    "confusion": "confus",
    "conversion": "convert",
    "division": "divid",
    "divide": "divid",
    "forgot": "forget",
    "forgotten": "forget",
    "fraction": "fraction",
    "multiplication": "multipli",
    "multiply": "multipli",
    "percentage": "percent",
}
_MATH_TRANSLATION = str.maketrans({"×": "*", "÷": "/", "⁄": "/", "−": "-"})
_OPERATOR_TERMS = {
    "+": "add", "-": "subtract", "*": "multipli", "/": "divid",
    "%": "percent", "=": "equal", "!=": "unequal", "≠": "unequal",
    "<": "inequality", ">": "inequality", "<=": "inequality", ">=": "inequality",
    "≤": "inequality", "≥": "inequality",
}
_TOKEN_PATTERN = re.compile(r"[a-z][a-z0-9]*|\d+(?:\.\d+)?|[\u4e00-\u9fff]+|[!<>]=|[+*/%=<>≤≥≠-]")
_FRACTION_PATTERN = re.compile(
    r"(?<![a-z0-9])(?:\d+(?:\.\d+)?|[a-z])\s*/\s*(?:\d+(?:\.\d+)?|[a-z])(?![a-z0-9]|\.\d)"
)
_WORD_HYPHEN = re.compile(r"(?<=[a-z]{2})-(?=[a-z]{2})")
_LEFT_OPERAND = re.compile(r"(?:[\d)\]]|\b[a-z])\s*\Z")
_MATH_HINT_WEIGHT = 0.25
_CONTRAST_WEIGHT = 0.01
_HYPOTHESIS_WEIGHT = 3.0
_PROMPT_CANDIDATES = 40
_PROMPT_RANKED_IDS = 25


def _stem_english(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        word = word[:-3] + "y"
    elif len(word) > 4 and word.endswith(("ches", "shes", "sses", "xes", "zzes")):
        word = word[:-2]
    elif len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        word = word[:-1]

    root = _EN_ROOTS.get(word)
    if root is not None:
        return root
    if len(word) > 5 and word.endswith("ly"):
        word = word[:-2]
    for suffix in ("ing", "ed", "est", "er"):
        if len(word) < len(suffix) + 3 or not word.endswith(suffix):
            continue
        root = word[:-len(suffix)]
        if suffix == "er" and not (root.endswith("i") or root[-1] == root[-2]):
            continue
        if len(root) >= 4 and root[-1] == root[-2] and root[-1] in "bdgmnprt":
            root = root[:-1]
        if root.endswith("i"):
            root = root[:-1] + "y"
        return _EN_ROOTS.get(root, root)
    for suffix, replacement in (("ation", ""), ("tion", "t"), ("ment", "")):
        if len(word) >= len(suffix) + 4 and word.endswith(suffix):
            return word[:-len(suffix)] + replacement
    return word


def _token_features(text: str) -> Iterable[Tuple[str, bool]]:
    """Yield tokens with a flag for indirect or weak mathematical cues."""
    normalized = normalize("NFKC", text or "").lower().translate(_MATH_TRANSLATION)
    normalized = _WORD_HYPHEN.sub(" ", normalized)
    for match in _TOKEN_PATTERN.finditer(normalized):
        token = match[0]
        if token in _OPERATOR_TERMS:
            term = _OPERATOR_TERMS[token]
            if token == "-" and not _LEFT_OPERAND.search(normalized, 0, match.start()):
                term = "negative"
            yield token, True
            yield term, True
        elif token[0].isdigit():
            yield token, len(token) == 1
        elif "a" <= token[0] <= "z":
            if len(token) > 1 and token not in _EN_STOPWORDS:
                yield token, False
                root = _stem_english(token)
                if root != token:
                    yield root, False
        else:
            for index, char in enumerate(token):
                yield char, False
                if index + 1 < len(token):
                    yield token[index:index + 2], False
    if "/" in normalized:
        for _ in _FRACTION_PATTERN.finditer(normalized):
            yield "fraction", True


def tokenize_bilingual(text: str) -> List[str]:
    """Tokenize exact words and roots, Chinese character n-grams, and mathematical notation."""
    return [token for token, _ in _token_features(text)]


def _build_retrieval_queries(
    question: str, correct_answer: str, student_answer: str,
) -> List[Tuple[str, float]]:
    """Use answer differences as a secondary signal alongside the complete work."""
    queries = [("\n".join((question, correct_answer, student_answer)), 1.0)]
    question_words = {
        token for token, is_math_hint in _token_features(question)
        if not is_math_hint and not token[0].isdigit()
    }
    student_tokens = dict.fromkeys(tokenize_bilingual(student_answer))
    correct_tokens = dict.fromkeys(tokenize_bilingual(correct_answer))
    contrast = [token for token in student_tokens if token not in correct_tokens]
    contrast.extend(token for token in correct_tokens if token not in student_tokens)
    contrast_text = " ".join(token for token in contrast if token != "-" and token not in question_words)
    if contrast_text:
        queries.append((contrast_text, _CONTRAST_WEIGHT))
    return queries


def _read_ranking(raw: str, valid_ids: set[str], limit: int) -> Tuple[List[str], Dict[str, object]]:
    if not isinstance(raw, str):
        return [], {}
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("```")[1].removeprefix("json").strip()
    try:
        parsed = json.loads(cleaned)
    except (ValueError, RecursionError):
        return [], {}
    if not isinstance(parsed, dict) or not isinstance(parsed.get("ranked_ids"), list):
        return [], {}
    ids = list(dict.fromkeys(str(mid) for mid in parsed["ranked_ids"] if str(mid) in valid_ids))[:limit]
    return (ids, parsed) if ids else ([], {})


def _analysis_text(value: object) -> str:
    return " ".join(value.split())[:400] if isinstance(value, str) else ""


def _search_terms(value: object) -> str:
    if isinstance(value, list):
        value = " ".join(term for term in value if isinstance(term, str))
    return _analysis_text(value)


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


class MisconceptionDiagnoser:
    """Hybrid BM25 + optional dense embedding + optional LLM error-diff misconception diagnoser."""

    def __init__(
        self,
        catalog: Sequence[MisconceptionEntry],
        *,
        k1: float = 1.5,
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
        weights: Dict[str, float] = {}
        for tok, is_math_hint in _token_features(query):
            if not is_math_hint:
                weights[tok] = 1.0
            elif tok not in weights:
                weights[tok] = _MATH_HINT_WEIGHT
        for tok, weight in weights.items():
            idf = self._idf.get(tok)
            if not idf:
                continue
            for idx, tf in self._postings[tok]:
                denom = tf + self.k1 * (1.0 - self.b + self.b * self._doc_lens[idx] / self._avgdl)
                scores[idx] += weight * idf * (tf * (self.k1 + 1.0) / denom)
        return scores

    def _dense_scores(self, query: str) -> Optional[List[float]]:
        if self._embed_fn is None or not self._doc_vecs:
            return None
        q_vec = self._normalize_vecs(self._embed_fn([query]))[0]
        return [sum(a * b for a, b in zip(q_vec, d_vec)) for d_vec in self._doc_vecs]

    @staticmethod
    def _add_rrf_scores(
        fused: Dict[int, float], scores: Sequence[float], weight: float, pool: int, rrf_k: int,
        *, positive_only: bool = False,
    ) -> None:
        order = sorted(range(len(scores)), key=lambda idx: -scores[idx])
        for rank, idx in enumerate(order[:pool], 1):
            if positive_only and scores[idx] <= 0:
                break
            fused[idx] += weight / (rrf_k + rank)

    def _candidate_rows(self, ranked: Iterable[Tuple[int, float]]) -> List[Dict[str, object]]:
        return [
            {
                "misconception_id": self.catalog[idx].misconception_id,
                "name": self.catalog[idx].name,
                "subject": self.catalog[idx].subject,
                "topic": self.catalog[idx].topic,
                "score": round(score, 6),
            }
            for idx, score in ranked
        ]

    def retrieve(
        self,
        query: str,
        *,
        top_k: int = 10,
        rrf_k: int = 60,
        bm25_weight: float = 1.0,
        dense_weight: float = 1.0,
    ) -> List[Dict[str, object]]:
        """Retrieve ranked misconception candidates using BM25 or Hybrid BM25+Dense RRF."""
        if not self.catalog:
            return []
        bm25 = self._bm25_scores(query)
        dense = self._dense_scores(query)
        if dense is None:
            order = sorted(range(self._n), key=lambda idx: -bm25[idx])
            return self._candidate_rows((idx, bm25[idx]) for idx in order[:top_k])

        fused: Dict[int, float] = defaultdict(float)
        pool = min(self._n, max(50, top_k * 3))
        self._add_rrf_scores(fused, bm25, bm25_weight, pool, rrf_k, positive_only=True)
        self._add_rrf_scores(fused, dense, dense_weight, pool, rrf_k)
        return self._candidate_rows(sorted(fused.items(), key=lambda item: -item[1])[:top_k])

    def retrieve_multi(
        self,
        queries: Sequence[Tuple[str, float]],
        *,
        top_k: int = 10,
        rrf_k: int = 60,
        dense_weight: float = 1.0,
    ) -> List[Dict[str, object]]:
        """Fuse weighted lexical and optional dense rankings across query views."""
        if not self.catalog or not queries:
            return []
        fused: Dict[int, float] = defaultdict(float)
        pool = min(self._n, max(50, top_k * 3))
        for query, weight in queries:
            if weight <= 0:
                continue
            self._add_rrf_scores(fused, self._bm25_scores(query), weight, pool, rrf_k, positive_only=True)
            if dense_weight > 0:
                dense = self._dense_scores(query)
                if dense is not None:
                    self._add_rrf_scores(fused, dense, weight * dense_weight, pool, rrf_k)
        order = sorted(range(self._n), key=lambda idx: -fused.get(idx, 0.0))
        return self._candidate_rows((idx, fused.get(idx, 0.0)) for idx in order[:top_k])

    def diagnose_with_llm(
        self,
        *,
        question: str,
        student_answer: str,
        correct_answer: str = "",
        llm_call: Callable[[str], str],
        top_k: int = 5,
        candidate_pool: int = 20,
        two_stage: bool = True,
    ) -> Dict[str, object]:
        """Diagnose the student's error, then refine the ranking when new evidence adds candidates."""
        effective_pool = min(self._n, max(candidate_pool, top_k * 2, 40))
        if not effective_pool:
            return {"candidates": [], "ranked_ids": [], "reasoning": ""}

        queries = _build_retrieval_queries(question, correct_answer, student_answer)
        initial = self.retrieve_multi(queries, top_k=effective_pool)
        initial_by_id = {candidate["misconception_id"]: candidate for candidate in initial}
        entries = {entry.misconception_id: entry for entry in self.catalog}
        context = f"Question: {question}\nCorrect answer: {correct_answer}\nStudent answer: {student_answer}\n"

        def rerank(candidate_ids: Sequence[str], error_analysis: str = "") -> Tuple[List[str], Dict[str, object]]:
            shown_ids = candidate_ids[:_PROMPT_CANDIDATES]
            limit = max(1, min(top_k, _PROMPT_RANKED_IDS, len(shown_ids)))
            lines = []
            for mid in shown_ids:
                entry = entries[mid]
                text = _analysis_text(entry.name)[:160]
                if entry.description and entry.description != entry.name:
                    text += " — " + _analysis_text(entry.description)[:100]
                lines.append(f"- [{mid}] {text}")
            prompt = (
                "You diagnose misconceptions across subjects in Chinese and English. "
                "Compare the student's steps with the correct solution step by step. "
                "Identify the first supported divergence and distinguish a misused or omitted rule "
                "from an arithmetic slip. If steps are missing, do not invent them. "
                "Rank by evidence in the student's work, not by overlap with the problem's story.\n"
                f"{context}{error_analysis}\nCandidate misconceptions:\n" + "\n".join(lines) + "\n\n"
                'Return only valid JSON with "reasoning" (one short sentence in the problem\'s language) and "ranked_ids" '
                f'(a non-empty list of 1 to {limit} IDs copied only from the supplied candidates). '
            )
            if not error_analysis:
                prompt += (
                    'Also include "error_hypothesis" (one short, generalizable pedagogical sentence '
                    'about the operation or concept misused or omitted, independent of the candidate names) '
                    'and "search_terms" (up to five short conceptual keywords or synonyms in the problem\'s language). '
                )
            try:
                raw = llm_call(prompt + "Do not include a full derivation or any text outside the JSON.")
            except Exception:
                if not error_analysis:
                    raise
                return [], {}
            return _read_ranking(raw, set(shown_ids), limit)

        ranked_ids, diagnosis = rerank(list(initial_by_id))
        evidence = " ".join(filter(None, (
            _analysis_text(diagnosis.get("error_hypothesis")),
            _search_terms(diagnosis.get("search_terms")) or _search_terms(diagnosis.get("search_keywords")),
        )))
        expanded_by_id = {}
        if evidence and self._n > effective_pool:
            expanded = self.retrieve_multi([*queries, (evidence, _HYPOTHESIS_WEIGHT)], top_k=effective_pool)
            expanded_by_id = {candidate["misconception_id"]: candidate for candidate in expanded}
            new_ids = [mid for mid in expanded_by_id if mid not in initial_by_id]
            if new_ids and two_stage:
                merged_ids = [*ranked_ids, *new_ids][:effective_pool]
                previous_reasoning = _analysis_text(diagnosis.get("reasoning"))
                analysis = f"Review this provisional error analysis against the work:\n{previous_reasoning}\n{evidence}\n"
                refined_ids, refinement = rerank(merged_ids, error_analysis=analysis)
                if refined_ids:
                    ranked_ids, diagnosis = refined_ids, refinement

        by_id = {**initial_by_id, **expanded_by_id}
        ranked_ids = list(dict.fromkeys([*ranked_ids, *expanded_by_id, *initial_by_id]))
        return {
            "reasoning": str(diagnosis.get("reasoning", "")).strip(),
            "ranked_ids": ranked_ids,
            "candidates": [by_id[mid] for mid in ranked_ids[:top_k]],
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


def get_default_diagnoser() -> MisconceptionDiagnoser:
    """Return cached bilingual BM25 diagnoser over UniMind's core subject misconception catalog."""
    global _DEFAULT_DIAGNOSER
    if _DEFAULT_DIAGNOSER is None:
        _DEFAULT_DIAGNOSER = MisconceptionDiagnoser(CORE_SUBJECT_MISCONCEPTIONS)
    return _DEFAULT_DIAGNOSER
