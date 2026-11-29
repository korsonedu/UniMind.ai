from collections import defaultdict
import os
from typing import Dict, List

from quizzes.models import ExamQuestionResult, UserQuestionStatus


DEFAULT_CAUSE = "expression"
_MIN_BM25_SCORE = 8.0
_MIN_DENSE_COSINE = 0.72
_MIN_DENSE_MARGIN = 0.08
_HIGH_CONFIDENCE_COSINE = 0.88

# 内联自 quizzes.services.review_insights（该模块在 B2 删除）
CAUSE_RULES = [
    ("concept", ["概念", "定义", "术语", "本质", "含义", "定理", "性质", "原理", "misconception", "concept", "definition"]),
    ("calculation", ["计算", "公式", "运算", "推导", "数量", "符号", "正负", "小数", "分数", "arithmetic", "calculation", "sign"]),
    ("reasoning", ["逻辑", "因果", "审题", "链条", "论证", "条件", "步骤", "推理", "reasoning", "step", "order of operations"]),
    ("memory", ["记忆", "混淆", "遗忘", "漏写", "遗漏", "混用", "记错", "forgot", "confused"]),
]

CAUSE_LABELS = {
    "concept": "概念理解",
    "calculation": "计算推导",
    "reasoning": "审题与逻辑",
    "memory": "记忆稳定性",
    "expression": "表达完整性",
}


def infer_primary_cause(feedback: str, analysis: str) -> str:
    text = f"{feedback or ''} {analysis or ''}".strip().lower()
    if not text:
        return "expression"

    for key, keywords in CAUSE_RULES:
        if any(kw in text for kw in keywords):
            return key
    return "expression"


def _diagnosis_query(question, *, snapshot=None, student_answer="", feedback="", analysis="") -> str:
    snapshot = snapshot or {}
    topic = snapshot.get("kp_name") or (question.knowledge_point.name if question.knowledge_point_id else "")
    text = snapshot.get("text", question.text) or ""
    correct_answer = snapshot.get("correct_answer", question.correct_answer) or ""
    return (
        f"Topic: {topic}\nQuestion: {text[:240]}\nCorrect answer: {correct_answer}\n"
        f"Student answer: {student_answer}\nFeedback: {feedback}\nExplanation: {analysis}"
    )


def _has_misconception_evidence(hit) -> bool:
    if hit["bm25_score"] >= _MIN_BM25_SCORE:
        return True
    if hit["retrieval_mode"] != "hybrid":
        return False
    cosine = hit["dense_score"]
    margin = hit["dense_margin"]
    return cosine >= _MIN_DENSE_COSINE and (
        cosine >= _HIGH_CONFIDENCE_COSINE or (margin is not None and margin >= _MIN_DENSE_MARGIN)
    )


def _pick_latest_wrong_details_by_question(user, question_ids: List[int]) -> Dict[int, Dict[str, str]]:
    latest_results = (
        ExamQuestionResult.objects.filter(
            exam__user=user,
            is_correct=False,
            question_id__in=question_ids,
        )
        .select_related("exam", "question__knowledge_point")
        .order_by("question_id", "-exam__created_at", "-id")
    )

    details: Dict[int, Dict[str, str]] = {}
    for row in latest_results:
        if row.question_id in details:
            continue
        details[row.question_id] = {
            "cause": infer_primary_cause(row.feedback, row.analysis),
            "query": _diagnosis_query(
                row.question,
                snapshot=row.question_snapshot,
                student_answer=row.user_answer,
                feedback=row.feedback,
                analysis=row.analysis,
            ),
        }
    return details


def _pick_latest_wrong_cause_by_question(user, question_ids: List[int]) -> Dict[int, str]:
    return {qid: item["cause"] for qid, item in _pick_latest_wrong_details_by_question(user, question_ids).items()}


