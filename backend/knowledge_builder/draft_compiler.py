"""Normalize model drafts and compile server-owned fields into IR v1."""

from collections import Counter, defaultdict
from heapq import heapify, heappop, heappush
import json
import re
import unicodedata

from jsonschema import Draft202012Validator, ValidationError

from .canonical_ir import normalize_modules
from .exceptions import InvariantViolationError
from .schemas import schema_for


MAX_ORDER = 2_147_483_647
BLOCK_DRAFTS = {
    "block_internals", "grounded_block_internals", "block_atoms_and_edges",
    "block_plan_and_interfaces", "repair_block_interfaces", "repair_block_edges",
}
NORMALIZED_DRAFTS = BLOCK_DRAFTS | {"plan_blocks", "plan_source_blocks"}
LOCAL_ID = re.compile(r"A[1-9][0-9]*\Z")
SUMMARY_ID = re.compile(r"\[([^\[\]\n]+)\]|\{([^{}\n]+)\}")
MACHINE_FIELDS = {
    "id", "code", "parent_code", "module_code", "from_atom", "to_atom", "from_atom_code", "to_atom_code",
    "from_block", "to_block", "cite_key", "evidence_chunk_keys", "source_node_refs", "core_atoms", "extension_atoms",
    "cognitive_level", "edge_strength", "goal_type", "interface_role", "kind", "overview_role", "role",
}


def _identifier(value):
    return unicodedata.normalize("NFKC", value).strip()


def _normalize_fields(value, field=None):
    if isinstance(value, str):
        return _identifier(value) if field in MACHINE_FIELDS else value.strip()
    if isinstance(value, list):
        return [_normalize_fields(item, field) for item in value]
    if isinstance(value, dict):
        return {key: _normalize_fields(item, key) for key, item in value.items()}
    return value


def _unique(values):
    # JSON identity preserves the distinction between a boolean and a number
    # even inside a nested draft object.
    unique = {}
    for value in values:
        unique.setdefault(json.dumps(value, sort_keys=True, ensure_ascii=False), value)
    return list(unique.values())


def _whole_int(value):
    return int(value) if isinstance(value, float) and value.is_integer() else value


def _bounded_integer(value, minimum=0):
    value = _whole_int(value)
    return type(value) is int and minimum <= value <= MAX_ORDER


def _rows(data, key):
    rows = data.get(key)
    if isinstance(rows, list):
        yield from ((index, row) for index, row in enumerate(rows) if isinstance(row, dict))


def _remove_echo(row, key, path, projected, matches, message):
    if key not in row:
        return
    if not matches(row[key]):
        raise ValidationError(f"{key}: {message}", path=(*path, key), validator="server_owned_field")
    del row[key]
    projected.append((*path, key))


def _without_echoes(row, echoes):
    return {key: value for key, value in row.items() if key not in echoes}


