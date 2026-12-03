import test from 'node:test';
import assert from 'node:assert/strict';
import type { KnowledgeTreeBuildDetail } from '../src/types/knowledgeBuilder.ts';
import {
  adaptKnowledgeTree,
  computeCanvasGeometry,
  computeColumnLayout,
  computeOuterWireRoutes,
  deriveBlockStates,
  placeBlockPreview,
  roundedOrthoPath,
  type BoxRect,
} from '../src/lib/knowledgeBuilderLayout.ts';

function makeSampleTree(): KnowledgeTreeBuildDetail {
  return {
    id: 'build-1',
    subject: '私募股权基金基础知识',
    status: 'COMPLETED',
    can_resume: false,
    current_stage: 'done',
    archetype: 'institution_mechanism_theory',
    dispatch_profile: {},
    requirements: {},
    build_track: 'ungrounded',
    grounding_mode: 'ungrounded',
    project_id: null,
    parent_build_id: null,
    source_ids: [],
    version: 1,
    stats: {},
    error_message: '',
    created_at: '2026-11-15T00:00:00Z',
    updated_at: '2026-11-15T00:00:00Z',
    completed_at: '2026-11-15T00:01:00Z',
    modules: [
      { id: 1, parent: null, code: 'M1', title: '概念域', path: 'M1', depth: 1, order: 1 },
      { id: 2, parent: 1, code: 'M1.1', title: '基金界定', path: 'M1/M1.1', depth: 2, order: 1 },
      { id: 3, parent: null, code: 'M2', title: '运作域', path: 'M2', depth: 1, order: 2 },
      { id: 4, parent: null, code: 'M3', title: '未使用模块', path: 'M3', depth: 1, order: 3 },
    ],
    atoms: [
      {
        id: 101,
        module: 2,
        code: 'A1',
        name: '私募股权基金定义',
        goal_statement: '掌握PE基金核心特征',
        parent_path: 'M1/M1.1',
        goal_type: 'concept',
        granularity_minutes: 10,
        cognitive_level: 'understand',
        key_elements: ['非公开募集'],
        prerequisites_hint: [],
        common_misconceptions: ['混同公募'],
        branch_condition: '',
        kind: '',
        overview_role: 'concrete',
        point_question: '',
        parent_question: '',
        covered_concepts: [],
        source_support_count: 0,
        core_level: '',
        coverage_tier: '',
        order: 1,
      },
      {
        id: 102,
        module: 2,
        code: 'A2',
        name: '合格投资者门槛',
        goal_statement: '区分机构与个人门槛',
        parent_path: 'M1/M1.1',
        goal_type: 'rule',
        granularity_minutes: 8,
        cognitive_level: 'apply',
        key_elements: [],
        prerequisites_hint: [],
        common_misconceptions: [],
        branch_condition: '',
        kind: '',
        overview_role: 'concrete',
        point_question: '',
        parent_question: '',
        covered_concepts: [],
        source_support_count: 0,
        core_level: '',
        coverage_tier: '',
        order: 2,
      },
      {
        id: 103,
        module: 3,
        code: 'A3',
        name: '基金募集流程',
        goal_statement: '掌握备案前募集顺序',
        parent_path: 'M2',
        goal_type: 'process',
        granularity_minutes: 12,
        cognitive_level: 'apply',
        key_elements: [],
        prerequisites_hint: [],
        common_misconceptions: [],
        branch_condition: '',
        kind: '',
        overview_role: 'concrete',
        point_question: '',
        parent_question: '',
        covered_concepts: [],
        source_support_count: 0,
        core_level: '',
        coverage_tier: '',
        order: 3,
      },
    ],
    atom_edges: [],
    blocks: [
      {
        id: 10,
        code: 'B1',
        short_title: '私募股权基金如何界定？',
        narrative_summary: '从定义到门槛',
        core_question: '',
        structure_type: '',
        intra_lines: [],
        layer: 1,
        contraction_group: 'G1',
        is_entry_block: true,
        node_shape: { entry: true },
        order: 1,
        steps: [
          {
            id: 1001,
            step_index: 2,
            step_title: '准入边界',
            step_role: '制度/规则',
            branch_condition: '',
            intra_lines: [],
            step_atoms: [{ atom: 102, membership_type: 'extension', position: 1 }],
          },
          {
            id: 1000,
            step_index: 1,
            step_title: '本质特征',
            step_role: '核心概念',
            branch_condition: '',
            intra_lines: [
              { from_atom_code: 'A1', to_atom_code: 'A2', kind: 'progression', reason: '界定后明确投资者边界' },
            ],
            step_atoms: [{ atom: 101, membership_type: 'core', position: 1 }],
          },
        ],
      },
      {
        id: 20,
        code: 'B2',
        short_title: '募集与设立如何合规开展？',
        narrative_summary: '依门槛开展特定对象募集',
        core_question: '',
        structure_type: '',
        intra_lines: [],
        layer: 2,
        contraction_group: 'G2',
        is_entry_block: false,
        node_shape: {},
        order: 2,
        steps: [
          {
            id: 2000,
            step_index: 1,
            step_title: '特定对象确定',
            step_role: '流程机制',
            branch_condition: '仅面向合格投资者',
            intra_lines: [],
            step_atoms: [{ atom: 103, membership_type: 'core', position: 1 }],
          },
        ],
      },
    ],
    block_edges: [
      {
        id: 500,
        from_block: 10,
        to_block: 20,
        edge_kind: 'unidirectional',
        directness_score: 0.9,
        hard_constraint_count: 1,
        hard_net: 1,
        similarity: 0.5,
        is_retained: true,
        exclusion_reason: '',
        rationale: '定义与合格投资者门槛决定募集对象合法性',
      },
      {
        id: 501,
        from_block: 20,
        to_block: 10,
        edge_kind: 'bidirectional',
        directness_score: 0.4,
        hard_constraint_count: 0,
        hard_net: 0,
        similarity: 0.7,
        is_retained: false,
        exclusion_reason: '弱反馈候选边',
        rationale: '实务反哺界定',
      },
    ],
    interfaces: [
      {
        id: 900,
        block_edge: 500,
        from_block: null,
        to_block: null,
        from_atom: 102,
        to_atom: 103,
        target_step: null,
        target_step_index: null,
        interface_role: '准入前置',
        bridge_explanation: '只有识别合格投资者，才能合法完成特定对象确定与推介',
      },
    ],
  };
}

