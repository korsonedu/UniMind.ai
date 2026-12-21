import { AUTO_CAPTURE_TAG, type Note, type NoteDraft } from '@/lib/notes';
import type { AxiosRequestConfig } from 'axios';
import type { QuestionItemPatch } from '@/lib/workbenchQuestionBankApi';
import type { LearningTask, ProjectLearning } from '@/lib/projectLearning';
import type { AtomMicroLessonResponse, BlockAssessmentResponse, KnowledgeTreeBuildDetail } from '@/types/knowledgeBuilder';
import type { ProjectQuestionBankDetail, ProjectQuestionExamDetail, ProjectSourceSummary, StudioArtifact, StudioKind, StudioQuizAttempt, WorkbenchCitation } from '@/types/workbench';

export const motionProject = { id: 9701, name: '债券学习 · 动效演示', instructions: '从折现理解债券的价格和利率风险。', has_knowledge_graph: true };
const topics = [
  ['现金流折现', '未来收到的同样金额，要按折现率换算成今天的价值。'],
  ['债券定价', '把每一期票息和到期本金折算成现值，再加总得到债券价格。'],
  ['价格与收益率', '现金流相同，折现率越高，债券价格越低。'],
  ['久期与利率风险', '修正久期可以近似衡量收益率变动引起的价格变化。'],
];
const checks = [
  ['一年后收到 105 元，按 5% 折现，今天值多少？', '今天值 100 元。用 105 除以 1.05。'],
  ['一年后还本 100 元、付息 5 元，收益率为 8%，今天的价格是多少？', '105 ÷ 1.08，约为 97.22 元。'],
  ['现金流不变时，收益率上升，价格会怎样？', '价格下降。相同金额要按更高的收益率折现。'],
  ['修正久期为 4 年，收益率上升 0.5 个百分点，价格约变动多少？', '价格约下降 2%。'],
];
const branched = new URLSearchParams(location.search).get('branches') === '1';
const longChain = branched || new URLSearchParams(location.search).get('longChain') === '1';
const stages = ['理解基础', '掌握定价', '分析收益率变化', '评估利率风险'];
if (longChain) {
  for (const [stage, title, takeaway, question, answer] of [
    ['修正线性估计', '凸性', '收益率变化较大时，用凸性修正久期估计的价格变化。', '为什么只用久期会有偏差？', '久期用切线近似弯曲的价格曲线。'],
    ['拆分现金流', '即期利率', '不同期限的现金流可以分别用对应期限的即期利率折现。', '第三年收到的票息该用哪一期利率？', '三年期即期利率。'],
    ['比较期限', '收益率曲线', '将不同期限的即期利率连起来，观察曲线的水平和斜率。', '长端不变，短端上升，斜率怎样变？', '长短端利差缩小，斜率下降。'],
    ['推导未来利率', '远期利率', '比较直接投资两年和逐年滚动的回报，推导隐含远期利率。', '远期利率一定等于未来即期利率吗？', '不一定，未来利率仍有不确定性。'],
    ['定位风险', '关键利率久期', '分期限考察利率变化，找出组合最敏感的曲线区段。', '如何衡量五年期利率单独变化的影响？', '查看五年期关键利率久期。'],
    ['合并风险', '组合久期', '按市值权重汇总债券久期，估算组合对利率平移的敏感度。', '两只债券等市值，久期分别为 2 和 6 年，组合久期是多少？', '4 年。'],
    ['匹配负债', '久期免疫', '让资产与负债的现值和久期匹配，减小利率小幅平移的影响。', '只匹配久期就够了吗？', '还应匹配现值，并定期再平衡。'],
    ['综合应用', '组合压力测试', '分别模拟利率平移和曲线变陡，比较资产与负债的净值变化。', '为什么还要测试曲线变陡？', '久期匹配后仍可能存在分期限的风险敞口。'],
  ]) {
    stages.push(stage);
    topics.push([title, takeaway]);
    checks.push([question, answer]);
  }
}
const layers = branched ? [1, 2, 3, 4, 5, 2, 3, 4, 5, 5, 6, 7] : topics.map((_, index) => index + 1);
const chapterNames = branched ? ['折现与定价', '利率与风险', '组合管理'] : ['债券定价基础', '凸性与期限结构', '组合风险管理'];
const chapterByLayer = branched ? [1, 1, 1, 2, 2, 3, 3] : layers.map(layer => Math.ceil(layer / 4));
const edges = branched ? [[1, 2], [1, 6], [2, 3], [6, 7], [3, 4], [7, 8], [4, 5], [4, 10], [7, 9], [10, 11], [5, 12], [11, 12], [9, 12], [8, 12], [9, 10]]
  : topics.slice(1).map((_, index) => [index + 1, index + 2]);
