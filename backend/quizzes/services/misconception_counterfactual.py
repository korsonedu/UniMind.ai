"""Deterministic checks for explicitly supported mathematical error rules."""

from dataclasses import dataclass
from fractions import Fraction
from operator import add, mul, sub, truediv
import re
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


@dataclass(frozen=True)
class Formula:
    text: str
    terms: tuple[str, ...]


def _formulas(text: str):
    for match in _FORMULA.finditer(normalize("NFKC", text.translate(_MATH_TRANSLATION))):
        value = match[0]
        stack = []
        for char in value:
            if char in "([":
                stack.append(")" if char == "(" else "]")
            elif char in ")]" and (not stack or stack.pop() != char):
                break
        else:
            if not stack:
                yield Formula(value, tuple(_EQUALITY.split(re.sub(r"\s+", "", value))))


def has_structural_work(text: str) -> bool:
    """Recognize balanced expressions, including a variable followed by an operator."""
    return any(
        re.search(r"[0-9a-z)](?:[<>]=?|[-+*/^])[(0-9a-z+\-]", formula.terms[0], re.IGNORECASE)
        or len(formula.terms) > 1 and all(formula.terms)
        for formula in _formulas(text)
    )


def _number_result(term: str):
    if re.fullmatch(_NUMBER, term):
        return Fraction(term)
    match = re.fullmatch(rf"({_NUMBER})/({_NUMBER})", term)
    if match and Fraction(match[2]):
        return Fraction(match[1]) / Fraction(match[2])
    return None


def _joins_to(work, inputs, result):
    for formula in work:
        for lhs, rhs in zip(formula.terms, formula.terms[1:]):
            if lhs in inputs and _number_result(rhs) == result:
                return formula.text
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
            return formula.text
        partial_step = _joins_to((formula,), {f"{a}{op}{b}"}, partial)
        if partial_step and index + 1 < len(work):
            successor = work[index + 1]
            first_term = _NUMBER_EXPRESSION.fullmatch(successor.terms[0])
            if (first_term and first_term[2] == next_op
                    and Fraction(first_term[1]) == partial and Fraction(first_term[3]) == Fraction(c)
                    and _joins_to((successor,), {successor.terms[0]}, incorrect)):
                return formula.text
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
        candidate = _LINEAR_INEQUALITY.fullmatch(first.terms[0])
        if candidate and candidate[2] == variable and candidate[4] == relation:
            ratio = Fraction(candidate[1]) / coefficient
            if ratio > 0 and Fraction(candidate[5]) - Fraction(candidate[3] or "0") == expected * ratio:
                # Keep the inequality operator intact when parsing this comparison.
                found = re.fullmatch(rf"{variable}{re.escape(relation)}({_NUMBER}(?:/{_NUMBER})?)",
                                     re.sub(r"\s+", "", second.text))
                if found and _number_result(found[1]) == expected / coefficient:
                    return second.text
    return None


def _distribution(match, work, *, first_only):
    coefficient, variable, constant = _coefficient(match[1]), match[2], Fraction(match[3])
    if not coefficient or not constant:
        return None
    incorrect = (-coefficient, constant) if first_only else (coefficient, -constant)
    for formula in work:
        for term in formula.terms:
            student = re.fullmatch(rf"({_NUMBER}|-)?{variable}({_SIGNED_CONSTANT})", term)
            if student and (_coefficient(student[1]), Fraction(student[2])) == incorrect:
                return formula.text
    return None


def _coefficient(text):
    return Fraction("-1" if text == "-" else text or "1")


def _drop_cross_term(match, work):
    coefficient, variable, constant = _coefficient(match[1]), match[2], Fraction(match[3])
    if not coefficient or not constant:
        return None
    for formula in work:
        for term in formula.terms:
            student = re.fullmatch(rf"({_NUMBER})?{variable}\^2({_SIGNED_CONSTANT})", term)
            if student and (_coefficient(student[1]), Fraction(student[2])) == (coefficient ** 2, constant ** 2):
                return formula.text
    return None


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


def matching_counterfactuals(question: str, student_answer: str, rules):
    """Return observed matching steps and whether any registered rule applies to the input form."""
    # Normalize source and student formula text identically, preserving comparison operators.
    sources = [re.sub(r"\s+", "", formula.text) for formula in _formulas(question)]
    work = tuple(_formulas(student_answer))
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
    return matches, computable
