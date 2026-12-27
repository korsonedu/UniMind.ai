import { submitPractice } from '@/lib/learningReceipts';
import { t, useLocale } from '@/i18n';
import { SelectField, SelectOption } from '@/components/ui/select';
import { useSystemStore } from '@/store/useSystemStore';
import type { QuizQuestion, KnowledgePoint } from '@/types/api';
import '@/styles/practice.css';
import React, { useState, useEffect } from 'react';
import { ArrowRight, CaretDown, Info } from '@phosphor-icons/react';
import { normalizeOptions } from '@/lib/utils';
import { Input } from '@/components/ui/input';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogTitle, DialogTrigger } from '@/components/ui/dialog';

import { Label } from '@/components/ui/label';
import { Checkbox } from '@/components/ui/checkbox';
import { PageWrapper } from '@/components/PageWrapper';
import { OdometerNumber } from '@/components/ui/odometer-number';
import { SegmentedControl } from '@/components/ui/segmented-control';
import { MOTION_SPRING, prefersReducedMotion } from '@/lib/motion';
import { toast } from "sonner";
import api from '@/lib/api';

import { useNavigate } from 'react-router-dom';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { formatApiErrorToast } from '@/lib/apiError';
import { useIsMobile } from '@/lib/useIsMobile';
import { useQuery } from '@tanstack/react-query';
import { queryKeys } from '@/lib/queryKeys';
import { useExamActivityStore } from '@/store/useExamActivityStore';

// Modularized Components
import { AssessmentDialog } from './test-ladder/AssessmentDialog';

