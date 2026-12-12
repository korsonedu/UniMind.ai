"""Shared replies for structured block generation tests."""


PROFILE = "institution_mechanism_theory"
INTERNAL_PROMPTS = {"block_internals", "grounded_block_internals"}


def point(block, path, index, cite_keys):
    code = f"{block['code']}-A{index}"
    name = f"{block['short_title']}的细点{index}"
    return {
        "code": code, "module_code": block["module_code"], "name": name, "goal_statement": f"解释{name}",
        "parent_path": path, "goal_type": "概念辨析", "granularity_minutes": 4, "cognitive_level": "理解",
        "key_elements": [name], "prerequisites_hint": [], "common_misconceptions": [],
        "branch_condition": "", "order": index - 1, "kind": "概念", "overview_role": "concrete",
        "point_question": f"{name}是什么？", "parent_question": block["core_question"],
        "covered_concepts": [name], "evidence_chunk_keys": cite_keys,
        "evidence_roles": [{"cite_key": key, "role": "primary"} for key in cite_keys],
    }


def local_edge(source_code, target_code):
    return {
        "from_atom": source_code, "to_atom": target_code, "edge_strength": "strong",
        "relation_label": "直接使用", "rationale": "后一细点使用前一细点的定义", "confidence": 0.9,
    }


class BlockFirstModel:
    def __init__(self, *, atom_counts=None):
        self.atom_counts = atom_counts or {}

    def __call__(self, prompt, payload, _operation):
        if prompt in INTERNAL_PROMPTS:
            block = payload["block"]
            keys = [row["cite_key"] for row in payload.get("chunks", [])]
            count = self.atom_counts.get(block["code"], 3)
            atoms = [point(block, payload["module_path"], i, keys) for i in range(1, count + 1)]
            codes = [atom["code"] for atom in atoms]
            first_group_size = min(4, max(1, len(codes) - 1))
            buckets = [codes[:first_group_size]]
            buckets.extend(codes[start:start + 4] for start in range(first_group_size, len(codes), 4))
            steps = [
                {
                    "step_title": f"回答第{i}问", "step_role": "核心概念", "branch_condition": "",
                    "core_atoms": bucket, "extension_atoms": [], "intra_lines": [],
                }
                for i, bucket in enumerate(buckets, 1)
            ]
            edges = [local_edge(*codes[:2])] if count > 1 else []
            if len(buckets[0]) >= 2:
                steps[0]["intra_lines"] = [{
                    "from_atom_code": codes[0], "to_atom_code": codes[1],
                    "kind": "progression", "reason": "使用前一点的定义",
                }]
            return {
                "atoms": atoms,
                "atom_edges": edges,
                "plan": {"steps": steps, "narrative_summary": "、".join(atom["name"] for atom in atoms)},
                "interface_bindings": [
                    {
                        "from_block": predecessor["code"], "from_atom": predecessor["core_atoms"][0]["code"],
                        "target_step_index": len(steps), "to_atom": steps[-1]["core_atoms"][0],
                        "interface_role": "application_transfer", "bridge_explanation": "将前一组的定义用于本步的分析",
                    }
                    for predecessor in payload["predecessors"]
                ],
            }
        raise AssertionError(f"unexpected prompt: {prompt}")


class SemanticFixture:
    """Return a block draft with predictable atom names."""

    titles = ('极限', '连续性')

    def atom_names(self, block, chunks):
        index = int(block['code'][1:])
        title = self.titles[index - 1] if index <= len(self.titles) else block['short_title']
        return [f'{title}能力{i}' for i in range(1, 4)]

    def evidence_keys(self, name, chunks):
        return [chunk['cite_key'] for chunk in chunks]

    def block_internals(self, payload):
        block, chunks = payload['block'], payload.get('chunks', [])
        atoms = []
        for index, name in enumerate(self.atom_names(block, chunks), 1):
            keys = self.evidence_keys(name, chunks)
            atoms.append(dict(
                code=f'{block["code"]}-A{index}', module_code=block['module_code'],
                name=name, goal_statement=f'解释{name}的使用方法', parent_path=payload['module_path'],
                goal_type='公式推导', granularity_minutes=4, cognitive_level='理解',
                key_elements=[name], prerequisites_hint=[], common_misconceptions=[],
                branch_condition='', order=index,
                kind='模型', overview_role='concrete',
                point_question=f'如何掌握{name}？', parent_question=block['core_question'],
                covered_concepts=[name], evidence_chunk_keys=keys,
                evidence_roles=[{'cite_key': key, 'role': 'primary'} for key in keys],
            ))
        codes = [atom['code'] for atom in atoms]
        edges = [
            dict(from_atom=source, to_atom=target, edge_strength='strong',
                 relation_label='计算输入', rationale='前一步输出供后续调用', confidence=.9)
            for source, target in zip(codes, codes[1:])
        ]
        buckets = [codes[:2], codes[2:]] if len(codes) == 3 else [[code] for code in codes]
        roles = payload['profile']['step_roles']
        steps = [
            dict(step_title=f'学习第{index + 1}步', step_role=roles[index], core_atoms=bucket, extension_atoms=[],
                 branch_condition='',
                 intra_lines=[dict(from_atom_code=left, to_atom_code=right, kind='progression', reason='使用前项定义')
                              for left, right in zip(bucket, bucket[1:])])
            for index, bucket in enumerate(buckets)
        ]
        return {
            'atoms': atoms, 'atom_edges': edges,
            'plan': {'steps': steps, 'narrative_summary': '，然后'.join(atom['name'] for atom in atoms)},
            'interface_bindings': [
                dict(from_block=source['code'], from_atom=source['core_atoms'][-1]['code'], to_atom=codes[-1],
                     target_step_index=len(steps),
                     interface_role='prerequisite_handoff',
                     bridge_explanation='前块能力为后块的具体动作提供输入')
                for source in payload['predecessors']
            ],
        }
