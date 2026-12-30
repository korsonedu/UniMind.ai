from django.db import models
from django.conf import settings
from django.utils import timezone

class KnowledgePoint(models.Model):
    LEVEL_CHOICES = (
        ('sub', '模块(SUB)'),
        ('ch', '篇章(CH)'),
        ('sec', '小节(SEC)'),
        ('kp', '考点(KP)'),
    )
    code = models.CharField(max_length=50, blank=True, null=True, db_index=True, verbose_name="唯一编码(如MB-1001)")
    name = models.CharField(max_length=100, verbose_name="知识点名称")
    level = models.CharField(max_length=10, choices=LEVEL_CHOICES, default='kp', db_index=True, verbose_name="层级")
    prefix_category = models.CharField(max_length=20, blank=True, null=True, verbose_name="学科前缀", help_text="如 MB, IF, CF 等")
    description = models.TextField(blank=True, verbose_name="知识点描述")
    parent = models.ForeignKey('self', on_delete=models.CASCADE, null=True, blank=True, related_name='children', verbose_name="上级知识点")
    institution = models.ForeignKey('users.Institution', on_delete=models.SET_NULL, null=True, blank=True, related_name='knowledge_points', verbose_name="所属机构")
    subject = models.CharField(max_length=100, blank=True, null=True, db_index=True, verbose_name="学科名称", help_text="如 金融431、法学、CPA 等")
    order = models.PositiveIntegerField(default=0, verbose_name="排序", help_text="同级节点中的显示顺序，数字越小越靠前")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['order', 'id']

    def save(self, *args, **kwargs):
        # 自动提取前缀，例如从 "MB-1001" 提取 "MB"
        if self.level == 'kp' and self.code:
            parts = self.code.split('-')
            if len(parts) > 1:
                self.prefix_category = parts[0].strip().upper()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"[{self.code}] {self.name}" if self.code else self.name

class Question(models.Model):
    QUESTION_TYPES = (
        ('objective', '客观题'),
        ('subjective', '主观题'),
    )
    SUBJECTIVE_TYPES = (
        ('noun', '名词解释'),
        ('short', '简答题'),
        ('essay', '论述题'),
        ('calculate', '计算题'),
    )
    DIFFICULTY_LEVELS = (
        ('entry', '入门 (Entry)'),
        ('easy', '简单 (Easy)'),
        ('normal', '适当 (Normal)'),
        ('hard', '困难 (Hard)'),
        ('extreme', '极限 (Extreme)'),
    )
    DIFFICULTY_MAP = {
        'entry': 800,
        'easy': 1000,
        'normal': 1200,
        'hard': 1400,
        'extreme': 1600,
    }
    
    knowledge_point = models.ForeignKey(KnowledgePoint, on_delete=models.SET_NULL, null=True, blank=True, related_name='questions')
    additional_knowledge_points = models.ManyToManyField(
        KnowledgePoint, blank=True, related_name='additional_questions', verbose_name='附加考点',
    )
    text = models.TextField(verbose_name="题目内容")
    q_type = models.CharField(max_length=20, choices=QUESTION_TYPES, default='objective', db_index=True)
    subjective_type = models.CharField(max_length=20, choices=SUBJECTIVE_TYPES, blank=True, null=True, verbose_name="主观题类型")
    difficulty_level = models.CharField(max_length=20, choices=DIFFICULTY_LEVELS, default='normal', verbose_name="难度等级", db_index=True)
    grading_points = models.TextField(blank=True, null=True, help_text="得分点说明（主观题必填）")
    options = models.JSONField(blank=True, null=True, help_text="客观题选项")
    correct_answer = models.TextField(blank=True, null=True, help_text="客观题标准答案或主观题参考答案")
    ai_answer = models.TextField(blank=True, null=True, verbose_name="AI 生成的深度解析答案")
    rubric = models.JSONField(blank=True, null=True, help_text="主观题采分点 JSON 结构")
    difficulty = models.IntegerField(default=1200, help_text="基准 ELO 分值")
    institution = models.ForeignKey("users.Institution", on_delete=models.SET_NULL, null=True, blank=True, related_name="questions", verbose_name="所属机构")
    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        # 自动同步标签到分值 (如果难度分值为默认或未手动指定，则根据级别映射)
        if self.difficulty_level and (self._state.adding or self.difficulty == 1200):
            self.difficulty = self.DIFFICULTY_MAP.get(self.difficulty_level, 1200)
        # 标准化 options 为 list 格式（兼容 dict 格式的历史数据）
        if isinstance(self.options, dict):
            self.options = [self.options[k] for k in sorted(self.options.keys())]
        super().save(*args, **kwargs)

    def get_max_score(self):
        if self.q_type == 'objective': return 10
        if self.subjective_type == 'noun': return 5
        if self.subjective_type == 'short': return 10
        if self.subjective_type == 'essay': return 20
        return 10

    def set_additional_knowledge_tags(self, codes):
        """Persist the classifier's unambiguous, same-institution leaf codes."""
        if not isinstance(codes, list) or not codes:
            return
        matches = {}
        duplicates = set()
        for code, pk in KnowledgePoint.objects.filter(
            code__in=[code for code in codes if isinstance(code, str) and code],
            level='kp', institution_id=self.institution_id,
        ).values_list('code', 'pk'):
            if code in matches:
                duplicates.add(code)
            matches[code] = pk
        ids = [pk for code, pk in matches.items() if code not in duplicates and pk != self.knowledge_point_id]
        self.additional_knowledge_points.set(ids)

    def __str__(self):
        return f"[{self.get_q_type_display()}] {self.text[:30]}"


