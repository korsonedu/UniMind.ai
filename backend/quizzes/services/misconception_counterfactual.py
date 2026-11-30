"""Deterministic checks for explicitly supported mathematical error rules."""

from dataclasses import dataclass, replace
from fractions import Fraction
from itertools import chain
from operator import add, mul, sub, truediv
import re
from typing import Literal
from unicodedata import normalize


_MATH_TRANSLATION = str.maketrans({"×": "*", "÷": "/", "⁄": "/", "−": "-", "≤": "<=", "≥": ">=", "²": "^2"})
_NUMBER = r"-?\d{1,12}(?:\.\d{1,12})?"
_SIGNED_CONSTANT = r"[+-]\d{1,12}(?:\.\d{1,12})?"
_TOKEN = r"(?:\d+(?:\.\d+)?|(?<![A-Za-z])[A-Za-z](?![A-Za-z])|[-+*/^=<>()\[\]])"
_FORMULA = re.compile(rf"{_TOKEN}(?:[ \t]*{_TOKEN})*")
_EQUALITY = re.compile(r"(?<![<>])=")
_NUMBER_EXPRESSION = re.compile(rf"\(?({_NUMBER})([+\-*/])({_NUMBER})\)?")
_LINEAR_INEQUALITY = re.compile(rf"({_NUMBER})([a-z])({_SIGNED_CONSTANT})?(<=?|>=?)({_NUMBER})")
_OPERATIONS = {"+": add, "-": sub, "*": mul, "/": truediv}
_STEP_BREAK = re.compile(
    r"[\n;；。!?！？,，]|(?<!\d)\.|\.(?!\d)|(?:-{1,2}>|→|⇒)|"
    r"\b(?=(?:but|then I corrected)\b)|(?=但(?:是|应|我|这)|而是)", re.IGNORECASE,
)
StepState = Literal["adopted", "rejected", "self_corrected", "tentative", "reported", "condition"]
Span = tuple[int, int]
_REJECTED = re.compile(
    r"\b(?:not\s+(?:that|equal|use|using|the case)|is(?:n't| not)\s+true|"
    r"do\s+not\s+(?:get|assume|take|write|have)|(?:don't|didn't)\s+(?:get|assume|take|write|have|use|think)|"
    r"(?:is|was|that's|this is)\s+(?:wrong|incorrect|invalid)|"
    r"(?:reject|retract|rule[sd]? out|discard|never used)|(?:cannot|can't)\s+(?:be|use|write))\b|"
    r"\bnot\s*(?=[\d(+-]|[a-z]\s*[=<>^])|"
    r"并非|不是|不等于|不能(?:写|用|取|是)|不应(?:写|用)|不成立|不对|错误|撤回|作废|划掉|排除",
    re.IGNORECASE,
)
_CORRECTION = re.compile(
    r"^(?:(?:but\s+)?(?:actually|instead|rather|correction|wait|sorry|oops|"
    r"(?:then\s+)?I corrected|I (?:correct|replace)|I changed my mind|I take that back|"
    r"(?:that|this|which)\s+(?:is|was)\s+(?:wrong|incorrect)|the correct)\b|"
    r"(?:但(?:是)?\s*)?(?:而是|其实|改成|应(?:该)?是|更正|纠正|我改|重新算))",
    re.IGNORECASE,
)
_STEP_REFERENCE = re.compile(r"\bstep\s+(\d+)\b|第\s*(\d+)\s*步", re.IGNORECASE)
_ALTERNATIVE = re.compile(r"\b(?:either|or|another (?:option|possibility))\b|要么|或者|另一种(?:可能|写法)", re.IGNORECASE)
_LINKED_ALTERNATIVE = re.compile(r"^(?:or\b|或者)", re.IGNORECASE)
_TENTATIVE = re.compile(
    r"\b(?:maybe|perhaps|consider|suppose|what if|if I|I wondered whether)\b|^(?:可能|也许|假设|如果|若按)",
    re.IGNORECASE,
)
_ADOPTION = re.compile(
    r"^(?:I (?:choose|will use|use|settle on|agree with)\b|I['’]ll use\b|(?:我|最终|最后)(?:选择|采用|确定|同意))",
    re.IGNORECASE,
)
_OTHER_PROPOSER = re.compile(
    r"^(?:(?:my|the|a|another)\s+)?(?:teacher|tutor|classmate|partner|friend|textbook|answer key)"
    r"(?:\s+(?:said|says|wrote|writes|suggested|suggests|got|gets|claims?|thinks?)\b|\s*[:：])|"
    r"^(?:据|我的|另一位)?(?:老师|同学|朋友|课本|参考答案)(?:说|写|认为|提出|给出|[:：])",
    re.IGNORECASE,
)
_CONDITION = re.compile(
    r"\b(?:if|when|whenever|provided that|assuming|depending on)\s+(?!I\b)|"
    r"\b(?:for|over)\s+(?=(?:all|every|real|integers?|positive|negative|nonzero|values?)\b|"
    r"[a-z]\s*(?:in\b|[=<>≤≥∈]))|"
    r"(?:仅当|只要|当|若|如果)(?!我)(?=\s*[A-Za-z])|(?:适用于|取值范围|定义域)", re.IGNORECASE,
)