def _normalize_planning(reply, context, grounded, projected):
    module_echoes = {"path", "depth", "order"}
    modules = reply.get("modules")
    derived = {}
    if isinstance(modules, list) and modules and all(isinstance(row, dict) for row in modules):
        slim = [_without_echoes(row, module_echoes) for row in modules]
        # Resolve actual paths before checking either the length or echoed values.
        if all(all(isinstance(row.get(field), str) for field in ("code", "parent_code", "title")) for row in slim):
            try:
                derived = {row["code"]: row for row in normalize_modules(slim)}
            except InvariantViolationError as exc:
                raise ValidationError(str(exc), path=("modules",), validator="module_ancestry") from exc
        if any(len(module["path"]) > 500 for module in derived.values()):
            raise ValidationError("normalized module paths must be at most 500 characters", path=("modules",),
                                  validator="maxLength")
    for index, row in _rows(reply, "modules"):
        path = ("modules", index)
        expected = derived.get(row.get("code")) if isinstance(row.get("code"), str) else None
        if expected is not None:
            _remove_echo(row, "path", path, projected, lambda value: value == expected["path"],
                         "must match the module ancestry")
            _remove_echo(row, "depth", path, projected,
                         lambda value: _bounded_integer(value, 1) and _whole_int(value) == expected["depth"],
                         "must match the module ancestry")
        _remove_echo(row, "order", path, projected, _bounded_integer, "must be a PostgreSQL non-negative integer")
    refs = {_identifier(node["source_node_ref"]): node["source_node_ref"] for node in context.get("source_nodes", ())}
    for index, row in _rows(reply, "blocks"):
        path = ("blocks", index)
        _remove_echo(row, "is_entry_block", path, projected, lambda value: type(value) is bool,
                     "must be a boolean when supplied")
        _remove_echo(row, "order", path, projected, _bounded_integer, "must be a PostgreSQL non-negative integer")
        if not grounded:
            _remove_echo(row, "source_node_refs", path, projected, lambda value: value == [],
                         "an ungrounded block cannot claim source nodes")
        elif isinstance(row.get("source_node_refs"), list):
            row["source_node_refs"] = [
                refs.get(ref, ref) if isinstance(ref, str) else ref for ref in row["source_node_refs"]
            ]


def _predecessor_owners(predecessors):
    return {atom["code"]: row["code"] for row in predecessors for atom in row["core_atoms"]}


def _normalize_atoms(reply, context, grounded, projected):
    block = context["block"]
    prefix = _identifier(f'{block["code"]}-')
    for index, row in _rows(reply, "atoms"):
        path = ("atoms", index)
        if "code" in row:
            legacy = row["code"]
            # An explicit canonical new ID is kept distinct from A<n> during a graft.
            supplied = row.setdefault("id", legacy)
            _remove_echo(
                row, "code", path, projected,
                lambda value: isinstance(value, str) and isinstance(supplied, str)
                and value in {supplied, prefix + supplied},
                "conflicts with the atom id",
            )
        atom_id = row.get("id")
        if isinstance(atom_id, str) and not LOCAL_ID.fullmatch(atom_id):
            if not atom_id.startswith(prefix) or not LOCAL_ID.fullmatch(atom_id.removeprefix(prefix)):
                raise ValidationError(f"{atom_id!r} is not an A<number> ID in block {block['code']}",
                                      path=(*path, "id"), validator="atom_id")
        _remove_echo(row, "module_code", path, projected, lambda value: value == _identifier(block["module_code"]),
                     "must match the block's module_code")
        _remove_echo(row, "parent_path", path, projected, lambda value: value == context["module_path"].strip(),
                     "must match the full module_path")
        _remove_echo(row, "order", path, projected, _bounded_integer, "must be a PostgreSQL non-negative integer")
        for field in ("key_elements", "covered_concepts"):
            if isinstance(row.get(field), list):
                row[field] = _unique(row[field])
        if "granularity_minutes" in row:
            row["granularity_minutes"] = _whole_int(row["granularity_minutes"])
        for field in ("point_question", "parent_question"):
            if isinstance(question := row.get(field), str) and question and not question.endswith(("?", "？")):
                row[field] = f"{question}？"

        if grounded:
            if isinstance(row.get("evidence_roles"), list):
                row.setdefault("citations", row["evidence_roles"])
            if isinstance(row.get("citations"), list):
                row["citations"] = _unique(row["citations"])
            citations = row.get("citations")
            expected_keys = [item["cite_key"] for item in citations
                             if isinstance(item, dict) and "cite_key" in item] if isinstance(citations, list) else None
            _remove_echo(row, "evidence_roles", path, projected,
                         lambda value: isinstance(value, list) and _unique(value) == citations,
                         "must match citations")
            _remove_echo(row, "evidence_chunk_keys", path, projected,
                         lambda value: isinstance(value, list) and expected_keys is not None
                         and all(isinstance(key, str) for key in [*value, *expected_keys])
                         and set(value) == set(expected_keys),
                         "must match citation keys")
        else:
            for field in ("evidence_chunk_keys", "evidence_roles"):
                _remove_echo(row, field, path, projected, lambda value: value == [],
                             "an ungrounded atom cannot cite sources")