class MisconceptionCatalog(models.Model):
    code = models.CharField(max_length=80, unique=True, db_index=True)
    subject = models.CharField(max_length=100, db_index=True)
    topic = models.CharField(max_length=120, blank=True, default='')
    name = models.CharField(max_length=300)
    description = models.TextField(blank=True, default='')
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['subject', 'code']

    def __str__(self):
        return f'{self.code} - {self.name}'


class QuestionDistractorDiagnosis(models.Model):
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name='distractor_diagnoses')
    option_key = models.CharField(max_length=32)
    catalog_fingerprint = models.CharField(max_length=64, db_index=True)
    question_fingerprint = models.CharField(max_length=64, blank=True, default='')
    misconception_code = models.CharField(max_length=80, blank=True, default='', db_index=True)
    misconception_name = models.CharField(max_length=300, blank=True, default='')
    subject = models.CharField(max_length=100, blank=True, default='')
    topic = models.CharField(max_length=120, blank=True, default='')
    ranked_codes = models.JSONField(default=list, blank=True)
    error_derivation = models.TextField(blank=True, default='')
    error_operation = models.TextField(blank=True, default='')
    alternative_hypothesis = models.TextField(blank=True, default='')
    distinguishing_probe = models.TextField(blank=True, default='')
    catalog_match = models.BooleanField(default=False)
    confidence = models.CharField(max_length=16, blank=True, default='low')
    evidence_level = models.CharField(max_length=32, default='suspected_choice')
    model_used = models.CharField(max_length=80, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('question', 'option_key', 'catalog_fingerprint')
        indexes = [models.Index(fields=['question', 'option_key'])]

    def __str__(self):
        return f'{self.question_id} - {self.option_key}'


class QuizAttempt(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    score = models.FloatField()
    elo_change = models.IntegerField(default=0)
    is_initial_placement = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

class UserQuestionStatus(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    question = models.ForeignKey(Question, on_delete=models.CASCADE)
    is_favorite = models.BooleanField(default=False, verbose_name="是否收藏")
    is_mastered = models.BooleanField(default=False, verbose_name="是否已掌握(排除)")
    wrong_count = models.IntegerField(default=0, verbose_name="错误次数")
    
    # Memorix Fields
    stability = models.FloatField(default=0.0, help_text="记忆稳定性 (S)，单位：天")
    difficulty = models.FloatField(default=0.0, help_text="记忆难度 (D)，范围 1-10")
    reps = models.IntegerField(default=0, help_text="总复习次数")
    lapses = models.IntegerField(default=0, help_text="忘记次数")
    last_review = models.DateTimeField(null=True, blank=True, help_text="上次复习时间")
    
    next_review_at = models.DateTimeField(auto_now_add=True, db_index=True)
    last_correct = models.BooleanField(default=False)

    error_type = models.CharField(max_length=32, blank=True, default='')
    error_metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        unique_together = ('user', 'question')
        indexes = [
            models.Index(fields=['user', 'next_review_at']),
        ]

class QuizExam(models.Model):
    STATUS_CHOICES = [
        ('pending', '待批改'),
        ('grading', '批改中'),
        ('completed', '已完成'),
        ('partial', '部分完成'),
        ('failed', '批改失败'),
    ]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='exams')
    ui_language = models.CharField(max_length=5, default='zh-CN', choices=[('zh-CN', '简体中文'), ('en', 'English')])
    total_score = models.FloatField(default=0)
    max_score = models.FloatField(default=0)
    elo_change = models.IntegerField(default=0)
    summary = models.TextField(blank=True, help_text="AI 对整张试卷的综合点评")
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='pending', db_index=True)
    requires_ulr = models.BooleanField(default=False)
    mastery_assistance = models.CharField(max_length=16, null=True, editable=False)
    total_questions = models.PositiveIntegerField(default=0)
    graded_count = models.PositiveIntegerField(default=0)
    failed_count = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True)
    grading_queued_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    grading_completed_at = models.DateTimeField(null=True, blank=True)
    notified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def assistance_for_mastery(self, task):
        # Prior submissions only recorded the learner's report on the task.
        return self.mastery_assistance or (task.assistance if task else 'independent')

    class Meta:
        ordering = ['-created_at']