@dataclass(frozen=True)
class Formula:
    text: str
    terms: tuple[str, ...]
    state: StepState
    span: Span


@dataclass(frozen=True)
class WorkStep:
    """A clause and its positions in the unmodified student answer."""

    text: str
    state: StepState
    span: Span
    proposer: Literal["student", "other"]
    correction_target: Span | None
    claim_end: int


def _clause_spans(text: str):
    cursor = 0
    for separator in chain(_STEP_BREAK.finditer(text), (None,)):
        stop = separator.start() if separator else len(text)
        clause = text[cursor:stop]
        if clause.strip():
            yield cursor + len(clause) - len(clause.lstrip()), cursor + len(clause.rstrip())
        if separator:
            cursor = separator.end()


def parse_step_states(text: str) -> tuple[WorkStep, ...]:
    steps = []
    labels = {}
    clauses = iter(_clause_spans(text))
    for start, end in clauses:
        clause = text[start:end]
        if _CORRECTION.fullmatch(clause) and not _REJECTED.search(clause) and (replacement := next(clauses, None)):
            end = replacement[1]
            clause = text[start:end]
        reference = _STEP_REFERENCE.search(clause)
        label = next(group for group in reference.groups() if group is not None) if reference else None
        if reference and reference.start() == 0 and (body := clause[reference.end():].lstrip()).startswith((":", "：")):
            labels.setdefault(label, []).append(len(steps))
            start = end - len(body[1:].lstrip())
            clause = text[start:end]
            reference = None

        other = bool(_OTHER_PROPOSER.match(clause))
        condition = _CONDITION.search(clause) if has_structural_work(clause) else None
        claim_end = condition.start() if condition else len(clause)
        claim = clause[:claim_end]
        condition_only = condition and (not claim.strip() or _LINKED_ALTERNATIVE.fullmatch(claim.strip()))
        rejected = _REJECTED.search(claim)
        correction = _CORRECTION.match(claim)
        target = None
        if not other and reference and (correction or rejected):
            if len(indices := labels.get(label, [])) == 1:
                target = indices[0]
        elif not other and correction and steps:
            previous = (index for index in range(len(steps) - 1, -1, -1)
                        if steps[index].state == "adopted" and steps[index].proposer == "student")
            if has_structural_work(claim):
                target = next((index for index in previous if any(_structural(formula)
                               for formula in _step_formulas(steps[index]))), None)
            else:
                target = next(previous, None)
        if target is not None and steps[target].state == "adopted":
            steps[target] = replace(steps[target], state="self_corrected")

        alternative = _ALTERNATIVE.search(claim)
        if not other and not condition_only and _LINKED_ALTERNATIVE.match(claim) and steps and steps[-1].state == "adopted":
            steps[-1] = replace(steps[-1], state="tentative")
        if other:
            state = "reported"
        elif condition_only:
            state = "condition"
        elif rejected:
            state = "rejected"
        elif alternative or (not _ADOPTION.match(claim) and _TENTATIVE.search(claim)):
            state = "tentative"
        else:
            state = "adopted"
        step = WorkStep(clause, state, (start, end), "other" if other else "student",
                        steps[target].span if target is not None else None, claim_end)
        if state == "adopted" and reference and target is not None:
            labels[label] = [len(steps)]
        if state == "adopted" and _ADOPTION.match(claim):
            # If a branch repeats an earlier claim, a later choice can supersede that claim.
            branches = set()
            for earlier in reversed(steps):
                if earlier.state == "adopted" and _ADOPTION.match(earlier.text):
                    break
                if earlier.state == "tentative":
                    branches.update(formula.terms for formula in _step_formulas(earlier))
            chosen = {formula.terms for formula in _step_formulas(step)}
            if chosen & branches:
                for index, earlier in enumerate(steps):
                    if earlier.state == "adopted" and any(formula.terms in branches - chosen
                                                          for formula in _step_formulas(earlier)):
                        steps[index] = replace(earlier, state="self_corrected")
        steps.append(step)
    return tuple(steps)


