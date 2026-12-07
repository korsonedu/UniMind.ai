"""Precise validation errors used by bounded semantic repair rounds."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from math import isfinite
import unicodedata

from .source_corpus import CITE_KEY_PATTERN

BRANCH_TERMS = ("分支", "分流", "路由", "鉴别", "诊断", "决策")
GOAL_TYPES = {"概念辨析", "公式推导", "实操计算", "机制分析", "对比区分", "综合应用", "操作方法", "排错诊断"}
COGNITIVE_LEVELS = {"记忆", "理解", "应用", "分析", "评价"}
ATOM_KINDS = ("概念", "制度分类", "理论", "模型", "公式计算", "比较辨析")
OVERVIEW_ROLES = ("intro", "synthesis", "concrete")
EVIDENCE_ROLES = ("primary", "derivation", "example", "extension")
RICH_ATOM_FIELDS = ("kind", "overview_role", "point_question", "parent_question", "covered_concepts")


def _nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def _branch_role(value):
    return any(term in value for term in BRANCH_TERMS)


def validate_atoms(atoms, modules, profile, *, min_atoms=6, require_rich=False):
    errors = []
    if len(atoms) < min_atoms:
        errors.append(f"atoms: total atom count must be at least {min_atoms}")
    module_map = {module["code"]: module for module in modules}
    codes = Counter(atom["code"] for atom in atoms)
    names = Counter(unicodedata.normalize("NFKC", atom["name"]).strip().casefold() for atom in atoms)
    covered = set()
    for atom in atoms:
        code = atom["code"]
        if codes[code] > 1:
            errors.append(f"{code}: duplicate atom code")
        name = unicodedata.normalize("NFKC", atom["name"]).strip().casefold()
        if not name or names[name] > 1:
            errors.append(f"{code}: empty or globally duplicate atom name")
        for field in ("goal_statement", "parent_path"):
            if not _nonempty(atom.get(field)):
                errors.append(f"{code}: {field} must be nonempty")
        minutes = atom.get("granularity_minutes")
        if type(minutes) is not int or not 3 <= minutes <= 6:
            errors.append(f"{code}: granularity_minutes must be an integer in [3, 6]")
        for field in ("key_elements", "prerequisites_hint", "common_misconceptions"):
            values = atom.get(field)
            if not isinstance(values, list) or any(not _nonempty(value) for value in values):
                errors.append(f"{code}: {field} must contain nonempty strings")
        if not atom.get("key_elements"):
            errors.append(f"{code}: key_elements must be nonempty")
        if require_rich:
            errors.extend(f"{code}: missing {field}" for field in RICH_ATOM_FIELDS if field not in atom)
        if "kind" in atom and atom["kind"] not in ATOM_KINDS:
            errors.append(f"{code}: unsupported kind")
        if atom.get("overview_role", "concrete") not in OVERVIEW_ROLES:
            errors.append(f"{code}: unsupported overview_role")
        for field in ("point_question", "parent_question"):
            if field in atom and (not _nonempty(atom[field]) or not atom[field].rstrip().endswith(("?", "？"))):
                errors.append(f"{code}: {field} must be a nonempty question")
        if "covered_concepts" in atom:
            concepts = atom["covered_concepts"]
            if not isinstance(concepts, list) or any(not _nonempty(value) for value in concepts):
                errors.append(f"{code}: covered_concepts must contain nonempty strings")
        if atom.get("goal_type") not in GOAL_TYPES:
            errors.append(f"{code}: unsupported goal_type")
        if atom.get("cognitive_level") not in COGNITIVE_LEVELS:
            errors.append(f"{code}: unsupported cognitive_level")
        module_code = atom.get("module_code")
        if module_code not in module_map:
            errors.append(f"{code}: unknown module_code {module_code!r}")
            continue
        module = module_map[module_code]
        branch_text = f"{module['title']} {atom['name']} {atom.get('goal_type', '')}"
        if profile.require_branch_condition and _branch_role(branch_text) and not _nonempty(atom.get("branch_condition")):
            errors.append(f"{code}: diagnostic/decision atom requires branch_condition")
        ancestors = set()
        while module_code:
            if module_code in ancestors or module_code not in module_map:
                errors.append(f"{code}: invalid module ancestry at {module_code}")
                break
            ancestors.add(module_code)
            covered.add(module_code)
            module_code = module_map[module_code].get("parent_code")
    for code in module_map.keys() - covered:
        errors.append(f"{code}: module has no atoms in its subtree")
    return errors


def find_strong_cycle(edges):
    """Return the directed edges of one strong cycle, or an empty list."""
    adjacency = defaultdict(list)
    for edge in edges:
        if edge["edge_strength"] == "strong":
            adjacency[edge["from_atom"]].append(edge)
    state = {}
    for root in list(adjacency):
        if state.get(root):
            continue
        state[root] = 1
        stack = [(root, iter(adjacency[root]))]
        path = []
        while stack:
            node, children = stack[-1]
            edge = next(children, None)
            if edge is None:
                state[node] = 2
                stack.pop()
                if path:
                    path.pop()
                continue
            target = edge["to_atom"]
            if state.get(target) == 1:
                start = next(index for index, (code, _) in enumerate(stack) if code == target)
                return path[start:] + [edge]
            if state.get(target) != 2:
                state[target] = 1
                stack.append((target, iter(adjacency[target])))
                path.append(edge)
    return []


@dataclass(frozen=True)
class EdgeConflict:
    message: str
    pairs: frozenset[tuple[str, str]]
    synthesis_target: str | None = None


def edge_pair_key(edge):
    return tuple(sorted((edge["from_atom"], edge["to_atom"])))


def _strong_cycle_conflicts(edges):
    cycle = find_strong_cycle(edges)
    if not cycle:
        return
    outgoing = defaultdict(list)
    for edge in edges:
        if edge["edge_strength"] == "strong":
            outgoing[edge["from_atom"]].append(edge)

    # Only inspect reachability when there is a cycle. Find every cyclic component
    # so a repair round can handle independent cycles without spending a round each.
    reachable = {code: set() for code in outgoing}
    for code, visited in reachable.items():
        pending = [edge["to_atom"] for edge in outgoing[code]]
        while pending:
            target = pending.pop()
            if target not in visited:
                visited.add(target)
                pending.extend(edge["to_atom"] for edge in outgoing.get(target, ()))
    assigned = set()
    for root, visited in reachable.items():
        if root in assigned or root not in visited:
            continue
        component = {code for code in visited if root in reachable.get(code, ())}
        assigned.update(component)
        related = [edge for code in sorted(component) for edge in outgoing[code] if edge["to_atom"] in component]
        cycle = find_strong_cycle(related)
        path = [cycle[0]["from_atom"], *(edge["to_atom"] for edge in cycle)]
        yield EdgeConflict("R1 strong prerequisite cycle: " + " -> ".join(path),
                           frozenset(map(edge_pair_key, related)))


def find_edge_conflicts(edges, atoms, profile, *, strict_rules=False):
    """Report validation failures with the original candidate pairs a repair can edit."""
    conflicts = []
    atom_map = {atom["code"]: atom for atom in atoms}
    seen = set()
    contrast_incident = defaultdict(list)
    contrast_pairs = []
    pair_strengths = defaultdict(set)
    strong_incoming = defaultdict(set)

    def report(message, pairs, synthesis_target=None):
        conflicts.append(EdgeConflict(message, frozenset(pairs), synthesis_target))

    for edge in edges:
        source, target = edge["from_atom"], edge["to_atom"]
        pair = (source, target)
        unordered = edge_pair_key(edge)
        strength = edge["edge_strength"]
        if source not in atom_map or target not in atom_map:
            report(f"R3 {pair}: unknown atom endpoint", [unordered])
            continue
        if source == target:
            report(f"R3 {pair}: self-loop", [unordered])
        if pair in seen:
            report(f"R3 {pair}: duplicate or mutually exclusive ordered relation", [unordered])
        seen.add(pair)
        if strength not in {"strong", "weak", "contrast", "bidirectional"}:
            report(f"R3 {pair}: invalid edge_strength", [unordered])
        if strict_rules:
            kinds = pair_strengths[unordered]
            if (strength == "contrast" and kinds & {"strong", "weak", "contrast"}
                    or strength in {"strong", "weak"} and "contrast" in kinds):
                report(f"R3 {pair}: contrast and prerequisite are mutually exclusive on an unordered pair", [unordered])
            kinds.add(strength)
            if strength == "strong" and source != target:
                strong_incoming[target].add(source)
                if atom_map[source].get("overview_role") == "synthesis":
                    report(f"R3 {pair}: synthesis atom cannot be a strong prerequisite source", [unordered])
        for field, low, high in (("confidence", 0, 1), ("similarity", -1, 1)):
            value = edge.get(field)
            if type(value) not in (int, float) or not isfinite(value) or not low <= value <= high:
                report(f"R3 {pair}: {field} outside finite [{low}, {high}]", [unordered])
        if not _nonempty(edge.get("rationale")):
            report(f"R3 {pair}: rationale must be nonempty", [unordered])
        if strength == "contrast":
            contrast_pairs.append(unordered)
            contrast_incident[source].append(unordered)
            contrast_incident[target].append(unordered)
        label = edge.get("relation_label", "").casefold()
        if strength == "strong" and any(term in label for term in ("包含", "从属", "组成", "上下级", "contains", "part_of", "is_a")):
            report(f"R5 {pair}: containment relation cannot be a strong prerequisite", [unordered])
    for code, incident in contrast_incident.items():
        degree = len(incident)
        if degree > 5:
            report(f"R3 {code}: contrast degree {degree} exceeds 5", incident)
    if edges and len(contrast_pairs) / len(edges) > profile.max_contrast_ratio:
        report(f"R3 contrast ratio exceeds profile maximum {profile.max_contrast_ratio}", contrast_pairs)
    if strict_rules:
        for code, atom in atom_map.items():
            incoming = strong_incoming[code]
            incoming_pairs = [tuple(sorted((source, code))) for source in incoming]
            if len(incoming) > 4:
                report(f"R1 {code}: strong prerequisite count exceeds 4", incoming_pairs)
            concrete = sum(atom_map[parent].get("overview_role") != "synthesis" for parent in incoming)
            if atom.get("overview_role") == "synthesis" and concrete < 2:
                report(f"R3 {code}: synthesis atom requires at least 2 non-synthesis strong prerequisites", [], code)
    conflicts.extend(_strong_cycle_conflicts(edges))
    return conflicts


def validate_edges(edges, atoms, profile, *, strict_rules=False):
    return [conflict.message for conflict in find_edge_conflicts(edges, atoms, profile, strict_rules=strict_rules)]


def _reachable(adjacency, source, target):
    pending = [source]
    visited = set()
    while pending:
        node = pending.pop()
        if node == target:
            return True
        if node not in visited:
            visited.add(node)
            pending.extend(adjacency.get(node, ()))
    return False


def validate_steps(plan, atoms, edges, profile):
    errors = []
    steps = plan["steps"]
    count = len(atoms)
    minimum, maximum = (2, 5) if count >= 4 else (1, count)
    if not minimum <= len(steps) <= maximum:
        errors.append(
            f"steps: got {len(steps)}, expected {minimum}..{maximum} steps for {count} atoms "
            f"(each step holds 1..4 atoms; merge or adjust into {minimum}..{maximum} steps)"
        )
    atom_map = {atom["code"]: atom for atom in atoms}
    memberships = []
    positions = {}
    adjacencies = []
    core_codes = []
    lines_count = 0
    for index, step in enumerate(steps):
        core, extension = step["core_atoms"], step["extension_atoms"]
        codes = core + extension
        if not core or len(codes) > 4:
            errors.append(f"step {index + 1}: requires core atoms and at most 4 total atoms")
        for field in ("step_title", "step_role"):
            if not _nonempty(step.get(field)):
                errors.append(f"step {index + 1}: {field} must be nonempty")
        memberships.extend(codes)
        core_codes.extend(core)
        positions.update({code: index for code in codes})
        adjacency = defaultdict(list)
        seen_lines = set()
        for line in step["intra_lines"]:
            source, target = line["from_atom_code"], line["to_atom_code"]
            kind = line["kind"]
            key = (source, target, kind)
            if source not in codes or target not in codes or source == target:
                errors.append(f"step {index + 1}: intra-line endpoints must be distinct atoms in the same step")
            if key in seen_lines:
                errors.append(f"step {index + 1}: duplicate intra-line {key}")
            seen_lines.add(key)
            if kind not in {"progression", "contrast"} or not _nonempty(line.get("reason")):
                errors.append(f"step {index + 1}: intra-line requires valid kind and reason")
            if kind == "progression":
                adjacency[source].append(target)
        adjacencies.append(adjacency)
        lines_count += len(step["intra_lines"])
        if profile.require_branch_condition and _branch_role(step["step_role"]) and not _nonempty(step.get("branch_condition")):
            errors.append(f"step {index + 1}: branching step requires branch_condition")
    frequency = Counter(memberships)
    missing = sorted(set(atom_map) - set(memberships))
    duplicated = sorted(code for code, value in frequency.items() if value > 1)
    unknown = sorted(set(memberships) - set(atom_map))
    if missing or duplicated or unknown:
        details = []
        if missing:
            details.append(f"missing={missing}")
        if duplicated:
            details.append(f"duplicated={duplicated}")
        if unknown:
            details.append(f"unknown={unknown}")
        errors.append("coverage: core_atoms + extension_atoms must be an exclusive complete partition of block atoms (" + ", ".join(details) + ")")
    if count >= 2 and lines_count > count // 2:
        errors.append(
            f"intra_lines: total {lines_count} exceeds {count // 2} "
            "(drop contrast/redundant lines, or move strong-edge targets to later steps so cross-step edges need 0 lines)"
        )
    for edge in edges:
        source, target = edge["from_atom"], edge["to_atom"]
        if edge["edge_strength"] != "strong" or source not in positions or target not in positions:
            continue
        if positions[source] > positions[target]:
            errors.append(f"backward strong edge: {source} -> {target}")
        if positions[source] == positions[target] and not _reachable(adjacencies[positions[source]], source, target):
            errors.append(
                f"same-step strong edge lacks directed intra-line path: {source} -> {target} "
                f"(move {target} to a later step than {source}, or add progression intra_line {source}->{target} in step {positions[source] + 1})"
            )
    if profile.require_branch_condition and len(steps) >= 2 and not any(_nonempty(step.get("branch_condition")) for step in steps):
        errors.append("diagnostic plan: at least one branching step requires branch_condition")
    summary = plan.get("narrative_summary", "")
    for code in core_codes:
        if code in atom_map and atom_map[code]["name"] not in summary:
            errors.append(f"narrative_summary: missing core atom name {atom_map[code]['name']}")
    return errors


def flag_tool_cross_module_strong_edges(edges, atoms):
    by_code = {atom["code"]: atom for atom in atoms}
    return [
        edge for edge in edges
        if edge["edge_strength"] == "strong"
        and edge["from_atom"] in by_code and edge["to_atom"] in by_code
        and by_code[edge["from_atom"]].get("kind") == "公式计算"
        and by_code[edge["from_atom"]].get("module_code") != by_code[edge["to_atom"]].get("module_code")
    ]


def validate_grounded_citations(atoms, valid_cite_keys):
    errors = []
    valid = set(valid_cite_keys)
    for atom in atoms:
        code = atom["code"]
        keys = atom.get("evidence_chunk_keys")
        if not isinstance(keys, list) or not keys:
            errors.append(f"{code}: evidence_chunk_keys must be a nonempty list")
            continue
        if any(not isinstance(key, str) or not CITE_KEY_PATTERN.fullmatch(key) for key in keys):
            errors.append(f"{code}: invalid citation key in {keys!r}")
            continue
        if len(set(keys)) != len(keys):
            errors.append(f"{code}: duplicate citations")
        if unknown := sorted(set(keys) - valid):
            errors.append(f"{code}: unknown citation keys {unknown}")
        if "evidence_roles" in atom:
            roles = atom["evidence_roles"]
            if (not isinstance(roles, list)
                    or any(not isinstance(role, dict) or role.get("role") not in EVIDENCE_ROLES
                           or not isinstance(role.get("cite_key"), str) for role in roles)
                    or Counter(role["cite_key"] for role in roles) != Counter(keys)):
                errors.append(f"{code}: each citation must have exactly one valid evidence role")
    return errors


BLOCK_COUNT_OUTSIDE_BOUNDS = "block repair: block count outside size bounds"


def validate_block_repair_plan(repair_result, current_blocks, all_atom_codes, size_bounds):
    blocks = repair_result.get("blocks")
    if not isinstance(blocks, list):
        return ["block repair: blocks must be a list"]
    errors = []
    if not size_bounds["min_blocks"] <= len(blocks) <= size_bounds["max_blocks"]:
        errors.append(BLOCK_COUNT_OUTSIDE_BOUNDS)
    expected = set(all_atom_codes)
    membership = Counter()
    block_codes = set()
    for block in blocks:
        if not isinstance(block, dict) or not _nonempty(block.get("code")):
            errors.append("block repair: every block needs a code")
            continue
        code = block["code"]
        if code in block_codes:
            errors.append(f"{code}: duplicate block code")
        block_codes.add(code)
        if not _nonempty(block.get("core_question")):
            errors.append(f"{code}: core_question must be nonempty")
        if not _nonempty(block.get("short_title")) or type(block.get("is_entry_block")) is not bool:
            errors.append(f"{code}: block needs short_title and is_entry_block")
        members = block.get("atom_codes")
        if not isinstance(members, list) or any(not _nonempty(atom) for atom in members):
            errors.append(f"{code}: atom_codes must be a list of nonempty strings")
            continue
        if not size_bounds["min_size"] <= len(members) <= size_bounds["max_size"]:
            errors.append(f"{code}: atom count outside size bounds")
        membership.update(members)
    if membership != Counter(expected):
        errors.append(f"block repair: atom coverage must be exclusive and complete "
                      f"(missing={sorted(expected - membership.keys())}, "
                      f"duplicate={sorted(code for code, count in membership.items() if count > 1)}, "
                      f"unknown={sorted(membership.keys() - expected)})")
    all_blocks = block_codes | {block["code"] for block in current_blocks}
    actions = repair_result.get("actions", [])
    if not isinstance(actions, list):
        return [*errors, "block repair: actions must be a list"]
    for row in actions:
        if not isinstance(row, dict) or row.get("action") not in ("split", "merge", "move") or not _nonempty(row.get("reason")):
            errors.append("block repair: action must provide its type and reason")
            continue
        for key, allowed in (("from_blocks", all_blocks), ("to_blocks", all_blocks), ("atom_codes", expected)):
            refs = row.get(key)
            if not isinstance(refs, list) or not refs or any(not isinstance(ref, str) or ref not in allowed for ref in refs):
                errors.append(f"block repair: action {key} must reference known items")
    return errors