def _normalize_plan(reply, projected):
    plan = reply.get("plan")
    if not isinstance(plan, dict):
        return
    for index, step in _rows(plan, "steps"):
        path = ("plan", "steps", index)
        _remove_echo(step, "step_index", path, projected,
                     lambda value: _bounded_integer(value, 1) and _whole_int(value) == index + 1,
                     "must match its position in the draft")
        if "intra_lines" in step:
            del step["intra_lines"]
            projected.append((*path, "intra_lines"))


def _normalize_interfaces(name, reply, context, projected):
    predecessors = context.get("predecessors", ())
    if not predecessors and name != "repair_block_interfaces":
        _remove_echo(reply, "interface_bindings", (), projected, lambda value: value == [],
                     "must be empty when there are no predecessors")
        return
    owners = {_identifier(code): _identifier(block) for code, block in _predecessor_owners(predecessors).items()}
    block_code = _identifier(context["block"]["code"])
    prefix = block_code + "-"
    plan = reply.get("plan", context.get("plan"))
    placement = {}
    if isinstance(plan, dict):
        for index, step in _rows(plan, "steps"):
            for field in ("core_atoms", "extension_atoms"):
                if isinstance(codes := step.get(field), list):
                    for code in codes:
                        if isinstance(code, str):
                            placement[_identifier(code)] = index + 1
    for code, index in list(placement.items()):
        alias = code.removeprefix(prefix)
        if LOCAL_ID.fullmatch(alias):
            placement.setdefault(alias if code != alias else prefix + alias, index)
    for index, row in _rows(reply, "interface_bindings"):
        path = ("interface_bindings", index)
        source = row.get("from_atom")
        _remove_echo(row, "from_block", path, projected,
                     lambda value: isinstance(source, str) and source in owners and value == owners[source],
                     "must own the predecessor core atom")
        _remove_echo(row, "to_block", path, projected, lambda value: value == block_code,
                     "must match the current block")
        target = row.get("to_atom")
        expected_step = placement.get(target) if isinstance(target, str) else None
        _remove_echo(row, "target_step_index", path, projected,
                     lambda value: _bounded_integer(value, 1) and (expected_step is None or value == expected_step),
                     (f"must match the target's draft step {expected_step}" if expected_step is not None
                      else "must be a positive PostgreSQL integer"))


def normalize_draft(name, reply, context, *, validate=True, on_projection=None):
    """Project recognized echoes and keep unknown or conflicting fields visible."""
    if name in NORMALIZED_DRAFTS and isinstance(reply, dict):
        reply = _normalize_fields(reply)
        projected = []
        if name in {"plan_blocks", "plan_source_blocks"}:
            _normalize_planning(reply, context, name == "plan_source_blocks", projected)
        else:
            properties = schema_for(name, context)["properties"]
            atom_properties = properties.get("atoms", {}).get("items", {}).get("properties", {})
            if "atoms" in reply and atom_properties:
                _normalize_atoms(reply, context, "citations" in atom_properties, projected)
            if "plan" in properties:
                _normalize_plan(reply, projected)
            if "interface_bindings" in reply and ("interface_bindings" in properties or "plan" in properties):
                _normalize_interfaces(name, reply, context, projected)
            for key in ("atom_edges", "remove", "upsert"):
                if key in properties and isinstance(reply.get(key), list):
                    if key != "remove":
                        for index, row in _rows(reply, key):
                            _remove_echo(row, "similarity", (key, index), projected,
                                         lambda value: type(value) in (int, float) and value == 0,
                                         "must be the uncomputed similarity 0")
                    reply[key] = _unique(reply[key])
        if projected and on_projection:
            on_projection(len(projected))
    if validate:
        Draft202012Validator(schema_for(name, context)).validate(reply)
    return reply