def has_unresolved_alternatives(steps: tuple[WorkStep, ...]) -> bool:
    for step in reversed(steps):
        if step.state == "adopted" and _ADOPTION.match(step.text):
            return False
        if step.state == "tentative" and _ALTERNATIVE.search(step.text[:step.claim_end]):
            return True
    return False


def _formulas(text: str, state: StepState = "adopted", *, offset: int = 0):
    normalized = []
    positions = []
    for index, char in enumerate(text, offset):
        value = normalize("NFKC", char.translate(_MATH_TRANSLATION))
        normalized.append(value)
        positions.extend([index] * len(value))
    for match in _FORMULA.finditer("".join(normalized)):
        value = match[0]
        stack = []
        for char in value:
            if char in "([":
                stack.append(")" if char == "(" else "]")
            elif char in ")]" and (not stack or stack.pop() != char):
                break
        else:
            if not stack:
                yield Formula(value, tuple(_EQUALITY.split(re.sub(r"\s+", "", value))), state,
                              (positions[match.start()], positions[match.end() - 1] + 1))


def _step_formulas(step: WorkStep):
    claim = step.text[:step.claim_end]
    # Mask numbered references without shifting the position of a replacement expression.
    claim = _STEP_REFERENCE.sub(lambda match: " " * len(match[0]), claim)
    return _formulas(claim, step.state, offset=step.span[0])


def replay_steps(steps: tuple[WorkStep, ...]) -> tuple[WorkStep, ...]:
    """Replay a replacement where the student placed its original step."""
    positions = {}
    active = {}
    for step in steps:
        original = positions[step.correction_target] if step.correction_target is not None else step.span
        positions[step.span] = original
        if step.state == "adopted":
            active[original] = step
        elif step.state in ("rejected", "reported"):
            # Keep explicit discarded or quoted formulas as barriers to joining adjacent work.
            active[step.span] = step
    return tuple(active[position] for position in sorted(active))


def has_structural_work(text: str) -> bool:
    """Recognize balanced expressions, including a variable followed by an operator."""
    return any(_structural(formula) for formula in _formulas(text))


def _number_result(term: str):
    if re.fullmatch(_NUMBER, term):
        return Fraction(term)
    match = re.fullmatch(rf"({_NUMBER})/({_NUMBER})", term)
    if match and Fraction(match[2]):
        return Fraction(match[1]) / Fraction(match[2])
    return None


