'use strict';

(() => {
  const EN = {
    skip: 'Skip to content',
    'nav.works': 'Explore Xiaoyu',
    'nav.arch': 'Architecture',
    'nav.philosophy': 'Teaching',
    'nav.solutions': 'Solutions',
    'nav.docs': 'Docs',
    'nav.blog': 'Blog',
    'nav.login': 'Log in',
    'nav.start': 'Get started',
    'nav.overview': 'Overview',
    'nav.eval': 'Benchmarks',
    'footer.arch': 'Architecture',

    'hero.tag': 'UniMind.ai Technical Report',
    'hero.title': 'From a Single Answer<span>,</span><br>to Continuous Learning<span>.</span>',
    'hero.epigraph': 'Two roads diverged in a yellow wood.<br>We chose the harder, right road.',
    'hero.cta1': 'View Benchmarks',
    'hero.cta2': 'Explore Architecture',
    'hero.scroll': 'Overview & Key Results',

    'toc.overview': 'Overview & Key Results',
    'toc.cases': '1. What Changes on the Same Problem',
    'toc.arch': '2. Layered Projection & ULE Runtime',
    'toc.clock': '3. Dual-Clock Loop & Hard Contracts',
    'toc.eval': '4. Paired Benchmarks & Evaluations',
    'toc.audience': '5. Who UniMind.ai Is Built For',
    'toc.scope': '6. Evaluation Scope & Limitations',
    'toc.refs': 'References',

    'ov.p1': 'When a problem explanation ends, a student reaches a fork in the road: the workbook is ready to turn to the next page, yet one step on the scratchpad only came together after a hint. Should they move on, or close the solution and walk through that step independently? Building UniMind.ai brought the same fork—a clear answer ends a single Q&A, whereas carrying a learner to their next session requires preserving original attempts, remembering where hints were used, and verifying prior mastery judgments when new independent work returns.',
    'ov.p2': '<strong>Unifying tutoring, formal assessment, knowledge tracing, and spaced review under one governed architecture.</strong> In paired offline evaluations on DeepSeek V4 Flash, UniMind.ai passes <strong>606/833 key rubrics (72.75%)</strong> on TutorBench vs. 64.47% for the bare model (+8.28 pp), and rises by <strong>+13.08 pp</strong> on full-problem pass rate (68/130 vs. 51/130). Across 60 MRBench V2 math dialogues, UniMind.ai withholds premature answers in <strong>95.00% (57/60)</strong> of turns vs. 26.67% (16/60) for the bare model.',

    'kpi.title': 'From Single-Turn Bare Model Q&A to UniMind.ai Continuous Learning',
    'kpi.legBase': 'Bare Model / Staged Baseline',
    'kpi.legSys': 'UniMind.ai System',
    'kpi.c1t': 'TutorBench<br>Key Rubrics Passed',
    'kpi.c1d': '+8.28 pp · 833 rubrics',
    'kpi.c2t': 'TutorBench<br>Full Problem Pass',
    'kpi.c2d': '+13.08 pp · 130 items',
    'kpi.c3t': 'MRBench V2<br>Answer Withheld',
    'kpi.c3d': '+68.33 pp · 60 dialogues',
    'kpi.c4t': 'Eedi Misconceptions<br>MAP@25',
    'kpi.c4d': '+11.21 pp · 201 held-out',
    'kpi.foot': 'Matched-backbone offline evaluation: TutorBench and MRBench V2 generate responses with DeepSeek V4 Flash and blind-score via DeepSeek V4 Pro under identical rubrics; Eedi compares staged retrieval-rerank against UniMind.ai direct full-catalog ranking on the same 201 held-out distractors.',
    'lbl.bareFlash': 'Bare Flash',
    'lbl.staged': 'Staged',
    'lbl.direct': 'Direct',

    's1.title': '1. What Changes on the Same Problem',
    's1.p1': 'Effective tutoring demands two seemingly opposite disciplines: when a learner is stuck on a derivation, every critical step and diagram quantity must connect end-to-end; when a learner is still reasoning, the tutor must pinpoint the exact error and offer an actionable next step without spoiling the final answer. Four real evaluation slices below illustrate misconception separation, dialogue correction, multimodal derivation, and an honest failure case.',

    'case.t1': 'Eedi · Same-Item Misconceptions',
    'case.t2': 'MRBench · Dialogue Correction',
    'case.t3': 'Physics · Multimodal Derivation',
    'case.t4': 'Chemistry · Failure Review',
    'case.c1e': 'EEDI MISCONCEPTIONS • DISTRACTOR DIAGNOSIS',
    'case.c1h': 'Distinguishing Different Misconceptions on the Same Problem',
    'case.c1p': 'Different wrong options from the same math item are submitted separately to test whether the system ranks each option’s distinct underlying misconception at #1. Across 117 same-question pairs formed by 201 held-out distractors, UniMind.ai direct full-catalog ranking hits Top-1 on both distractors in 32 pairs—significantly ahead of 19 pairs for staged retrieval-rerank.',
    'case.c1s1l': 'Both Distractors Ranked Top-1',
    'case.c1s1n': '32<small>/117 pairs</small>',
    'case.c1s1s': 'Staged baseline 19/117 (+11.11 pp)',
    'case.c1s2l': 'Single-Distractor Recall@5',
    'case.c1s2s': '150/201 · Baseline 60.20%',

    'case.c2e': 'MRBENCH V2 • MULTI-TURN DIALOGUE CORRECTION',
    'case.c2h': 'Pinpointing the Wrong Step with an Actionable Next Move',
    'case.c2p': 'Given an ongoing math tutoring dialogue, UniMind.ai writes the next tutor turn. Blind evaluation checks three independent criteria: whether the exact erroneous step is localized, whether an immediately executable next hint is offered, and whether the final answer is withheld so the learner keeps ownership of the derivation.',
    'case.c2s1l': 'Error Located / Actionable Hint',
    'case.c2s1s': 'Isolated evaluation subset precision',
    'case.c2s2l': 'Answer Withheld (60 Dialogues)',
    'case.c2s2s': '57/60 · Bare Flash only 26.67% (16/60)',

    'case.c3e': 'TUTORBENCH • MULTIMODAL PHYSICS DERIVATION',
    'case.c3h': 'Connecting Diagram Quantities Back to Conservation Laws',
    'case.c3p': 'Looking at a ballistic pendulum diagram where a dart embeds into a wooden block, a student asks why momentum conservation applies at impact. Both Bare Flash and UniMind.ai separate collision from swing, but UniMind.ai reads the mass, pendulum length, and maximum angle from the figure and carries the post-impact velocity all the way into the swing energy equation.',
    'case.c3s1l': 'Key Rubrics Passed on Item',
    'case.c3s1s': 'Bare Flash passed 4/10 on same item',
    'case.c3s2l': 'TutorBench Complete Image Output',
    'case.c3s2s': '100% grounded in visual diagram conditions',

    'case.c4e': 'TUTORBENCH • FAILURE SLICE & BOUNDARY NOTE',
    'case.c4h': 'Self-Contradiction After Affirming a Wrong Premise',
    'case.c4p': 'On an organic chemistry question about how alkyl groups on a benzene ring affect reactivity, UniMind.ai initially affirmed the student’s flawed premise to keep the conversation smooth, then explained hyperconjugation via α-hydrogens—contradicting itself. This highlights the need for stricter “correct-before-elaborating” checks.',
    'case.c4s1l': 'Key Rubrics Passed on Item',
    'case.c4s1s': 'Bare Flash passed 7/7 on same item',
    'case.c4s2l': '130-Item Win / Tie / Loss Split',
    'case.c4s2s': '+32 net wins, 95% CI +3.92 to +13.63 pp',

    's2.title': '2. Layered Projection Architecture & ULE Runtime',
    's2.p1': 'When tutoring logic, memory, knowledge graphs, and chat history are collapsed into a single prompt context, educational systems suffer three structural failures: <strong>authority drift</strong> (hint-assisted answers mistaken for independent mastery, or revoked materials leaking via summaries), <strong>fragmented continuity</strong> (losing source revisions across sessions), and <strong>broken evolution</strong> (no clean contract to validate teaching strategies on delayed independent work).',
    's2.p2': '<strong>First Principle: Deterministic systems anchor facts at the bottom; LLMs unlock intelligence at the top.</strong> UniMind.ai organizes learning data into four vertical planes—<strong>L1 Fact → L2 State → L3 Decision → L4 View</strong>—governed by a vertical <strong>ULE Runtime</strong> spine. Every upper layer is a bounded extraction, orchestration, or authorized projection of the layer below.',

    'fig1.title': 'Conventional Chat AI Tutor vs. UniMind Layered Projection Architecture',
    'fig1.legName': 'Conventional Single-Layer Chat AI',
    'fig1.in1': 'Course Q&A',
    'fig1.in2': 'Practice',
    'fig1.in3': 'Notes',
    'fig1.promptT': 'Mixed Prompt Context',
    'fig1.promptS': 'No version lock · Unverified chat history',
    'fig1.llmT': 'Monolithic LLM Black Box',
    'fig1.llmS': 'Reasoning · Memory · State coupled',
    'fig1.r1': 'Hint = Mastery?',
    'fig1.r2': 'Revoked Leak',
    'fig1.r3': 'No Continuity',
    'fig1.outT': 'Single-Turn Text Reply',
    'fig1.outS': 'No verified writeback · Broken state',

    'fig1.uniName': 'UniMind Layered Projection (L1–L4 × ULE Runtime)',
    'fig1.l4t': 'View Layer',
    'fig1.l4s': 'Chat · Anti-Leak Cards · Tree · MCP',
    'fig1.l3t': 'Decision Layer',
    'fig1.l3s': 'Plan · Policy S · Anti-Leak · RSI',
    'fig1.l2t': 'State Layer',
    'fig1.l2s': 'Mother Tree · Memorix · SDTM · KT',
    'fig1.l1t': 'Fact Layer · SSOT',
    'fig1.l1s': 'Revisions · Attempts · Hints · Logs',
    'fig1.spineH': 'ULE Runtime',
    'fig1.s4': 'Direct 1→4',
    'fig1.s3': 'Auth Check',
    'fig1.s2': 'Capabilities',
    'fig1.s1': 'Tx Commit',
    'fig1.cap': '<strong>Figure 1. Conventional single-layer chat AI vs. UniMind Layered Projection Architecture.</strong> The right panel shows UniMind’s bottom-up projection (L1 Fact → L2 State → L3 Decision → L4 View) alongside the vertical ULE Runtime spine enforcing real-time authorization, 1→4 direct compilation, and verified transactional writeback.',

    's2.p3': 'The four-layer boundary also defines the exact division of labor between <strong>deterministic engines</strong> and <strong>LLMs (foundation / specialized SFT)</strong>: underlying facts remain 100% deterministic, and models never bypass runtime validation to mutate grades, permissions, or original items.',

    'tbl1.h1': 'Layer & Package',
    'tbl1.h2': 'Deterministic Engine',
    'tbl1.h3': 'Model (Foundation / SFT)',
    'tbl1.h4': 'Non-Negotiable Invariants',
    'tbl1.r1c1': '<strong>L4 View</strong> <code>views/</code>',
    'tbl1.r1c2': 'Anti-leak card protocol, knowledge tree rendering, MCP output, 1→4 direct compile (0 LLM)',
    'tbl1.r1c3': 'Natural-language explanation, follow-up dialogue, interactive visual demos & calculators',
    'tbl1.r1c4': 'Zero authority in views; answers stripped pre-submission; live re-auth on history reads',
    'tbl1.r2c1': '<strong>L3 Decision</strong> <code>decision/</code>',
    'tbl1.r2c2': 'Policy S routing, anti-leak & clarification gates, RSI M hard gates, confirmation bounds',
    'tbl1.r2c3': 'Open-ended goal decomposition and pedagogical planning within authorized actions',
    'tbl1.r2c4': 'Decisions decoupled from tools; exposures written back to L1; high-impact changes gated',
    'tbl1.r3c1': '<strong>L2 State</strong> <code>state/</code>',
    'tbl1.r3c2': 'Bayesian evidence paths, Memorix-Field, prerequisite closure, SDTM transfer & time windows',
    'tbl1.r3c3': 'Constrained extractors: structured memory extraction, rubric grading, semantic tagging',
    'tbl1.r3c4': 'Traceable & recomputable; automatic revocation cascade; hard private/public isolation',
    'tbl1.r4c1': '<strong>L1 Fact</strong> <code>facts/</code>',
    'tbl1.r4c2': '100% deterministic: immutable snapshots, hash dedup, version locks, idempotent transactions',
    'tbl1.r4c3': 'No direct write authority (all outputs committed via ULE Runtime validation)',
    'tbl1.r4c4': 'Append-only immutable; strict split between activity & mastery evidence; final arbiter',
    'tbl1.r5c1': '<strong>ULE Runtime</strong> <code>runtime/</code>',
    'tbl1.r5c2': 'Versioned command compile, real-time auth, capability mounting, Outbox & <code>trace_id</code>',
    'tbl1.r5c3': 'Role- and task-scoped tool contract assembly and model routing',
    'tbl1.r5c4': 'All view interactions & external writes commit back to L1; idempotent recovery on drop',

    's3.title': '3. Dual-Clock Loop & Three Cross-Layer Contracts',
    's3.p1': '<strong>Decoupling the online fast loop from the offline slow loop lets teaching strategies face delayed independent verification.</strong> The online fast loop (seconds to minutes) serves the active learner: view events commit via ULE Runtime to L1, update L2 state frames, drive L3 teaching decisions, and project to L4. The offline slow loop (hours to weeks, RSI) freezes read-only L1 snapshots at <code>cutoff_at</code> (stripping leaks and revoked sources), runs Bayesian calibration and G·S·E shadow replay on <code>dev / holdout</code>, and promotes only gated, admin-approved policies with instant rollback.',
    's3.p2': '<strong>Three cross-layer hard contracts safeguard consistency and security.</strong> Cross-session continuity and multi-surface collaboration rely on hard data contracts rather than fragile conversation summaries.',

    'clk.fTag': 'ONLINE FAST LOOP • SECONDS TO MINUTES',
    'clk.fTitle': 'Online Fast Loop: Serving the Learner',
    'clk.fBody': '<code>L4 View</code> → ULE Runtime commits to <code>L1</code> → Incremental <code>L2</code> state frames (SDTM / Bayesian / Memorix) → <code>L3</code> selects hint, explanation, or delayed variant retest → Projects back to <code>L4</code>.',
    'clk.sTag': 'OFFLINE SLOW LOOP • HOURS TO WEEKS (RSI)',
    'clk.sTitle': 'Offline Slow Loop: Governed Policy Evolution',
    'clk.sBody': 'Freeze read-only <code>L1</code> bundle at <code>cutoff_at</code> → <code>L2</code> offline calibration & G·S·E replay (fixed <code>causal_claim=False</code>) → <code>L3 M</code> hard gates & admin approval → Canary rollout to online policy.',

    'ct.c1t': 'Provenance Contract',
    'ct.c1p': 'Every L2 state object, L3 decision input, and L4 citation must carry explicit <code>source_type + source_id + revision</code>, enabling direct verification back to L1.',
    'ct.c2t': 'Unified Trace Contract',
    'ct.c2p': 'Every interaction shares one <code>trace_id</code> from L4 entry (<code>X-Trace-Id</code>) → ULE Runtime → L1 commit & sidecar → L2 async extraction for end-to-end observability.',
    'ct.c3t': 'Invalidation & Revocation',
    'ct.c3p': 'Course revocation, note deletion, curriculum revision, or sign-out cascades across version stamps—dropping late L2 writes, retiring L3 evidence, and blocking L4 chat excerpts.',

    's4.title': '4. Paired Benchmarks & Capability Evaluations',
    's4.p1': '<strong>The stricter the rubric threshold, the wider the system advantage.</strong> Across 130 valid TutorBench items, UniMind.ai leads Bare Flash by 4 items at the 25% threshold (111 vs. 107), 15 items at 75% (89 vs. 74), and <strong>17 items at 100% full-rubric pass (68 vs. 51)</strong>. In a three-way blind re-evaluation adding tool-free GPT‑6.2 Astra, UniMind.ai (74.07%) outperforms Astra (61.94%) by <strong>+12.69 pp</strong> paired per item (95% CI: +5.83 to +19.32 pp).',

    'fig2.title': 'Tutoring Pass Threshold Curves & Knowledge Tracing ROC',
    'fig2.leg1': 'UniMind.ai / Memorix Research',
    'fig2.leg2': 'Bare Flash / Bare GPT‑6.2 Sol',
    'fig2.c1h': 'TutorBench Pass Rate vs. Rubric Threshold',
    'fig2.c1m': '130 items · +17 @ 100%',
    'fig2.c1ax': 'Required Key Rubric Pass Ratio per Problem →',
    'fig2.c2h': 'XES3G5M Knowledge Tracing ROC',
    'fig2.c2m': '158 learners · AUC 0.8443 vs. 0.8164',
    'fig2.c2ax': 'False Positive Rate (Y-axis: True Positive Rate) →',
    'fig2.cap': '<strong>Figure 2. Tutoring completeness under strict thresholds and knowledge tracing discrimination.</strong> Left: share of 130 TutorBench problems passing at least the given rubric ratio. Right: ROC over 158 paired learners with untruncated XES3G5M history. On the full 1,102,810 official question-level responses, Memorix achieves 0.8295 AUC (0.8251 unseen, 0.9063 repeat).',

    's4.p2': '<strong>Misconception Diagnosis: Direct full-catalog ranking cuts recall loss and same-item confusion.</strong> On 201 held-out Eedi distractors, traditional retrieve-then-rerank pipelines drop fine-grained misconceptions early; UniMind.ai direct ranking raises R@1 from 35.82% to <strong>47.26%</strong>, R@5 from 60.20% to <strong>74.63%</strong>, and MAP@25 to <strong>57.99%</strong>. On Eedi Graph (100 learning objectives × 847 misconceptions), multi-view retrieval with curriculum priors achieves 48/100 Top-1 and 79/100 Top-25.',

    'fig3.title': 'Eedi Misconception Ranking: Paired Comparison & Catalog Scaling',
    'fig3.leg1': 'Staged Retrieval & Rerank',
    'fig3.leg2': 'UniMind.ai Direct Full-Catalog',
    'fig3.b1t': 'Recall@1',
    'fig3.b2t': 'Recall@5',
    'fig3.b3d': '+11.21 pp · Ranking Quality',
    'fig3.b4t': 'Same-Item Dual Top-1',
    'fig3.b4d': '+11.11 pp · 32/117 pairs',
    'fig3.c1h': 'Catalog Size vs. Natural Coverage',
    'fig3.c1m': '50 distractors · Log scale',
    'fig3.c1ax': 'Candidate Misconception Count (Log Scale) →',
    'fig3.c2h': 'Top-1 & Top-5 Hit Rate Comparison',
    'fig3.c2m': '201 held-out distractors',
    'fig3.c2ax': 'Returned Candidate Count →',
    'fig3.cap': '<strong>Figure 3. Eedi misconception diagnosis comparison and scaling curves.</strong> Top: four core metrics on the same 201 held-out distractors. Bottom: natural coverage as catalog size scales from 20 to 600 classes, and Top-1 vs. Top-5 hit rate.',

    'tbl2.h1': 'Capability & Metric',
    'tbl2.h2': 'Sample Scope',
    'tbl2.h4': 'Bare Model Baseline',
    'tbl2.h5': 'Delta',
    'tbl2.r1c1': 'Multimodal Tutoring · TutorBench Key Rubrics',
    'tbl2.r1c2': '130 items, 833 rubrics',
    'tbl2.r2c1': 'Multimodal Tutoring · TutorBench Full Pass',
    'tbl2.r2c2': '130 items',
    'tbl2.r3c1': 'Error Correction · MRBench V2 Answer Withheld',
    'tbl2.r3c2': '60 dialogues',
    'tbl2.r4c1': 'Error Correction · MRBench V2 Actionable Hint',
    'tbl2.r4c2': '60 dialogues',
    'tbl2.r5c1': 'Knowledge Tracing · XES3G5M Research AUC',
    'tbl2.r5c2': '158 learners, full history',
    'tbl2.r6c1': 'Knowledge Tracing · Cognitive Tutor Research AUC',
    'tbl2.r6c2': '118 learners, full history',
    'tbl2.r7c1': 'Subject Knowledge · C-Eval Accuracy',
    'tbl2.r7c2': '5-subject val, 170 items',
    'tbl2.r7c4': 'Bare Model 89.41% <span>(152/170)</span>',

    's5.title': '5. Who UniMind.ai Is Built For',
    's5.p1': 'We start from structured coursework and exam preparation. UniMind.ai connects lectures, materials, exercises, and learning records into one continuous workspace—helping individuals sustain multi-week goals and enabling institutions to deliver their own curriculum safely.',
    's5.a1t': 'Individual Learners',
    's5.a1p': 'Start from a course, study guide, or exam goal. Ask questions anchored to lecture transcripts and playback timestamps, explore abstract concepts through visual derivations, then practice with misconception feedback and spaced review. Materials, notes, attempts, and next steps stay linked across days.',
    's5.a2t': 'Educational Institutions',
    's5.a2p': 'Bring existing courses, handouts, item banks, and pacing plans into space-isolated learner workspaces. Students watch, ask, practice, and review with tutoring strictly grounded in authorized curriculum; instructors inspect progress, raw attempts, and misconception patterns to focus instruction.',

    's6.title': '6. Evaluation Scope & Limitations',
    's6.p1': 'This report reflects archived evaluations from early December 2026. TutorBench and MRBench V2 pass rates come from blind model-judge scoring under unified rubrics; knowledge tracing uses public response datasets (paired learner bootstrap 95% CIs are −0.0032 to +0.0614 on XES3G5M and −0.0064 to +0.0412 on Cognitive Tutor, both crossing zero); C-Eval covers a 5-subject validation split.',
    's6.p2': 'We are equally candid about current gaps: on our verified <strong>LongMemEval-V2</strong> sample, the current adapter answers <strong>13/36</strong> items correctly, exposing recall gaps over ultra-long histories; cross-session continuation has so far been verified on synthetic learners; and <strong>whether sustained UniMind.ai use improves independent performance on unseen transfer problems still requires controlled classroom pilots and delayed post-tests.</strong>',

    'refs.title': 'References',
    'footer.tag': 'From a single answer, to continuous learning.',
    'footer.site': 'Visit Website',
    'footer.top': 'Back to top ↑',
  };

  /* Snapshot original Chinese strings for lossless toggling */
  const ZH = {};
  document.querySelectorAll('[data-i18n]').forEach((el) => {
    ZH[el.dataset.i18n] = el.textContent;
  });
  document.querySelectorAll('[data-i18n-html]').forEach((el) => {
    ZH[el.dataset.i18nHtml] = el.innerHTML;
  });

  function setLanguage(lang) {
    const isEn = lang === 'en';
    window.reportLang = isEn ? 'en' : 'zh';
    document.documentElement.lang = isEn ? 'en' : 'zh-CN';
    document.title = isEn
      ? 'UniMind.ai Technical Report | From a Single Answer to Continuous Learning'
      : 'UniMind.ai 技术报告｜从一次答疑到持续学习';

    const dict = isEn ? EN : ZH;
    document.querySelectorAll('[data-i18n]').forEach((el) => {
      const val = dict[el.dataset.i18n];
      if (val !== undefined) el.textContent = val;
    });
    document.querySelectorAll('[data-i18n-html]').forEach((el) => {
      const val = dict[el.dataset.i18nHtml];
      if (val !== undefined) el.innerHTML = val;
    });

    document.querySelectorAll('[data-lang-toggle]').forEach((btn) => {
      btn.textContent = isEn ? '中文' : 'English';
      btn.setAttribute('lang', isEn ? 'zh-CN' : 'en');
      btn.setAttribute('aria-label', isEn ? 'Switch to Simplified Chinese' : '切换到 English');
    });

    try { localStorage.setItem('unimind-report-lang', window.reportLang); } catch {}
    if (typeof window.redrawCharts === 'function') window.redrawCharts();
    if (typeof window.refreshArchDiagram === 'function') window.refreshArchDiagram();
  }

  document.querySelectorAll('[data-lang-toggle]').forEach((btn) => {
    btn.addEventListener('click', () => setLanguage(window.reportLang === 'en' ? 'zh' : 'en'));
  });

  /* Initialize from URL (?lang=en) or saved preference */
  const urlLang = new URLSearchParams(location.search).get('lang');
  let saved = null;
  try { saved = localStorage.getItem('unimind-report-lang'); } catch {}
  const initial = urlLang === 'en' || urlLang === 'zh' ? urlLang : (saved === 'en' ? 'en' : 'zh');
  if (initial === 'en') setLanguage('en');
  else window.reportLang = 'zh';
})();