class PracticeSubmission(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='practice_submissions')
    session_id = models.UUIDField(unique=True)
    answers_hash = models.CharField(max_length=64)
    response = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)


class ExamQuestionResult(models.Model):
    STATUS_CHOICES = [
        ('pending', '待批改'),
        ('graded', '已批改'),
        ('failed', '批改失败'),
    ]
    exam = models.ForeignKey(QuizExam, on_delete=models.CASCADE, related_name='results')
    details = models.JSONField(blank=True, null=True, help_text="主观题采分明细")
    question = models.ForeignKey(Question, on_delete=models.SET_NULL, null=True)
    position = models.PositiveIntegerField(default=0)
    user_answer = models.TextField()
    score = models.FloatField()
    max_score = models.FloatField()
    feedback = models.TextField(blank=True)
    analysis = models.TextField(blank=True, help_text="思维链分析")
    is_correct = models.BooleanField(default=False)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='pending', db_index=True)
    error_type = models.CharField(max_length=32, blank=True, default='')
    error_metadata = models.JSONField(default=dict, blank=True)
    question_snapshot = models.JSONField(default=dict, blank=True)
    answer_manifest = models.JSONField(default=list, db_default=[], blank=True, editable=False)
    mastery_knowledge_point_ids = models.JSONField(null=True, blank=True, editable=False)
    attempts = models.PositiveIntegerField(default=0)
    graded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = ('exam', 'question')
        indexes = [
            models.Index(fields=['exam', 'position']),
        ]


class PracticeReview(models.Model):
    result = models.OneToOneField(ExamQuestionResult, on_delete=models.CASCADE, related_name='practice_review')
    reason = models.TextField('复核理由')
    original_score = models.FloatField('原分数')
    original_feedback = models.TextField('原评语', blank=True)
    requested_at = models.DateTimeField(auto_now_add=True)
    score = models.FloatField('复核分数', null=True)
    feedback = models.TextField('复核说明')
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    reviewed_at = models.DateTimeField(null=True)

    class Meta:
        verbose_name = verbose_name_plural = '随堂练习复核'


class ExamAnswerFiles(models.Model):
    # Keep private storage keys out of history, analytics and ordinary result queries.
    result = models.OneToOneField(ExamQuestionResult, primary_key=True, on_delete=models.CASCADE, related_name='file_submission')
    files = models.JSONField(editable=False)


def _delete_answer_files(sender, instance, using, **kwargs):
    from django.db import transaction
    from ai_assistant.services.facts.task_answers import delete_files
    transaction.on_commit(lambda: delete_files(instance.files), using=using, robust=True)


models.signals.post_delete.connect(_delete_answer_files, sender=ExamAnswerFiles)