const reasons: Record<string, string> = {
  '1:2': '债券价格就是每笔未来现金流折现后的总和。',
  '1:6': '同一笔钱在不同期限的现值不同，因此要分别确定每个期限的折现率。',
  '2:3': '固定票息和本金后，改变折现率，就能看到债券价格怎样随收益率变化。',
  '3:4': '知道价格随收益率反向变化后，久期进一步衡量价格会变化多少。',
  '4:5': '久期用直线估算价格变化，凸性用来修正曲线弯曲带来的偏差。',
  '4:10': '先衡量每只债券的利率敏感度，再按市值权重合并成组合久期。',
  '6:7': '把各期限的即期利率按到期时间排列，就得到即期收益率曲线。',
  '7:8': '比较曲线上两种期限的复利回报，就能推导中间一段时间的远期利率。',
  '7:9': '关键利率久期把收益率曲线分段，考察每个期限单独变化时的影响。',
  '9:10': '组合久期衡量整体平移的影响，关键利率久期能看出风险集中在哪些期限。',
  '10:11': '比较资产和负债的组合久期，才能判断利率变化时两边的价值能否同步变化。',
  '5:12': '利率大幅变动时，只用久期容易低估曲率的影响，压力测试也要考虑凸性。',
  '8:12': '用当前曲线隐含的远期利率作参照，可以比较不同利率情景下的组合表现。',
  '9:12': '不同期限的利率变动幅度不同时，要分段估算组合的损益。',
  '11:12': '久期匹配主要抵御小幅平移，压力测试可以检验曲线变陡时还剩多少风险。',
};
const buildId = branched ? 'preview-branches' : longChain ? 'preview-long-chain' : 'preview-workbench-motion';
const graphPath = '/knowledge-builder/';
const projectPath = `/ai/projects/${motionProject.id}/`;
const today = new Date().toISOString();
const assessmentDemo = new URLSearchParams(location.search).has('motionAssessment');
const tree: KnowledgeTreeBuildDetail = {
  id: buildId, subject: '债券学习', status: 'COMPLETED', can_resume: false, current_stage: 'completed', archetype: '',
  dispatch_profile: {}, requirements: { intent_mode: assessmentDemo ? 'deep_exam' : 'quick_concept' }, build_track: 'ungrounded', grounding_mode: 'ungrounded',
  project_id: longChain ? 1 : motionProject.id, parent_build_id: null, source_ids: [], version: 1, stats: { block_count: topics.length, atom_count: topics.length },
  error_message: '', created_at: today, updated_at: today, completed_at: today, interfaces: [], atom_edges: [],
  modules: (longChain ? chapterNames : stages).map((title, index) => ({
    id: index + 1, parent: null, code: `M${String(index + 1).padStart(2, '0')}`, title, path: title, depth: 0, order: index,
  })),
  blocks: topics.map(([title, takeaway], index) => ({
    id: index + 1, code: `B${String(index + 1).padStart(2, '0')}`, short_title: title, narrative_summary: takeaway, core_question: `怎样理解${title}？`,
    has_source_alignment: index < 2 || (branched && index === 3), structure_type: '', intra_lines: [], layer: layers[index], contraction_group: '', is_entry_block: index === 0, node_shape: {}, order: index,
    steps: [{ id: index + 1, step_index: 1, step_title: title, step_role: '', branch_condition: '', intra_lines: [],
      step_atoms: [{ atom: index + 1, membership_type: 'core', position: 0 }] }],
  })),
  atoms: topics.map(([title, takeaway], index) => ({
    id: index + 1, module: longChain ? chapterByLayer[layers[index] - 1] : layers[index], code: `B${String(index + 1).padStart(2, '0')}A1`, name: title, goal_statement: takeaway, key_elements: [checks[index][1]],
    parent_path: '', goal_type: '', granularity_minutes: 3, cognitive_level: '', prerequisites_hint: [], common_misconceptions: [],
    branch_condition: '', order: index, kind: '', overview_role: 'concrete', point_question: checks[index][0], parent_question: '', covered_concepts: [],
    source_support_count: 0, core_level: '', coverage_tier: '',
  })),
  block_edges: edges.map(([from_block, to_block], index) => {
    const related = layers[from_block - 1] === layers[to_block - 1];
    return { id: index + 1, from_block, to_block, edge_kind: related ? 'bidirectional' : 'unidirectional',
      directness_score: 1, hard_constraint_count: 0, hard_net: 0, similarity: 0, is_retained: true, exclusion_reason: '',
      rationale: reasons[`${from_block}:${to_block}`] ?? '' };
  }),
};
const citation: WorkbenchCitation = {
  cite_key: 'S1#C1', index: 1, source_id: 'preview-bonds', source_title: '债券定价讲义.txt',
  source_type: 'text', chunk_id: 1, quote: topics[1][1], companion_url: null, anchor_type: 'section',
  locator_label: '债券定价', heading: '债券定价', chunk_index: 0,
  page_number: null, slide_number: null, start_seconds: null, end_seconds: null,
};
const artifact: StudioArtifact = {
  id: 'preview-bond-guide', title: '债券定价资料导读', status: 'ready', kind: 'study_guide', citations: [citation], source_ids: [citation.source_id],
  error_message: '', content_markdown: '## 债券如何定价\n\n票息和本金都要折算成现值。保持现金流不变，收益率升高会使债券价格下降。[S1#C1]',
  linked_note: null, created_at: today, updated_at: today,
};
const pause = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));
const makeSource = (id: string, title: string, source_type: ProjectSourceSummary['source_type'], status: ProjectSourceSummary['status']): ProjectSourceSummary => ({
  id, title, source_type, status, project_id: motionProject.id, mime_type: '', file_size: 0, source_url: '',
  course_id: null, companion_course_id: null, external_key: '', error_message: '', is_selected: true,
  summary: '', unit_count: 2, word_count: 80, duration_seconds: 0, metadata: {}, file_preview_url: null, companion_play_url: null,
  created_at: today, updated_at: today,
});
export const projectSources = new Map([[motionProject.id, [makeSource('preview-bonds', '债券定价讲义.txt', 'text', 'ready')]]]);
const handout = { ...makeSource('preview-fixed-income', '固定收益讲义', 'text', 'ready'), project_id: 1, is_selected: false, unit_count: branched ? 4 : 3, summary: '从票息和本金出发，计算每期现金流的现值。' };
projectSources.set(handout.project_id, [handout]);
const maturityQuote = '到期现金流包括最后一期票息和偿还的本金。';
const handoutChunks = [
  ['票息与本金', '持有固定利率债券时，每期票息由面值和票面利率决定。本金通常在到期日一次偿还。'],
  ['到期现金流', maturityQuote + '以面值 100 元、年票息 5 元的债券为例，还剩一年到期时，最后一笔现金流就是 105 元。'],
  ['折算现值', '将每笔现金流按对应期限的市场收益率折现，再把现值相加，就得到债券今天的价格。'],
  ...(branched ? [['利率风险', '修正久期衡量债券价格对收益率变化的敏感程度。']] : []),
].map(([heading, content], index) => ({ id: index + 1, chunk_index: index, heading, content,
  slide_number: null, start_seconds: null, end_seconds: null,
  locator_label: `第 ${index + 11} 页`, page_number: index + 11, anchor_type: 'page', token_estimate: 60, metadata: {} }));
