"""快速与批量出题共用的候选生成和批量审计。"""
import logging
from typing import Dict, List, Optional

from ai_assistant.services.ulr_structured import teaching_enabled
from ai_service import AIService
from ai_engine.tools import AUTHOR_OUTPUT_SCHEMA, CLASSIFIER_OUTPUT_SCHEMA
from core.prompt_manager import PromptManager
from quizzes.models import KnowledgePoint

logger = logging.getLogger(__name__)


def _update_task(task, progress, status_text, stage_log, stage_name):
    from ai_assistant.services.dsh_scope import check_teaching_task
    check_teaching_task()
    task.progress = progress
    # 创建新 dict 确保 Django JSONField 变更检测生效
    task.payload = {
        **(task.payload or {}),
        "stages": stage_log,
        "current_stage": stage_name,
        "status_text": status_text,
    }
    task.save(update_fields=["progress", "payload", "updated_at"])


AUTHOR_SYSTEM_PROMPT = """\
你是学科命题专家。根据知识点核心概念和学科标准命题。

【命题准则】
1. 知识点精准：每道题必须紧扣目标知识点的核心概念，不得偏题或泛化到无关领域。
2. 难度定义（所有题目必须严格遵守目标难度）：
   - entry：概念识记，纯记忆型，单步结论
   - easy：基础理解 + 1-2 步直接推理，干扰项较弱
   - normal：概念+情境结合，2-3 步推理，干扰项有迷惑性
   - hard：跨章节或多模型联动，至少 3 步严谨推理，干扰项高相似
   - extreme：高压综合题，模型选择/条件变化/现实约束，需严密论证与批判性分析
3. 题型规范：
   - objective（客观选择）：4 个选项（A/B/C/D），只有一个正确答案，干扰项要有迷惑性但非明显错误。
   - subjective:noun（名词解释）：要求解释核心概念，答案需包含定义+特征+学科意义。
   - subjective:short（简答）：要求分点作答，答案需包含关键论点+简要论证。
   - subjective:essay（论述）：要求综合分析，答案需包含背景+分析框架+核心论点+结论。
   - subjective:calculate（计算）：给出实际数据，要求计算并解释结果含义。
4. LaTeX 规范：所有数学公式使用 $...$ 包裹，如 $E(R_i) = R_f + \\beta_i[E(R_m) - R_f]$。
5. 答案完整：客观题给出正确答案字母并附简要解析，主观题给出完整参考答案和判分要点。
6. 难度锁定：所有题目的 difficulty_level 必须严格等于目标难度，不得自行偏离。同一知识点可从不同角度考察，但难度一致。

调用 submit_questions 提交题目列表，每道题为一个 JSON 对象包含 question/q_type/subjective_type/options/answer/grading_points/difficulty_level 字段。"""


def _get_subject_knowledge_points(kps: List[KnowledgePoint], institution=None, strict_scope=False) -> List[KnowledgePoint]:
    """获取与已选 KP 同科目的所有知识点，作为 Classifier 知识标签候选。"""
    subjects = set(k.subject for k in kps if k.subject)
    if not subjects:
        return kps
    qs = KnowledgePoint.objects.filter(subject__in=subjects)
    if strict_scope:
        qs = qs.filter(institution=institution)
    elif institution:
        from django.db.models import Q
        qs = qs.filter(Q(institution=institution) | Q(institution__isnull=True))
    return list(qs.order_by('subject', 'code'))


def _difficulty_label(d: str) -> str:
    return {"entry": "入门", "easy": "简单", "normal": "适中", "hard": "困难", "extreme": "极限"}.get(d, d)


def quick_questions(kps, count, difficulty, types):
    base, extra = divmod(count, len(kps))
    questions = []
    for index, kp in enumerate(kps):
        size = base + int(index < extra)
        if size:
            questions.extend(_author_generate([kp], q_per_kp=size, difficulty=difficulty, types=types)[:size])
    return questions


def _author_generate(kps: List[KnowledgePoint], q_per_kp: int, difficulty: str = "normal", types: Optional[List[str]] = None) -> List[Dict]:
    """按人工指定的难度和题型从知识点资料生成候选题目。"""
    system_prompt = PromptManager.get_prompt("AI_QUESTION_AUTHOR", AUTHOR_SYSTEM_PROMPT)

    types_list = types or []
    type_hint = ""
    if types_list:
        type_labels = []
        for t in types_list:
            if t == 'objective':
                type_labels.append('客观选择题')
            elif t == 'subjective:noun':
                type_labels.append('名词解释')
            elif t == 'subjective:short':
                type_labels.append('简答题')
            elif t == 'subjective:essay':
                type_labels.append('论述题')
            elif t == 'subjective:calculate':
                type_labels.append('计算题')
        if type_labels:
            type_hint = f"\n题型限制：只生成以下题型：{'、'.join(type_labels)}。\n"

    difficulty_label = _difficulty_label(difficulty)

    questions = []
    for kp in kps:
        prompt = (
            f"【目标知识点】\n"
            f"名称：{kp.name}\n"
            f"描述：{kp.description or '（请根据学科大纲理解该知识点的标准内容）'}\n"
            f"编码：{kp.code}\n\n"
            f"【出题要求】\n"
            f"目标难度：{difficulty_label}（{difficulty}）\n"
            f"所有 {q_per_kp} 道题目的 difficulty_level 必须严格为 {difficulty}，不得自行偏离。{type_hint}\n"
            f"调用 submit_questions 提交题目。"
        )
        try:
            result = AIService.structured_output(
                system_prompt=system_prompt,
                user_prompt=prompt,
                schema=AUTHOR_OUTPUT_SCHEMA,
                tool_name="submit_questions",
                tool_description="提交生成的题目列表",
                temperature=0.7,
                max_tokens=8192,
                operation="pipeline.author",
            )
            if result is None:
                logger.warning("Author structured_output returned None for kp=%s", kp.code)
            q_list = (result or {}).get("questions", [])
            if isinstance(q_list, list):
                for q in q_list:
                    q["kp_code"] = kp.code
                    q["kp_name"] = kp.name
                    q["kp_id"] = kp.id
                questions.extend(q_list)
        except Exception as exc:
            if teaching_enabled('pipeline.author'):
                raise
            logger.warning("Author generation failed for kp=%s: %s", kp.code, exc)

    return questions