class MisconceptionMirrorAttempt(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    exam_result = models.ForeignKey(ExamQuestionResult, on_delete=models.SET_NULL, null=True, blank=True)
    question_id = models.PositiveBigIntegerField(null=True, blank=True)
    scope_key = models.CharField(max_length=96)
    bug_id = models.CharField(max_length=128)
    bug_name = models.CharField(max_length=16)
    payload = models.JSONField()
    resolved_at = models.DateTimeField(null=True, blank=True)
    # Keep the receipt even after a learner deletes the note.
    saved_note_id = models.PositiveBigIntegerField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'scope_key'], name='quizzes_mirror_user_scope_uniq')]
        indexes = [models.Index(fields=['user', 'bug_id'], name='quizzes_mirror_user_bug_idx')]


# ── 0013 ContentPipelineTask ──
class ContentPipelineTask(models.Model):
    TASK_TYPES = [
        ("ai_parse", "AI 整理解析"), ("ai_generate", "AI 智能命题"),
        ("bulk_import", "批量题库导入"), ("course_publish", "课程发布流水线"),
        ("article_publish", "文章发布流水线"), ("other", "其他任务"),
    ]
    STATUS_CHOICES = [
        ("draft", "草稿"), ("pending", "待执行"), ("running", "执行中"),
        ("review", "待审核"), ("completed", "已完成"),
        ("failed", "失败"), ("cancelled", "已取消"),
    ]
    task_type = models.CharField(max_length=30, choices=TASK_TYPES, default="other", verbose_name="任务类型")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending", verbose_name="任务状态", db_index=True)
    title = models.CharField(max_length=200, verbose_name="任务标题")
    description = models.TextField(blank=True, verbose_name="任务说明")
    progress = models.PositiveSmallIntegerField(default=0, verbose_name="进度百分比")
    payload = models.JSONField(blank=True, default=dict, verbose_name="输入载荷")
    result = models.JSONField(blank=True, default=dict, verbose_name="输出结果")
    error_message = models.TextField(blank=True, verbose_name="错误信息")
    request_id = models.CharField(max_length=80, blank=True, verbose_name="请求链路 ID")
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="assigned_pipeline_tasks", verbose_name="处理人")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="pipeline_tasks", verbose_name="创建人", db_index=True)
    institution = models.ForeignKey('users.Institution', on_delete=models.SET_NULL, null=True, blank=True, related_name='pipeline_tasks', verbose_name="所属机构")
    started_at = models.DateTimeField(null=True, blank=True, verbose_name="开始时间")
    finished_at = models.DateTimeField(null=True, blank=True, verbose_name="完成时间")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        ordering = ["-created_at"]


# ── 0016 PromptTemplateVersion ──
class PromptTemplateVersion(models.Model):
    namespace = models.CharField(max_length=50, default="quizzes", verbose_name="模板命名空间")
    template_name = models.CharField(max_length=120, verbose_name="模板文件名")
    version = models.PositiveIntegerField(default=1, verbose_name="版本号")
    content = models.TextField(verbose_name="模板内容")
    change_note = models.CharField(max_length=200, blank=True, verbose_name="变更说明")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="prompt_template_versions", verbose_name="操作人")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")

    class Meta:
        ordering = ["-created_at", "-id"]
        unique_together = ("namespace", "template_name", "version")
        verbose_name = "历史提示词版本"
        verbose_name_plural = "历史提示词版本"


# ── 0017 KnowledgePointAnnotation ──
class KnowledgePointAnnotation(models.Model):
    MASTERY_CHOICES = [
        ("unknown", "未知"), ("weak", "薄弱"), ("learning", "学习中"),
        ("stable", "已稳定"), ("mastered", "已掌握"),
    ]
    PRIORITY_CHOICES = [("low", "低"), ("medium", "中"), ("high", "高")]
    SOURCE_CHOICES = [("auto", "系统计算"), ("manual", "用户标注")]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="knowledge_annotations")
    knowledge_point = models.ForeignKey(KnowledgePoint, on_delete=models.CASCADE, related_name="user_annotations")
    mastery_level = models.CharField(max_length=20, choices=MASTERY_CHOICES, default="unknown", verbose_name="掌握等级")
    priority = models.CharField(max_length=10, choices=PRIORITY_CHOICES, default="medium", verbose_name="复习优先级")
    confidence_score = models.PositiveSmallIntegerField(default=0, verbose_name="信心分(0-100)")
    tags = models.JSONField(blank=True, default=list, verbose_name="个性标签")
    note = models.TextField(blank=True, verbose_name="个性备注")
    source = models.CharField(max_length=10, choices=SOURCE_CHOICES, default="manual", verbose_name="数据来源")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("user", "knowledge_point")