const cards = topics.map(([title, answer], index) => ({ id: String(index + 1), front: `什么是${title}？`,
  back: answer, hint: '', cite_key: '', mastery: 'unseen' as const }));
const artifacts: StudioArtifact[] = [artifact, {
  ...artifact, id: 'preview-bond-cards', kind: 'flashcards', title: '债券定价闪卡', structured_payload: { cards },
}];
const bank: ProjectQuestionBankDetail = {
  id: 'preview-bond-exam', project_id: motionProject.id, title: '债券基础题库', status: 'ready', error_message: '',
  source_ids: [], answer_source_ids: [], total_units: 2, processed_units: 2, question_count: 2,
  answered_count: 0, correct_count: 0, wrong_count: 0, favorite_count: 0, schema_version: '1', metadata: {},
  created_at: today, updated_at: today, recent_exams: [],
  items: topics.slice(0, 2).map(([title, answer], index) => ({
    id: String(index + 1), order_index: index, number_label: String(index + 1), section_title: '单项选择',
    question_type: 'single_choice', material_stem: index === 1 ? '某固定票息债券每年付息一次，到期偿还本金。' : '', prompt: `关于${title}，下列说法正确的是？`,
    options: [{ key: 'A', text: answer }, { key: 'B', text: '利率对现值没有影响。' }],
    correct_answer: 'A', has_official_answer: true, explanation: answer, rubric: [], has_figure: false, figure_url: null,
    figure_caption: '', source_id: null, source_chunk_id: null, source_page: null, source_locator: '', source_quote: '',
    confidence: 1, is_edited: false, progress: { last_answer: null, is_correct: null, last_score: null, last_feedback: '',
      last_grading_method: '', attempt_count: 0, wrong_count: 0, is_favorite: false, user_note: '', last_answered_at: null },
  })),
};
const parsingBank = { ...bank, id: 'preview-bond-parsing', title: '解析进度演示' };
let parsingStarted: number | undefined;
const removedBanks = new Set<string>();
const builds = new Map<string, KnowledgeTreeBuildDetail>();
const courses = Array.from({ length: 24 }, (_, index) => ({
  id: 9800 + index, title: `${topics[index % topics.length][0]} · 第 ${Math.floor(index / topics.length) + 1} 课`,
}));
const exams = new Map<number, string>();
let failedExamOnce = false;
let sequence = 0;