test('跨块前置没有导航边时仍显示在接口指定的学习步骤', () => {
  const tree = makeSampleTree();
  const target = tree.blocks[1];
  const targetStep = target.steps[0];
  target.steps = [
    { ...targetStep, id: 2001, step_atoms: [] },
    { ...targetStep, step_index: 2 },
  ];
  tree.block_edges = [];
  tree.interfaces[0] = {
    ...tree.interfaces[0], block_edge: null, from_block: 10, to_block: 20,
    target_step: targetStep.id, target_step_index: 2,
  };

  const { steps } = adaptKnowledgeTree(tree).blockById.get(20)!;
  assert.equal(steps[0].dependencies.length, 0);
  assert.equal(steps[1].dependencies[0].sourceBlockId, 10);
  assert.equal(steps[1].dependencies[0].toAtomName, '基金募集流程');
});

test('adaptKnowledgeTree resolves root domains, sorted steps, interface jumps, and counts', () => {
  const adapted = adaptKnowledgeTree(makeSampleTree());

  assert.equal(adapted.entryBlockId, 10);
  assert.equal(adapted.retainedCount, 1);
  assert.equal(adapted.retainedUniCount, 1);
  assert.equal(adapted.retainedBiCount, 0);
  assert.equal(adapted.totalEdgeCount, 2);
  assert.equal(adapted.atomCount, 3);

  // Unused root module M3 must not pollute domain legend.
  assert.deepEqual(
    adapted.domains.map(d => d.code),
    ['M1', 'M2']
  );

  const b1 = adapted.blockById.get(10)!;
  assert.equal(b1.domainTitle, '概念域');
  assert.equal(b1.color, '#5476a5');
  assert.equal(b1.coreCount, 1);
  assert.equal(b1.extensionCount, 1);
  assert.deepEqual(
    b1.steps.map(s => s.stepIndex),
    [1, 2]
  );
  assert.equal(b1.steps[1].atoms[0].isInterfacePoint, true);

  const b2 = adapted.blockById.get(20)!;
  assert.equal(b2.steps[0].dependencies.length, 1);
  assert.equal(b2.steps[0].dependencies[0].sourceBlockId, 10);
  assert.equal(b2.steps[0].dependencies[0].fromAtomName, '合格投资者门槛');
});