# ── 0018 MemorixProfile / ReviewLog / UserKnowledgeState ──
class MemorixProfile(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memorix_profile")
    weights = models.JSONField(default=list)
    optimizer_state = models.JSONField(default=dict, blank=True)
    last_optimized_at = models.DateTimeField(null=True, blank=True)
    total_reviews_used = models.IntegerField(default=0)
    current_loss = models.FloatField(null=True, blank=True)


class ReviewLog(models.Model):
    GRADE_CHOICES = [(1, "Again"), (2, "Hard"), (3, "Good"), (4, "Easy")]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="review_logs")
    knowledge_point = models.ForeignKey(KnowledgePoint, on_delete=models.SET_NULL, null=True)
    question_ref = models.PositiveBigIntegerField(null=True)
    grade = models.IntegerField(choices=GRADE_CHOICES)
    review_time = models.DateTimeField(default=timezone.now, db_index=True)
    elapsed_days = models.FloatField(help_text="距离上次复习过去的天数")
    predicted_retrievability = models.FloatField(null=True)


class UserKnowledgeState(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="knowledge_states")
    knowledge_point = models.ForeignKey(KnowledgePoint, on_delete=models.CASCADE)
    mastery_score = models.FloatField(default=0.0, help_text="综合掌握度评分")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("user", "knowledge_point")


