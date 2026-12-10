from collections import defaultdict
from typing import Dict, List

from django.db.models import F, Window
from django.db.models.functions import RowNumber

from quizzes.models import ExamQuestionResult, QuestionDistractorDiagnosis, UserQuestionStatus
from quizzes.services.misconception_diagnosis import (
    build_static_catalog_prefix,
    load_active_catalog,
)
from quizzes.services.misconception_persistence import (
    get_result_distractor_option,
    question_subject,
    read_current_distractor_diagnosis,
)


DEFAULT_CAUSE = "expression"
DIAGNOSIS_KEY = "misconception_diagnosis"
DIAGNOSIS_DETAILS = ("evidence_level", "error_operation", "distinguishing_probe", "confidence")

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


def _pick_latest_wrong_results_by_question(user, question_ids: List[int]) -> Dict[int, ExamQuestionResult]:
    latest_results = (
        ExamQuestionResult.objects.filter(
            exam__user=user,
            status="graded",
            is_correct=False,
            question_id__in=question_ids,
        )
        .annotate(
            exam_created_at=F("exam__created_at"),
            attempt_order=Window(
                expression=RowNumber(),
                partition_by=F("question_id"),
                order_by=[F("exam__created_at").desc(), F("pk").desc()],
            ),
        )
        .filter(attempt_order=1)
    )

    return {row.question_id: row for row in latest_results.iterator()}


def _read_persisted_diagnoses(statuses, wrong_results):
    diagnoses = {}
    missing_distractors = []
    for status in statuses:
        result = wrong_results.get(status.question_id)
        result_metadata = result.error_metadata if result and isinstance(result.error_metadata, dict) else {}
        metadata = result_metadata if DIAGNOSIS_KEY in result_metadata else status.error_metadata
        if isinstance(metadata, dict) and DIAGNOSIS_KEY in metadata:
            diagnosis = metadata[DIAGNOSIS_KEY]
            if isinstance(diagnosis, dict):
                diagnoses[status.question_id] = diagnosis
                continue
            # A graded attempt awaiting direct diagnosis reserves this key with null.
            diagnoses[status.question_id] = None
        if result:
            option_key = get_result_distractor_option(result, status.question)
            if option_key:
                missing_distractors.append((status.question, option_key))

    if not missing_distractors:
        return diagnoses

    catalog = load_active_catalog()
    prefixes_by_subject = {}
    keys = {}
    for question, option_key in missing_distractors:
        subject = question_subject(question)
        if subject not in prefixes_by_subject:
            prefixes_by_subject[subject] = build_static_catalog_prefix(subject, catalog=catalog)
        prefix = prefixes_by_subject[subject]
        keys[(question.pk, option_key, prefix.catalog_sha256)] = (question, prefix)

    cached_rows = QuestionDistractorDiagnosis.objects.filter(
        question_id__in={key[0] for key in keys},
        option_key__in={key[1] for key in keys},
        catalog_fingerprint__in={key[2] for key in keys},
    )
    for row in cached_rows:
        lookup = keys.get((row.question_id, row.option_key, row.catalog_fingerprint))
        if lookup is not None:
            question, prefix = lookup
            diagnosis = read_current_distractor_diagnosis(row, question, prefix)
            if diagnosis is not None:
                diagnoses[row.question_id] = diagnosis
    return diagnoses


def _retrieve_legacy_misconception(question, result):
    from quizzes.services.misconception_diagnosis import get_default_diagnoser

    kp = question.knowledge_point
    queries = [part for part in (kp.name if kp else "", question.text[:240]) if part and part.strip()]
    hypotheses = []
    if result:
        hypotheses = [part.strip() for part in (result.feedback, result.analysis) if part and part.strip()]
    if not queries and not hypotheses:
        return None
    hits = get_default_diagnoser().retrieve_multiview(
        queries,
        hypotheses=hypotheses,
        subject=question_subject(question),
        top_k=1,
    )
    return hits[0] if hits and hits[0]["score"] > 0.0 else None


def _catalog_hit(diagnosis):
    if diagnosis.get("catalog_match") is not True or not diagnosis.get("misconception_code"):
        return None
    return {
        "misconception_id": diagnosis["misconception_code"],
        "name": diagnosis.get("misconception_name", ""),
        "subject": diagnosis.get("subject", ""),
        "topic": diagnosis.get("topic", ""),
        **{key: diagnosis[key] for key in DIAGNOSIS_DETAILS if key in diagnosis},
    }