test('adaptKnowledgeTree translates fixed labels and preserves authored content and default Chinese', () => {
  const tree = makeSampleTree();
  tree.modules = [];
  tree.interfaces[0].interface_role = 'prerequisite_handoff';
  const labels: Record<string, string> = {
    '入口': 'Entry',
    '先修前置': 'Prerequisite',
    '通用模块': 'General module',
    '目标：': 'Goal: ',
    '易错点：': 'Common mistakes: ',
    '约 {0} 分钟': 'About {0} minutes',
  };
  const translated = adaptKnowledgeTree(tree, source => labels[source] ?? source);
  const first = translated.blockById.get(10)!;
  assert.deepEqual(first.shapeTags, ['Entry']);
  assert.equal(first.domainTitle, 'General module');
  assert.equal(first.shortTitle, tree.blocks[0].short_title);
  assert.equal(first.steps[0].atoms[0].tooltip,
    'Goal: 掌握PE基金核心特征\nconcept · understand · About 10 minutes\nCommon mistakes: 混同公募');
  assert.equal(translated.blockById.get(20)!.steps[0].dependencies[0].role, 'Prerequisite');

  const original = adaptKnowledgeTree(tree).blockById.get(10)!;
  assert.deepEqual(original.shapeTags, ['入口']);
  assert.equal(original.domainTitle, '通用模块');
  assert.equal(original.steps[0].atoms[0].tooltip,
    '目标：掌握PE基金核心特征\nconcept · understand · 约 10 分钟\n易错点：混同公募');
});

test('computeColumnLayout reduces edge crossings via barycenter and clears pad when block is open', () => {
  const tree = makeSampleTree();
  // Create 2 blocks on layer 1 (B1, B1b) and 2 blocks on layer 2 (B2, B2b) intentionally crossed.
  const b1Top = { ...tree.blocks[0], id: 1, code: 'B1', layer: 1, order: 1 };
  const b1Bot = { ...tree.blocks[0], id: 2, code: 'B1b', layer: 1, order: 2 };
  const b2Top = { ...tree.blocks[1], id: 3, code: 'B2', layer: 2, order: 1 };
  const b2Bot = { ...tree.blocks[1], id: 4, code: 'B2b', layer: 2, order: 2 };
  const adapted = adaptKnowledgeTree({
    ...tree,
    blocks: [b1Top, b1Bot, b2Top, b2Bot],
    block_edges: [
      { ...tree.block_edges[0], id: 1, from_block: 1, to_block: 4, is_retained: true },
      { ...tree.block_edges[0], id: 2, from_block: 2, to_block: 3, is_retained: true },
    ],
    interfaces: [],
  });

  const retained = adapted.edges.filter(e => e.isRetained);
  const collapsed = computeColumnLayout(adapted.blocks, retained, new Set());
  assert.equal(collapsed.columns.length, 2);
  // Layer 2 order should flip to match [4, 3] (or layer 1 flips to [2, 1]) so edges do not cross.
  const l1Order = collapsed.columns[0].blocks.map(b => b.id);
  const l2Order = collapsed.columns[1].blocks.map(b => b.id);
  const idx1 = l1Order.indexOf(1);
  const idx2 = l1Order.indexOf(2);
  const idx4 = l2Order.indexOf(4);
  const idx3 = l2Order.indexOf(3);
  assert.ok((idx1 - idx2) * (idx4 - idx3) > 0, 'expected crossing edges to uncross');
  assert.equal(collapsed.columns[0].colPadPx, 56);

  const opened = computeColumnLayout(adapted.blocks, retained, new Set([1]));
  assert.equal(opened.columns[0].colPadPx, 0);
});

test('computeOuterWireRoutes emits same-column, adjacent Bezier, and corridor-avoiding orthogonal paths', () => {
  const tree = makeSampleTree();
  const adapted = adaptKnowledgeTree(tree);
  const eSameCol = { ...adapted.edges[0], id: 1, from: 10, to: 11 };
  const eAdj = { ...adapted.edges[0], id: 2, from: 10, to: 20 };
  const eLong = { ...adapted.edges[0], id: 3, from: 10, to: 30 };

  const blockBoxes = new Map<number, BoxRect>([
    [10, { x: 40, y: 120, w: 188, h: 120 }],
    [11, { x: 40, y: 310, w: 188, h: 120 }],
    [20, { x: 346, y: 140, w: 188, h: 160 }],
    [30, { x: 652, y: 130, w: 188, h: 120 }],
  ]);
  const headerBoxes = new Map<number, BoxRect>(blockBoxes);
  const colMap = new Map<number, number>([
    [10, 0],
    [11, 0],
    [20, 1],
    [30, 2],
  ]);

  const wires = computeOuterWireRoutes({
    blockBoxes,
    headerBoxes,
    columnIndexByBlockId: colMap,
    activeEdges: [eSameCol, eAdj, eLong],
  });

  assert.equal(wires.length, 3);
  assert.match(wires[0].d, /^M .* L /);
  assert.match(wires[1].d, / C /);
  assert.match(wires[2].d, / Q /);
  assert.equal(roundedOrthoPath([[0, 0], [50, 0], [50, 50]], 10).includes('Q 50.0 0.0'), true);
});