const stageProgress: NonNullable<ProjectLearning['stage_progress']> = {};
export const previewGraphProgress = longChain ? stageProgress : undefined;
export const previewGraphBuilder = longChain ? { build_id: buildId } : undefined;
if (longChain) {
  for (const id of branched ? [1, 2, 3, 4, 6, 7, 8] : [1, 2, 3, 4, 5, 6]) {
    stageProgress[id] = { status: 'explored', completed_step_ids: [id] };
  }
}
const notebook = { id: 9701, name: '债券学习', parent: null, position: 0 };
const reviewNotebook = { id: 9702, name: '考前复习', parent: null, position: 1 };
const notes = new Map<number, Note>();
const references = new Map<string, number[]>();
for (let index = 0; index < 18; index++) {
  const [title, content] = topics[index % topics.length];
  const id = 9720 + index;
  notes.set(id, { id, title: `${title} · 复习记录 ${index + 1}`, content, notebook: notebook.id,
    tags: [AUTO_CAPTURE_TAG, '防坑口诀'], version: 1, is_favorite: false, deleted_at: null, updated_at: today, backlinks: [] });
}

notes.set(9719, { id: 9719, title: '票息和本金 · 回收站示例', content: topics[1][1], notebook: notebook.id,
  tags: [], version: 1, is_favorite: false, deleted_at: today, updated_at: today, backlinks: [] });

type MotionPayload = {
  title?: string; subject?: string; project_id?: number; learning_activity?: { block_id: number }; action?: string; block_id?: number;
  kind?: StudioKind | 'web_url' | 'course'; url?: string; course_id?: number; source_ids?: string[]; submission_id?: string;
  answers?: { item_id?: string; question_id?: string; answer: string | string[] | number }[]; duration_seconds?: number;
  flashcard_mastery?: Record<string, 'mastered' | 'learning'>;
  is_selected?: boolean; note_ids?: number[];
};

