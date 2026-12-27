"""
MemorySystem - 统一记忆查询接口。

将 PlannerToolExecutor 中直接操作 model 的查询逻辑
抽取到此层，供 Agent 工具调用和 API 复用。
"""

import logging
from datetime import datetime, timedelta, timezone as utc_timezone
from typing import Dict, Optional

from django.db import models
from django.utils import timezone
from core.utils import get_content_institution_id
from users.feature_access import has_learning_feature

logger = logging.getLogger(__name__)


class MemorySystem:
    """记忆系统查询入口 — 所有方法都是静态方法，直接传 user。"""

    # 固定间隔：第 N 次复习的间隔天数
    FIXED_INTERVALS = [1, 3, 7, 14, 30]

    @staticmethod
    def _due_reviews_fixed(user, limit: int = 20, institution=None):
        """固定间隔调度：根据 last_review + 固定间隔 计算到期题目。"""
        from quizzes.models import UserQuestionStatus

        limit = min(int(limit), 50)
        now = timezone.now()

        # 收集所有有 review 记录的题目，在 Python 层计算固定间隔是否到期
        all_statuses = UserQuestionStatus.objects.filter(
            user=user, reps__gt=0, is_mastered=False, question__institution_id=get_content_institution_id(user)
        ).select_related('question__knowledge_point').order_by('last_review')

        due_list = []
        for d in all_statuses:
            if d.last_review is None:
                # 从未复习过 → 视为到期
                due_list.append(d)
                continue
            interval_idx = min(d.reps, len(MemorySystem.FIXED_INTERVALS) - 1)
            interval_days = MemorySystem.FIXED_INTERVALS[interval_idx]
            next_due = d.last_review + timedelta(days=interval_days)
            if next_due <= now:
                due_list.append(d)

        # 按最 overdue 排序
        due_list.sort(key=lambda d: d.last_review or now)
        due_count = len(due_list)
        due_list = due_list[:limit]

        def _priority(d):
            if d.lapses >= 3:
                return "critical"
            if d.difficulty >= 7:
                return "high"
            if d.reps == 0:
                return "high"
            return "medium" if d.wrong_count > 0 else "low"

        return {
            "due_count": due_count,
            "interval_policy": "fixed",
            "reviews": [
                {
                    "question_id": d.question_id,
                    "question_text": (d.question.text or '')[:200],
                    "kp_name": d.question.knowledge_point.name if d.question.knowledge_point else '',
                    "wrong_count": d.wrong_count,
                    "stability": round(d.stability, 2),
                    "difficulty": round(d.difficulty, 1),
                    "reps": d.reps,
                    "lapses": d.lapses,
                    "error_type": d.error_type or '',
                    "error_metadata": d.error_metadata or {},
                    "priority": _priority(d),
                    "next_review_at": d.next_review_at.isoformat() if d.next_review_at else None,
                }
                for d in due_list
            ],
        }

    @staticmethod
    def query_learning_stats(user, institution=None) -> Dict:
        """查询用户学习统计数据。"""
        from quizzes.services.learning_stats import build_learning_stats

        return build_learning_stats(user, institution=institution)

    @staticmethod
    def query_learning_sessions(user, days=14, kind='all', limit=20) -> Dict:
        from datetime import datetime, time
        from zoneinfo import ZoneInfo
        from django.db.models import Count, Min, Sum
        from django.db.models.functions import TruncDate
        from users.models import LearningSession

        zone = ZoneInfo('Asia/Shanghai')
        days, limit = max(1, min(int(days), 30)), max(1, min(int(limit), 50))
        today = timezone.localdate(timezone=zone)
        since = datetime.combine(today - timedelta(days=days - 1), time.min, tzinfo=zone)
        until = datetime.combine(today + timedelta(days=1), time.min, tzinfo=zone)
        sessions = LearningSession.objects.filter(user=user, started_at__gte=since, started_at__lt=until)
        if kind in ('video', 'practice'):
            sessions = sessions.filter(kind=kind)
        totals = list(sessions.values('kind').annotate(session_count=Count('id'),
            active_seconds=Sum('active_seconds'), focused_seconds=Sum('focused_seconds')).order_by('kind'))
        starts = sessions.annotate(date=TruncDate('started_at', tzinfo=zone)).values('date').annotate(first=Min('started_at')).order_by('date')
        records = sessions.order_by('-started_at', '-id').values(
            'kind', 'course_id', 'question_ids', 'started_at', 'ended_at', 'active_seconds', 'focused_seconds')[:limit]
        return {
            'timezone': 'Asia/Shanghai', 'date_from': since.date().isoformat(), 'date_to': today.isoformat(),
            'total_sessions': sum(item['session_count'] for item in totals), 'totals_by_kind': totals,
            'daily_first_start': [{'date': item['date'].isoformat(), 'started_at': item['first'].astimezone(zone).isoformat()} for item in starts],
            'sessions': [{**item, 'started_at': item['started_at'].astimezone(zone).isoformat(),
                          'ended_at': item['ended_at'].astimezone(zone).isoformat()} for item in records],
            'notes': '仅统计查询日期内开始的站内听课和做题会话，不含线下学习、自习室计时。听课按实际经过时间，做题按页面可见时间；专注仅为前台窗口参考。各会话可能重叠，分类累计不可直接相加为全天去重时长。无记录不代表没有学习；样本少时不要断言固定习惯。',
        }

    @staticmethod
    def query_mastery_map(user, subject: Optional[str] = None, institution=None) -> Dict:
        """查询用户知识掌握图谱。"""
        from quizzes.models import UserKnowledgeState

        qs = UserKnowledgeState.objects.filter(user=user).select_related('knowledge_point')
        qs = qs.filter(knowledge_point__institution_id=get_content_institution_id(user))
        subject_filter = (subject or '').strip()
        if subject_filter:
            qs = qs.filter(knowledge_point__subject=subject_filter)

        result = {}
        for uks in qs:
            kp = uks.knowledge_point
            subj = kp.subject or '未分类'
            if subj not in result:
                result[subj] = []
            result[subj].append({
                "kp_id": kp.id,
                "kp_code": kp.code or '',
                "kp_name": kp.name,
                "mastery_score": round(uks.mastery_score, 2),
            })

        for subj in result:
            result[subj].sort(key=lambda x: x['mastery_score'])

        from quizzes.services.learning_stats import build_mastery_summary

        return {
            "mastery_map": result,
            "mastery": build_mastery_summary(user, institution=institution),
        }

    @staticmethod
    def query_knowledge_mastery(user, *, subject='', topic='') -> Dict:
        """Project the latest scoped diagnostic or practice estimate for each knowledge point."""
        from quizzes.memorix.service import estimate_user_mastery
        from quizzes.models import KnowledgePoint, UserKnowledgeState

        points = KnowledgePoint.objects.filter(institution_id=get_content_institution_id(user))
        if subject:
            points = points.filter(subject=subject)
        if topic:
            points = points.filter(models.Q(name__icontains=topic) | models.Q(code__icontains=topic))

        diagnoses = UserKnowledgeState.objects.filter(user=user, knowledge_point__in=points).select_related('knowledge_point')
        mastery = {
            row.knowledge_point_id: (row.knowledge_point, row.mastery_score, row.updated_at, 'diagnostic')
            for row in diagnoses
        }
        practice = estimate_user_mastery(user)['knowledge_mastery']
        for point in points.filter(pk__in=practice):
            evidence = practice[point.pk]
            observed_at = datetime.fromtimestamp(evidence['observed_at'], tz=utc_timezone.utc)
            previous = mastery.get(point.pk)
            if previous is None or observed_at > previous[2]:
                mastery[point.pk] = (point, evidence['score'], observed_at, 'practice')

        result = {}
        for point, score, _, source in sorted(mastery.values(), key=lambda row: (row[1], row[0].pk)):
            result.setdefault(point.subject or '未分类', []).append({
                'kp_id': point.pk, 'kp_code': point.code or '', 'kp_name': point.name,
                'mastery_score': round(score, 2), 'mastery_source': source,
            })
        sources = {row[3] for row in mastery.values()}
        scores = [row[1] for row in mastery.values()]
        return {
            'mastery_map': result,
            'mastery': {
                'source': 'mixed' if len(sources) > 1 else next(iter(sources), 'diagnostic'),
                'kp_count': len(scores),
                'mastered_kp_count': sum(score >= 80 for score in scores),
                'avg_mastery': round(sum(scores) / len(scores), 1) if scores else None,
                'updated_at': max(row[2] for row in mastery.values()).isoformat() if scores else None,
            },
        }

    @staticmethod
    def query_weak_points(user, institution=None, *, subject='', topic='') -> Dict:
        """查询用户薄弱知识点。"""
        from django.db.models import Sum
        from quizzes.models import UserQuestionStatus

        qs = UserQuestionStatus.objects.filter(user=user, wrong_count__gt=0)
        qs = qs.filter(question__institution_id=get_content_institution_id(user))
        if subject:
            qs = qs.filter(question__knowledge_point__subject=subject)
        if topic:
            qs = qs.filter(models.Q(question__knowledge_point__name__icontains=topic)
                           | models.Q(question__knowledge_point__code__icontains=topic))

        aggregated = (
            qs.values('question__knowledge_point_id', 'question__knowledge_point__name', 'question__knowledge_point__code')
            .annotate(total_wrong=Sum('wrong_count'))
            .order_by('-total_wrong')[:5]
        )

        return {
            "weak_points": [
                {
                    "kp_id": item['question__knowledge_point_id'],
                    "kp_name": item['question__knowledge_point__name'] or '未知',
                    "kp_code": item['question__knowledge_point__code'] or '',
                    "total_wrong": item['total_wrong'],
                }
                for item in aggregated
            ],
        }

    @staticmethod
    def query_due_reviews(user, limit: int = 20, institution=None) -> Dict:
        """查询到期复习题目。开通 Memorix 复习的学员使用自适应调度。"""
        if not has_learning_feature(user, 'memorix.review'):
            return MemorySystem._due_reviews_fixed(user, limit, institution)

        from quizzes.models import UserQuestionStatus

        limit = min(int(limit), 50)
        now = timezone.now()
        due_qs = UserQuestionStatus.objects.filter(user=user, reps__gt=0, is_mastered=False, next_review_at__lte=now)
        due_qs = due_qs.filter(question__institution_id=get_content_institution_id(user))
        due_qs = due_qs.select_related('question__knowledge_point').order_by('next_review_at')
        due_count = due_qs.count()
        due_list = due_qs[:limit]

        def _calculate_memorix_priority(d):
            if d.lapses >= 3:
                return "critical"
            if d.difficulty >= 7:
                return "high"
            if d.stability < 2:
                return "high"
            if d.stability < 7:
                return "medium"
            return "low"

        return {
            "due_count": due_count,
            "interval_policy": "memorix",
            "reviews": [
                {
                    "question_id": d.question_id,
                    "question_text": (d.question.text or '')[:200],
                    "kp_name": d.question.knowledge_point.name if d.question.knowledge_point else '',
                    "wrong_count": d.wrong_count,
                    "stability": round(d.stability, 2),
                    "difficulty": round(d.difficulty, 1),
                    "reps": d.reps,
                    "lapses": d.lapses,
                    "error_type": d.error_type or '',
                    "error_metadata": d.error_metadata or {},
                    "memorix_priority": _calculate_memorix_priority(d),
                    "next_review_at": d.next_review_at.isoformat() if d.next_review_at else None,
                }
                for d in due_list
            ],
        }

    @staticmethod
    def query_user_profile(user, institution=None) -> Dict:
        """查询用户综合画像 — 聚合学习统计 + 掌握图谱 + 薄弱点。"""
        stats = MemorySystem.query_learning_stats(user, institution=institution)
        mastery = MemorySystem.query_mastery_map(user, institution=institution)
        weak = MemorySystem.query_weak_points(user, institution=institution)

        return {
            "stats": stats,
            "mastery_map": mastery.get("mastery_map", {}),
            "weak_points": weak.get("weak_points", []),
        }

    @staticmethod
    def query_difficulty_analysis(user, subject: Optional[str] = None, institution=None) -> Dict:
        """查询知识点的 Memorix 难度分析。"""
        from quizzes.models import UserQuestionStatus

        subject = (subject or '').strip()

        qs = UserQuestionStatus.objects.filter(
            user=user
        ).select_related('question__knowledge_point')

        qs = qs.filter(question__institution_id=get_content_institution_id(user))

        if subject:
            qs = qs.filter(question__knowledge_point__subject=subject)

        # 按知识点聚合
        kp_stats = {}
        for status in qs:
            kp = status.question.knowledge_point
            if not kp:
                continue
            kp_name = (kp.pk, kp.name)
            if kp_name not in kp_stats:
                kp_stats[kp_name] = {
                    "difficulties": [],
                    "stabilities": [],
                    "total_reviews": 0,
                    "lapse_counts": []
                }
            kp_stats[kp_name]["difficulties"].append(status.difficulty)
            kp_stats[kp_name]["stabilities"].append(status.stability)
            kp_stats[kp_name]["total_reviews"] += status.reps
            kp_stats[kp_name]["lapse_counts"].append(status.lapses)

        # 计算统计
        knowledge_points = []
        for (kp_id, kp_name), stats in kp_stats.items():
            avg_diff = sum(stats["difficulties"]) / len(stats["difficulties"])
            avg_stab = sum(stats["stabilities"]) / len(stats["stabilities"])
            total_lapses = sum(stats["lapse_counts"])

            if avg_diff >= 7 or avg_stab < 2:
                mastery = "weak"
            elif avg_diff >= 5 or avg_stab < 5:
                mastery = "developing"
            else:
                mastery = "strong"

            insight_parts = []
            if avg_diff >= 7:
                insight_parts.append(f"平均难度较高（{avg_diff:.1f}）")
            if avg_stab < 3:
                insight_parts.append(f"记忆稳定性低（{avg_stab:.1f}天）")
            if total_lapses >= 5:
                insight_parts.append(f"累计遗忘 {total_lapses} 次")

            if insight_parts:
                insight = f"该知识点{', '.join(insight_parts)}，建议增加复习频率并使用间隔重复策略"
            else:
                insight = "该知识点掌握情况良好"

            knowledge_points.append({
                "name": kp_name,
                "avg_difficulty": round(avg_diff, 1),
                "avg_stability": round(avg_stab, 1),
                "total_reviews": stats["total_reviews"],
                "mastery_level": mastery,
                "memorix_insight": insight
            })

        knowledge_points.sort(key=lambda x: x["avg_difficulty"], reverse=True)

        weak_count = sum(1 for kp in knowledge_points if kp["mastery_level"] == "weak")

        return {
            "knowledge_points": knowledge_points,
            "summary": f"共 {len(knowledge_points)} 个知识点，其中 {weak_count} 个需要重点关注"
        }

    @staticmethod
    def query_user_wrong_questions(user, limit=5, institution=None):
        """查询用户错题列表。"""
        from quizzes.models import UserQuestionStatus

        limit = min(int(limit), 10)
        qs = UserQuestionStatus.objects.filter(user=user, wrong_count__gt=0)
        qs = qs.filter(question__institution_id=get_content_institution_id(user))
        wrong_qs = qs.select_related('question__knowledge_point').order_by('-wrong_count')[:limit]

        return {
            "questions": [
                {
                    "id": wq.question_id,
                    "text": (wq.question.text or '')[:500],
                    "answer": (wq.question.correct_answer or '')[:300],
                    "q_type": wq.question.q_type,
                    "kp_name": wq.question.knowledge_point.name if wq.question.knowledge_point else '',
                    "wrong_count": wq.wrong_count,
                }
                for wq in wrong_qs
            ],
        }

    # ── Phase 4: 以下方法从 tool_executor handler 迁移 ────────

    @staticmethod
    def query_user_subjects(user, institution=None) -> Dict:
        """查询用户有做题记录的学科列表。"""
        from quizzes.models import UserQuestionStatus
        return {
            "subjects": list(
                UserQuestionStatus.objects.filter(user=user, question__institution_id=get_content_institution_id(user))
                .values_list('question__knowledge_point__subject', flat=True)
                .distinct()
            ),
        }

    @staticmethod
    def query_knowledge_tree(query: str, subject: str, user, institution=None, *, exact_name=False) -> Dict:
        """搜索知识点树。"""
        from django.db.models import Q, Count
        from quizzes.models import KnowledgePoint

        match = Q(name__iexact=query) if exact_name else Q(name__icontains=query) | Q(description__icontains=query)
        qs = KnowledgePoint.objects.filter(match)
        if subject:
            qs = qs.filter(subject=subject)
        else:
            user_subjects_data = MemorySystem.query_user_subjects(user, institution)
            user_subjects = user_subjects_data.get("subjects", [])
            if user_subjects:
                qs = qs.filter(Q(subject__in=user_subjects) | Q(subject__isnull=True))
        qs = qs.filter(institution_id=get_content_institution_id(user))

        nodes = list(qs.select_related('parent').values(
            'id', 'code', 'name', 'level', 'subject', 'parent__name',
        )[:15])

        node_ids = [n['id'] for n in nodes]
        child_counts = dict(
            KnowledgePoint.objects.filter(parent_id__in=node_ids)
            .values_list('parent_id')
            .annotate(cnt=Count('id'))
            .values_list('parent_id', 'cnt')
        )
        for node in nodes:
            node['child_count'] = child_counts.get(node['id'], 0)

        return {
            "found": len(nodes),
            "results": [
                {
                    "id": n['id'],
                    "code": n['code'] or '',
                    "name": n['name'],
                    "level": n['level'],
                    "subject": n['subject'] or '',
                    "parent": n['parent__name'] or '',
                    "child_count": n['child_count'],
                }
                for n in nodes
            ],
        }

    @staticmethod
    def query_question(question_id: int, institution=None) -> Dict:
        """根据 ID 查询题目详情。"""
        from django.db.models import Q
        from quizzes.models import Question

        qs = Question.objects.select_related('knowledge_point')
        qs = qs.filter(institution_id=getattr(institution, 'pk', None))
        try:
            q = qs.get(id=question_id)
        except Question.DoesNotExist:
            return {"error": f"题目 #{question_id} 不存在"}

        return {
            "id": q.id,
            "text": q.text or '',
            "q_type": q.q_type,
            "subjective_type": q.subjective_type or '',
            "options": q.options or [],
            "correct_answer": q.correct_answer or '',
            "grading_points": q.grading_points or '',
            "difficulty_level": q.difficulty_level,
            "knowledge_point_id": q.knowledge_point_id,
            "kp_name": q.knowledge_point.name if q.knowledge_point else '',
            "kp_code": q.knowledge_point.code if q.knowledge_point else '',
            "subject": q.knowledge_point.subject if q.knowledge_point else '',
        }

    @staticmethod
    def query_practice_questions(user, kp_name: str = '', subject: str = '',
                                 difficulty: str = '', limit: int = 5,
                                 exclude_mastered: bool = True,
                                 institution=None, q_type: str = '',
                                 subjective_type: str = '', knowledge_point_id: int | None = None,
                                 include_sources: bool = False, question_ids=None, include_versions=False) -> Dict:
        """从题库中抽取练习题。优先返回做错过的题目。"""
        from quizzes.models import Question, UserQuestionStatus

        limit = min(int(limit), 10)
        qs = Question.objects.select_related('knowledge_point')

        scope_id = get_content_institution_id(user)
        qs = qs.filter(institution_id=scope_id)
        if question_ids is not None:
            qs = qs.filter(pk__in=question_ids)
        if include_sources:
            qs = qs.filter(models.Q(knowledge_point__isnull=True) | models.Q(knowledge_point__institution_id=scope_id))

        if knowledge_point_id is not None:
            qs = qs.filter(knowledge_point_id=knowledge_point_id, knowledge_point__institution_id=scope_id)
        if kp_name:
            qs = qs.filter(knowledge_point__name__icontains=kp_name)
        if subject:
            qs = qs.filter(knowledge_point__subject=subject)
        if difficulty:
            qs = qs.filter(difficulty_level=difficulty)
        if q_type:
            qs = qs.filter(q_type=q_type)
        if subjective_type:
            qs = qs.filter(subjective_type=subjective_type)

        if exclude_mastered:
            mastered_ids = set(
                UserQuestionStatus.objects.filter(
                    user=user, is_mastered=True
                ).values_list('question_id', flat=True)
            )
            if mastered_ids:
                qs = qs.exclude(id__in=mastered_ids)

        wrong_qids = set(
            UserQuestionStatus.objects.filter(
                user=user, wrong_count__gt=0
            ).values_list('question_id', flat=True)
        )

        wrong_qs = qs.filter(id__in=wrong_qids).order_by('?')[:limit]
        wrong_list = list(wrong_qs)

        remaining = limit - len(wrong_list)
        new_list = []
        if remaining > 0:
            wrong_ids = {q.id for q in wrong_list}
            new_qs = qs.exclude(id__in=wrong_ids | wrong_qids).order_by('?')[:remaining]
            new_list = list(new_qs)

        all_questions = wrong_list + new_list
        from .practice import grading_version
        reviewed = set(UserQuestionStatus.objects.filter(user=user, reps__gt=0,
            question_id__in=[q.pk for q in all_questions]).values_list('question_id', flat=True))

        return {
            "total_found": qs.count(),
            **({'versions': {q.pk: grading_version(q) for q in all_questions}} if include_versions else {}),
            **({'_ulr_practice_points': [q.knowledge_point_id for q in all_questions]} if include_sources else {}),
            "questions": [
                {
                    "id": q.id,
                    "text": q.text or '',
                    "q_type": q.q_type,
                    "subjective_type": q.subjective_type or '',
                    "options": q.options or [],
                    "difficulty_level": q.difficulty_level,
                    "kp_name": q.knowledge_point.name if q.knowledge_point else '',
                    "kp_code": q.knowledge_point.code if q.knowledge_point else '',
                    "is_review": q.id in reviewed,
                }
                for q in all_questions
            ],
            "practice_url": "/quiz/practice",
            "message": f"已从题库抽取 {len(all_questions)} 道题目" + (
                f"（{len(reviewed)} 道复习题 + {len(all_questions) - len(reviewed)} 道新题）"
            ),
        }

    @staticmethod
    def query_exam_history(user, limit: int = 10, institution=None) -> Dict:
        """查询用户考试历史。"""
        from quizzes.models import QuizExam

        from quizzes.services.practice_results import exam_history_summary
        exams = QuizExam.objects.filter(user=user).order_by('-created_at')[:max(0, min(int(limit), 20))]
        return {'exams': [exam_history_summary(exam) for exam in exams]}

    @staticmethod
    def write_grading_record(user, question_id: int, score: float, max_score: float,
                             is_correct: bool, error_type: str, error_metadata: dict,
                             feedback: str, analysis: str) -> Dict:
        """写入判分记录。"""
        from quizzes.models import GradingRecord

        try:
            record = GradingRecord.objects.create(
                user=user,
                question_id=question_id,
                score=score,
                max_score=max_score,
                is_correct=is_correct,
                error_type=error_type,
                error_metadata=error_metadata,
                feedback=feedback,
                analysis=analysis,
            )
            return {"grading_record_id": record.id}
        except Exception:
            logger.exception("write_grading_record failed")
            return {"error": "判分记录保存失败"}

    @staticmethod
    def write_question_status_error(user, question_id: int, error_type: str,
                                    error_metadata: dict) -> bool:
        """更新 UserQuestionStatus 的错因字段。"""
        from quizzes.models import UserQuestionStatus

        try:
            uqs = UserQuestionStatus.objects.filter(
                user=user, question_id=question_id
            ).first()
            if uqs:
                uqs.error_type = error_type
                uqs.error_metadata = error_metadata
                uqs.save(update_fields=['error_type', 'error_metadata'])
                return True
        except Exception as e:
            logger.warning("write_question_status_error failed: %s", e)
        return False

    @staticmethod
    def query_similar_questions(kp_id: int, difficulty_level: str = 'normal',
                                exclude_id: int = 0, limit: int = 3,
                                institution=None) -> Dict:
        """查询同知识点、相近难度的题目（变式题匹配）。"""
        from quizzes.models import Question

        DIFFICULTY_ORDER = {'entry': 0, 'easy': 1, 'normal': 2, 'hard': 3, 'extreme': 4}
        target_rank = DIFFICULTY_ORDER.get(difficulty_level, 2)
        adjacent = [k for k, v in DIFFICULTY_ORDER.items() if abs(v - target_rank) <= 1]

        qs = Question.objects.filter(
            knowledge_point_id=kp_id,
            difficulty_level__in=adjacent,
        ).exclude(id=exclude_id)
        qs = qs.filter(institution_id=getattr(institution, 'pk', None))

        questions = list(qs.select_related('knowledge_point').order_by('?')[:limit])
        return {
            "questions": [
                {
                    "id": q.id,
                    "text": (q.text or '')[:300],
                    "difficulty_level": q.difficulty_level,
                    "kp_name": q.knowledge_point.name if q.knowledge_point else '',
                }
                for q in questions
            ],
        }

    @staticmethod
    def query_kp_breakdown(user, kp_ids: list) -> Dict:
        """查询指定知识点的掌握度和练习统计。"""
        from django.db.models import Sum
        from quizzes.models import UserKnowledgeState, UserQuestionStatus

        states = UserKnowledgeState.objects.filter(
            user=user, knowledge_point_id__in=kp_ids
        ).select_related('knowledge_point')

        breakdown = []
        for state in states:
            kp = state.knowledge_point
            uqs_agg = UserQuestionStatus.objects.filter(
                user=user, question__knowledge_point_id=kp.id
            ).aggregate(
                total_reps=Sum('reps'),
                total_wrong=Sum('wrong_count'),
            )
            total_attempts = uqs_agg['total_reps'] or 0
            total_wrong = uqs_agg['total_wrong'] or 0
            correct_count = max(0, total_attempts - total_wrong)

            breakdown.append({
                "kp_id": kp.id,
                "kp_name": kp.name,
                "mastery_score": round(state.mastery_score, 1),
                "total_attempts": total_attempts,
                "correct_count": correct_count,
            })

        return {"kp_breakdown": breakdown}
