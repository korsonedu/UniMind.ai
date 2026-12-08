"""Generate and validate the teaching plan and handoffs for a single block."""

from collections import defaultdict
from dataclasses import asdict
import json
import re
import unicodedata

from .exceptions import AIResponseError, PipelineRepairExhaustedError
from .validators import validate_atoms, validate_edges, validate_grounded_citations, validate_steps


SOURCE_WINDOW_BYTES = 48 * 1024
INTERFACE_ROLES = {"prerequisite_handoff", "application_transfer", "diagnostic_escalation", "contrast_bridge"}


def summarize_block(block, plan, atoms):
    names = {atom["code"]: atom["name"] for atom in atoms}
    return {
        **{field: block[field] for field in ("code", "short_title", "core_question")},
        "core_atoms": [
            {"code": code, "name": names[code]}
            for step in plan["steps"] for code in step["core_atoms"]
        ],
    }


def _call_with_repair(call, name, payload, validate, block_code):
    repair = {}
    for _ in range(2):
        cause = None
        request = {**payload, **repair}
        if "source_notes" in request:
            from .prompts import fit_request_text

            request = fit_request_text(name, request, "knowledge_tree_block", "source_notes", "note", minimum=1)
        try:
            reply = call(name, request)
        except AIResponseError as exc:
            cause = exc
            repair = {"validation_errors": [str(exc)]}
        else:
            result, errors = validate(reply)
            if not errors:
                return result
            repair = {"validation_errors": errors, "previous_reply": reply}
    raise PipelineRepairExhaustedError(
        f"{block_code} {name}: " + " | ".join(repair["validation_errors"])
    ) from cause


def _json_size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _source_windows(chunks):
    window = []
    size = 0
    for chunk in chunks:
        text = chunk["content"]
        if _json_size(chunk) > SOURCE_WINDOW_BYTES:
            # JSON escapes can use six bytes per character. Keep the citation
            # key and the offset when a single source chunk needs splitting.
            fragment_size = SOURCE_WINDOW_BYTES // 8
            fragments = (
                {"cite_key": chunk["cite_key"], "anchor": chunk["anchor"],
                 "content": text[offset:offset + fragment_size], "content_offset": offset}
                for offset in range(0, len(text), fragment_size)
            )
        else:
            fragments = (chunk,)
        for fragment in fragments:
            fragment_bytes = _json_size(fragment) + 1
            if window and size + fragment_bytes + 1 > SOURCE_WINDOW_BYTES:
                yield window
                window, size = [], 0
            window.append(fragment)
            size += fragment_bytes
    if window:
        yield window


def _validated_notes(reply, keys):
    notes = reply["notes"]
    seen = set()
    errors = []
    for row in notes:
        key = row["cite_key"]
        note = row["note"]
        if key not in keys or key in seen:
            errors.append(f"evidence note has an unknown or duplicate cite_key: {key}")
        if not note.strip() or len(note) > 200:
            errors.append(f"{key}: evidence note must contain 1..200 characters")
        seen.add(key)
    return notes, errors


def _source_context(call, payload, chunks, block_code):
    rows = [{**asdict(chunk), "anchor": f"[{chunk.cite_key}]"} for chunk in chunks]
    if _json_size(rows) <= SOURCE_WINDOW_BYTES:
        return {"chunks": rows}

    notes_by_chunk = defaultdict(list)
    for window in _source_windows(rows):
        keys = {row["cite_key"] for row in window}
        notes = _call_with_repair(
            call, "block_evidence_window", {**payload, "chunks": window},
            lambda reply: _validated_notes(reply, keys), block_code,
        )
        for row in notes:
            notes_by_chunk[row["cite_key"]].append(row["note"])
    return {"chunks": [], "source_notes": [
        {"cite_key": key, "note": "\n".join(notes)} for key, notes in notes_by_chunk.items()
    ]}


def _source_metadata(atom, by_key):
    aliases = {key.split("#", 1)[0] for key in atom["evidence_chunk_keys"]}
    paths = sorted({
        (key.split("#", 1)[0], tuple(by_key[key].heading_path))
        for key in atom["evidence_chunk_keys"] if by_key[key].heading_path
    })
    return {
        **atom, "grounding_mode": "source_grounded", "source_support_count": len(aliases),
        "section_paths": [{"source_alias": alias, "heading_path": list(path)} for alias, path in paths],
    }