def compile_atoms(rows, *, block, module_path, existing_atoms=()):
    """Allocate canonical atom codes without changing historical atom identities."""
    prefix = f'{block["code"]}-'
    draft_prefix = _identifier(prefix)
    existing = {_identifier(row["code"]): row["code"] for row in existing_atoms}
    used = set(existing)
    aliases = dict(existing)
    ids = [row["id"] for row in rows]
    if len(ids) != len(set(value.removeprefix(draft_prefix) for value in ids)):
        raise ValidationError("duplicate local atom id", path=("atoms",), validator="uniqueItems")
    reserved = {draft_prefix + atom_id.removeprefix(draft_prefix) for atom_id in ids}
    mapping = {}
    next_number = 1
    for atom_id in ids:
        if atom_id in existing:
            raise ValidationError(f"{atom_id!r} is already an existing atom code; choose an unused id for the new atom",
                                  path=("atoms",), validator="atom_id")
        short_id = atom_id.removeprefix(draft_prefix)
        code = prefix + short_id
        if draft_prefix + short_id in used or len(code) > 40:
            while draft_prefix + f"A{next_number}" in used | reserved:
                next_number += 1
            code = prefix + f"A{next_number}"
            if len(code) > 40:
                raise ValidationError(f"block {block['code']!r} cannot allocate an atom code up to 40 characters",
                                      path=("atoms",), validator="atom_id")
        canonical_id = _identifier(code)
        used.add(canonical_id)
        mapping[atom_id] = code
        aliases.setdefault(short_id, code)
        aliases.setdefault(draft_prefix + short_id, code)
        aliases.setdefault(canonical_id, code)

    atoms = []
    for order, row in enumerate(rows, len(existing_atoms)):
        citations = row.get("citations", [])
        atoms.append({
            **_without_echoes(row, {"id", "citations"}),
            "code": mapping[row["id"]],
            "module_code": block["module_code"],
            "parent_path": module_path,
            "order": order,
            "evidence_chunk_keys": [citation["cite_key"] for citation in citations],
            "evidence_roles": [dict(citation) for citation in citations],
        })
    return atoms, aliases


def resolve_atom_id(value, id_map):
    value = _identifier(value)
    return id_map.get(value, value)


def compile_atom_edges(rows, id_map):
    unique = {}
    for row in rows:
        source, target = (resolve_atom_id(row[key], id_map) for key in ("from_atom", "to_atom"))
        edge = {**row, "from_atom": source, "to_atom": target, "similarity": 0.0}
        identity = edge
        if edge["edge_strength"] in {"contrast", "bidirectional"}:
            first, second = sorted((source, target))
            identity = {**edge, "from_atom": first, "to_atom": second}
        unique.setdefault(json.dumps(identity, sort_keys=True, ensure_ascii=False), edge)
    return list(unique.values())


def _progression_lines(step, strong):
    members = set(step["core_atoms"] + step["extension_atoms"])
    # A path of shorter dependencies already expresses its transitive edge.
    local = [edge for edge in strong if {edge["from_atom"], edge["to_atom"]} <= members]
    adjacency = defaultdict(list)
    for edge in local:
        adjacency[edge["from_atom"]].append(edge["to_atom"])
    progression = []
    for edge in local:
        source, target = edge["from_atom"], edge["to_atom"]
        visited = {source}
        pending = [code for code in adjacency[source] if code != target]
        while pending and target not in visited:
            code = pending.pop()
            if code not in visited:
                visited.add(code)
                pending.extend(adjacency[code])
        if target not in visited:
            progression.append({"from_atom_code": source, "to_atom_code": target, "kind": "progression",
                                "reason": edge["rationale"]})
    return progression