# ── 0020 MemorixOptimizationLog ──
class MemorixOptimizationLog(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memorix_optimization_logs")
    previous_loss = models.FloatField(null=True, blank=True)
    new_loss = models.FloatField(null=True, blank=True)
    improvement_ratio = models.FloatField(default=0.0, help_text="(old - new) / old")
    reviews_used = models.IntegerField(default=0)
    accepted = models.BooleanField(default=False)
    note = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


# ── Memorix-Field 机构级参数自进化 ──
class MemorixFieldConfig(models.Model):
    """
    Per-institution Field 参数覆盖 + 自进化状态。

    自进化循环（每周）：
      1. 每日计算机构 Brier score (7天窗口 ReviewLog)
      2. 每周日选取一个参数 ±10%，记录基线 Brier
      3. 下周对比 Brier → 改善则保留，劣化则回退
      4. 8 周完整周期（4 参数 × 2 方向）
    """
    institution = models.OneToOneField(
        "users.Institution", on_delete=models.CASCADE,
        null=True, blank=True, related_name="memorix_field_config",
        help_text="NULL=全局默认，不参与自进化"
    )
    # 参数值
    decay = models.FloatField(default=0.02, help_text="α: 自然衰减率/天")
    beta_e = models.FloatField(default=0.005, help_text="βe: 扩散强度")
    beta_a = models.FloatField(default=0.5, help_text="βa: 评分放大系数")
    eta = models.FloatField(default=0.02, help_text="η: 复习转移系数")

    # 自进化状态
    brier_score = models.FloatField(null=True, blank=True, help_text="最近 7 天 Brier score")
    reviews_evaluated = models.IntegerField(default=0, help_text="评估窗口内的复习次数")
    last_evaluated_at = models.DateTimeField(null=True, blank=True)

    # 扰动状态（当前正在进行的参数实验）
    perturbation_param = models.CharField(max_length=16, null=True, blank=True,
                                          help_text="正在测试的参数名: decay/beta_e/beta_a/eta")
    perturbation_multiplier = models.FloatField(null=True, blank=True,
                                                help_text="扰动倍率: 1.1 或 0.9")
    perturbation_brier_before = models.FloatField(null=True, blank=True,
                                                  help_text="扰动前的 Brier score")
    perturbation_original_value = models.FloatField(null=True, blank=True,
                                                    help_text="扰动前的参数值")
    last_perturbed_at = models.DateTimeField(null=True, blank=True)

    # 扰动历史
    perturbation_history = models.JSONField(default=list, blank=True,
                                            help_text="[{param, old, new, brier_before, brier_after, accepted, at}]")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Memorix Field 机构配置"
        verbose_name_plural = "Memorix Field 机构配置"


class GradingRecord(models.Model):
    """记录每次评分的完整历史，用于追溯和分析。"""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    question = models.ForeignKey(Question, on_delete=models.SET_NULL, null=True)
    score = models.FloatField()
    max_score = models.FloatField()
    is_correct = models.BooleanField()
    error_type = models.CharField(max_length=32, blank=True, default='')
    error_metadata = models.JSONField(default=dict, blank=True)
    feedback = models.TextField(blank=True)
    analysis = models.TextField(blank=True)
    graded_at = models.DateTimeField(auto_now_add=True, db_index=True)

class ItemParameter(models.Model):
    """IRT 项目参数模型 - 存储每道题的三参数 Logistic 模型参数。机构隔离：同一道题在不同机构有不同参数。"""
    question = models.ForeignKey(
        Question,
        on_delete=models.CASCADE,
        help_text="关联的题目"
    )
    institution = models.ForeignKey(
        'users.Institution',
        on_delete=models.CASCADE,
        help_text="所属机构（机构级隔离）"
    )
    discrimination = models.FloatField(
        default=1.0,
        help_text="IRT a参数，区分度"
    )
    difficulty = models.FloatField(
        default=0.0,
        help_text="IRT b参数，难度"
    )
    guessing = models.FloatField(
        default=0.25,
        help_text="IRT c参数，猜测概率"
    )
    responses_count = models.IntegerField(
        default=0,
        help_text="用于估计的答题次数"
    )
    last_estimated_at = models.DateTimeField(null=True)

    class Meta:
        unique_together = [('question', 'institution')]

    def __str__(self):
        return f"ItemParam(q={self.question_id}, inst={self.institution_id}, a={self.discrimination:.2f}, b={self.difficulty:.2f})"


# ── Phase 6: UserAbility ──
class UserAbility(models.Model):
    """IRT 学生能力模型 - 学生对每个知识点的能力 θ 估计。机构隔离。"""
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE
    )
    institution = models.ForeignKey(
        'users.Institution',
        on_delete=models.CASCADE,
        help_text="所属机构（机构级隔离）"
    )
    knowledge_point = models.ForeignKey(
        KnowledgePoint,
        on_delete=models.CASCADE
    )
    theta = models.FloatField(
        default=0.0,
        help_text="IRT θ参数，学生能力"
    )
    responses_count = models.IntegerField(
        default=0
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [('user', 'knowledge_point', 'institution')]

    def __str__(self):
        return f"Ability(u={self.user_id}, kp={self.knowledge_point_id}, θ={self.theta:.3f})"


class StudentHealthSnapshot(models.Model):
    """旧学情预警的历史快照，随账户注销一同清理。"""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='health_snapshots')
    institution = models.ForeignKey('users.Institution', on_delete=models.CASCADE, related_name='student_health_snapshots')
    score = models.IntegerField(verbose_name='健康分 (0-100)')
    level = models.CharField(max_length=20, choices=[
        ('healthy', '健康'), ('at_risk', '注意'), ('critical', '危险'),
    ], verbose_name='健康等级')
    components = models.JSONField(default=dict, verbose_name='分维度得分')
    details = models.JSONField(default=dict, verbose_name='诊断详情')
    snapshot_date = models.DateField(db_index=True, verbose_name='快照日期')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-snapshot_date']
        constraints = [
            models.UniqueConstraint(fields=['user', 'snapshot_date'], name='unique_health_snapshot_per_day'),
        ]
        verbose_name = '历史学情健康快照'
        verbose_name_plural = '历史学情健康快照'

    def __str__(self):
        return f'{self.user.username} {self.snapshot_date} score={self.score}'