CLASSIFIER_SYSTEM_PROMPT = """\
你是学科题目审计专家。对每道候选题目，完成三层审计：

【第一层：答案正确性审计】
- 客观题：检查正确答案字母对应的选项是否确实是该题的唯一正确答案。干扰项是否确实错误（而非模棱两可）。
- 主观题：检查参考答案是否覆盖了核心要点、是否存在事实性错误或遗漏关键论据。
- answer_correct=true 表示答案无事实错误；false 表示存在事实错误或严重遗漏。
- answer_accuracy_note 仅在 answer_correct=false 时填写，说明具体问题。

【第二层：认知层级与难度审计】
- 难度定义：
  - entry：概念识记，纯记忆型，单步结论
  - easy：基础理解 + 1-2 步直接推理，干扰项较弱
  - normal：概念+情境结合，2-3 步推理，干扰项有迷惑性
  - hard：跨章节或多模型联动，至少 3 步严谨推理，干扰项高相似
  - extreme：高压综合题，模型选择/条件变化/现实约束，需严密论证与批判性分析
- 你会被告知目标难度。根据题目内容判断实际难度 → detected_difficulty。
- 实际难度与目标一致 → difficulty_match=true；偏离 → difficulty_match=false 并在 difficulty_mismatch_reason 中说明。
- 不得修改题目的 difficulty_level，只记录检测结果。
- Bloom 认知层级（独立于难度）：
  - remember：识记——回忆事实、术语、基本概念
  - understand：理解——解释、归纳、比较、推断
  - apply：应用——用已知方法/公式解决新问题
  - analyze：分析——拆解结构、识别关系、区分因果
  - evaluate：评价——基于标准做出判断、论证观点
  - create：创造——综合信息产生新方案、设计新模型
- 标注题目实际要求的最高认知层级 → bloom_level。

【第三层：知识标签与题型分类】
- knowledge_tags：从全学科知识点列表中选出题目实际涉及的知识点（1-5 个编码），按相关度排序。
  题目可能跨知识点——这是你存在的核心价值，不限于题目归属的单个 KP。
- question_type：objective（客观选择）或 subjective（主观题）。
- subjective_type：noun/short/essay/calculate，仅主观题填写（客观题为 null）。

调用 submit_classification 提交审计结果。"""

def _classifier_tag(question: Dict, kps: List[KnowledgePoint], target_difficulty: str = "normal") -> Dict:
    """三层审计——答案正确性 + 认知层级/难度合规 + 知识标签/题型分类。"""
    system_prompt = PromptManager.get_prompt("AI_QUESTION_CLASSIFIER", CLASSIFIER_SYSTEM_PROMPT)
    kp_list = ", ".join(f"{k.code or '?'}:{k.name}" for k in kps)
    prompt = (
        f"【全学科知识点标签候选】\n{kp_list}\n\n"
        f"【目标难度】{target_difficulty}（{_difficulty_label(target_difficulty)}）\n\n"
        f"【待审计题目】\n"
        f"题干：{question.get('question')}\n"
        f"题型：{question.get('q_type')}\n"
        f"答案：{question.get('answer')}\n"
        f"判分点：{question.get('grading_points', '无')}\n"
        f"声明难度：{question.get('difficulty_level', target_difficulty)}\n\n"
        f"请完成三层审计：\n"
        f"1. 答案是否事实正确？\n"
        f"2. 实际难度是否匹配目标难度 {target_difficulty}？Bloom 认知层级是？\n"
        f"3. 从全学科标签候选集中找出题目实际涉及的知识点，确认题型分类。\n"
        f"调用 submit_classification 提交审计结果。"
    )
    try:
        result = AIService.structured_output(
            system_prompt=system_prompt,
            user_prompt=prompt,
            schema=CLASSIFIER_OUTPUT_SCHEMA,
            tool_name="submit_classification",
            tool_description="提交题目审计结果（答案正确性+难度审计+Bloom层级+知识标签+题型分类）",
            temperature=0.1,
            max_tokens=2048,
            operation="pipeline.classifier",
        )
        if result is None:
            logger.warning("Classifier structured_output returned None")
        return result or {}
    except Exception as exc:
        if teaching_enabled('pipeline.classifier'):
            raise
        logger.warning("Classifier failed: %s", exc)
        return {
            "detected_difficulty": target_difficulty, "difficulty_match": False,
            "difficulty_mismatch_reason": f"[系统错误] Classifier 审计失败: {exc}",
            "knowledge_tags": [],
            "question_type": "objective", "subjective_type": None,
            "answer_correct": False, "answer_accuracy_note": f"[系统错误] Classifier 审计失败，无法验证答案正确性",
            "bloom_level": "understand",
        }
