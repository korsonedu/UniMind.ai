import { workspacePreview } from './workspacePreview';
import api from '@/lib/api';
import { useAuthStore } from '@/store/useAuthStore';
import { FEATURES } from '@/store/useInstitutionStore';
import { AxiosError } from 'axios';
import type { DashData } from '@/pages/course-center/types';
import type { Message } from '@/hooks/useAgentConversation';
import type { ConversationProject, ProjectSection } from '@/hooks/useConversationProjects';
import type { ProjectLearning } from '@/lib/projectLearning';
import { agentDemoScenes, buildDemoHistory, demoSceneForMessage } from './agentDemoFixtures';
import { motionProject, previewGraphBuilder, previewGraphProgress, projectSources, workbenchMotionPreview } from './workbenchMotionPreview';

if (!import.meta.env.DEV) throw new Error('Development fixtures only.');

// Use Vite's dev server URL so production asset processing leaves the fixture alone.
const demoVideoUrl = new URL(`${import.meta.env.BASE_URL}src/dev/fixtures/demo-knowledge.mp4`, location.origin).href;

// Local fixtures only. Never persist a preview identity or call a production API.
useAuthStore.persist.setOptions({ storage: { getItem: () => null, setItem: () => {}, removeItem: () => {} } });
useAuthStore.setState({ user: { id: 0, username: 'learner_demo', nickname: '小林', role: 'student', avatar_url: '', avatar_style: '', avatar_seed: 'learner_demo', bio: '', is_member: true, has_completed_initial_assessment: true, tour_dismissed_at: new Date().toISOString() }, token: null });
const date = (offset = 0) => { const value = new Date(); value.setDate(value.getDate() + offset); return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit' }).format(value); };
// 180 days, 128 active dates, and exactly 2,460 practice attempts.
const activeDayIndices = [...Array.from({ length: 110 }, (_, index) => Math.floor(index * 161 / 110)), ...Array.from({ length: 18 }, (_, index) => index + 162)];
const activeDays = activeDayIndices.map(index => date(index - 179));
const practiceWeights = activeDayIndices.map((_, index) => 13 + index % 13);
const practiceWeightTotal = practiceWeights.reduce((sum, value) => sum + value, 0);
const practiceCounts = practiceWeights.map(value => Math.floor(2460 * value / practiceWeightTotal));
practiceCounts[practiceCounts.length - 1] += 2460 - practiceCounts.reduce((sum, value) => sum + value, 0);
const heatmapDays = Array.from({ length: 180 }, (_, index) => ({ date: date(index - 179), count: practiceCounts[activeDayIndices.indexOf(index)] || 0 }));
let guest = new URLSearchParams(location.search).has('guest') || sessionStorage.getItem('unimind-preview-signed-out') === '1';
const workspaceRole = new URLSearchParams(location.search).get('workspace');
const role = workspaceRole === 'admin' ? 'teacher' : workspaceRole ? 'student' : sessionStorage.getItem('unimind-preview-role') || 'student';
if (workspaceRole) sessionStorage.setItem('unimind-preview-role', role);
if (new URLSearchParams(location.search).has('personal')) sessionStorage.setItem('unimind-preview-personal', new URLSearchParams(location.search).get('personal') === '1' ? '1' : '0');
const personalPreview = sessionStorage.getItem('unimind-preview-personal') === '1';
const blockedFeatures = new URLSearchParams(location.search).getAll('blocked');
const showMotionDemo = new URLSearchParams(location.search).has('motion');
const user = { ...useAuthStore.getState().user!, email: 'learner_demo@example.com', id: 1,
  role: (role === 'admin' ? 'admin' : 'student') as 'student' | 'admin',
  is_admin: role === 'admin' };
useAuthStore.setState({ user: guest ? null : user });
const kps = [{ id: 1, name: '金融学', description: '金融市场与货币政策', parent: null, level: 0, order: 0, questions_count: 24 }, { id: 2, name: '货币政策', description: '利率与货币政策传导', parent: 1, level: 1, order: 0, questions_count: 12 }];
kps.push(...['资金时间价值', '现金流折现', '债券定价', '收益率与期限结构', '风险溢价', '久期与利率风险'].map((name, index) => ({ id: index + 3, name, description: ['未来现金流的现值与终值', '折现率与现金流的关系', '固定收益证券的估值', '不同期限收益率的联系', '承担风险所要求的额外回报', '债券价格对收益率的敏感程度'][index], parent: 1, level: 1, order: index + 1, questions_count: 8 + index * 2 })));
const practiceQuestions = [
  { id: 101, text: '央行降低政策利率，通常会通过哪条路径影响实体经济？', q_type: 'objective', options: ['融资成本下降，消费与投资增加', '融资成本上升，消费与投资减少', '货币需求完全不变', '所有资产价格保持不变'], difficulty_level: 'normal', difficulty_level_display: '适当', difficulty: 1200, knowledge_point: 2, knowledge_point_detail: kps[1], is_favorite: false, is_mastered: false },
  { id: 102, text: '未来两年后收到 100 元，年利率为 5%。现值的计算式是？\n\n$$PV = \\frac{FV}{(1+r)^n}$$', q_type: 'objective', options: ['$100 / (1.05)^2$', '$100 \\times (1.05)^2$', '$100 / 1.10$', '$100 \\times 1.10$'], difficulty_level: 'hard', difficulty_level_display: '困难', difficulty: 1400, knowledge_point: 2, knowledge_point_detail: kps[1], is_favorite: false, is_mastered: false },
  { id: 103, text: '解释政策利率如何通过融资成本影响消费与投资，并说明一种可能阻碍传导的因素。', q_type: 'subjective', subjective_type: 'short', options: null, difficulty_level: 'hard', difficulty_level_display: '困难', difficulty: 1400, knowledge_point: 2, knowledge_point_detail: kps[1], is_favorite: false, is_mastered: false },
];
const bondQuestions = agentDemoScenes[3].tools[1].visual!.payload.questions as { id: number; text: string; q_type: string; options: string[]; kp_name: string }[];
bondQuestions.forEach(question => practiceQuestions.push({ ...question, difficulty_level: 'normal', difficulty_level_display: '适当', difficulty: 1200, knowledge_point: 2, knowledge_point_detail: kps[1], is_favorite: false, is_mastered: false }));
const submissions = new Map<string, { exam_id: number; answers: { position: number; answer: string }[] }>();
const createExam = (id: number, answers: { question_id: number; answer: string }[]) => {
  const results = answers.map((answer, index) => {
    const question = practiceQuestions.find(item => item.id === answer.question_id) || practiceQuestions[0];
    const correctAnswer = question.q_type === 'objective' ? question.options![0] : '10 年期债券通常更敏感，因为更远期的现金流受折现率变化影响更大，久期更长。';
    const correct = question.q_type === 'subjective' ? answer.answer.trim().length > 12 : answer.answer === correctAnswer || answer.answer === 'A';
    return { question_id: question.id, position: index + 1, status: 'graded', question_text: question.text, q_type: question.q_type, subjective_type: question.q_type === 'subjective' ? 'short' : '', options: question.options || [], user_answer: answer.answer, correct_answer: correctAnswer, analysis: question.id === 105 ? '将到期本金按市场收益率折现：1000 ÷ 1.05 ≈ 952.38 元。' : '债券的未来现金流保持不变时，收益率提高会使各期现金流现值下降。期限越长，利率风险通常越大。', feedback: correct ? '方向与理由都正确，注意始终区分票面利率和市场收益率。' : '请回到现金流折现关系，先确定现金流，再判断折现率改变的影响。', error_type: correct ? '' : 'concept', error_metadata: {}, score: correct ? 10 : 0, max_score: 10, is_correct: correct, kp_id: 2, kp_name: '债券定价', kp_code: 'FIN-02' };
  });
  const correctCount = results.filter(item => item.is_correct).length;
  return { id, kind: 'exam', title: '债券定价 · 随堂练习', status: 'completed', created_at: new Date().toISOString(), completed_at: new Date().toISOString(), total_questions: results.length, graded_count: results.length, failed_count: 0, pending_count: 0, total_score: correctCount * 10, max_score: results.length * 10, correct_count: correctCount, correct_rate: results.length ? Math.round(correctCount / results.length * 100) : 0, summary_text: '已完成逐题批改。巩固折现率与债券价格的关系，再尝试解释久期的作用。', kp_breakdown: [{ kp_id: 2, kp_name: '债券定价', correct_rate: results.length ? Math.round(correctCount / results.length * 100) : 0 }], href: `/tests/results/${id}`, results };
};
const examCorrectCounts = [17, 19, 21, 20, 23, 22, 25, 24, 26, 25, 27, 28];
const exams = examCorrectCounts.map((correctCount, index) => {
  const answers = Array.from({ length: 30 }, (_, position) => {
    const question = bondQuestions[position % bondQuestions.length];
    const correct = position * 7 % 30 < correctCount;
    return { question_id: question.id, answer: question.q_type === 'objective' ? question.options[correct ? 0 : 1] : correct ? '10 年期债券的价格更敏感，因为更远期现金流对折现率更敏感。' : '暂不确定' };
  });
  const exam = createExam(12 - index, answers);
  return { ...exam, title: `债券定价 · 第 ${index + 1} 轮巩固`, total_score: correctCount, max_score: 30, results: exam.results.map(result => ({ ...result, score: result.is_correct ? 1 : 0, max_score: 1 })), created_at: `${date(-1 - (11 - index) * 13)}T08:30:00Z`, completed_at: `${date(-1 - (11 - index) * 13)}T08:42:00Z` };
}).reverse();
const albums = ['金融学基础', '固定收益与投资', '公司金融', '经济学与分析方法'].map((name, index) => ({ id: index + 1, name }));
const courseTitles = ['金融市场与利率', '货币政策的传导', '风险与收益', '现金流折现与债券定价', '收益率曲线与期限结构', '久期与利率风险', '资本预算与投资决策', '资本结构与企业价值', '财务报表分析', '市场结构与定价', '宏观经济与政策组合', '统计推断与金融数据'];
const courseTopics = ['货币市场、资本市场与均衡利率', '政策利率、银行信贷与市场预期', '风险度量、分散投资与风险溢价', '票息、本金与到期收益率', '即期利率、远期利率与预期理论', '久期、凸性与债券价格敏感性', '净现值、内部收益率与项目现金流', '资本成本、融资决策与企业估值', '盈利能力、现金流与经营质量', '竞争结构、边际收益与价格决策', '总需求、总供给与政策传导', '估计、假设检验与回归分析'];
const completionDates = [12, 27, 43, 59, 76, 92].map(index => activeDays[index]);
const courses = courseTitles.map((title, index) => {
  const album = albums[Math.floor(index / 3)];
  const duration = 2700 + index % 4 * 420;
  const courseware = 'data:text/plain;charset=utf-8,' + encodeURIComponent(`${title} · 学习讲义\n\n学习目标：${courseTopics[index]}。\n\n一、概念与适用条件\n梳理核心定义，明确变量和假设。\n\n二、推导与例题\n先建立经济直觉，再完成公式推导与数值计算。\n\n三、复习清单\n用自己的话解释关键关系；独立完成例题；记录易混淆的概念。`);
  const references = 'data:text/plain;charset=utf-8,' + encodeURIComponent(`${title} · 课后练习与阅读提要\n\n1. 整理${courseTopics[index]}之间的逻辑关系。\n2. 改变例题中的一个条件，重新判断结论。\n3. 对照课程讲义，解释计算结果的经济含义。\n\n本资料为虚构演示账号的本地示例，不包含真实学员资料。`);
  return { id: index + 1, title, description: `围绕${courseTopics[index]}，结合概念讲解、推导和案例练习建立完整理解。`, subject_name: index < 9 ? '金融学' : '经济学', module: album.id, module_name: album.name, module_sort_order: album.id - 1, album, album_name: album.name, tags: [index < 9 ? '金融学' : '经济学', index < 3 ? '基础' : '进阶'], courseware, reference_materials: references, knowledge_points: [index % 7 + 2], video_file: demoVideoUrl, cover_image: '', created_at: `${date(-179 + index * 7)}T01:00:00Z`, knowledge_point: index % 7 + 2, video_url: '', thumbnail: '', duration, sort_order: index, materials: [], progress: index < 6 ? { last_position: duration, is_finished: true, updated_at: `${completionDates[index]}T09:20:00Z` } : index < 9 ? { last_position: Math.round(duration * [.63, .32, .18][index - 6]), is_finished: false, updated_at: `${date(-1 - (index - 6) * 2)}T10:15:00Z` } : null };
});
const articles = [{ id: 1, title: '理解货币政策的传导', content: '<p>从政策利率、融资成本与消费投资三个环节理解货币政策。</p>', summary: '政策利率如何影响经济活动', tags: ['金融学'], author_display_name: 'UniMind', created_at: date(-2), updated_at: date(-1), view_count: 36 }];
const notifications = [{ id: 1, ntype: 'exam', title: '你的随堂练习已完成批改', content: '债券定价 · 3 道题，打开查看逐题复盘与下一步建议。', link: '/tests/results/1', is_read: false, created_at: `${date()}T07:30:00Z` }];
const watchLater: { course: number; created_at: string }[] = [8, 10, 11, 12].map((course, index) => ({ course, created_at: `${date(-index - 1)}T08:00:00Z` }));
const courseActivity = activeDays.map((day, index) => {
  const completed = completionDates.indexOf(day);
  return { date: day, course: completed >= 0 ? completed + 1 : index < 110 ? index % 6 + 1 : index % 3 + 7, watched_seconds: 900 + index * 317 % 1700, completions: completed >= 0 ? 1 : 0 };
});
const dashboard: DashData = {
  stats: { streak_days: 18, weekly_activity: heatmapDays.slice(-7).reduce((sum, day) => sum + day.count, 0), accuracy: 82, total_attempted: 2460, attempted_questions: 1280, total_attempts: 2460, last_accuracy: 82, lifetime_accuracy: 79.5, has_attempts: true, is_new_user: new URLSearchParams(location.search).has('new'), today_checked_in: true, checkin_streak: 18, checkin_history: heatmapDays.map(day => ({ date: day.date, checked_in: day.count > 0 })),
    heatmap_days: heatmapDays,
  }, reviews: { due_count: 8 }, exams: exams.map(exam => ({ id: exam.id, total_score: exam.total_score, max_score: exam.max_score, percentage: exam.correct_rate, created_at: exam.created_at })),
};
let history: Message[] = buildDemoHistory(date());
const archivedConversations = [
  ['净现值与内部收益率', '为什么净现值和内部收益率有时会给出不同结论？', '先比较项目规模和现金流发生的时间。互斥项目需要比较创造的价值；出现多个符号变化时，内部收益率还可能不唯一。', -2],
  ['资本成本复习', '帮我整理一下加权平均资本成本的计算步骤。', '先区分权益和债务融资，再按市场价值确定权重；债务成本需要考虑税盾。最后核对折现率和现金流口径是否一致。', -8],
  ['上月学习复盘', '回顾一下我上个月的学习情况。', '你完成了固定收益专题的课程，现金流折现更稳定了。接下来继续巩固久期，并把估值思路迁移到公司金融。', -25],
  ['收益率曲线的直觉', '向上倾斜的收益率曲线说明什么？', '可以结合未来短期利率预期和期限溢价理解。先把不同期限的收益率放在同一张图上，再区分预期与风险补偿。', -51],
  ['货币政策的预期渠道', '为什么政策宣布之后，市场会在政策落地前变化？', '资产价格反映对未来现金流和折现率的预期。政策改变预期时，交易和定价就可能先发生变化。', -93],
  ['建立金融学复习路径', '我想系统复习金融学，应该从哪里开始？', '从资金时间价值开始，接着理解金融市场与利率，再进入固定收益和公司金融。每完成一章，结合课程讲义做一次回忆和练习。', -173],
] as const;
history.push(...archivedConversations.flatMap((entry, index): Message[] => {
  const base = { conversation_id: `demo-archive-${index}`, conversation_title: entry[0], timestamp: `${date(entry[3])}T08:00:00Z` };
  return [{ ...base, id: 2000 + index * 2, role: 'user', content: entry[1] }, { ...base, id: 2001 + index * 2, role: 'assistant', content: entry[2] }];
}));
const projectFixtures: {
  projects: (ConversationProject & { planning_enabled?: boolean })[];
  sections: ProjectSection[];
  assignments: Record<string, number | null>;
} = JSON.parse(sessionStorage.getItem('unimind-preview-demo-projects') || JSON.stringify({
  projects: [
    { id: 1, name: '金融学系统复习', instructions: '从已有练习记录出发，连接时间价值、固定收益与货币政策。' },
    { id: 2, name: '公司金融专题', instructions: '结合课程进度，巩固资本预算、资本成本与企业价值。' },
  ],
  assignments: { 'demo-plan': 1, 'demo-bond': 1, 'demo-map': 1, 'demo-practice': 1, 'demo-archive-0': 2, 'demo-archive-1': 2 },
}));
projectFixtures.sections ??= [];
for (const project of projectFixtures.projects) project.section_id ??= null;
const cardInteractions: { id: number; card_action_url: string; completed: boolean }[] = [];
const saveProjects = () => sessionStorage.setItem('unimind-preview-demo-projects', JSON.stringify(projectFixtures));
const previewKnowledge = {
  version_id: 1, revision: 1, title: '债券定价知识地图', builder: previewGraphBuilder,
  nodes: [
    { id: 'pv', ...(previewGraphProgress && { builder_block_ids: [1], learning_status: 'supported' as const }), title: '现金流折现', prerequisites: [], outcome: '把未来各期现金流折算为同一时点的价值。' },
    { id: 'price', ...(previewGraphProgress && { builder_block_ids: [2], learning_status: 'review' as const }), title: '债券定价', prerequisites: ['pv'], outcome: '根据票息、面值和到期收益率计算债券价格。' },
    { id: 'duration', ...(previewGraphProgress && { builder_block_ids: [4], learning_status: 'recheck' as const }), title: '久期与利率风险', prerequisites: ['price'], outcome: '比较不同债券价格对收益率变化的敏感程度。' },
  ].map(node => ({ ...node, citation: { resource_id: 1, revision: 1, quote: node.outcome, url: '', title: '金融学复习资料', read_at: '' } })),
};
const conversationFixtures: Record<string, { title: string; is_pinned: boolean }> = JSON.parse(sessionStorage.getItem('unimind-preview-demo-conversations') || '{}');
const deletedConversationsKey = 'unimind-preview-deleted-conversations';
const deletedConversations = new Set<string>(JSON.parse(sessionStorage.getItem(deletedConversationsKey) || '[]'));
const previewGrants: { id: number; name: string; can_write: boolean; share_notes: boolean; expires_at: string | null; last_used_at: null }[] = [];
const previewMcpServers = [{
  id: 1, name: '本地演示工具', slug: 'preview', url: 'https://example.invalid/mcp', auth_type: 'none',
  auth_header_name: '', has_secret: false, enabled: true, allow_write_tools: false, tool_count: 0,
  tools: [] as { name: string; namespaced_name: string; description: string; read_only: boolean }[], last_synced_at: null as string | null, last_error: '',
}];
history = history.filter(message => !deletedConversations.has(message.conversation_id!)).map(message => ({ ...message, conversation_project: projectFixtures.assignments[message.conversation_id!] ?? null, conversation_title: conversationFixtures[message.conversation_id!]?.title || message.conversation_title, conversation_pinned: conversationFixtures[message.conversation_id!]?.is_pinned || false }));
function removePreviewConversations(ids: string[]) {
  for (const id of ids) {
    deletedConversations.add(id);
    delete projectFixtures.assignments[id];
  }
  history = history.filter(message => !deletedConversations.has(message.conversation_id!));
  sessionStorage.setItem(deletedConversationsKey, JSON.stringify([...deletedConversations]));
  saveProjects();
}
api.defaults.adapter = async config => {
  let data: unknown = {};
  const payload = typeof config.data === 'string' ? JSON.parse(config.data || '{}') : config.data;
  const url = new URL(config.url || '', location.origin);
  const path = url.pathname;
  if (config.headers.get('X-UniMind-Workspace') === 'personal' && path === '/quizzes/questions/') {
    return { data: [], status: 200, statusText: 'OK', headers: {}, config };
  }
  if (path.startsWith('/users/workspace/')) {
    if (path === '/users/workspace/courses/' && config.method === 'post' && config.onUploadProgress) {
      for (const progress of [0.25, 0.7, 1]) {
        await new Promise(resolve => setTimeout(resolve, 220));
        config.onUploadProgress({ progress, loaded: progress * 100, total: 100, bytes: 0, lengthComputable: true, upload: true });
      }
    }
    try {
      const result = workspacePreview(path, config.method, payload);
      return { data: result, status: 200, statusText: 'OK', headers: {}, config };
    } catch (error) {
      throw new AxiosError('Workspace preview', 'WORKSPACE_PREVIEW', config, undefined, { data: { detail: error instanceof Error ? error.message : '操作失败' }, status: 400, statusText: 'Bad Request', headers: {}, config });
    }
  }
  const params = new URLSearchParams(url.search);
  Object.entries(config.params || {}).forEach(([key, value]) => params.set(key, String(value)));
  if (showMotionDemo || (personalPreview && path.startsWith('/notes/items/')) || /^\/ai\/projects\/\d+\/(sources|block-conversations)\//.test(path) || path.startsWith('/knowledge-builder/')
    || (path === '/courses/' && params.has('workbench_project'))) {
    const demo = await workbenchMotionPreview(path, config.method, params, payload, config.onUploadProgress);
    if (demo !== undefined) return { data: structuredClone(demo), status: 200, statusText: 'OK', headers: {}, config };
  }
  const projectRead = config.method === 'get' && path.match(/^\/ai\/projects\/(\d+)\/(learning(?:\/tasks|\/knowledge)?|sources|studio|notes)\/$/);
  if (projectRead) {
    const project = projectFixtures.projects.find(item => item.id === Number(projectRead[1]));
    if (project) {
      switch (projectRead[2]) {
        case 'learning': data = {
          project_id: project.id, name: project.name, instructions: project.instructions, revision: 0,
          conversation_id: null, server_time: new Date().toISOString(), planning_enabled: !!project.planning_enabled, reminders_enabled: false,
          status: 'preparing', plan: {}, resources: [], current_stage: '', feedback: '', next_action: '', pending_plan: {},
          followup_at: null, followup_text: '', resume_at: null, events: [],
          stage_progress: project.id === 1 ? previewGraphProgress : undefined,
          knowledge: project.id === 1 ? { ...previewKnowledge, algorithm: 'preview', path: null, recommendations: [] } : undefined,
        } satisfies ProjectLearning; break;
        case 'learning/tasks': data = { tasks: [] }; break;
        case 'learning/knowledge': data = params.has('version_id') ? previewKnowledge : {
          maps: project.id === 1 ? [{ id: 1, title: previewKnowledge.title, versions: [{ id: 1, revision: 1 }] }] : [],
        }; break;
        case 'studio': data = { artifacts: [] }; break;
        case 'notes': data = { notes: [] }; break;
      }
      return { data, status: 200, statusText: 'OK', headers: {}, config };
    }
  }
  switch (path) {
    case '/users/logout/': guest = true; sessionStorage.setItem('unimind-preview-signed-out', '1'); data = { status: 'ok' }; break;
    case '/users/me/': if (guest) throw new AxiosError('Guest preview', 'PREVIEW_GUEST', config, undefined, { data: {}, status: 401, statusText: 'Unauthorized', headers: {}, config }); data = user; break;
    case '/users/me/update/':
      await new Promise(resolve => setTimeout(resolve, 600));
      Object.assign(user, { nickname: payload.nickname, bio: payload.bio, avatar_style: payload.avatar_style, avatar_seed: payload.avatar_seed });
      data = { ...user };
      break;
    case '/users/learning/access/': data = { is_course_student: !personalPreview, ai_usage: { used: 12, limit: 100, remaining: 88, base_remaining: 88, addon_remaining: 0, configured: true, unlimited: false, resets_at: `${date(7)}T00:00:00+08:00` }, addons: [] }; break;
    case '/ai/card-interactions/': if (config.method === 'post') cardInteractions.push({ id: Date.now(), ...payload }); data = { interactions: cardInteractions }; break;
    case '/users/me/learning-sessions/': data = { id: payload?.session_id || 'preview-session', ...payload }; break;
    case '/notes/references/': data = { note_ids: [] }; break;
    case '/notes/notebooks/': data = []; break;
    case '/ai/bots/': data = [{ id: 1, name: '小宇', bot_type: 'planner', avatar: null }]; break;
    case '/ai/history/': data = params.has('conversation_id') ? history.filter(message => message.conversation_id === params.get('conversation_id')) : history; break;
    case '/ai/project-sections/':
      if (config.method === 'post') {
        const section = { id: Date.now(), name: payload.name };
        projectFixtures.sections.push(section);
        saveProjects();
        data = section;
      } else data = projectFixtures.sections;
      break;
    case '/ai/projects/': if (config.method === 'post') { const project = { id: Date.now(), name: payload.name, section_id: payload.section_id ?? null, instructions: payload.instructions || '', planning_enabled: payload.planning_enabled === true }; projectFixtures.projects.push(project); saveProjects(); data = project; } else data = showMotionDemo ? [...projectFixtures.projects, motionProject] : projectFixtures.projects; break;
    case '/ai/dashboard/': data = dashboard; break;
    case '/users/me/checkin/': data = { created: !dashboard.stats.today_checked_in }; if (!dashboard.stats.today_checked_in) dashboard.stats.checkin_streak++; dashboard.stats.today_checked_in = true; break;
    case '/ai/delete-conversation/': removePreviewConversations([payload.conversation_id]); break;
    case '/ai/messages/delete/': history = history.filter(message => !payload.message_ids.includes(message.id)); break;
    case '/ai/feedback/': history = history.map(message => message.id === payload.message_id ? { ...message, feedback: payload.feedback } : message); break;
    case '/csrf/': data = { csrf_token: 'local-preview' }; break;
    case '/users/institution/me/features/': data = { features: [...Object.values(FEATURES), 'learning.memory.connectors'].filter(feature => !blockedFeatures.includes(feature)), is_platform_admin: false, has_course_catalog: !personalPreview }; break;
    case '/notifications/unread-count/': data = { unread_count: notifications.filter(item => !item.is_read).length }; break;
    case '/notifications/': data = notifications; break;
    case '/notifications/read/': {
      if (showMotionDemo) await new Promise(resolve => setTimeout(resolve, 550));
      notifications.forEach(item => { item.is_read = true; });
      break;
    }
    case '/notifications/clear/': notifications.splice(0); break;
    case '/courses/tags/': data = [...new Set(courses.flatMap(course => course.tags))].map(name => ({ name, count: courses.filter(course => course.tags.includes(name)).length })); break;
    case '/courses/learning-progress/': data = courses.filter(c => c.progress).map(c => ({ course: c.id, ...c.progress, duration: c.duration })); break;
    case '/courses/learning-activity/': data = { today: date(), tracking_started_at: date(-179), days: courseActivity, totals: courses.map(item => ({ course: item.id, watched_seconds: courseActivity.filter(day => day.course === item.id).reduce((sum, day) => sum + day.watched_seconds, 0), completions: courseActivity.filter(day => day.course === item.id).reduce((sum, day) => sum + day.completions, 0) })) }; break;
    case '/courses/watch-later/': data = watchLater; break;
    case '/courses/albums/': data = albums; break;
    case '/courses/': {
      const filtered = courses.filter(course => (!params.get('search') || course.title.includes(params.get('search')!)) && (params.get('saved') !== '1' || watchLater.some(item => item.course === course.id)));
      data = params.has('page_size') ? { items: filtered, total_pages: 1, count: filtered.length } : filtered; break;
    }
    case '/quizzes/knowledge-points/': data = kps; break;
    case '/quizzes/stats/': data = { review_goal: 8, new_questions: 10, at_risk_count: 3, recommended_questions: 18, estimated_minutes: 20, weak_focus_count: 2 }; break;
    case '/quizzes/questions/': {
      const ids = params.get('ids')?.split(',').map(Number);
      let questions = ids ? ids.flatMap(id => practiceQuestions.filter(question => question.id === id)) : practiceQuestions;
      if (params.get('difficulty_level')) questions = questions.filter(question => question.difficulty_level === params.get('difficulty_level'));
      if (params.get('sub_ids') && !params.get('sub_ids')!.split(',').some(id => ['1', '2'].includes(id))) questions = [];
      data = questions.slice(0, Number(params.get('limit') || questions.length)); break;
    }
    case '/quizzes/favorite/toggle/': { const question = practiceQuestions.find(question => question.id === payload.question_id)!; question.is_favorite = !question.is_favorite; data = { is_favorite: question.is_favorite }; break; }
    case '/quizzes/mastered/toggle/': { const question = practiceQuestions.find(question => question.id === payload.question_id)!; question.is_mastered = !question.is_mastered; data = { is_mastered: question.is_mastered }; break; }
    case '/quizzes/submit-exam/': {
      if (showMotionDemo) await new Promise(resolve => setTimeout(resolve, 750));
      const exam = createExam(Date.now(), payload.answers || []);
      if (payload.submission_id) submissions.set(payload.submission_id, { exam_id: exam.id,
        answers: exam.results.map(row => ({ position: row.position, answer: row.user_answer })) });
      exams.unshift(exam); data = { exam_id: exam.id, status: exam.status, href: exam.href }; break; }
    case '/quizzes/exams/': data = { items: exams }; break;
    case '/quizzes/wrong-questions/insights/': data = { overview: { wrong_questions: 2, wrong_attempts: 5 }, recommended_drills: [{ drill_type: 'cause', drill_key: 'concept', drill_label: '概念理解', question_count: 2, question_ids: [103, 101], recommended_questions: 2 }, { drill_type: 'knowledge_point', drill_key: '2', drill_label: '货币政策', question_count: 2, question_ids: [103, 101], recommended_questions: 2 }], cause_breakdown: [{ cause_key: 'concept', cause_label: '概念理解', question_count: 2, wrong_attempts: 5, ratio: 1 }], knowledge_point_breakdown: [{ knowledge_point_id: 2, knowledge_point_name: '货币政策', question_count: 2, avg_wrong_count: 2.5 }] }; break;
    case '/payments/orders/': data = []; break;
    case '/payments/referral/': data = { url: `${location.origin}/register?ref=PREVIEW&preview=1&guest=1` }; break;
    case '/payments/referral/validate/': data = { valid: params.get('code') === 'PREVIEW' }; break;
    default:
      if (/^\/notifications\/read\/\d+\/$/.test(path)) { const notification = notifications.find(item => item.id === Number(path.split('/')[3])); if (notification) notification.is_read = true; }
      else if (/^\/ai\/messages\/\d+\/$/.test(path) && config.method === 'delete') {
        history = history.filter(message => message.id !== Number(path.split('/')[3]));
      }
      else if (path === '/ai/learning-memory/grants/' && config.method === 'get') data = [...previewGrants];
      else if (path === '/ai/learning-memory/grants/' && config.method === 'post') {
        await new Promise(resolve => setTimeout(resolve, 600));
        const id = Date.now();
        previewGrants.push({ id, name: payload.name, can_write: payload.can_write, share_notes: payload.share_notes,
          expires_at: payload.expires_in_days == null ? null : date(payload.expires_in_days), last_used_at: null });
        data = { token: 'demo_unimind_local_preview_only_not_a_credential' };
      }
      else if (/^\/ai\/learning-memory\/grants\/\d+\/$/.test(path) && config.method === 'delete') {
        const index = previewGrants.findIndex(grant => grant.id === Number(path.split('/')[4]));
        if (index !== -1) previewGrants.splice(index, 1);
      }
      else if (path === '/ai/mcp-servers/' && config.method === 'get') data = { servers: previewMcpServers.map(server => ({ ...server })), presets: [] };
      else if (path === '/ai/mcp-servers/' && config.method === 'post') {
        await new Promise(resolve => setTimeout(resolve, 550));
        const id = Date.now();
        const server = { id, name: payload.name, slug: `preview-${id}`, url: payload.url, auth_type: payload.auth_type,
          auth_header_name: payload.auth_header_name, has_secret: !!payload.auth_secret, enabled: true,
          allow_write_tools: !!payload.allow_write_tools, tool_count: 0, tools: [], last_synced_at: null, last_error: '' };
        previewMcpServers.push(server);
        data = server;
      }
      else if (/^\/ai\/mcp-servers\/\d+\/sync\/$/.test(path) && config.method === 'post') {
        await new Promise(resolve => setTimeout(resolve, 650));
        Object.assign(previewMcpServers.find(server => server.id === Number(path.split('/')[3])) ?? {}, {
          tool_count: 1, last_synced_at: new Date().toISOString(),
          tools: [{ name: 'lookup', namespaced_name: 'preview_lookup', description: '本地示例', read_only: true }],
        });
      }
      else if (/^\/ai\/mcp-servers\/\d+\/$/.test(path)) {
        const index = previewMcpServers.findIndex(server => server.id === Number(path.split('/')[3]));
        if (index >= 0 && config.method === 'patch') Object.assign(previewMcpServers[index], payload);
        if (index >= 0 && config.method === 'delete') previewMcpServers.splice(index, 1);
      }
      else if (config.method === 'get' && path === '/knowledge-builder/') data = [];
      else if (config.method === 'get' && path === '/ai/conversations/' && params.get('block_bound') === '1') {
        const mapChat = history.find(message => message.conversation_id === 'demo-map');
        data = mapChat?.conversation_project === 1 ? [{
          conversation_id: mapChat.conversation_id, project_id: mapChat.conversation_project,
          title: mapChat.conversation_title, is_pinned: mapChat.conversation_pinned, updated_at: mapChat.timestamp,
          learning_activity: { block_id: 2, version_id: previewKnowledge.version_id },
        }] : [];
      }
      else if (path.startsWith('/quizzes/submissions/')) data = submissions.get(path.split('/')[3]) ?? null;
      else if (/^\/quizzes\/exams\/\d+\/(status\/|retry\/)?$/.test(path)) data = exams.find(exam => exam.id === Number(path.split('/')[3])) || exams[0];
      else if (/^\/ai\/conversations\/[^/]+\/$/.test(path)) {
        const id = path.split('/')[3];
        const existing = history.find(message => message.conversation_id === id);
        const metadata = { ...(conversationFixtures[id] || { title: existing?.conversation_title || '', is_pinned: existing?.conversation_pinned || false }), ...payload };
        conversationFixtures[id] = { title: metadata.title, is_pinned: metadata.is_pinned };
        if ('project_id' in payload) projectFixtures.assignments[id] = payload.project_id;
        data = { conversation_id: id, title: metadata.title, is_pinned: metadata.is_pinned, project_id: projectFixtures.assignments[id] ?? null };
        history = history.map(message => message.conversation_id === id ? { ...message, conversation_title: metadata.title, conversation_pinned: metadata.is_pinned, conversation_project: projectFixtures.assignments[id] ?? null } : message);
        sessionStorage.setItem('unimind-preview-demo-conversations', JSON.stringify(conversationFixtures));
        saveProjects();
      }
      else if (/^\/ai\/project-sections\/\d+\/$/.test(path)) {
        const id = Number(path.split('/')[3]);
        if (config.method === 'delete') {
          projectFixtures.sections = projectFixtures.sections.filter(section => section.id !== id);
          for (const project of projectFixtures.projects) if (project.section_id === id) project.section_id = null;
        } else {
          const section = projectFixtures.sections.find(section => section.id === id)!;
          section.name = payload.name;
          data = section;
        }
        saveProjects();
      }
      else if (/^\/ai\/projects\/\d+\/$/.test(path)) {
        const id = Number(path.split('/')[3]);
        if (config.method === 'delete') {
          projectFixtures.projects = projectFixtures.projects.filter(project => project.id !== id);
          removePreviewConversations(Object.keys(projectFixtures.assignments).filter(key => projectFixtures.assignments[key] === id));
        } else {
          const project = projectFixtures.projects.find(project => project.id === id)!;
          data = Object.assign(project, payload);
          saveProjects();
        }
      }
      else if (/^\/courses\/\d+\/outline\/$/.test(path)) data = { status: 'completed', items: ['课程导入', '利率的基本含义', '名义利率与实际利率', '资金的时间价值', '债券价格与收益率', '期限结构', '风险溢价', '政策利率', '金融市场的联系', '案例讨论', '本节回顾', '思考与练习'].map((title, index) => ({ index, title, timestamp: index * 90, description: index === 0 ? '从一笔未来现金流出发，理解债券估值的思路。' : '' })) };
      else if (/^\/courses\/\d+\/transcript\/$/.test(path)) data = { status: 'completed', segments: [{ start: 0, end: 90, text: '债券的价格取决于未来现金流及其折现率。市场收益率上升时，现金流的现值会下降。' }], full_text: '债券的价格取决于未来现金流及其折现率。市场收益率上升时，现金流的现值会下降。' };
      else if (/^\/courses\/\d+\/progress\/$/.test(path)) data = { status: 'ok' };
      else if (/^\/courses\/\d+\/$/.test(path)) data = { ...courses.find(c => c.id === Number(path.split('/')[2])), video_file: demoVideoUrl, ai_outline_enabled: true };
      else if (/^\/courses\/\d+\/watch-later\/$/.test(path)) { const course = Number(path.split('/')[2]); if (config.method === 'delete') { const index = watchLater.findIndex(item => item.course === course); if (index >= 0) watchLater.splice(index, 1); } else { const item = { course, created_at: new Date().toISOString() }; if (!watchLater.some(item => item.course === course)) watchLater.push(item); data = item; } }
      else if (/^\/courses\/albums\/\d+\/courses\/$/.test(path)) data = courses.filter(course => course.album.id === Number(path.split('/')[3]));
      else if (/^\/articles\/\d+\/$/.test(path)) data = articles[0];
      else throw new AxiosError('此操作需要连接真实后端', 'PREVIEW_UNAVAILABLE', config, undefined, { data: { detail: '此操作需要连接真实后端' }, status: 501, statusText: 'Preview', headers: {}, config });
  }
  return { data: structuredClone(data), status: 200, statusText: 'OK', headers: {}, config };
};
let failPreviewSend = showMotionDemo && new URLSearchParams(location.search).has('motionSendFail');
const realFetch = window.fetch.bind(window);
window.fetch = async (input, init) => {
  const url = new URL(input instanceof Request ? input.url : String(input), location.href);
  if (url.pathname === '/api/ai/chat/stream/') {
    if (failPreviewSend) {
      failPreviewSend = false;
      return Response.json({ detail: '演示：本次发送失败。' }, { status: 503 });
    }
    const payload = JSON.parse(String(init?.body || '{}'));
    if (!(payload.conversation_id in projectFixtures.assignments)) projectFixtures.assignments[payload.conversation_id] = payload.project_id ?? null;
    saveProjects();
    const message = String(payload.message || '');
    const block = payload.learning_activity?.block_id;
    const practice = payload.workbench_source_ids?.length && block >= 1 && block <= 4 &&
      /针对这个知识块的练习题|one practice question on this block/.test(message);
    let scene = demoSceneForMessage(message);
    const runId = crypto.randomUUID();
    if (practice) {
      const question = bondQuestions[block === 4 ? 2 : block === 3 ? 0 : 1];
      const title = message.match(/「(.+?)」/)?.[1] || question.kp_name;
      const tool = agentDemoScenes[3].tools[1];
      const explanation = [
        '把一年后的 105 元看成一笔到期现金流。如果今天投入 100 元，年收益率是 5%，一年后正好能拿到 105 元，所以这笔钱今天值 100 元。',
        '按讲义中的例子，到期收到的 105 元包含 100 元本金和 5 元票息。若市场收益率为 8%，今天的价格就是 105 ÷ 1.08，约为 97.22 元。',
        '以讲义中的 105 元到期现金流为例，收益率是 5% 时，现值为 100 元。收益率升到 8%，现值降到约 97.22 元。未来收的钱没变，今天愿意付的价格却降低了。',
        '把讲义里的每笔现金流分别折现。越晚收到的钱，折现次数越多，对收益率变化也越敏感。久期把这种敏感程度汇总到一起。',
      ][block - 1];
      scene = { ...scene, answer: explanation, tools: [{ ...tool, summary: '已选取 1 道针对性练习', visual: { type: 'practice_quiz',
        payload: { title, practice_id: runId, questions: [question] } } }] };
    }
    const answer = scene.answer;
    const visuals = scene.tools.flatMap(tool => tool.visual ? [tool.visual] : []);
    const messageId = Date.now();
    const conversationId = payload.conversation_id || runId;
    const title = conversationFixtures[conversationId]?.title || history.find(message => message.conversation_id === conversationId)?.conversation_title || scene.title;
    const base = { timestamp: new Date().toISOString(), conversation_id: conversationId, conversation_project: projectFixtures.assignments[conversationId], conversation_title: title, conversation_pinned: conversationFixtures[conversationId]?.is_pinned || false };
    const attachments = projectSources.get(Number(payload.project_id ?? base.conversation_project))
      ?.filter(source => payload.workbench_source_ids?.includes(source.id))
      .map(({ id, title, source_type }) => ({ id, title, source_type }));
    const metadata = attachments?.length ? { workbench_attachments: attachments } : {};
    history.push({ ...base, id: messageId, role: 'user', content: payload.message, metadata });
    const events: object[] = [{ type: 'user_message', message_id: messageId, metadata }];
    scene.tools.forEach((tool, index) => {
      const step = { type: 'step', run_id: runId, call_id: `${runId}-${index}`, round: index + 1, name: tool.name, label: tool.label };
      const summary = scene.id === 'demo-summary' && attachments?.length ? `已选取 ${attachments.length} 份资料` : tool.summary;
      events.push({ ...step, status: 'queued' }, { ...step, status: 'running' }, { ...step, status: 'succeeded', duration_ms: 280 + index * 90, result_summary: summary, ...(tool.visual ? { visual: tool.visual } : {}) });
    });
    const chunks = answer.match(/.{1,16}|\n/g) || [];
    chunks.forEach(delta => events.push({ type: 'text_delta', run_id: runId, delta }));
    events.push({ done: true, run_id: runId, full_content: answer, conversation_title: title, message_id: messageId + 1, metadata: { all_visuals: visuals } });
    let eventIndex = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        const stop = () => { if (stopped) return; stopped = true; clearTimeout(timer); init?.signal?.removeEventListener('abort', stop); controller.close(); };
        if (init?.signal?.aborted) { stop(); return; }
        init?.signal?.addEventListener('abort', stop, { once: true });
        const next = () => {
          if (stopped) return;
          controller.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(events[eventIndex++])}\n\n`));
          if (eventIndex >= events.length) {
            history.push({ ...base, id: messageId + 1, role: 'assistant', content: answer, metadata: { all_visuals: visuals } });
            stop();
          } else timer = setTimeout(next, eventIndex <= scene.tools.length * 3 ? 120 : 24);
        };
        next();
      },
      cancel() { stopped = true; clearTimeout(timer); },
    });
    return new Response(stream, { headers: { 'Content-Type': 'text/event-stream' } });
  }
  if (url.pathname === '/api/users/me/learning-sessions/') return Response.json({ saved: true });
  if (url.pathname.startsWith('/api/')) return new Response('{}', { status: 404 });
  return realFetch(input, init);
};