def _joins_to(work, inputs, result):
    for formula in work:
        if formula.state != "adopted":
            continue
        for lhs, rhs in zip(formula.terms, formula.terms[1:]):
            if lhs in inputs and _number_result(rhs) == result:
                return formula
    return None


def _fraction_parts(match, work):
    a, b, op, c, d = match.groups()
    numerator, denominator = _OPERATIONS[op](Fraction(a), Fraction(c)), _OPERATIONS[op](Fraction(b), Fraction(d))
    if not Fraction(b) or not Fraction(d) or not denominator:
        return None
    incorrect = numerator / denominator
    if incorrect == _OPERATIONS[op](Fraction(a) / Fraction(b), Fraction(c) / Fraction(d)):
        return None
    inputs = {match[0], f"({a}{op}{c})/({b}{op}{d})"}
    return _joins_to(work, inputs, incorrect)


def _left_to_right(match, work):
    a, op, b, next_op, c = match.groups()
    if next_op == "/" and not Fraction(c):
        return None
    partial = _OPERATIONS[op](Fraction(a), Fraction(b))
    incorrect = _OPERATIONS[next_op](partial, Fraction(c))
    correct = _OPERATIONS[op](Fraction(a), _OPERATIONS[next_op](Fraction(b), Fraction(c)))
    if incorrect == correct:
        return None
    for index, formula in enumerate(work):
        if _joins_to((formula,), {match[0], f"({a}{op}{b}){next_op}{c}"}, incorrect):
            return formula
        partial_step = _joins_to((formula,), {f"{a}{op}{b}"}, partial)
        if partial_step and index + 1 < len(work):
            successor = work[index + 1]
            first_term = _NUMBER_EXPRESSION.fullmatch(successor.terms[0])
            if (first_term and first_term[2] == next_op
                    and Fraction(first_term[1]) == partial and Fraction(first_term[3]) == Fraction(c)
                    and _joins_to((successor,), {successor.terms[0]}, incorrect)):
                return formula
    return None


def _negative_divisor(match, work):
    if Fraction(match[1]) >= 0:
        return None
    coefficient, variable, constant, bound = Fraction(match[1]), match[2], Fraction(match[3] or "0"), Fraction(match[5])
    expected = bound - constant
    relation = match[4]
    # Each confirmed step must still be the original inequality or its affine rearrangement.
    comparisons = [formula for formula in work if "<" in formula.text or ">" in formula.text]
    for first, second in zip(comparisons, comparisons[1:]):
        if first.state != "adopted" or second.state != "adopted":
            continue
        candidate = _LINEAR_INEQUALITY.fullmatch(first.terms[0])
        if candidate and candidate[2] == variable and candidate[4] == relation:
            ratio = Fraction(candidate[1]) / coefficient
            if ratio > 0 and Fraction(candidate[5]) - Fraction(candidate[3] or "0") == expected * ratio:
                # Keep the inequality operator intact when parsing this comparison.
                found = re.fullmatch(rf"{variable}{re.escape(relation)}({_NUMBER}(?:/{_NUMBER})?)",
                                     re.sub(r"\s+", "", second.text))
                if found and _number_result(found[1]) == expected / coefficient:
                    return second
    return None


def _distribution(match, work, *, first_only):
    coefficient, variable, constant = _coefficient(match[1]), match[2], Fraction(match[3])
    if not coefficient or not constant:
        return None
    incorrect = (-coefficient, constant) if first_only else (coefficient, -constant)
    for formula in work:
        term = _expansion_result(match, formula)
        student = re.fullmatch(rf"({_NUMBER}|-)?{variable}({_SIGNED_CONSTANT})", term)
        if student and (_coefficient(student[1]), Fraction(student[2])) == incorrect:
            return formula
    return None


def _coefficient(text):
    return Fraction("-1" if text == "-" else text or "1")