def _normalize_interfaces(bindings, predecessors, plan, block_code):
    sources = {row["code"]: {atom["code"] for atom in row["core_atoms"]} for row in predecessors}
    placement = {
        code: step["step_index"] for step in plan["steps"]
        for code in step["core_atoms"] + step["extension_atoms"]
    }
    seen = set()
    covered = set()
    errors = []
    for row in bindings:
        predecessor, source, target = (row[field] for field in ("from_block", "from_atom", "to_atom"))
        step = row["target_step_index"]
        pair = (source, target)
        if predecessor not in sources or source not in sources[predecessor]:
            errors.append(f"interface source {predecessor}/{source} must be a supplied predecessor core atom")
        elif type(step) is not int or step != placement.get(target):
            errors.append(f"interface target {target} does not belong to step {step}")
        elif pair in seen:
            errors.append(f"duplicate interface {source} -> {target}")
        elif row["interface_role"] not in INTERFACE_ROLES or not row["bridge_explanation"].strip():
            errors.append(f"interface {source} -> {target} requires a valid role and bridge explanation")
        else:
            seen.add(pair)
            covered.add(predecessor)
    if missing := sources.keys() - covered:
        errors.append(f"interfaces must cover every predecessor; missing {sorted(missing)}")
    return [{**row, "to_block": block_code} for row in bindings], errors


def generate_block_internals(
    call, context, block, module_path, predecessors, chunks, profile, *, existing_atoms=(), existing_atom_edges=(),
):
    """Return validated atoms, local edges, the full plan, and incoming interfaces.

    A graft can supply existing local atoms and edges. The model adds new
    atoms/edges and replans their combined membership without replacing them.
    """
    code = block["code"]
    module_code = block["module_code"]
    module = {"code": module_code, "title": module_path.rsplit(" > ", 1)[-1]}
    by_key = {chunk.cite_key: chunk for chunk in chunks}
    payload = {
        **context, "profile": profile.as_dict(), "block": block,
        "module_path": module_path, "predecessors": predecessors,
    }
    if existing_atoms:
        payload.update(existing_atoms=list(existing_atoms), existing_atom_edges=list(existing_atom_edges))
    source_context = _source_context(call, payload, chunks, code)
    payload.update(source_context)
    cite_keys = {row["cite_key"] for row in source_context.get("source_notes", source_context["chunks"])}
    atom_code_pattern = re.compile(re.escape(code) + r"-A[1-9][0-9]*\Z")
    existing_codes = {atom["code"] for atom in existing_atoms}
    existing_names = {unicodedata.normalize("NFKC", atom["name"]).strip().casefold() for atom in existing_atoms}
    # A historical synthesis atom may depend on a cross-block prerequisite.
    # Its original local deficiency can persist in a graft, and the combined
    # canonical graph will still validate all of its strong prerequisites.
    inherited_synthesis_errors = {
        error for error in validate_edges(existing_atom_edges, existing_atoms, profile, strict_rules=True)
        if error.endswith(": synthesis atom requires at least 2 non-synthesis strong prerequisites")
    }

    def validate(reply):
        new_atoms = [{**atom, "parent_path": module_path} for atom in reply["atoms"]]
        new_codes = {atom["code"] for atom in new_atoms}
        errors = validate_atoms(new_atoms, [module], profile, require_rich=True)
        for atom in new_atoms:
            atom_code = atom["code"]
            if atom["module_code"] != module_code:
                errors.append(f"{atom_code}: expected module_code {module_code}")
            if len(atom_code) > 40 or not atom_code_pattern.fullmatch(atom_code) or atom_code in existing_codes:
                errors.append(f"{atom_code}: expected unused code in {code}-A<number> format, with at most 40 characters")
            if unicodedata.normalize("NFKC", atom["name"]).strip().casefold() in existing_names:
                errors.append(f"{atom_code}: atom name is already in this block")
        if by_key:
            errors.extend(validate_grounded_citations(new_atoms, cite_keys, require_roles=True))
        elif any(atom.get("evidence_chunk_keys") or atom.get("evidence_roles") for atom in new_atoms):
            errors.append("ungrounded atoms cannot cite source chunks")
        if errors:
            return None, errors

        if by_key:
            new_atoms = [_source_metadata(atom, by_key) for atom in new_atoms]
        atoms = [*existing_atoms, *new_atoms]
        edges = [*existing_atom_edges]
        for edge in reply["atom_edges"]:
            if not {edge["from_atom"], edge["to_atom"]} & new_codes:
                errors.append(f"edge {edge['from_atom']} -> {edge['to_atom']} must involve a new atom")
            edges.append({**edge, "similarity": 0.0})
        errors.extend(
            error for error in validate_edges(edges, atoms, profile, strict_rules=True)
            if error not in inherited_synthesis_errors
        )
        raw_plan = reply["plan"]
        plan = {**raw_plan, "steps": [
            {**step, "step_index": index} for index, step in enumerate(raw_plan["steps"], 1)
        ]}
        errors.extend(validate_steps(plan, atoms, edges, profile))
        interfaces, interface_errors = _normalize_interfaces(reply["interface_bindings"], predecessors, plan, code)
        errors.extend(interface_errors)
        return {"atoms": atoms, "atom_edges": edges, "plan": plan, "interfaces": interfaces}, errors

    name = "grounded_block_internals" if by_key else "block_internals"
    return _call_with_repair(call, name, payload, validate, code)