def _topological(membership, strong):
    position = {code: index for index, code in enumerate(membership)}
    incoming = Counter()
    children = defaultdict(set)
    for edge in strong:
        source, target = edge["from_atom"], edge["to_atom"]
        if source in position and target in position and target not in children[source]:
            incoming[target] += 1
            children[source].add(target)
    ready = [position[code] for code in membership if not incoming[code]]
    heapify(ready)
    ordered = []
    while ready:
        node = membership[heappop(ready)]
        ordered.append(node)
        for target in children[node]:
            incoming[target] -= 1
            if not incoming[target]:
                heappush(ready, position[target])
    return ordered


def _step_slice(step, codes):
    core = [code for code in codes if code in step["core_atoms"]]
    return {
        **step,
        "core_atoms": core or codes[:1],
        "extension_atoms": [code for code in codes if code not in (core or codes[:1])],
    }


def _rebalance(steps, atoms, strong):
    count = len(atoms)
    membership = [code for step in steps for code in step["core_atoms"] + step["extension_atoms"]]
    if Counter(membership) != Counter(atoms.keys()) or any(not step["core_atoms"] for step in steps):
        return steps
    locations = {code: index for index, step in enumerate(steps) for code in step["core_atoms"] + step["extension_atoms"]}
    backwards = any(
        edge["from_atom"] in locations and edge["to_atom"] in locations
        and locations[edge["from_atom"]] > locations[edge["to_atom"]] for edge in strong
    )
    lines = [len(_progression_lines(step, strong)) for step in steps]
    if (not backwards and sum(lines) <= count // 2
            and (count == 1 or len(steps) >= 2)
            and all(len(step["core_atoms"]) + len(step["extension_atoms"]) <= 4 for step in steps)):
        return steps
    ordered = _topological(membership, strong)
    if len(ordered) != count:  # The edge validator reports the cycle.
        return steps
    groups = []
    for code in ordered:
        origin = locations[code]
        if not groups or groups[-1][0] != origin or len(groups[-1][1]) == 4:
            groups.append((origin, []))
        groups[-1][1].append(code)
    steps = [_step_slice(steps[origin], codes) for origin, codes in groups]
    lines = [len(_progression_lines(step, strong)) for step in steps]
    rank = {code: index for index, code in enumerate(ordered)}
    while sum(lines) > count // 2 or (count >= 2 and len(steps) == 1):
        candidates = []
        for index, step in enumerate(steps):
            codes = sorted(step["core_atoms"] + step["extension_atoms"], key=rank.__getitem__)
            for cut in range(1, len(codes)):
                pieces = [_step_slice(step, codes[:cut]), _step_slice(step, codes[cut:])]
                line_counts = [len(_progression_lines(piece, strong)) for piece in pieces]
                promoted = sum(len(piece["core_atoms"]) for piece in pieces) - len(step["core_atoms"])
                score = (promoted, sum(line_counts) - lines[index], index, cut)
                if sum(lines) <= count // 2 or sum(line_counts) < lines[index]:
                    candidates.append((score, pieces, line_counts))
        # Splitting a valid multi-atom step into singleton steps always removes its
        # lines. For a DAG, a cut separating at least one endpoint exists.
        score, pieces, line_counts = min(candidates, key=lambda item: item[0])
        index = score[2]
        steps[index:index + 1] = pieces
        lines[index:index + 1] = line_counts
    return steps


def _append_sentence(summary, sentence):
    return summary + ("" if summary.endswith(("。", "！", "？", ".", "!", "?")) else "。") + sentence


def _legacy_contrasts(plan, names, id_map):
    contrasts = {}
    for _, step in _rows(plan, "steps"):
        for _, raw in _rows(step, "intra_lines"):
            line = _normalize_fields(raw)
            source, target, reason = (line.get(key) for key in ("from_atom_code", "to_atom_code", "reason"))
            if line.get("kind") != "contrast" or not all(isinstance(value, str) and value for value in (source, target, reason)):
                continue
            source, target = (resolve_atom_id(code, id_map) for code in (source, target))
            if source != target and source in names and target in names:
                contrasts.setdefault((frozenset((source, target)), reason), {
                    "from_atom_code": source, "to_atom_code": target, "kind": "contrast", "reason": reason,
                })
    return list(contrasts.values())


