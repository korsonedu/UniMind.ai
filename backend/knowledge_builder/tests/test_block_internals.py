import json

from knowledge_builder.archetypes import get_profile
from knowledge_builder.block_internals import SOURCE_WINDOW_BYTES, generate_block_internals
from knowledge_builder.source_corpus import SourceChunkItem


def _chunk(index, content):
    return SourceChunkItem(
        cite_key=f"S1#C{index}", source_id="source", source_title="金融基础", source_type="pdf",
        chunk_index=index, section_node_id="利率", heading_path=("利率",), locator_label=f"第 {index + 1} 页",
        content=content, char_count=len(content),
    )


def test_large_source_block_windows_keep_citations_and_repair_foreign_notes():
    large = "名义利率和实际利率\u0000" * 2_600
    chunks = [_chunk(0, large), _chunk(1, "实际利率可用于比较不同通胀环境的回报。")]
    block = {"code": "B1", "module_code": "M1", "short_title": "利率", "core_question": "利率如何比较？"}
    profile = get_profile("institution_mechanism_theory")
    sent = {chunk.cite_key: [] for chunk in chunks}
    repair = []

    def call(name, payload):
        if name == "block_evidence_window":
            if not any(sent.values()) and not payload.get("validation_errors"):
                return {"notes": [{"cite_key": "S2#C0", "note": "其他块资料"}]}
            if payload.get("validation_errors"):
                repair.extend(payload["validation_errors"])
            window = payload["chunks"]
            assert len(json.dumps(window, ensure_ascii=False, separators=(",", ":")).encode()) <= SOURCE_WINDOW_BYTES
            keys = set()
            for fragment in window:
                key = fragment["cite_key"]
                assert fragment["anchor"] == f"[{key}]"
                sent[key].append(fragment["content"])
                keys.add(key)
            return {"notes": [{"cite_key": key, "note": "资料解释利率比较依据"} for key in sorted(keys)]}

        assert name == "grounded_block_internals"
        assert not payload["chunks"]
        assert {row["cite_key"] for row in payload["source_notes"]} == set(sent)
        atom = {
            "code": "B1-A1", "module_code": "M1", "name": "实际利率", "goal_statement": "解释实际利率",
            "goal_type": "概念辨析", "granularity_minutes": 4, "cognitive_level": "理解",
            "key_elements": ["通胀"], "prerequisites_hint": [], "common_misconceptions": [],
            "branch_condition": "", "kind": "概念", "overview_role": "concrete", "order": 0,
            "point_question": "实际利率是什么？", "parent_question": block["core_question"],
            "covered_concepts": ["实际利率"], "evidence_chunk_keys": list(sent),
            "evidence_roles": [{"cite_key": key, "role": "primary"} for key in sent],
        }
        step = {"step_title": "读出实际利率", "step_role": "核心概念", "branch_condition": "",
                "core_atoms": [atom["code"]], "extension_atoms": [], "intra_lines": []}
        return {"atoms": [atom], "atom_edges": [],
                "plan": {"steps": [step], "narrative_summary": atom["name"]}, "interface_bindings": []}

    result = generate_block_internals(call, {"subject": "金融基础"}, block, "利率", [], chunks, profile)
    assert len(repair) == 1 and "S2#C0" in repair[0]
    assert {key: "".join(fragments) for key, fragments in sent.items()} == {
        chunk.cite_key: chunk.content for chunk in chunks
    }
    atom, = result["atoms"]
    assert atom["evidence_chunk_keys"] == ["S1#C0", "S1#C1"]
    assert atom["source_support_count"] == 1
    assert atom["section_paths"] == [{"source_alias": "S1", "heading_path": ["利率"]}]


def test_combined_window_notes_fit_request_budget_without_dropping_citations():
    from ai_assistant.services.ulr_structured import _within_request_budget
    from ai_engine.service import AIEngine
    from knowledge_builder.prompts import render_messages
    from knowledge_builder.schemas import SCHEMAS
    from knowledge_builder.tests.test_mother_tree_engine import point

    raw = "比较实际利率、名义利率和风险调整折现率。" * 60
    note = ("实际利率、名义利率和风险调整折现率共同决定不同估值环境下的收益预期。" * 10)[:200]
    chunks = [_chunk(index, raw) for index in range(420)]
    keys = [chunk.cite_key for chunk in chunks]
    block = {"code": "B1", "module_code": "M1", "short_title": "利率", "core_question": "利率如何比较？",
             "chunk_keys": keys}
    profile = get_profile("institution_mechanism_theory")

    def call(name, payload):
        if name == "block_evidence_window":
            return {"notes": [{"cite_key": chunk["cite_key"], "note": note} for chunk in payload["chunks"]]}
        assert name == "grounded_block_internals"
        system, user = render_messages(name, payload)
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        tool = AIEngine._tool_def(name, "提交本次结构化结果", SCHEMAS[name])
        assert _within_request_budget(messages, [tool], "knowledge_tree_block")
        assert [row["cite_key"] for row in payload["source_notes"]] == keys
        assert all(row["note"] and row["note"] != note and note.startswith(row["note"])
                   for row in payload["source_notes"])
        atom = point(block, "利率", 1, [keys[-1]])
        step = {"step_title": "比较利率", "step_role": "核心概念", "branch_condition": "",
                "core_atoms": [atom["code"]], "extension_atoms": [], "intra_lines": []}
        return {"atoms": [atom], "atom_edges": [], "interface_bindings": [],
                "plan": {"steps": [step], "narrative_summary": atom["name"]}}

    result = generate_block_internals(call, {"subject": "金融基础"}, block, "利率", [], chunks, profile)
    assert result["atoms"][0]["evidence_chunk_keys"] == [keys[-1]]