def _record_catalog_hit(bucket, hit, question_id, wrong_count):
    key = hit["misconception_id"]
    item = bucket.setdefault(key, {
        "misconception_id": key,
        "name": hit["name"],
        "subject": hit["subject"],
        "topic": hit["topic"],
        "question_ids": [],
        "wrong_attempts": 0,
        "question_count": 0,
        **{field: hit[field] for field in DIAGNOSIS_DETAILS if field in hit},
    })
    for field in DIAGNOSIS_DETAILS:
        if field in item and (field not in hit or item[field] != hit[field]):
            del item[field]
    item["question_ids"].append(question_id)
    item["wrong_attempts"] += wrong_count
    item["question_count"] += 1


def build_wrong_question_insights(user, top_k: int = 3, *, mirror_attempts=()) -> Dict[str, object]:
    verified_misconceptions = []
    suspected_misconceptions = []
    open_misconceptions = []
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
            "verified_misconceptions": verified_misconceptions,
            "suspected_misconceptions": suspected_misconceptions,
            "open_misconceptions": open_misconceptions,
            "knowledge_point_breakdown": [],
            "recommended_drills": [],
        }

    question_ids = [status.question_id for status in statuses]
    wrong_results = _pick_latest_wrong_results_by_question(user=user, question_ids=question_ids)
    diagnoses = _read_persisted_diagnoses(statuses, wrong_results)
    cleared_result_ids = set()
    catalog_clearances = {}
    for attempt in mirror_attempts:
        if not attempt["resolved_at"]:
            continue
        cleared_result_ids.add(attempt["exam_result_id"])
        bug_id = attempt["bug_id"]
        if bug_id.startswith("catalog:"):
            cleared_at = attempt["resolved_at"]
            catalog_clearances[bug_id] = max(cleared_at, catalog_clearances.get(bug_id, cleared_at))

    cause_bucket = defaultdict(lambda: {"question_ids": [], "wrong_attempts": 0, "question_count": 0})
    kp_bucket = defaultdict(
        lambda: {"knowledge_point_id": None, "knowledge_point_name": "未归类考点", "question_ids": [], "wrong_attempts": 0}
    )
    misc_bucket = {}

    total_wrong_attempts = 0
    for status in statuses:
        wrong_count = status.wrong_count
        total_wrong_attempts += wrong_count
        qid = status.question_id
        result = wrong_results.get(qid)
        cause_key = infer_primary_cause(result.feedback, result.analysis) if result else DEFAULT_CAUSE
        cause_item = cause_bucket[cause_key]
        cause_item["question_ids"].append(qid)
        cause_item["wrong_attempts"] += wrong_count
        cause_item["question_count"] += 1

        if result is None or result.pk not in cleared_result_ids:
            diagnosis = diagnoses.get(qid)
            hit = _catalog_hit(diagnosis) if diagnosis is not None else None
            if qid not in diagnoses:
                hit = _retrieve_legacy_misconception(status.question, result)
            cleared_at = catalog_clearances.get(f'catalog:{hit["misconception_id"]}') if hit else None
            wrong_at = (result.graded_at or result.exam_created_at) if result else status.last_review
            if cleared_at is None or (wrong_at is not None and wrong_at > cleared_at):
                if diagnosis is not None:
                    item = {**diagnosis, "question_id": qid, "wrong_attempts": wrong_count}
                    evidence = diagnosis.get("evidence_level")
                    if diagnosis.get("catalog_match") is False and diagnosis.get("error_operation"):
                        open_misconceptions.append(item)
                    elif evidence in ("verified_work", "verified_tutoring"):
                        verified_misconceptions.append(item)
                    elif evidence == "suspected_choice":
                        suspected_misconceptions.append(item)
                if hit:
                    _record_catalog_hit(misc_bucket, hit, qid, wrong_count)

        kp = status.question.knowledge_point
        kp_key = kp.id if kp else "unknown"
        kp_item = kp_bucket[kp_key]
        kp_item["knowledge_point_id"] = kp.id if kp else None
        kp_item["knowledge_point_name"] = kp.name if kp else "未归类考点"
        kp_item["question_ids"].append(qid)
        kp_item["wrong_attempts"] += wrong_count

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
        "verified_misconceptions": verified_misconceptions,
        "suspected_misconceptions": suspected_misconceptions,
        "open_misconceptions": open_misconceptions,
        "knowledge_point_breakdown": knowledge_point_breakdown,
        "recommended_drills": recommended_drills,
    }