def _project_contrasts(steps, edges, legacy, atom_count):
    positions = {code: step for step in steps for code in step["core_atoms"] + step["extension_atoms"]}
    slots = atom_count // 2 - sum(len(step["intra_lines"]) for step in steps)
    displayed = set()
    notes = []
    edge_lines = [{"from_atom_code": edge["from_atom"], "to_atom_code": edge["to_atom"],
                   "kind": "contrast", "reason": edge["rationale"]}
                  for edge in edges if edge["edge_strength"] == "contrast"]
    for index, line in enumerate([*legacy, *edge_lines]):
        source, target = line["from_atom_code"], line["to_atom_code"]
        pair = frozenset((source, target))
        step = positions.get(source)
        if slots > 0 and step is not None and step is positions.get(target) and pair not in displayed:
            step["intra_lines"].append(line)
            displayed.add(pair)
            slots -= 1
        elif index < len(legacy):
            notes.append(line)
    return notes


def compile_plan_draft(plan, atoms, edges, id_map, *, legacy_plan=None):
    names = {atom["code"]: atom["name"] for atom in atoms}
    steps = [{
        **_without_echoes(step, {"intra_lines"}),
        "core_atoms": [resolve_atom_id(code, id_map) for code in step["core_atoms"]],
        "extension_atoms": [resolve_atom_id(code, id_map) for code in step["extension_atoms"]],
    } for step in plan["steps"]]
    legacy = _legacy_contrasts(plan if legacy_plan is None else legacy_plan, names, id_map)
    strong = [edge for edge in edges if edge["edge_strength"] == "strong"]
    steps = _rebalance(steps, names, strong)
    steps = [{**step, "step_index": index, "intra_lines": _progression_lines(step, strong)}
             for index, step in enumerate(steps, 1)]
    contrast_notes = _project_contrasts(steps, edges, legacy, len(atoms))

    def render(match):
        placeholder = match.group(1) or match.group(2)
        if placeholder is None:
            return match.group()
        # Compatibility-looking math such as [A₁] is literal teaching text.
        code = id_map.get(placeholder.strip())
        return names.get(code, match.group())

    # Literal atom names can themselves contain bracketed notation. Match
    # those names first so a second compilation cannot expand their text.
    literals = sorted({name for name in names.values() if SUMMARY_ID.search(name)}, key=lambda name: (-len(name), name))
    placeholders = re.compile("|".join([*(re.escape(name) for name in literals), SUMMARY_ID.pattern])) if literals else SUMMARY_ID
    summary = placeholders.sub(render, plan["narrative_summary"])
    for line in contrast_notes:
        source, target = (names[line[field]] for field in ("from_atom_code", "to_atom_code"))
        reason = line["reason"].rstrip("。！？.!?")
        summary = _append_sentence(summary, f"学习时还要对照“{source}”和“{target}”，{reason}。")
    core_names = _unique([names[code] for step in steps for code in step["core_atoms"] if code in names])
    if summary and (missing := [name for name in core_names if name not in summary]):
        summary = _append_sentence(summary, "本块还要掌握" + "、".join(f"“{name}”" for name in missing) + "。")
    return {"steps": steps, "narrative_summary": summary}


def compile_interfaces(rows, *, block, predecessors, plan, id_map):
    owners = _predecessor_owners(predecessors)
    sources = {_identifier(code): code for code in owners}
    positions = {code: step["step_index"] for step in plan["steps"]
                 for code in step["core_atoms"] + step["extension_atoms"]}
    result = []
    for row in rows:
        source = sources.get(row["from_atom"], row["from_atom"])
        target = resolve_atom_id(row["to_atom"], id_map)
        result.append({
            **row,
            "from_block": owners.get(source, ""),
            "from_atom": source,
            "to_atom": target,
            "to_block": block["code"],
            "target_step_index": positions.get(target, 0),
        })
    return result
