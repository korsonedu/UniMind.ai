import assert from 'node:assert/strict';
import test from 'node:test';
import { createServer } from 'vite';

globalThis.sessionStorage = { getItem: () => null };
globalThis.document = { querySelectorAll: () => [], querySelector: () => null, documentElement: {} };
globalThis.window = { addEventListener() {} };
globalThis.localStorage = { getItem: () => 'zh-CN' };
const server = await createServer({ server: { middlewareMode: true, hmr: false }, optimizeDeps: { noDiscovery: true } });

try {
  const {
    buildXiaoYuQuestionPrompt, examAnswers, filterQuestions, formatExamDuration, formatQuestionAnswer,
    normalizeDraft, questionProgressStats,
  } = await server.ssrLoadModule('/src/components/workbench/qbank/questionBankPractice.ts');
  const { sourceTypeLabel, sourceUnitLabel } = await server.ssrLoadModule('/src/components/workbench/workbenchSourcePresentation.ts');

  const items = [
    { id: 'a', question_type: 'single_choice', progress: { is_correct: true, attempt_count: 2, wrong_count: 1, is_favorite: false } },
    { id: 'b', question_type: 'multiple_choice', progress: { is_correct: false, attempt_count: 1, is_favorite: true } },
    { id: 'c', question_type: 'true_false', progress: { is_correct: null, attempt_count: 0, is_favorite: true } },
    { id: 'd', question_type: 'subjective', progress: { is_correct: null, attempt_count: 1, is_favorite: false } },
  ];
  const ids = value => value.map(item => item.id);

  await test('题型可叠加在练习筛选上，未判定的已提交题不算未做', () => {
    assert.deepEqual(ids(filterQuestions(items, 'all', '')), ['a', 'b', 'c', 'd']);
    assert.deepEqual(ids(filterQuestions(items, 'unanswered', '')), ['c']);
    assert.deepEqual(ids(filterQuestions(items, 'wrong', '')), ['b']);
    assert.deepEqual(ids(filterQuestions(items, 'favorite', 'true_false')), ['c']);
    assert.deepEqual(ids(filterQuestions(items, 'wrong', 'single_choice')), []);
  });

  await test('统计与题库汇总一致，答题数按提交过的题目计，错题按最新判定计', () => {
    assert.deepEqual(questionProgressStats(items), { total: 4, answered: 3, correct: 1, wrong: 1, favorites: 2, accuracy: 33 });
    assert.deepEqual(questionProgressStats([]), { total: 0, answered: 0, correct: 0, wrong: 0, favorites: 0, accuracy: 0 });
  });

  await test('判断题、多选题、填空题和空答案的显示格式', () => {
    assert.equal(formatQuestionAnswer('T', 'true_false'), '正确 (T)');
    assert.equal(formatQuestionAnswer('F', 'true_false'), '错误 (F)');
    assert.equal(formatQuestionAnswer(['A', 'D'], 'multiple_choice'), 'A、D');
    assert.equal(formatQuestionAnswer(['第一空', '', '第三空'], 'fill_blank'), '第一空 / — / 第三空');
    assert.equal(formatQuestionAnswer(null, 'subjective'), '');
    assert.equal(formatExamDuration(3665), '61:05');
  });

  await test('模考只发送有效草稿，保留中间的空白填空位', () => {
    assert.equal(normalizeDraft([' ', '']), null);
    assert.deepEqual(examAnswers(items, { a: ' A ', b: [' A ', 'B'], c: '  ', d: null, deleted: 'C' }), [
      { item_id: 'a', answer: 'A' }, { item_id: 'b', answer: ['A', 'B'] },
    ]);
    assert.deepEqual(examAnswers([{ id: 'fill' }], { fill: [' ', ' 现金流 ', '利润'] }), [
      { item_id: 'fill', answer: ['', '现金流', '利润'] },
    ]);
  });

  await test('问小宇保留材料、公式、题干及用户与原卷答案', () => {
    const item = {
      question_type: 'multiple_choice', material_stem: '阅读案例。', prompt: '计算 $x^2$。',
      options: [{ key: 'A', text: '四' }, { key: 'B', text: '九' }], correct_answer: ['A', 'B'],
    };
    const prompt = buildXiaoYuQuestionPrompt(item, ['B']);
    assert.match(prompt, /逐步讲解/);
    assert.match(prompt, /【材料】\n阅读案例。\n\n【题干】\n计算 \$x\^2\$。/);
    assert.match(prompt, /【选项】\nA\. 四\nB\. 九/);
    assert.match(prompt, /【我的答案】\nB\n\n【原卷答案】\nA、B$/);

    const noOfficial = buildXiaoYuQuestionPrompt({ ...item, options: [], correct_answer: null }, null);
    assert.match(noOfficial, /【我的答案】\n未作答$/);
    assert.doesNotMatch(noOfficial, /【原卷答案】|【选项】/);
    assert.match(buildXiaoYuQuestionPrompt(item, 'A', ['B']), /【原卷答案】\nB$/);
  });

  await test('图片资料显示图片类型和张数', () => {
    const source = { source_type: 'image', unit_count: 3, mime_type: 'image/webp' };
    assert.equal(sourceTypeLabel(source), '图片');
    assert.equal(sourceUnitLabel(source), '3 张图片');
  });
} finally {
  await server.close();
}