export const TestLadder: React.FC = () => {
  useLocale();
  const navigate = useNavigate();
  const isMobile = useIsMobile();
  const [selectedSubIds, setSelectedSubIds] = useState<number[]>([]);
  const { practiceCount, practicePreference: preference, setExperience } = useSystemStore();

  // Data State
  const [submissionId, setSubmissionId] = useState('');
  const [questions, setQuestions] = useState<QuizQuestion[]>([]);
  const [goals, setGoals] = useState({
    review_goal: 0,
    new_questions: 0,
    at_risk_count: 0,
    recommended_questions: 5,
    estimated_minutes: 14,
    weak_focus_count: 0,
  });

  // Assessment UI State
  const [isTestOpen, setIsTestOpen] = useState(false);
  const [difficulty, setDifficulty] = useState("mixed");
  const [customQCount, setQCount] = useState("5");
  const [isCustomCount, setIsCustomCount] = useState(false);
  const [qCountEdited, setQCountEdited] = useState(false);
  const [currentIdx, setCurrentIdx] = useState(0);
  const [answers, setAnswers] = useState<Record<number, string>>({});
  const [starting, setStarting] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [submitFailed, setSubmitFailed] = useState(false);
  const [gradingMessage] = useState("");



  // React Query: 学科列表 — 低频变更数据，缓存 2 分钟
  const { data: subjectList = [] } = useQuery({
    queryKey: queryKeys.knowledgePoints.subjects,
    queryFn: () => api.get('/quizzes/knowledge-points/').then(r => {
      const data = Array.isArray(r.data) ? r.data : (r.data?.results || []);
      return data.map((item: KnowledgePoint) => ({ id: item.id, name: item.name, code: item.code }));
    }),
    staleTime: 120000,
  });
  const [loadingStates, setLoadingStates] = useState({ goals: true });

  const suggestedCount = Number(goals.recommended_questions);
  const qCount = qCountEdited ? customQCount : practiceCount !== 'recommended' ? practiceCount : Number.isFinite(suggestedCount) && suggestedCount > 0
    ? String(Math.max(1, Math.min(50, suggestedCount))) : '5';

  const fetchGoals = () => {

    return api.get('/quizzes/stats/').then((res) => {
      setGoals(res.data);
    })
      .catch((e: unknown) => { console.error('fetchGoals failed', e); })
      .finally(() => {
        setLoadingStates(s => ({ ...s, goals: false }));

      });
  };

  useEffect(() => {
    fetchGoals();
  }, []);

  const toggleFavorite = async (qId: number) => {
    try {
      const res = await api.post('/quizzes/favorite/toggle/', { question_id: qId });
      setQuestions(questions.map(q => q.id === qId ? { ...q, is_favorite: res.data.is_favorite } : q));
      toast.success(res.data.is_favorite ? t('已加入收藏') : t('已取消收藏'));
    } catch (e) { toast.error(formatApiErrorToast(e, t('操作失败'))); }
  };

  const toggleMastered = async (qId: number) => {
    try {
      const res = await api.post('/quizzes/mastered/toggle/', { question_id: qId });
      const isNowMastered = res.data.is_mastered;
      setQuestions(questions.map(q => q.id === qId ? { ...q, is_mastered: isNowMastered } : q));
      if (isNowMastered) {
        const newAnswers = { ...answers };
        delete newAnswers[qId];
        setAnswers(newAnswers);
        toast.success(t('已标记掌握'));
      }
    } catch (e) { toast.error(formatApiErrorToast(e, t('操作失败'))); }
  };

  const startTest = async () => {
    const parsedCount = Number.parseInt(qCount, 10);
    const normalizedCount = Number.isFinite(parsedCount) ? Math.max(1, Math.min(parsedCount, 50)) : 5;
    setQCount(String(normalizedCount));
    setQCountEdited(true);

    const params = new URLSearchParams({ preference });
    if (selectedSubIds.length) params.set('sub_ids', selectedSubIds.join(','));
    if (difficulty !== 'mixed') params.set('difficulty_level', difficulty);
    if (isMobile) {
      params.set('count', String(normalizedCount));
      navigate(`/tests/session?${params}`);
      return;
    }
    if (starting) return;
    setStarting(true);
    params.set('limit', String(normalizedCount));
    try {
      const res = await api.get(`/quizzes/questions/?${params.toString()}`);
      if (res.data.length === 0) return toast.error(t('题库暂无可用题目'));
      setSubmissionId(crypto.randomUUID());
      setQuestions(res.data.map((q: QuizQuestion) => ({ ...q, options: normalizeOptions(q.options) })));
      setIsTestOpen(true);
      setAnswers({});
      setSubmitFailed(false);
      setCurrentIdx(0);
    } catch (e) { toast.error(formatApiErrorToast(e, t('题目加载失败'))); }
    finally { setStarting(false); }
  };

  const handleSubmit = async () => {
    if (isSubmitting) return;
    const unmasteredQuestions = questions.filter(q => !q.is_mastered);
    const answeredCount = unmasteredQuestions.filter(q => typeof answers[q.id] === 'string' && answers[q.id].trim()).length;
    if (unmasteredQuestions.length > 0 && answeredCount < unmasteredQuestions.length) {
      return toast.error(t('请完成所有题目 ({0}/{1})', { 0: answeredCount, 1: unmasteredQuestions.length }));
    }
    if (unmasteredQuestions.length === 0) {
      setIsTestOpen(false);
      return toast.info(t('练习已结束'));
    }
    setSubmitFailed(false);
    setIsSubmitting(true);
    try {
      const payload = unmasteredQuestions.map(q => ({ question_id: q.id, answer: answers[q.id] }));
      const response = await submitPractice(submissionId, payload);
      const examId = Number(response.data?.exam_id);
      if (Number.isFinite(examId)) {
        useExamActivityStore.getState().start({
          examId,
          total: Number(response.data?.total_questions) || unmasteredQuestions.length,
        });
      }
      toast.success(t('已提交 AI 批改'));
      setIsTestOpen(false);
      fetchGoals();
    } catch (e: unknown) {
      setSubmitFailed(true);
      toast.error(formatApiErrorToast(e, t('提交失败')));
    } finally { setIsSubmitting(false); }
  };

  const renderMemorixStat = (value: number | null | undefined) =>
    loadingStates.goals || typeof value !== 'number' || !Number.isFinite(value)
      ? '—'
      : <OdometerNumber value={value} />;

  const ratioByPreference: Record<string, number> = {
    balanced: 0.5,
    new_first: 0.25,
    review_first: 0.75,
  };
  const reviewRatio = ratioByPreference[preference] ?? 0.5;
  const reviewPercent = Math.round(reviewRatio * 100);
  const newPercent = 100 - reviewPercent;
  const ratioTrackLen = 196;
  const reducedMotion = prefersReducedMotion();

  return (
    <PageWrapper title={t('习题训练')}>
      <div className="um-practice-home">
        {!isMobile && <section className="um-memorix-intro" aria-label={t('Memorix-Field 产品介绍')}>
          <div className="um-memorix-copy">
            <h1>{t('由')} <span>Memorix-Field</span> <span className="um-memorix-drive">{t('驱动。')}</span><br />{t('持续进化的调度算法，')}<br />{t('为强化记忆而打造。')}</h1>
            <Dialog>
              <DialogTrigger asChild><Button variant="ghost" className="um-memorix-about"><Info size={16} />{t('了解双引擎')}</Button></DialogTrigger>
              <DialogContent className="um-memorix-explanation">
                <DialogTitle>{t('Memorix-Field 双引擎')}</DialogTitle>
                <DialogDescription>{t('Memorix-Field 在间隔重复的基础上引入了知识图谱全局诊断，从「单题维度的记忆管理」扩展到「知识结构维度的诊断」。')}</DialogDescription>
                <div className="um-memorix-explanation-body">
                  <section><h3>{t('记忆引擎：题级遗忘建模')}</h3><p>{t('持续拟合每道题的记忆衰减曲线，以题为单位做个体化参数估计。在临界遗忘点精准介入，减少无效重复，提高单位时间的记忆留存率。这是 Memorix 第一代的核心能力，在第二代中继续作为调度基础。')}</p></section>
                  <section><h3>{t('图诊断引擎：知识图谱全局推断')}</h3><p>{t('将学科知识建模为高斯马尔可夫随机场（GMRF），利用图结构上相邻知识点的掌握度相似性，从部分观测外推全部知识点的掌握度。一场覆盖 10% 知识点的考试，就能输出全域掌握度热力图。')}</p></section>
                  <section><h3>{t('双引擎协同')}</h3><p>{t('记忆引擎输出「何时复习哪道题」，图诊断引擎输出「哪些知识群存在结构薄弱」。前者优化时间分配，后者优化知识建构。两者共享同一个学生模型，调度结果受诊断结果加权。')}</p></section>
                </div>
              </DialogContent>
            </Dialog>
          </div>
          <dl className="um-memorix-stats" aria-label={t('复习状态')}><div><dt>{t('今日待复习')}</dt><dd>{renderMemorixStat(goals.review_goal)}<small> {t('题')}</small></dd></div><div><dt>{t('接近遗忘')}</dt><dd>{renderMemorixStat(goals.at_risk_count)}<small> {t('题')}</small></dd></div><div><dt>{t('尚未练习')}</dt><dd>{renderMemorixStat(goals.new_questions)}<small> {t('题')}</small></dd></div></dl>
        </section>}
        <section className="um-practice-setup" aria-label={t('练习设置')}>
        <header className="um-practice-heading"><div><h2>{t('本轮训练')}</h2><p>{loadingStates.goals ? t('正在读取练习建议…') : t('建议 {0} 题，预计 {1} 分钟，含 {2} 题薄弱强化。', { 0: goals.recommended_questions, 1: goals.estimated_minutes, 2: goals.weak_focus_count })}</p></div><div className="um-practice-heading-actions"><Button variant="ghost" onClick={() => navigate('/tests/history')}>{t('最近练习')}<ArrowRight size={15} /></Button><Button variant="ghost" onClick={() => navigate('/tests/review')}>{t('错题复盘')}<ArrowRight size={15} /></Button></div></header>
          <div className="um-practice-controls">
            <label className="um-practice-count"><span>{t('题数')}</span><SelectField aria-label={t('题数')} value={isCustomCount ? 'custom' : qCount} onValueChange={value => {
              setQCountEdited(true);
              if (value === 'custom') {
                setIsCustomCount(true);
                return;
              }
              setIsCustomCount(false);
              setQCount(value);
            }}>
              {[...new Set([String(goals.recommended_questions || 5), '3', '5', '10', '20'])].map(value => <SelectOption key={value} value={value}>{value} {t('题')}</SelectOption>)}<SelectOption value="custom">{t('自定义')}</SelectOption>
            </SelectField>{isCustomCount && <Input aria-label={t('自定义题数')} type="number" min="1" max="50" value={qCount} onChange={event => { setQCountEdited(true); setQCount(event.target.value); }} />}</label>
            <label>{t('难度')}<SelectField aria-label={t('难度')} value={difficulty} onValueChange={value => setDifficulty(value)}><SelectOption value="mixed">{t('混合难度')}</SelectOption><SelectOption value="entry">{t('入门')}</SelectOption><SelectOption value="easy">{t('简单')}</SelectOption><SelectOption value="normal">{t('适当')}</SelectOption><SelectOption value="hard">{t('困难')}</SelectOption></SelectField></label>

            <div className="um-practice-subject"><span className="um-practice-label">{t('学科范围')}</span><Popover><PopoverTrigger asChild><Button variant="outline" aria-label={t('选择学科')}>{selectedSubIds.length ? t('已选 {0} 个学科', { 0: selectedSubIds.length }) : t('全部学科')}<CaretDown size={14} /></Button></PopoverTrigger><PopoverContent className="um-practice-popover" align="start"><h2>{t('学科范围')}</h2>{subjectList.map((subject: { id: number; name: string }) => <Label key={subject.id}><Checkbox checked={selectedSubIds.includes(subject.id)} onCheckedChange={checked => setSelectedSubIds(prev => checked ? [...prev, subject.id] : prev.filter(id => id !== subject.id))} />{subject.name}</Label>)}{!subjectList.length && <p>{t('暂无可选学科')}</p>}{selectedSubIds.length > 0 && <Button variant="ghost" onClick={() => setSelectedSubIds([])}>{t('清除筛选')}</Button>}</PopoverContent></Popover></div>
          </div>
          <div className="um-practice-start"><div><span className="um-practice-label">{t('练习偏好')}</span><SegmentedControl className="um-practice-preference" buttonClassName="!bg-transparent !shadow-none" roleMode="group" ariaLabel={t('练习偏好')} value={preference} onChange={value => setExperience({ practicePreference: value as typeof preference })} options={[{ value: 'balanced', label: t('均衡') }, { value: 'new_first', label: t('偏新题') }, { value: 'review_first', label: t('偏复习') }]} /><div className="mt-1.5 flex flex-col gap-1" aria-label={t('复习与新题配比')}><svg viewBox="0 0 200 10" className="h-2.5 w-full overflow-visible" aria-hidden="true"><line x1="2" y1="5" x2="198" y2="5" stroke="hsl(var(--unimind-blue) / 0.35)" strokeWidth="2.5" strokeDasharray="4 4" strokeLinecap="round" /><line x1="2" y1="5" x2="198" y2="5" stroke="hsl(var(--unimind-blue))" strokeWidth="2.5" strokeLinecap="round" strokeDasharray={ratioTrackLen} strokeDashoffset={ratioTrackLen * (1 - reviewRatio)} style={{ transition: reducedMotion ? 'none' : `stroke-dashoffset 420ms ${MOTION_SPRING}` }} /><circle cx="0" cy="5" r="3" fill="hsl(var(--unimind-blue))" style={{ transform: `translateX(${2 + ratioTrackLen * reviewRatio}px)`, transition: reducedMotion ? 'none' : `transform 420ms ${MOTION_SPRING}` }} /></svg><div className="flex items-center justify-between gap-3 text-[11px] leading-none text-muted-foreground tabular-nums"><span className="inline-flex items-center gap-1.5"><span className="inline-block h-0.5 w-2.5 rounded-full bg-[hsl(var(--unimind-blue))]" aria-hidden="true" />{t('复习')} <OdometerNumber value={reviewPercent} />%</span><span className="inline-flex items-center gap-1.5">{t('新题')} <OdometerNumber value={newPercent} />%<span className="inline-block h-0 w-3 border-t-2 border-dashed border-[hsl(var(--unimind-blue)/0.55)]" aria-hidden="true" /></span></div></div></div><Button onClick={startTest} disabled={starting || loadingStates.goals} className="um-practice-primary">{starting ? t('正在读取题目…') : t('开始练习')}<ArrowRight size={15} /></Button></div>
        </section>
        {/* Modularized Assessment Flow */}
        <AssessmentDialog 
          open={isTestOpen} 
          onOpenChange={setIsTestOpen} 
          questions={questions} 
          currentIdx={currentIdx} 
          setCurrentIdx={setCurrentIdx} 
          answers={answers} 
          handleSelect={(id, val) => setAnswers({ ...answers, [id]: val })} 
          toggleMastered={toggleMastered} 
          toggleFavorite={toggleFavorite} 
          handleSubmit={handleSubmit} 
          isSubmitting={isSubmitting}
          submitFailed={submitFailed}
          gradingMessage={gradingMessage}
        />
      </div>
    </PageWrapper>
  );
};