export async function workbenchMotionPreview(path: string, method: string | undefined, params: URLSearchParams,
  input?: MotionPayload | FormData, onUploadProgress?: AxiosRequestConfig['onUploadProgress']): Promise<unknown> {
  const payload = input instanceof FormData ? {} : input ?? {};
  const sourceProjectId = Number(path.match(/^\/ai\/projects\/(\d+)\/sources\//)?.[1]) || motionProject.id;
  const sourcePath = `/ai/projects/${sourceProjectId}/sources/`;
  const sources = projectSources.get(sourceProjectId) ?? [];
  const bankPath = `${projectPath}question-banks/`;
  const studioPath = `${projectPath}studio/`;
  const requestedBuild = path.split('/')[2];
  const graph = requestedBuild === buildId ? tree : builds.get(requestedBuild);
  const buildPath = `${graphPath}${requestedBuild}/`;
  if (method === 'get' && path === `${projectPath}learning/`) return {
    project_id: motionProject.id, name: motionProject.name, instructions: motionProject.instructions, stage_progress: stageProgress,
    revision: 1, conversation_id: null, server_time: today, planning_enabled: false, reminders_enabled: false,
    status: 'active', plan: {}, resources: [], current_stage: '', feedback: '', next_action: '', pending_plan: {},
    followup_at: null, followup_text: '', resume_at: null, events: [],
    knowledge: { title: tree.subject, version_id: 1, algorithm: 'preview', builder: { build_id: tree.id }, path: null, nodes: [], recommendations: [] },
  } satisfies ProjectLearning;
  if (path === '/courses/' && params.has('workbench_project')) {
    const page = Number(params.get('page') ?? 1);
    const matches = courses.filter(course => course.title.includes(params.get('search') ?? ''));
    if (page > 1) await pause(650);
    return { items: matches.slice((page - 1) * 20, page * 20), page, total_pages: Math.ceil(matches.length / 20) };
  }
  if (method === 'delete') {
    const sourceIndex = sources.findIndex(row => path === `${sourcePath}${row.id}/`);
    const artifactIndex = artifacts.findIndex(row => path === `${studioPath}${row.id}/`);
    const itemIndex = bank.items.findIndex(row => path === `${bankPath}${bank.id}/items/${row.id}/`);
    const removedBank = [bank, parsingBank].find(row => path === `${bankPath}${row.id}/`);
    if (sourceIndex >= 0 || artifactIndex >= 0 || itemIndex >= 0 || removedBank) {
      await pause(400);
      if (sourceIndex >= 0) sources.splice(sourceIndex, 1);
      if (artifactIndex >= 0) artifacts.splice(artifactIndex, 1);
      if (itemIndex >= 0) {
        bank.items.splice(itemIndex, 1);
        bank.question_count = bank.items.length;
      }
      if (removedBank) removedBanks.add(removedBank.id);
      return {};
    }
  }
  if (method === 'patch' && path.startsWith(sourcePath)) {
    const source = sources.find(row => path === `${sourcePath}${row.id}/`);
    if (source) {
      await pause(450);
      if (payload.is_selected !== undefined) source.is_selected = payload.is_selected;
      if (payload.title !== undefined) source.title = payload.title;
      return source;
    }
  }
  if (method === 'get' && sourceProjectId === handout.project_id && path === `${sourcePath}${handout.id}/`) {
    return { ...handout, chunks: handoutChunks };
  }
  if (method === 'get' && path === `${sourcePath}${citation.source_id}/`) return {
    ...sources.find(source => source.id === citation.source_id),
    chunks: [{ ...citation, id: citation.chunk_id, content: citation.quote, token_estimate: 30, metadata: {} }],
  };
  if (path === sourcePath) return { project_id: sourceProjectId, sources, total_count: sources.length,
    selected_count: sources.filter(row => row.is_selected).length, ready_count: sources.filter(row => row.status === 'ready').length };
  if (path === `${projectPath}workbench-overview/`) return { overview: '', suggested_questions: [] };
  if (method === 'post' && (path === `${sourcePath}upload/` || path === `${sourcePath}import/`)) {
    const files = input instanceof FormData ? input.getAll('files').filter((file): file is File => file instanceof File) : [];
    for (const progress of files.length ? [.22, .58, 1] : [1]) {
      await pause(250);
      onUploadProgress?.({ loaded: progress * 100, total: 100, progress, bytes: 0, lengthComputable: true, upload: true });
    }
    if (files.length) await pause(350);
    const course = courses.find(row => row.id === payload.course_id);
    const added = (files.length ? files.map(file => file.name) : [payload.url ?? course?.title ?? '示例课程']).map(title => ({
      ...makeSource(`preview-source-${++sequence}`, title, files.length ? 'text' : course ? 'course' : 'web_url', 'processing'),
      project_id: sourceProjectId, course_id: course?.id ?? null, source_url: payload.url ?? '',
    }));
    sources.unshift(...added);
    projectSources.set(sourceProjectId, sources);
    setTimeout(() => added.forEach(row => {
      row.status = 'ready';
      if (row.source_url) row.title = `示例网页 · ${new URL(row.source_url).hostname}`;
    }), 3200);
    return files.length ? { sources: added } : added[0];
  }
  if (path === `${projectPath}learning/tasks/`) return { tasks: [] };
  if (path === bankPath || path === `${bankPath}${parsingBank.id}/`) {
    if (path !== bankPath) parsingStarted ??= Date.now();
    const processed = parsingStarted === undefined ? 0 : Math.min(6, 1 + Math.floor((Date.now() - parsingStarted) / 2300));
    const parsing = { ...parsingBank, total_units: 6, processed_units: processed,
      status: processed === 6 ? 'ready' : 'processing', items: processed ? bank.items : [], question_count: processed ? bank.items.length : 0 };
    return path === bankPath ? { project_id: motionProject.id, banks: [bank, parsing].filter(row => !removedBanks.has(row.id)) } : parsing;
  }
  if (path === `${bankPath}${bank.id}/`) return bank;
  if (path.startsWith(`${bankPath}${bank.id}/items/`) && method === 'patch') {
    const item = bank.items.find(row => path.endsWith(`/${row.id}/`));
    if (item) {
      const { is_favorite, user_note, ...fields } = payload as QuestionItemPatch;
      await pause(550);
      Object.assign(item, fields);
      if (is_favorite !== undefined) item.progress.is_favorite = is_favorite;
      if (user_note !== undefined) item.progress.user_note = user_note;
      return item;
    }
  }
  if (path === `${bankPath}${bank.id}/exam-submit/` && method === 'post') {
    await pause(950);
    if (new URLSearchParams(location.search).has('motionFail') && !failedExamOnce) {
      failedExamOnce = true;
      throw new Error('演示：本次交卷失败。');
    }
    const results = bank.items.map(item => {
      const value = payload.answers?.find(row => row.item_id === item.id)?.answer;
      const answer = typeof value === 'number' ? null : value ?? null;
      const correct = answer === item.correct_answer;
      return { item_id: item.id, answer, correct_answer: item.correct_answer, is_correct: correct, score: Number(correct),
        max_score: 1, grading_method: 'objective', feedback: item.explanation };
    });
    const correct = results.filter(row => row.is_correct).length;
    const exam: ProjectQuestionExamDetail = { id: String(++sequence), duration_seconds: payload.duration_seconds ?? 0,
      score: correct, max_score: results.length, correct_count: correct, answered_count: results.filter(row => row.answer != null).length,
      total_count: results.length, results, created_at: today };
    bank.recent_exams.unshift(exam);
    return exam;
  }
  if (path === studioPath && method === 'get') return { artifacts };
  if (path === studioPath && method === 'post' && payload.kind && payload.kind !== 'web_url' && payload.kind !== 'course') {
    await pause(700);
    const kind = payload.kind;
    const title = ({ study_guide: '债券学习导读', briefing: '债券学习简报', faq: '债券学习问答', flashcards: '债券学习闪卡', quiz: '债券知识自测' })[kind];
    const row = { ...artifact, id: `preview-studio-${++sequence}`, kind, title, linked_note: null, source_ids: payload.source_ids ?? [], citations: [] };
    artifacts.unshift({ ...row, status: 'generating' });
    setTimeout(() => {
      artifacts[artifacts.findIndex(item => item.id === row.id)] = kind === 'flashcards'
        ? { ...row, kind, status: 'ready', structured_payload: { cards } }
        : kind === 'quiz'
          ? { ...row, kind, status: 'ready', structured_payload: { questions: [{ id: '1', prompt: '收益率升高时，固定票息债券的价格怎么变？',
              type: 'single_choice', options: ['下降', '上升'], cite_key: '' }] } }
          : { ...row, kind, status: 'ready' };
    }, 3200);
    return artifacts[0];
  }
  if (method === 'post' && path.startsWith(studioPath) && path.endsWith('/submit-quiz/')) {
    const row = artifacts.find(item => path === `${studioPath}${item.id}/submit-quiz/`);
    if (row?.status === 'ready' && row.kind === 'quiz') {
      await pause(950);
      const results = row.structured_payload.questions.map(question => {
        const answer = payload.answers?.find(item => item.question_id === question.id)?.answer;
        return { question_id: question.id, answer: typeof answer !== 'object' ? answer ?? null : null,
          correct_answer: 0, score: Number(answer === 0), max_score: 1, feedback: '', explanation: topics[2][1], citation };
      });
      const attempt: StudioQuizAttempt = { score: results.reduce((score, item) => score + item.score, 0),
        max_score: results.length, results, submitted_at: new Date().toISOString() };
      row.structured_payload.latest_attempt = attempt;
      return attempt;
    }
  }
  if (method === 'patch' && payload.flashcard_mastery && path.startsWith(studioPath)) {
    const index = artifacts.findIndex(item => path === `${studioPath}${item.id}/`);
    const current = artifacts[index];
    if (current?.status === 'ready' && current.kind === 'flashcards') {
      await pause(350);
      return artifacts[index] = { ...current, structured_payload: { cards: current.structured_payload.cards.map(card =>
        ({ ...card, mastery: payload.flashcard_mastery?.[card.id] ?? card.mastery })) } };
    }
  }
  if (path === '/quizzes/submit-exam/' && payload.submission_id?.startsWith('motion-')) {
    await pause(800);
    const examId = Number(payload.submission_id.split('-').at(-1)) + 97010;
    exams.set(examId, String(payload.answers?.[0]?.answer ?? ''));
    return { exam_id: examId };
  }
  if (path.startsWith('/quizzes/exams/')) {
    const answer = exams.get(Number(path.split('/')[3]));
    if (answer !== undefined) return { status: 'completed', results: [{ position: 1, status: 'graded',
      is_correct: true, user_answer: answer, correct_answer: answer, analysis: '票息和到期本金都要折算成现值，再把两者相加。' }] };
  }
  function handoutAlignment(blockId: number) {
    const pages = blockId === 1 ? [2] : blockId === 2 ? [1, 2] : blockId === 4 && branched ? [3] : [];
    return pages.map(page => {
      const chunk = handoutChunks[page];
      return {
        id: blockId * 10 + page, source_title: handout.title, locator: chunk.locator_label, excerpt_quote: page === 1 ? maturityQuote : chunk.content,
        project_source_id: graph?.project_id === handout.project_id ? handout.id : '', source_chunk_id: chunk.id,
        full_excerpt: chunk.content, block: blockId, source_url: '',
      };
    });
  }
  if (graph && path === `${buildPath}sources/`) {
    return { sources: graph.project_id === handout.project_id ? [{ project_source_id: handout.id,
      alignments: graph.blocks.filter(block => block.has_source_alignment).flatMap(block => handoutAlignment(block.id)) }] : [] };
  }
  if (graph && path.startsWith(`${buildPath}blocks/`)) {
    const blockId = Number(path.split('/')[4]);
    if (path.endsWith('/resources/') && payload.action === 'ensure_project') return { project_id: motionProject.id };
    if (path.endsWith('/resources/')) {
      return { resources: [], internal_candidates: [], web_candidates: [], source_alignments: handoutAlignment(blockId) };
    }
    if (path.endsWith('/quiz/')) {
      const examId = blockId + 97010;
      if (payload.action === 'generate') {
        exams.delete(examId);
        await pause(550);
      }
      const complete = exams.has(examId);
      const task: LearningTask = { id: `motion-${blockId}`, stage_id: '', title: '检测', instructions: '', node_id: '', version_id: null,
        status: complete ? 'completed' : 'ready', exam_id: complete ? examId : null, assistance: 'independent', review_due_at: null,
        response_type: 'explanation', summary: complete ? { total_score: 1, max_score: 1, graded_count: 1, total_questions: 1 } : null,
        payload: { practice_id: `motion-${blockId}`, title: '债券定价检测题', questions: [{
          id: 1, q_type: 'subjective', text: '债券定价时，应当把哪些现金流折算成现值？', options: [],
        }] } };
      return { assessment: { id: blockId, block_id: blockId, mode: 'objective', complete, passed: complete, accuracy: complete ? 1 : null,
        items: [{ task_id: task.id, atom_id: blockId, atom_name: topics[blockId - 1]?.[0], membership_type: 'core', q_type: 'subjective', task }] },
        preparation: null } satisfies BlockAssessmentResponse;
    }
  }
  if (path === `${projectPath}studio/${artifact.id}/save-note/` && method === 'post') {
    await pause(550);
    const note = { id: 9701, title: artifact.title, content: artifact.content_markdown, notebook: notebook.id, tags: [],
      is_favorite: false, version: 1, deleted_at: null, updated_at: today, backlinks: [] } satisfies Note;
    notes.set(note.id, note);
    artifact.linked_note = note.id;
    return { ...note, notebook_id: notebook.id };
  }
  if (method === 'get' && path === '/notes/items/') {
    const folder = params.get('notebook');
    const search = params.get('q')?.trim().toLowerCase();
    const tag = params.get('tag');
    return [...notes.values()].filter(note => Boolean(note.deleted_at) === (params.get('trash') === '1')
      && (!folder || (folder === 'unfiled' ? note.notebook === null : note.notebook === Number(folder)))
      && (!search || `${note.title} ${note.content}`.toLowerCase().includes(search))
      && (!tag || note.tags.includes(tag))
      && (params.get('favorite') !== '1' || note.is_favorite));
  }
  if (method === 'post' && /^\/notes\/items\/\d+\/restore\/$/.test(path)) {
    const note = notes.get(Number(path.split('/')[3]));
    if (note) {
      await pause(350);
      Object.assign(note, { deleted_at: null, updated_at: new Date().toISOString(), version: note.version + 1 });
      return note;
    }
  }
  if (method === 'get' && path === '/notes/lookup/') {
    const ids = params.get('ids');
    return [...notes.values()].filter(note => !note.deleted_at && (ids
      ? ids.split(',').includes(String(note.id)) : note.title.includes(params.get('q') ?? '')));
  }
  if (path === '/notes/references/') {
    const conversationId = params.get('conversation_id') ?? '';
    if (method === 'put') references.set(conversationId, payload.note_ids ?? []);
    return { note_ids: references.get(conversationId) ?? [] };
  }
  if (/^\/notes\/items\/\d+\/$/.test(path)) {
    const note = notes.get(Number(path.split('/')[3]));
    await pause(600);
    if (note && method === 'patch') Object.assign(note, payload as Partial<NoteDraft>,
      { version: note.version + 1, updated_at: new Date().toISOString() });
    return note;
  }
  if (method === 'get' && path === '/notes/notebooks/') return [notebook, reviewNotebook];
  if (path === '/notes/tags/') return [];
  if (path === graphPath && method === 'post' && payload.project_id) {
    await pause(950);
    const created: KnowledgeTreeBuildDetail = { ...tree, id: `preview-motion-build-${++sequence}`,
      project_id: payload.project_id, subject: payload.subject || '债券学习', source_ids: payload.source_ids ?? [],
      status: 'RUNNING', current_stage: 'drafting', created_at: new Date().toISOString(), completed_at: null,
      requirements: { ...tree.requirements, streaming_cold_start: true },
      planned_blocks: tree.blocks.length, completed_blocks: 0, blocks: [], block_edges: [] };
    builds.set(created.id, created);
    return created;
  }
  if (path === graphPath && params.has('project')) return [...builds.values(), tree].filter(row => row.project_id === Number(params.get('project')));
  if (method === 'get' && graph && (path === buildPath || path === `${buildPath}status/`)) {
    if (graph !== tree) {
      const completed = Math.min(tree.blocks.length, Math.floor((Date.now() - Date.parse(graph.created_at)) / 2500));
      const finished = completed === tree.blocks.length;
      Object.assign(graph, { completed_blocks: completed, status: finished ? 'COMPLETED' : completed ? 'STREAMING' : 'RUNNING',
        current_stage: finished ? 'completed' : 'drafting', completed_at: finished ? today : null,
        blocks: tree.blocks.slice(0, completed), block_edges: tree.block_edges.filter(edge => edge.from_block <= completed && edge.to_block <= completed) });
    }
    return graph;
  }
  const blockProject = path.match(/^\/ai\/projects\/(\d+)\/block-conversations\/$/);
  if (blockProject && payload.learning_activity) return {
    conversation_id: `preview-motion-${blockProject[1]}-${payload.learning_activity.block_id}`, project_id: Number(blockProject[1]),
    title: payload.title, is_pinned: false, updated_at: today, message_count: 0, learning_activity: payload.learning_activity,
  };
  if (graph && path.startsWith(`${buildPath}atoms/`)) {
    const atom = Number(path.split('/')[4]);
    if (path.endsWith('/stage-signal/')) {
      if (payload.action === 'explore' && payload.block_id) stageProgress[payload.block_id] = { status: 'explored', completed_step_ids: [payload.block_id] };
      return { review_status: 'unscheduled', review_due_at: null, pitfalls: [] };
    }
    if (path.endsWith('/micro-lesson/')) return {
      exists: true, build: graph.id, atom, version: 1, difficulty_tier: 'L1', difficulty_label: '入门',
      is_source_grounded: false, hook_summary: topics[atom - 1]?.[1],
      pitfalls: ['票息和到期本金都属于现金流，计算现值时要把两项都算进去。'],
      citations: [{ alignment_id: 1, source_id: citation.source_id, project_source_id: citation.source_id,
        source_chunk_id: citation.chunk_id, heading_path: citation.heading, title: citation.source_title,
        source_kind: 'markdown', section_title: '', locator: citation.locator_label, quote: citation.quote,
        url: '', alignment_role: 'primary_textbook' }], status: 'ready',
    } satisfies AtomMicroLessonResponse;
  }
}
