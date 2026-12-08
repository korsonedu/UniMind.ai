"""Generate and validate the teaching plan and handoffs for a single block."""

from collections import defaultdict
from dataclasses import asdict, dataclass, field
import json
import logging
import re
import unicodedata

from jsonschema import Draft202012Validator, ValidationError

from ai_assistant.services.facts.workbench_parsers import clean_resource_excerpt
from ai_assistant.services.ulr_structured import InvalidStructuredOutput

from .draft_compiler import (
    compile_atom_edges, compile_atoms, compile_interfaces, compile_plan_draft, normalize_draft, resolve_atom_id,
)
from .exceptions import AIResponseError, InvariantViolationError, PipelineRepairExhaustedError
from .prompts import draft_request_observation
from .schemas import schema_for
from .validators import validate_atoms, validate_edges, validate_grounded_citations, validate_steps


SOURCE_WINDOW_BYTES = 48 * 1024
INTERFACE_ROLES = {"prerequisite_handoff", "application_transfer", "diagnostic_escalation", "contrast_bridge"}
OPERATION = "knowledge_tree_block"
logger = logging.getLogger(__name__)


def summarize_block(block, plan, atoms):
    names = {atom["code"]: atom["name"] for atom in atoms}
    return {
        **{field: block[field] for field in ("code", "short_title", "core_question")},
        "core_atoms": [
            {"code": code, "name": names[code]}
            for step in plan["steps"] for code in step["core_atoms"]
        ],
    }


def _error_detail(error, field, default=None):
    while error is not None:
        if (value := getattr(error, field, None)) is not None:
            return value
        error = error.__cause__
    return default


def _describe(errors):
    return " | ".join(error["message"] if isinstance(error, dict) else error for error in errors)


def _bounded_request(name, request):
    from .prompts import fit_request_text, request_fits

    if "previous_reply" in request:
        previous = request["previous_reply"]
        try:
            json.dumps(previous, ensure_ascii=False, allow_nan=False).encode("utf-8")
        except ValueError:
            # Preserve an invalid decoded value visibly as text (e.g. a lone
            # surrogate), so it cannot make the next request unencodable.
            request = {**request, "previous_reply": {"invalid_json": json.dumps(previous, ensure_ascii=True)}}
    if request_fits(name, request, OPERATION):
        return request
    has_notes = bool(request.get("source_notes"))

    def minimum_notes(payload):
        if not has_notes:
            return payload
        return {**payload, "source_notes": [{**row, "note": row["note"][:1]} for row in payload["source_notes"]]}

    base = {key: value for key, value in request.items() if key != "previous_reply"}
    if "validation_errors" in request and not request_fits(name, minimum_notes(base), OPERATION):
        errors = [{**error, "message": error["message"][:512]} if isinstance(error, dict) else error[:512]
                  for error in request["validation_errors"]]
        request = {**request, "validation_errors": errors}
        base["validation_errors"] = errors
    if "previous_reply" in request and not request_fits(name, minimum_notes(request), OPERATION):
        # Keep the decoded draft verbatim where possible. Use an explicitly
        # labelled JSON prefix only when the previous result exceeds the request budget.
        previous = json.dumps(request["previous_reply"], ensure_ascii=False, separators=(",", ":"))

        def with_prefix(length):
            return {**base, "previous_reply": {"json_prefix": previous[:length], "truncated": True}}

        low, high = 0, len(previous)
        while low < high:
            middle = (low + high + 1) // 2
            if request_fits(name, minimum_notes(with_prefix(middle)), OPERATION):
                low = middle
            else:
                high = middle - 1
        request = with_prefix(low) if low else base
    if has_notes:
        return fit_request_text(name, request, OPERATION, "source_notes", "note", minimum=1)
    if not request_fits(name, request, OPERATION):
        raise InvariantViolationError(f"{name}: request metadata exceeds the structured request budget")
    return request