def _drop_cross_term(match, work):
    coefficient, variable, constant = _coefficient(match[1]), match[2], Fraction(match[3])
    if not coefficient or not constant:
        return None
    for formula in work:
        term = _expansion_result(match, formula)
        student = re.fullmatch(rf"({_NUMBER})?{variable}\^2({_SIGNED_CONSTANT})", term)
        if student and (_coefficient(student[1]), Fraction(student[2])) == (coefficient ** 2, constant ** 2):
            return formula
    return None


def _expansion_result(source, formula):
    if formula.state != "adopted":
        return ""
    if len(formula.terms) == 1:
        return formula.terms[0]
    if formula.terms[0] == source[0]:
        return formula.terms[1]
    return ""


_NEGATED_SUM = re.compile(rf"-\(({_NUMBER}|-)?([a-z])({_SIGNED_CONSTANT})\)")
_RULES = {
    "fraction_parts": (re.compile(rf"({_NUMBER})/({_NUMBER})([+-])({_NUMBER})/({_NUMBER})"), _fraction_parts),
    "left_to_right": (re.compile(rf"({_NUMBER})([+-])({_NUMBER})([*/])({_NUMBER})"), _left_to_right),
    "negative_divisor": (_LINEAR_INEQUALITY, _negative_divisor),
    "negate_first": (_NEGATED_SUM, lambda match, work: _distribution(match, work, first_only=True)),
    "negate_second": (_NEGATED_SUM, lambda match, work: _distribution(match, work, first_only=False)),
    "drop_cross_term": (re.compile(rf"\(({_NUMBER}|-)?([a-z])({_SIGNED_CONSTANT})\)\^2"), _drop_cross_term),
}


def validate_rules(rules):
    for rule in rules:
        if rule not in _RULES:
            raise ValueError(f"Unknown misconception error rule: {rule}")


def _structural(formula):
    return re.search(r"[0-9a-z)](?:[<>]=?|[-+*/^])[(0-9a-z+\-]", formula.terms[0], re.IGNORECASE) or (
        len(formula.terms) > 1 and all(formula.terms)
    )


def _supported_prefix(formula, known):
    if not _structural(formula) or all(term in known for term in formula.terms):
        return True
    left, *rest = formula.terms
    expression = _NUMBER_EXPRESSION.fullmatch(left)
    if len(rest) != 1 or not expression:
        return False
    lhs, operator, rhs = expression.groups()
    if operator == "/" and not Fraction(rhs):
        return False
    return _OPERATIONS[operator](Fraction(lhs), Fraction(rhs)) == _number_result(rest[0])


def matching_counterfactuals(question: str, correct_answer: str, steps: tuple[WorkStep, ...], rules):
    """Return observed matching steps and whether any registered rule applies to the input form."""
    # Normalize source and student formula text identically, preserving comparison operators.
    sources = [re.sub(r"\s+", "", formula.text) for formula in _formulas(question)]
    work = tuple(formula for step in replay_steps(steps) for formula in _step_formulas(step))
    known = {term for formula in _formulas(f"{question}\n{correct_answer}") for term in formula.terms}
    matches = {}
    computable = False
    for rule in rules:
        pattern, execute = _RULES[rule]
        for source in sources:
            source_match = pattern.fullmatch(source)
            if source_match is None:
                continue
            computable = True
            evidence = execute(source_match, work)
            if evidence:
                matches[rule] = evidence
                break
    if len(matches) == 1:
        rule, evidence = next(iter(matches.items()))
        prefix = work[:next(index for index, step in enumerate(work) if step is evidence)]
        # The preceding affine state is independently verified by the inequality rule.
        if rule == "negative_divisor":
            first = next(step for step in reversed(prefix) if "<" in step.text or ">" in step.text)
            known.update(first.terms)
        if not all(_supported_prefix(step, known) for step in prefix if step.state == "adopted"):
            return {}, computable
    return matches, computable