def build_wrong_question_insights(user, top_k: int = 3) -> Dict[str, object]:
    statuses = list(
        UserQuestionStatus.objects.filter(user=user, wrong_count__gt=0)
        .select_related("question__knowledge_point")
        .order_by("-wrong_count", "question_id")
    )
    if not statuses:
        return {
            "overview": {
                "wrong_questions": 0,
                "wrong_attempts": 0,
            },
            "cause_breakdown": [],
            "misconception_breakdown": [],
            "knowledge_point_breakdown": [],
            "recommended_drills": [],
        }

    question_ids = [status.question_id for status in statuses]
    wrong_details = _pick_latest_wrong_details_by_question(user=user, question_ids=question_ids)

    cause_bucket = defaultdict(lambda: {"question_ids": [], "wrong_attempts": 0, "question_count": 0})
    kp_bucket = defaultdict(
        lambda: {"knowledge_point_id": None, "knowledge_point_name": "未归类考点", "question_ids": [], "wrong_attempts": 0}
    )
    misc_bucket = {}

    from quizzes.services.misconception_diagnosis import get_default_diagnoser

    use_embeddings = os.getenv("AI_MISCONCEPTION_USE_EMBEDDINGS", "").strip().lower() in {"1", "true", "yes", "on"}
    diagnoser = get_default_diagnoser(use_embeddings=use_embeddings)

    total_wrong_attempts = 0
    for status in statuses:
        total_wrong_attempts += int(status.wrong_count or 0)
        qid = status.question_id
        detail = wrong_details.get(qid)
        cause_key = detail["cause"] if detail else DEFAULT_CAUSE
        cause_item = cause_bucket[cause_key]
        cause_item["question_ids"].append(qid)
        cause_item["wrong_attempts"] += int(status.wrong_count or 0)
        cause_item["question_count"] += 1

        kp = status.question.knowledge_point
        query = detail["query"] if detail else _diagnosis_query(status.question)
        hits = diagnoser.retrieve(query, top_k=1)
        if use_embeddings and hits and hits[0]["retrieval_mode"] == "bm25":
            # Use the same offline fallback for the rest of this report if the endpoint is down.
            diagnoser = get_default_diagnoser()
            use_embeddings = False
        if hits and _has_misconception_evidence(hits[0]):
            hit = hits[0]
            mid = hit["misconception_id"]
            if mid not in misc_bucket:
                misc_bucket[mid] = {
                    "misconception_id": mid,
                    "name": hit["name"],
                    "subject": hit["subject"],
                    "topic": hit["topic"],
                    "question_ids": [],
                    "wrong_attempts": 0,
                    "question_count": 0,
                }
            misc_bucket[mid]["question_ids"].append(qid)
            misc_bucket[mid]["wrong_attempts"] += int(status.wrong_count or 0)
            misc_bucket[mid]["question_count"] += 1

        kp_key = kp.id if kp else "unknown"
        kp_item = kp_bucket[kp_key]
        kp_item["knowledge_point_id"] = kp.id if kp else None
        kp_item["knowledge_point_name"] = kp.name if kp else "未归类考点"
        kp_item["question_ids"].append(qid)
        kp_item["wrong_attempts"] += int(status.wrong_count or 0)

    total_wrong_questions = len(statuses)
    cause_breakdown = []
    for cause_key, item in cause_bucket.items():
        cause_breakdown.append(
            {
                "cause_key": cause_key,
                "cause_label": CAUSE_LABELS.get(cause_key, cause_key),
                "question_count": item["question_count"],
                "wrong_attempts": item["wrong_attempts"],
                "ratio": round(item["question_count"] / total_wrong_questions, 4) if total_wrong_questions else 0,
                "question_ids": item["question_ids"],
            }
        )
    cause_breakdown.sort(key=lambda x: (-x["question_count"], -x["wrong_attempts"]))

    misconception_breakdown = sorted(
        misc_bucket.values(),
        key=lambda x: (-x["question_count"], -x["wrong_attempts"], x["misconception_id"]),
    )[:top_k]

    knowledge_point_breakdown = []
    for _, item in kp_bucket.items():
        question_count = len(item["question_ids"])
        knowledge_point_breakdown.append(
            {
                "knowledge_point_id": item["knowledge_point_id"],
                "knowledge_point_name": item["knowledge_point_name"],
                "question_count": question_count,
                "wrong_attempts": item["wrong_attempts"],
                "avg_wrong_count": round(item["wrong_attempts"] / question_count, 2) if question_count else 0,
                "question_ids": item["question_ids"],
            }
        )
    knowledge_point_breakdown.sort(key=lambda x: (-x["question_count"], -x["wrong_attempts"]))

    recommended_drills = []
    for cause_item in cause_breakdown[:top_k]:
        question_ids_for_drill = cause_item["question_ids"][:10]
        recommended_drills.append(
            {
                "drill_type": "cause",
                "drill_key": cause_item["cause_key"],
                "drill_label": f"{cause_item['cause_label']}专项",
                "question_count": len(question_ids_for_drill),
                "question_ids": question_ids_for_drill,
                "recommended_questions": min(10, max(3, len(question_ids_for_drill))),
            }
        )

    for kp_item in knowledge_point_breakdown[:top_k]:
        question_ids_for_drill = kp_item["question_ids"][:10]
        recommended_drills.append(
            {
                "drill_type": "knowledge_point",
                "drill_key": str(kp_item["knowledge_point_id"] or "unknown"),
                "drill_label": f"{kp_item['knowledge_point_name']}专项",
                "question_count": len(question_ids_for_drill),
                "question_ids": question_ids_for_drill,
                "recommended_questions": min(10, max(3, len(question_ids_for_drill))),
            }
        )

    return {
        "overview": {
            "wrong_questions": total_wrong_questions,
            "wrong_attempts": total_wrong_attempts,
        },
        "cause_breakdown": cause_breakdown,
        "misconception_breakdown": misconception_breakdown,
        "knowledge_point_breakdown": knowledge_point_breakdown,
        "recommended_drills": recommended_drills,
    }