# ── Phase 6: QMatrixEntry ──
class QMatrixEntry(models.Model):
    """Q-matrix 条目 - 题目与知识点的关联矩阵，标记该题是否需要掌握此知识点才能答对。"""
    question = models.ForeignKey(
        Question,
        on_delete=models.CASCADE
    )
    knowledge_point = models.ForeignKey(
        KnowledgePoint,
        on_delete=models.CASCADE
    )
    required = models.BooleanField(
        default=True,
        help_text="该题是否需要掌握此知识点才能答对"
    )

    class Meta:
        unique_together = ('question', 'knowledge_point')


# ── Memorix Phase 1: KnowledgeEdge ──
class KnowledgeEdge(models.Model):
    """
    知识图的有向边。source → target 表示"复习 source 会通过扩散
    影响 target 的记忆状态"。边是有向的——扩散方向不一定可逆。
    """
    EDGE_TYPES = [
        ('contains',     '包含'),
        ('prerequisite', '前驱'),
        ('similar',      '相似'),
        ('contrast',     '对立'),
        ('confusion',    '混淆'),
        ('co_occur',     '共现'),
        ('derivation',   '推导'),
    ]
    SOURCE_TYPES = [
        ('tree',   '从 KnowledgePoint 树派生'),
        ('llm',    'LLM 批量生成'),
        ('manual', '手工标注'),
        ('data',   'ReviewLog 数据驱动'),
    ]

    source = models.ForeignKey(
        KnowledgePoint, on_delete=models.CASCADE,
        related_name='out_edges',
    )
    target = models.ForeignKey(
        KnowledgePoint, on_delete=models.CASCADE,
        related_name='in_edges',
    )
    edge_type = models.CharField(max_length=16, choices=EDGE_TYPES)
    weight = models.FloatField(default=1.0, help_text='扩散权重 [0, 1]')
    source_type = models.CharField(max_length=16, choices=SOURCE_TYPES, default='tree')
    is_active = models.BooleanField(default=True, help_text='权重<0.05自动标记为False')
    institution = models.ForeignKey(
        'users.Institution', on_delete=models.CASCADE,
        null=True, blank=True,
        help_text='机构专属边（NULL=全局）',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('source', 'target', 'edge_type', 'institution')
        indexes = [
            models.Index(fields=['source', 'is_active']),
            models.Index(fields=['target', 'is_active']),
            models.Index(fields=['institution', 'is_active']),
            models.Index(fields=['source_type']),
            models.Index(fields=['edge_type', 'is_active']),
        ]
        verbose_name = '知识图边'
        verbose_name_plural = '知识图边'

    def __str__(self):
        return f"{self.source} → {self.target} ({self.edge_type}, w={self.weight})"


class MarketplaceListing(models.Model):
    LICENSE_CHOICES = [
        ('free', '免费'), ('one_time', '买断'), ('subscription', '订阅'),
    ]
    CONTENT_CHOICES = [
        ('question_set', '题库'), ('course', '课程'), ('exam_template', '出题模板'),
    ]
    STATUS_CHOICES = [
        ('draft', '草稿'), ('published', '已上架'), ('unpublished', '已下架'),
    ]
    publisher = models.ForeignKey('users.Institution', null=True, blank=True, on_delete=models.SET_NULL, related_name='published_listings')
    title = models.CharField(max_length=300, verbose_name='商品标题')
    description = models.TextField(blank=True, verbose_name='商品描述')
    content_type = models.CharField(max_length=20, choices=CONTENT_CHOICES, verbose_name='内容类型')
    content_ids = models.JSONField(default=list, verbose_name='内容 ID 列表', help_text='{question_ids: [], course_ids: []}')
    subject = models.CharField(max_length=100, verbose_name='学科')
    grade = models.CharField(max_length=50, blank=True, verbose_name='适用年级')
    price_cents = models.IntegerField(default=0, verbose_name='价格(分)')
    license_type = models.CharField(max_length=20, choices=LICENSE_CHOICES, default='free')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft', db_index=True)
    downloads = models.IntegerField(default=0, verbose_name='下载/购买次数')
    rating = models.FloatField(default=0, verbose_name='平均评分')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = '市场列表'
        verbose_name_plural = '市场列表'

    def __str__(self):
        return f'{self.title} ({self.get_content_type_display()})'