test('computeCanvasGeometry uses aligned labels and fixed card sizes with room between rows and columns', () => {
  const { blocks, edges } = adaptKnowledgeTree(makeSampleTree());
  const layout = computeColumnLayout([
    ...blocks,
    { ...blocks[0], id: 11, order: 3 },
    { ...blocks[0], id: 12, order: 4 },
  ], edges);
  const { blockBoxes, columnIndexByBlockId, layerHeaderBoxes, width, height } = computeCanvasGeometry(layout);
  const first = blockBoxes.get(10)!;
  const nextRow = blockBoxes.get(11)!;
  const nextColumn = blockBoxes.get(20)!;
  assert.deepEqual(first, { x: 32, y: 64, w: 228, h: 84 });
  assert.equal(nextRow.y - first.y - first.h, 32);
  assert.equal(nextColumn.x - first.x - first.w, 104);
  assert.equal(columnIndexByBlockId.get(20), 1);
  assert.equal(first.y - layerHeaderBoxes[0].y - layerHeaderBoxes[0].h, 28);
  assert.equal(layerHeaderBoxes[0].y, layerHeaderBoxes[1].y);
  assert.ok(nextColumn.y > first.y);
  assert.equal(width - nextColumn.x - nextColumn.w, 32);
  assert.equal(height - blockBoxes.get(12)!.y - first.h, 64);
});

test('deriveBlockStates uses retained prerequisites and reports near and far locks', () => {
  const { blocks, edges } = adaptKnowledgeTree(makeSampleTree());
  const graph = [...blocks, { ...blocks[1], id: 30, layer: 3 }, { ...blocks[1], id: 40, layer: 4 }];
  const [edge] = edges;
  const links = [
    ...edges,
    { ...edge, id: 502, from: 20, to: 30 },
    { ...edge, id: 503, from: 30, to: 10 },
    { ...edge, id: 504, from: 30, to: 40, isRetained: false },
  ];

  const states = deriveBlockStates(graph, links);
  assert.equal(states.get(10)!.status, 'ready');
  assert.deepEqual(states.get(10)!.dots, ['current', 'pending']);
  assert.deepEqual(states.get(10)!.prerequisiteIds, []);
  assert.equal(states.get(20)!.status, 'locked');
  assert.equal(states.get(20)!.lockDepth, 'near');
  assert.deepEqual(states.get(20)!.blockingPrerequisiteIds, [10]);
  assert.deepEqual(states.get(20)!.dots, ['pending']);
  assert.equal(states.get(30)!.lockDepth, 'far');
  assert.equal(states.get(40)!.status, 'ready');

  const withProgress = deriveBlockStates(graph, links, { 10: 'supported', 20: 'unassessed' });
  assert.equal(withProgress.get(10)!.status, 'completed');
  assert.equal(withProgress.get(10)!.completedSteps, 2);
  assert.deepEqual(withProgress.get(20)!.blockingPrerequisiteIds, []);
  assert.equal(withProgress.get(20)!.status, 'ready');
  assert.equal(withProgress.get(30)!.lockDepth, 'near');
});

test('deriveBlockStates maps review and recheck progress to at most five dots', () => {
  const { blocks, edges } = adaptKnowledgeTree(makeSampleTree());
  const target = { ...blocks[1], steps: Array.from({ length: 8 }, () => blocks[1].steps[0]) };
  const graph = [blocks[0], target];

  const review = deriveBlockStates(graph, edges, { 20: 'review' }).get(20)!;
  assert.equal(review.status, 'ready');
  assert.equal(review.completedSteps, 1);
  assert.equal(review.totalSteps, 8);
  assert.deepEqual(review.dots, ['complete', 'current', 'pending', 'pending', 'pending']);

  const recheck = deriveBlockStates(graph, edges, { 20: 'recheck' }).get(20)!;
  assert.equal(recheck.status, 'ready');
  assert.equal(recheck.completedSteps, 7);
  assert.deepEqual(recheck.dots, ['complete', 'complete', 'complete', 'complete', 'current']);

  const complete = deriveBlockStates(graph, edges, { 20: 'supported' }).get(20)!;
  assert.equal(complete.completedSteps, 8);
  assert.deepEqual(complete.dots, Array(5).fill('complete'));
  const withoutSteps = deriveBlockStates([{ ...target, steps: [] }], [], { 20: 'recheck' }).get(20)!;
  assert.equal(withoutSteps.completedSteps, 0);
  assert.deepEqual(withoutSteps.dots, []);
});