def _call_evidence_with_repair(call, name, payload, validate, block_code):
    repair = {}
    for _ in range(2):
        cause = None
        try:
            reply = call(name, _bounded_request(name, {**payload, **repair}))
        except (AIResponseError, InvalidStructuredOutput) as exc:
            if _error_detail(exc, "error_category") == "circuit_open":
                raise
            cause = exc
            repair = {"validation_errors": _error_detail(exc, "issues") or [str(exc)]}
            if (previous := _error_detail(exc, "parsed_payload")) is not None:
                repair["previous_reply"] = previous
        else:
            result, errors = validate(reply)
            if not errors:
                return result
            repair = {"validation_errors": errors[:8], "previous_reply": reply}
    raise PipelineRepairExhaustedError(
        f"{block_code} {name}: " + _describe(repair["validation_errors"])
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
    try:
        Draft202012Validator(schema_for("block_evidence_window", {})).validate(reply)
    except ValidationError as exc:
        return None, [_issue(exc)]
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


def _excerpt_notes(chunks):
    notes = []
    size = 2
    for chunk in chunks:
        note = clean_resource_excerpt(chunk.content, max_len=0)[:200] or chunk.content.strip()[:200]
        row = {"cite_key": chunk.cite_key, "note": note}
        row_bytes = _json_size(row) + 1
        if size + row_bytes > SOURCE_WINDOW_BYTES:
            break
        if note:
            notes.append(row)
            size += row_bytes
    return notes


def _source_context(call, payload, chunks, block_code):
    rows = [{**asdict(chunk), "anchor": f"[{chunk.cite_key}]"} for chunk in chunks]
    if _json_size(rows) <= SOURCE_WINDOW_BYTES:
        return {"chunks": rows}

    notes_by_chunk = defaultdict(list)
    for window in _source_windows(rows):
        keys = {row["cite_key"] for row in window}
        notes = _call_evidence_with_repair(
            call, "block_evidence_window", {**payload, "chunks": window},
            lambda reply: _validated_notes(reply, keys), block_code,
        )
        for row in notes:
            notes_by_chunk[row["cite_key"]].append(row["note"])
    notes = [{"cite_key": key, "note": "\n".join(excerpts)} for key, excerpts in notes_by_chunk.items()]
    return {"chunks": [], "source_notes": notes or _excerpt_notes(chunks)}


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


def _issue(error, section=None):
    parts = list(error.path)
    if section is not None and (not parts or parts[0] != section):
        parts.insert(0, section)
    path = "$" + "".join(f"[{part}]" if isinstance(part, int) else f".{part}" for part in parts)
    return {"path": path, "rule": error.validator, "message": error.message}


def _draft_sections(name, reply, payload):
    """Validate fields independently so a broken section cannot hide valid siblings."""
    errors = {}
    sections = {}
    if not isinstance(reply, dict):
        return sections, {"$": ["expected an object"]}
    schema = schema_for(name, payload)
    properties = schema["properties"]
    unexpected = reply.keys() - properties.keys()
    # A well-formed legacy draft can echo the empty server-owned interface list.
    if "plan" in properties and reply.get("interface_bindings") == []:
        unexpected.discard("interface_bindings")
    if unexpected:
        errors["$"] = [{"path": "$", "rule": "additionalProperties", "unexpected_keys": sorted(unexpected),
                        "allowed_keys": sorted(properties), "message": f"unexpected keys: {sorted(unexpected)}"}]
    for key, subschema in properties.items():
        if key not in reply:
            if key in schema["required"]:
                errors[key] = [{"path": "$", "rule": "required", "missing_keys": [key],
                                "message": f"missing required key: {key}"}]
            continue
        context = payload
        if key == "interface_bindings" and isinstance(reply.get("plan"), dict):
            context = {**payload, "plan": reply["plan"]}
        try:
            normalized = normalize_draft(name, {key: reply[key]}, context, validate=False)[key]
        except ValidationError as exc:
            errors[key] = [_issue(exc, key)]
            continue
        issues = []
        for error in Draft202012Validator(subschema).iter_errors(normalized):
            issues.append(_issue(error, key))
            if len(issues) == 8:
                break
        if issues:
            errors[key] = issues
        else:
            sections[key] = normalized
    return sections, errors


@dataclass
class _DraftAssessment:
    reply: object = None
    errors: dict = field(default_factory=dict)
    atoms: list = field(default_factory=list)
    edges: list = field(default_factory=list)
    id_map: dict = field(default_factory=dict)
    plan: dict | None = None
    interfaces: list = field(default_factory=list)
    cause: Exception | None = None
    request_id: str | None = None

    def result(self):
        return {"atoms": self.atoms, "atom_edges": self.edges, "plan": self.plan, "interfaces": self.interfaces}

    def diagnostics(self):
        return [issue for issues in self.errors.values() for issue in issues][:8]


class _BlockCompiler:
    def __init__(self, payload, chunks, profile, existing_atoms, existing_edges, validate_global_edges, checkpoint):
        self.payload = payload
        self.block = payload["block"]
        self.module_path = payload["module_path"]
        self.predecessors = payload["predecessors"]
        self.profile = profile
        self.existing_atoms = existing_atoms
        self.existing_edges = existing_edges
        self.validate_global_edges = validate_global_edges
        self.validate_checkpoint = checkpoint
        self.by_key = {chunk.cite_key: chunk for chunk in chunks}
        self.cite_keys = {row["cite_key"] for row in payload.get("source_notes", payload["chunks"])}

    def _atoms(self, section, assessment):
        try:
            atoms, assessment.id_map = compile_atoms(section, block=self.block, module_path=self.module_path,
                                                    existing_atoms=self.existing_atoms)
        except ValidationError as exc:
            assessment.errors["atoms"] = [_issue(exc)]
            return []
        module = {"code": self.block["module_code"]}
        errors = validate_atoms(atoms, [module], self.profile, require_rich=True)
        existing_names = {unicodedata.normalize("NFKC", atom["name"]).strip().casefold()
                          for atom in self.existing_atoms}
        errors.extend(f"{atom['code']}: atom name is already in this block" for atom in atoms
                      if unicodedata.normalize("NFKC", atom["name"]).strip().casefold() in existing_names)
        if self.by_key:
            errors.extend(validate_grounded_citations(atoms, self.cite_keys, require_roles=True))
        if errors:
            assessment.errors["atoms"] = errors
            return []
        return [_source_metadata(atom, self.by_key) for atom in atoms] if self.by_key else atoms

    def _edges(self, section, new_atoms, assessment):
        new_codes = {atom["code"] for atom in new_atoms}
        new_edges = compile_atom_edges(section, assessment.id_map)
        errors = [f"edge {edge['from_atom']} -> {edge['to_atom']} must involve a new atom" for edge in new_edges
                  if not {edge["from_atom"], edge["to_atom"]} & new_codes]
        edges = [*self.existing_edges, *new_edges]
        if self.validate_global_edges is not None:
            errors.extend(validate_edges(edges, assessment.atoms, self.profile))
            errors.extend(self.validate_global_edges(assessment.atoms, edges))
        else:
            # A historical synthesis atom may derive its prerequisites from another block.
            inherited = {error for error in validate_edges(self.existing_edges, self.existing_atoms,
                                                           self.profile, strict_rules=True)
                         if error.endswith(": synthesis atom requires at least 2 non-synthesis strong prerequisites")}
            errors.extend(error for error in validate_edges(edges, assessment.atoms, self.profile, strict_rules=True)
                          if error not in inherited)
        if errors:
            assessment.errors["atom_edges"] = errors
        return edges

    def assess(self, name, reply):
        sections, errors = _draft_sections(name, reply, self.payload)
        checked = _DraftAssessment(reply=reply, errors=errors)
        if "atoms" not in sections or not (new_atoms := self._atoms(sections["atoms"], checked)):
            return checked
        checked.atoms = [*self.existing_atoms, *new_atoms]
        if "atom_edges" in sections:
            checked.edges = self._edges(sections["atom_edges"], new_atoms, checked)
        if "plan" not in sections:
            return checked
        # New invalid edges must not block validation of the teaching content.
        step_edges = self.existing_edges if "atom_edges" in checked.errors else checked.edges
        checked.plan = compile_plan_draft(
            sections["plan"], checked.atoms, step_edges, checked.id_map, legacy_plan=reply["plan"],
        )
        if plan_errors := validate_steps(checked.plan, checked.atoms, step_edges, self.profile):
            checked.errors["plan"] = plan_errors
        if "interface_bindings" not in checked.errors:
            bindings = compile_interfaces(sections.get("interface_bindings", []), block=self.block,
                                          predecessors=self.predecessors, plan=checked.plan, id_map=checked.id_map)
            checked.interfaces, interface_errors = _normalize_interfaces(
                bindings, self.predecessors, checked.plan, self.block["code"],
            )
            if interface_errors:
                checked.errors["interface_bindings"] = interface_errors
        if not checked.errors and self.validate_checkpoint is not None:
            try:
                self.validate_checkpoint(checked.result())
            except InvariantViolationError as exc:
                checked.errors["$"] = [str(exc)]
        return checked


def _request_draft(call, name, payload):
    observation = {}
    token = draft_request_observation.set(observation)
    try:
        reply = call(name, _bounded_request(name, payload))
    except (AIResponseError, InvalidStructuredOutput) as exc:
        if _error_detail(exc, "error_category") == "circuit_open":
            raise
        return (_error_detail(exc, "parsed_payload"), exc,
                _error_detail(exc, "request_id") or observation.get("request_id"))
    else:
        return reply, None, observation.get("request_id")
    finally:
        draft_request_observation.reset(token)


def _assess_reply(compiler, name, reply, error, request_id):
    checked = compiler.assess(name, reply) if reply is not None or error is None else _DraftAssessment()
    checked.request_id = request_id
    if error is not None:
        checked.cause = error
        issues = _error_detail(error, "issues") or [str(error)]
        if not checked.errors:
            checked.errors["$"] = issues
        elif (transport_issues := _error_detail(error, "issues")):
            # The transport observes the reply before compilation and supplies
            # richer schema details including allowed and unexpected keys.
            for issue in reversed(transport_issues):
                match = re.match(r"^\$\.([\w]+)", issue["path"])
                section = match[1] if match else "$"
                if section in checked.errors:
                    checked.errors[section].insert(0, issue)
    return checked


def _repair_exhausted(block_code, name, assessment):
    errors = assessment.diagnostics()
    failure = PipelineRepairExhaustedError(f"{block_code} {name}: {_describe(errors)}")
    failure.issues = errors
    failure.parsed_payload = assessment.reply
    failure.request_id = assessment.request_id
    raise failure from assessment.cause


def _apply_edge_patch(rows, patch, id_map):
    def pair(edge):
        return tuple(resolve_atom_id(edge[key], id_map) for key in ("from_atom", "to_atom"))

    removed = {pair(edge) for edge in patch["remove"]}
    upserts = {pair(edge): edge for edge in patch["upsert"]}
    if len(upserts) != len(patch["upsert"]):
        raise InvariantViolationError("edge patch supplies conflicting upserts for the same ordered pair")
    replaced = set(upserts)
    result = []
    for edge in rows:
        key = pair(edge)
        if key in upserts:
            result.append(upserts.pop(key))
        elif key not in removed and key not in replaced:
            result.append(edge)
    return [*result, *upserts.values()]


def _surgical_repair(call, name, payload, previous, compiler):
    fields = set(previous.errors)
    if fields == {"interface_bindings"} and compiler.predecessors:
        tool = "repair_block_interfaces"
    elif "plan" in fields and fields <= {"plan", "interface_bindings"} and previous.atoms:
        tool = "block_plan_and_interfaces"
    elif (fields == {"atom_edges"} and isinstance(previous.reply.get("atom_edges"), list)
          and all(isinstance(row, dict) and all(isinstance(row.get(key), str) for key in ("from_atom", "to_atom"))
                  for row in previous.reply["atom_edges"])):
        tool = "repair_block_edges"
    else:
        return None

    # The repair tools see precisely the locked teaching atoms and placement.
    request = {key: value for key, value in payload.items() if key not in {"chunks", "source_notes"}}
    request.update(atoms=previous.atoms, plan=previous.plan, validation_errors=previous.diagnostics())
    previous_bindings = {}
    if tool == "repair_block_edges":
        request["atom_edges"] = previous.reply["atom_edges"]
    else:
        request["atom_edges"] = previous.edges
    if tool == "block_plan_and_interfaces":
        for key in ("plan", "existing_atoms", "existing_atom_edges"):
            request.pop(key, None)
        if "plan" in previous.reply:
            request["previous_reply"] = {"plan": previous.plan if previous.plan is not None else previous.reply["plan"]}
        if "interface_bindings" not in fields and previous.interfaces:
            # Keep the semantic handoff and derive its target step again after the repair.
            bindings = [{key: row[key] for key in ("from_atom", "to_atom", "interface_role", "bridge_explanation")}
                        for row in previous.interfaces]
            request["previous_interface_bindings"] = bindings
            previous_bindings["interface_bindings"] = bindings
    reply, error, request_id = _request_draft(call, tool, request)
    if error is not None:
        return _assess_reply(compiler, tool, reply, error, request_id)
    patch, errors = _draft_sections(tool, reply, request)
    if errors:
        return _DraftAssessment(reply=reply, errors=errors, request_id=request_id)
    if tool == "repair_block_interfaces":
        merged = {**previous.reply, **patch}
    elif tool == "block_plan_and_interfaces":
        merged = {**previous.reply, **previous_bindings, **patch, "plan": reply["plan"]}
    else:
        try:
            edges = _apply_edge_patch(previous.reply["atom_edges"], patch, previous.id_map)
        except InvariantViolationError as exc:
            return _DraftAssessment(reply=reply, errors={"atom_edges": [str(exc)]}, request_id=request_id)
        merged = {**previous.reply, "atom_edges": edges}
    return _assess_reply(compiler, name, merged, None, request_id)


def _split_draft(call, name, payload, compiler):
    tool = "block_atoms_and_edges"
    checked = _assess_reply(compiler, tool, *_request_draft(call, tool, payload))
    code = payload["block"]["code"]
    if checked.errors:
        _repair_exhausted(code, tool, checked)

    tool = "block_plan_and_interfaces"
    request = {key: value for key, value in payload.items()
               if key not in {"chunks", "source_notes", "existing_atoms", "existing_atom_edges"}}
    request.update(atoms=checked.atoms, atom_edges=checked.edges)
    second, error, request_id = _request_draft(call, tool, request)
    # Only merge declared stage-two fields. A malformed second call must never replace the validated atoms.
    plan, errors = _draft_sections(tool, second, request)
    if errors or error is not None:
        diagnostics = _error_detail(error, "issues") or [str(error)]
        failed = _DraftAssessment(reply=second, errors=errors or {"$": diagnostics}, cause=error, request_id=request_id)
        _repair_exhausted(code, tool, failed)
    combined = _assess_reply(compiler, name, {**checked.reply, **plan, "plan": second["plan"]}, None, request_id)
    if combined.errors:
        _repair_exhausted(code, tool, combined)
    return combined.result()


def _generate_draft(call, name, payload, compiler):
    reply, error, request_id = _request_draft(call, name, payload)
    if _error_detail(error, "error_category") == "truncated_length":
        return _split_draft(call, name, payload, compiler)
    previous = _assess_reply(compiler, name, reply, error, request_id)
    if not previous.errors:
        return previous.result()
    diagnostics = previous.diagnostics()
    summaries = [" ".join((issue["message"] if isinstance(issue, dict) else issue).split())[:240]
                 for issue in diagnostics]
    logger.info("Repairing knowledge builder block block_code=%s tool=%s request_id=%s sections=%s errors=%s",
                payload["block"]["code"], name, previous.request_id, sorted(previous.errors), summaries)
    repaired = _surgical_repair(call, name, payload, previous, compiler)
    if repaired is None:
        request = {**payload, "validation_errors": diagnostics}
        if reply is not None:
            request["previous_reply"] = reply
        repaired = _assess_reply(compiler, name, *_request_draft(call, name, request))
    if _error_detail(repaired.cause, "error_category") == "truncated_length":
        return _split_draft(call, name, payload, compiler)
    if repaired.errors:
        if not isinstance(repaired.reply, dict) or "atoms" not in repaired.reply:
            repaired.reply = previous.reply
        _repair_exhausted(payload["block"]["code"], name, repaired)
    return repaired.result()


def _should_escalate(error):
    return isinstance(error, PipelineRepairExhaustedError) or _error_detail(error, "error_category") == "circuit_open"


def _escalate_block(fallback_call, name, payload, compiler, failure):
    def scoped_fallback(tool, request):
        return fallback_call(tool, request, failure)

    request = {**payload, "validation_errors": _error_detail(failure, "issues") or [str(failure)]}
    if (previous := _error_detail(failure, "parsed_payload")) is not None:
        request["previous_reply"] = previous
    checked = _assess_reply(compiler, name, *_request_draft(scoped_fallback, name, request))
    if checked.errors:
        _repair_exhausted(payload["block"]["code"], name, checked)
    return checked.result()


def generate_block_internals(
    call, context, block, module_path, predecessors, chunks, profile, *, existing_atoms=(), existing_atom_edges=(),
    validate_global_edges=None, validate_checkpoint=None, fallback_call=None,
):
    """Generate and validate new teaching content while keeping historical graft atoms locked."""
    payload = {
        **context, "profile": profile.as_dict(), "block": block,
        "module_path": module_path, "predecessors": predecessors,
    }
    if existing_atoms:
        payload.update(existing_atoms=list(existing_atoms), existing_atom_edges=list(existing_atom_edges))
    name = "grounded_block_internals" if chunks else "block_internals"

    def compiler_for(source_context):
        request = {**payload, **source_context}
        return request, _BlockCompiler(request, chunks, profile, existing_atoms, existing_atom_edges,
                                       validate_global_edges, validate_checkpoint)

    try:
        source_context = _source_context(call, payload, chunks, block["code"])
    except Exception as exc:
        if fallback_call is None or not _should_escalate(exc):
            raise
        # Evidence extraction shares the block route. Escalate with grounded
        # excerpts when that route cannot produce usable evidence notes.
        request, compiler = compiler_for({"chunks": [], "source_notes": _excerpt_notes(chunks)})
        return _escalate_block(fallback_call, name, request, compiler, exc)

    request, compiler = compiler_for(source_context)
    try:
        return _generate_draft(call, name, request, compiler)
    except Exception as exc:
        if fallback_call is None or not _should_escalate(exc):
            raise
        return _escalate_block(fallback_call, name, request, compiler, exc)
