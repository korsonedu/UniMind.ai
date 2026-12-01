# Education Misconception Diagnosis Experiments (2026-12-02)

Isolated benchmark harnesses and results comparing multi-stage misconception diagnosis pipelines against single-pass static-prefix full-catalog LLM diagnosis on the official Eedi mathematics misconception catalog (2,587 standard misconceptions; deterministic 20% question-level holdout of 373 questions / 887 distractors).

## Structure

- `misconception-v2/` — 4-layer zero-shot diagnosis pipeline (`DeepSeek V4 Flash Thinking` L1 error derivation → `Qwen3-Embedding-8B` + BM25 L2 recall → `Qwen3-Reranker-8B` L3 rerank → `DeepSeek V4 Flash Thinking` L4 final listwise judgment + recall rescue), full 887 holdout summary & Chinese sanity check.
- `scale-inflection/` — Catalog scale curve (`N = 20 / 50 / 100 / 300 / 600`), absent-gold abstention calibration (`N = 50`), and static-prefix full-catalog (`N = 2,587`) direct-LLM benchmark.
- `scale-inflection/results/full200/` — 201-option (86 full questions, 117 different-gold pairs) paired Go/No-Go verification plus 20-item reverse-order position control.

## Headline Results

| Method | Sample Scope | R@1 | R@5 | MAP@25 | Avg Latency | Est. LLM Cost / Item |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Legacy R6 BM25 | 887 holdout | 6.20% | — | 13.35% | <0.1s | ¥0 |
| 4-Layer Pipeline (`misconception-v2`) | 887 holdout | 42.84% | 66.07% | 53.17% | ~59.3s | ¥0.0363 (+embed/rerank) |
| 4-Layer Pipeline (paired 201 subset) | 201 options | 35.82% | 60.20% | 46.78% | 59.3s | ¥0.0363 (+embed/rerank) |
| **Single-Pass 2,587 Full-Catalog Static Prefix** | **201 options** | **47.26%** | **74.63%** | **57.99%** | **18.4s** | **¥0.0135** (99.56% cache hit) |

- Paired 95% question-clustered bootstrap CI (`Full-Catalog Direct − 4-Layer`, 201 options): **R@1 `+11.44 [+4.59, +17.87]`**, **MAP@25 `+11.21 [+5.00, +17.12]`**.
- Raw Kaggle Eedi dataset archives, embedding `.npz` caches, and multi-hundred-MB raw trace JSONLs are intentionally excluded from git.