test('deriveBlockStates uses a declared entry when a prerequisite cycle has no available block', () => {
  const { blocks, edges } = adaptKnowledgeTree(makeSampleTree());
  const graph = [blocks[0], { ...blocks[1], layer: 1 }];
  const [edge] = edges;
  const links = [edge, { ...edge, id: 502, from: 20, to: 10 }];
  const states = deriveBlockStates(graph, links);
  assert.equal(states.get(10)!.status, 'ready');
  assert.equal(states.get(20)!.status, 'locked');
  assert.equal(states.get(20)!.lockDepth, 'near');
  const mutual = deriveBlockStates(graph, links.map(link => ({ ...link, kind: 'bidirectional' })));
  assert.equal(mutual.get(20)!.status, 'ready');
});

test('computeOuterWireRoutes uses inter-card space or a bottom lane below the layer labels', () => {
  const { edges } = adaptKnowledgeTree(makeSampleTree());
  const edge = { ...edges[0], to: 30 };
  const blockBoxes = new Map<number, BoxRect>([
    [10, { x: 32, y: 124, w: 228, h: 84 }],
    [20, { x: 364, y: 64, w: 228, h: 84 }],
    [21, { x: 364, y: 180, w: 228, h: 84 }],
    [30, { x: 696, y: 124, w: 228, h: 84 }],
  ]);
  const args = {
    blockBoxes,
    headerBoxes: blockBoxes,
    layerHeaderBoxes: [{ x: 364, y: 22, w: 228, h: 14 }],
    columnIndexByBlockId: new Map([[10, 0], [20, 1], [21, 1], [30, 2]]),
    activeEdges: [edge],
  };
  const path = computeOuterWireRoutes(args)[0].d;
  assert.match(path, /L 678\.0 166\.0/);

  blockBoxes.set(20, { x: 364, y: 64, w: 228, h: 200 });
  const bottom = computeOuterWireRoutes(args)[0].d;
  assert.match(bottom, /Q.*L 6\d\d\.\d 278\.0/);
});

test('computeOuterWireRoutes preserves reverse arrows and uses the facing edges for adjacent columns', () => {
  const { edges } = adaptKnowledgeTree(makeSampleTree());
  const blockBoxes = new Map<number, BoxRect>([
    [10, { x: 32, y: 64, w: 228, h: 84 }],
    [11, { x: 32, y: 180, w: 228, h: 84 }],
    [20, { x: 364, y: 64, w: 228, h: 84 }],
  ]);
  const [same, adjacent] = computeOuterWireRoutes({
    blockBoxes,
    headerBoxes: blockBoxes,
    columnIndexByBlockId: new Map([[10, 0], [11, 0], [20, 1]]),
    activeEdges: [
      { ...edges[0], id: 500, from: 11, to: 10 },
      { ...edges[0], id: 501, from: 20, to: 10 },
    ],
  });
  assert.equal(same.d, 'M 146.0 180.0 L 146.0 148.0');
  assert.match(adjacent.d, /^M 364\.0 106\.0 C .* 260\.0 106\.0$/);
});

test('placeBlockPreview opens beside the card and clamps to the viewport', () => {
  const anchor = { x: 100, y: 200, w: 228, h: 84 };
  const viewport = { w: 900, h: 640 };
  const preview = { w: 320, h: 260 };
  assert.deepEqual(placeBlockPreview(anchor, viewport, preview), { left: 340, top: 112 });
  assert.deepEqual(placeBlockPreview({ ...anchor, x: 640, y: 550 }, viewport, preview), { left: 308, top: 368 });
  assert.deepEqual(placeBlockPreview({ ...anchor, x: -30, y: -20 }, viewport, preview), { left: 210, top: 12 });
  assert.deepEqual(placeBlockPreview(anchor, { w: 330, h: 240 }, preview), { left: 12, top: 12 });
});
