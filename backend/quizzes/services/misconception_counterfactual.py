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
Speaker = Literal["student", "teacher", "peer", "reference", "unknown"]
CommitmentStatus = Literal["adopted", "quoted", "retracted", "self_corrected"]
Span = tuple[int, int]
_REJECTED = re.compile(
    r"\b(?:not\s+(?:that|equal|use|using|the case)|is(?:n't| not)\s+true|"
    r"do\s+not\s+(?:get|assume|take|write|have)|(?:don't|didn't)\s+(?:get|assume|take|write|have|use|think)|"
    r"(?:is|was|that's|this is)\s+(?:wrong|incorrect|invalid)|"
    r"(?:reject|retract|rule[sd]? out|discard|never used|I take that back)|(?:cannot|can't)\s+(?:be|use|write))\b|"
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
_OTHER_SUBJECT = (
    r"(?:(?:my|the|a|another)\s+)?(?:teacher|tutor|classmate|partner|friend|textbook|answer key)\b|"
    r"(?:我的|另一位)?(?:老师|教师|同学|朋友|课本|参考答案)"
)
_REPORT_VERB = r"(?:said|says|told|wrote|writes|suggested|suggests|got|gets|claims?|thinks?|showed|shows|noted|notes)\b"
_OTHER_REPORT = re.compile(
    rf"^(?:(?:but|and|whereas|while)\s+|但(?:是)?|而)?(?:(?:actually|instead|其实)[,，]\s*)?"
    rf"(?:(?:according to|I (?:copied|quoted|transcribed)(?: down)?)\s+|据|我(?:抄录|引用)(?:了)?)?"
    rf"(?P<reporter>{_OTHER_SUBJECT})", re.IGNORECASE,
)
_REPORT_TAIL = rf"\s*(?P<reporter>{_OTHER_SUBJECT})\s+(?:(?:first|then)\s+)?{_REPORT_VERB}\s*(?=[.!?\n]|$)"
_TRAILING_REPORT = re.compile(_REPORT_TAIL, re.IGNORECASE)
_STUDENT_VOICE = re.compile(
    r"^(?:(?:but|and|whereas|while|then)\s+|但(?:是)?|而)?(?:I\s+(?=[A-Za-z])|(?:me|student)\s*[:：]|我|学生\s*[:：])",
    re.IGNORECASE,
)
_STUDENT_ASSERTION = re.compile(
    r"^(?:(?:but|and|then)\s+|但(?:是)?|而)?(?:I\s+(?:first\s+|initially\s+)?"
    r"(?:wrote|write|got|get|used|use|chose|choose|will use|settled on)\s*:?\s*|"
    r"我(?:先|最后|最终)?(?:写(?:成|了)?|得(?:到|出)?|算出|采用|选了|选择)\s*[:：]?\s*)$", re.IGNORECASE,
)
_QUOTATION = re.compile(r'"[^"\n]*"|“[^”]*”|‘[^’]*’|「[^」]*」|『[^』]*』|(?<!\w)\'[^\'\n]+\'(?!\w)')
_STEP_BREAK = re.compile(
    rf"[\n;；。!?！？]|[,，](?!{_REPORT_TAIL})|(?<!\d)\.|\.(?!\d)|(?:-{{1,2}}>|→|⇒)|"
    rf"\b(?=(?:but|then I corrected)\b)|\b(?=(?:and|while|whereas)\s+(?:I\b|{_OTHER_SUBJECT}))|"
    r"(?=但(?:是|应|我|这)|而是|而(?:我|老师|同学))", re.IGNORECASE,
)
_SENTENCE_END = frozenset("\n.!?。！？")
_CONDITION = re.compile(
    r"\b(?:if|when|whenever|provided that|assuming|depending on)\s+(?!I\b)|"
    r"\b(?:for|over)\s+(?=(?:all|every|real|integers?|positive|negative|nonzero|values?)\b|"
    r"[a-z]\s*(?:in\b|[=<>≤≥∈]))|"
    r"(?:仅当|只要|当|若|如果)(?!我)(?=\s*[A-Za-z])|(?:适用于|取值范围|定义域)", re.IGNORECASE,
)


@dataclass(frozen=True)
class WorkStep:
    """A clause and its positions in the unmodified student answer."""

    text: str
    span: Span
    speaker: Speaker
    commitment_status: CommitmentStatus | None
    correction_target: Span | None
    claim: str
    alternative: bool = False

    @property
    def is_adopted(self):
        return self.speaker == "student" and self.commitment_status == "adopted"


@dataclass(frozen=True)
class Formula:
    text: str
    terms: tuple[str, ...]
    span: Span
    step: WorkStep | None = None

    @property
    def is_adopted(self):
        return self.step is not None and self.step.is_adopted


def _clause_spans(text: str, surface: str):
    cursor = 0
    for separator in chain(_STEP_BREAK.finditer(surface), (None,)):
        stop = separator.start() if separator else len(text)
        clause = text[cursor:stop]
        if clause.strip():
            yield cursor + len(clause) - len(clause.lstrip()), cursor + len(clause.rstrip()), bool(
                separator and separator[0] in _SENTENCE_END,
            )
        if separator:
            cursor = separator.end()


def _reporter_speaker(reporter: str) -> Speaker:
    if re.search(r"teacher|tutor|老师|教师", reporter, re.IGNORECASE):
        return "teacher"
    if re.search(r"classmate|partner|friend|同学|朋友", reporter, re.IGNORECASE):
        return "peer"
    return "reference"


def parse_step_states(text: str) -> tuple[WorkStep, ...]:
    """Bind original claims to their speaker before resolving the student's commitments."""
    quotes = list(_QUOTATION.finditer(text))
    surface = _QUOTATION.sub(lambda match: " " * len(match[0]), text)
    steps = []
    labels = {}
    reported_speaker = None
    speaker_label = False
    clauses = iter(_clause_spans(text, surface))
    for start, end, sentence_end in clauses:
        unquoted = surface[start:end]
        if (reported_speaker is None and _CORRECTION.fullmatch(unquoted) and not _REJECTED.search(unquoted)
                and (replacement := next(clauses, None))):
            _, end, sentence_end = replacement
            unquoted = surface[start:end]
        reference = _STEP_REFERENCE.search(unquoted)
        label = next(group for group in reference.groups() if group is not None) if reference else None
        numbered = reference and reference.start() == 0 and (
            body := unquoted[reference.end():].lstrip()
        ).startswith((":", "："))
        if numbered:
            body = text[start:end][reference.end():].lstrip()
            start = end - len(body[1:].lstrip())
            unquoted = surface[start:end]
            reference = None

        clause = text[start:end]
        report = _OTHER_REPORT.match(unquoted) or _TRAILING_REPORT.search(unquoted)
        speaker: Speaker = "student"
        if report:
            speaker = _reporter_speaker(report["reporter"])
            reported_speaker = speaker
            speaker_label = unquoted[report.end():].lstrip().startswith((":", "："))
        elif _STUDENT_VOICE.match(unquoted):
            reported_speaker = None
            speaker_label = False
        elif reported_speaker is not None:
            speaker = reported_speaker
        if sentence_end and not speaker_label:
            reported_speaker = None

        # Only an explicit first-person assertion licenses the literal content of a quote.
        claim = unquoted
        quote = next((match for match in quotes if start <= match.start() and match.end() <= end), None)
        if speaker == "student" and quote and _STUDENT_ASSERTION.fullmatch(text[start:quote.start()]):
            quote_start, quote_end = quote.start() - start, quote.end() - start
            claim = unquoted[:quote_start + 1] + quote[0][1:-1] + unquoted[quote_end - 1:]
        if speaker == "student" and not claim.strip() and quote:
            speaker = "unknown"

        condition = _CONDITION.search(claim) if has_structural_work(claim) else None
        claim = claim[:condition.start()] if condition else claim
        condition_only = condition and (not claim.strip() or _LINKED_ALTERNATIVE.fullmatch(claim.strip()))
        rejected = _REJECTED.search(claim)
        correction = _CORRECTION.match(claim)
        target = None
        if speaker == "student" and reference and (correction or rejected):
            if len(indices := labels.get(label, [])) == 1:
                target = indices[0]
        elif speaker == "student" and correction and steps:
            previous = (index for index in range(len(steps) - 1, -1, -1)
                        if steps[index].is_adopted)
            if has_structural_work(claim):
                target = next((index for index in previous if any(_structural(formula)
                               for formula in _step_formulas(steps[index]))), None)
            else:
                target = next(previous, None)
        if target is not None and steps[target].is_adopted:
            steps[target] = replace(steps[target], commitment_status="self_corrected")

        alternative = bool(speaker == "student" and not condition_only and _ALTERNATIVE.search(claim))
        if alternative and _LINKED_ALTERNATIVE.match(claim) and steps and steps[-1].is_adopted:
            steps[-1] = replace(steps[-1], commitment_status=None, alternative=True)
        if speaker != "student":
            commitment = "quoted"
        elif rejected:
            commitment = "retracted"
        elif condition_only or alternative or (not _ADOPTION.match(claim) and _TENTATIVE.search(claim)):
            commitment = None
        else:
            commitment = "adopted"
        step = WorkStep(clause, (start, end), speaker, commitment,
                        steps[target].span if target is not None else None, claim, alternative)
        if numbered and speaker == "student":
            labels.setdefault(label, []).append(len(steps))
        if step.is_adopted and reference and target is not None:
            labels[label] = [len(steps)]
        if step.is_adopted and _ADOPTION.match(claim):
            # If a branch repeats an earlier claim, a later choice can supersede that claim.
            branches = set()
            for earlier in reversed(steps):
                if earlier.is_adopted and _ADOPTION.match(earlier.claim):
                    break
                if earlier.alternative:
                    branches.update(formula.terms for formula in _step_formulas(earlier))
            chosen = {formula.terms for formula in _step_formulas(step)}
            if chosen & branches:
                for index, earlier in enumerate(steps):
                    if earlier.is_adopted and any(formula.terms in branches - chosen
                                                for formula in _step_formulas(earlier)):
                        steps[index] = replace(earlier, commitment_status="self_corrected")
        steps.append(step)
    return tuple(steps)


def has_unresolved_alternatives(steps: tuple[WorkStep, ...]) -> bool:
    pending = False
    branches = set()
    for step in steps:
        if step.alternative:
            pending = True
            branches.update(formula.terms for formula in _step_formulas(step) if _structural(formula))
        elif pending and step.is_adopted and _ADOPTION.match(step.claim) and any(
            formula.terms in branches for formula in _step_formulas(step)
        ):
            pending = False
            branches.clear()
    return pending


def _formulas(text: str, *, offset: int = 0, step: WorkStep | None = None):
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
                yield Formula(value, tuple(_EQUALITY.split(re.sub(r"\s+", "", value))),
                              (positions[match.start()], positions[match.end() - 1] + 1), step)


def _step_formulas(step: WorkStep):
    claim = step.text if step.commitment_status == "quoted" else step.claim
    # Mask numbered references without shifting the position of a replacement expression.
    claim = _STEP_REFERENCE.sub(lambda match: " " * len(match[0]), claim)
    return _formulas(claim, offset=step.span[0], step=step)


def replay_steps(steps: tuple[WorkStep, ...]) -> tuple[WorkStep, ...]:
    """Replay a replacement where the student placed its original step."""
    positions = {}
    active = {}
    for step in steps:
        original = positions[step.correction_target] if step.correction_target is not None else step.span
        positions[step.span] = original
        if step.is_adopted:
            active[original] = step
        elif step.commitment_status in ("retracted", "quoted"):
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
        if not formula.is_adopted:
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
        if not first.is_adopted or not second.is_adopted:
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
    if not formula.is_adopted:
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
        if not all(_supported_prefix(step, known) for step in prefix if step.is_adopted):
            return {}, computable
    return matches, computable
