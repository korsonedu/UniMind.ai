"""Check complete arithmetic answers without interpreting prose or running student code."""
import ast
from fractions import Fraction
import operator
import re


_SYMBOLS = str.maketrans('×÷−＋－（）＝？', '*/-+-()=?')
_BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


def _value(expression):
    if not re.fullmatch(r'[0-9.()+*/ \t-]+', expression):
        return None

    def compute(node):
        if isinstance(node, ast.Constant):
            # Read the literal, not Python's rounded binary float.
            return Fraction(ast.get_source_segment(expression, node))
        if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
            return _BINARY[type(node.op)](compute(node.left), compute(node.right))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            return compute(node.operand) * (-1 if isinstance(node.op, ast.USub) else 1)
        raise ValueError

    try:
        return compute(ast.parse(expression, mode='eval').body)
    except (SyntaxError, ValueError, ZeroDivisionError):
        return None


def calculation(student):
    if len(student) > 120:
        return None
    question = student.translate(_SYMBOLS).strip().removesuffix('?').rstrip()
    if not question.endswith('='):
        return None
    expression = question[:-1].strip()
    value = _value(expression)
    return (expression, value) if value is not None else None


def matches_answer(problem, draft):
    """None means the answer requires interpretation."""
    if not problem or len(draft) > 240:
        return None
    expression, value = problem
    terms = [s.strip() for s in draft.translate(_SYMBOLS).strip().removesuffix('。').split('=')]
    if len(terms) > 1 and terms[0].replace(' ', '') != expression.replace(' ', ''):
        return None
    numeric = re.fullmatch(r'[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:/[0-9]+)?', terms[-1])
    if not numeric:
        return None
    values = [_value(term) for term in terms]
    return None if None in values else all(term == value for term in values)


def arithmetic_evidence(value):
    """Keep repeating digits separate from the non-repeating prefix."""
    whole, remainder = divmod(abs(value.numerator), value.denominator)
    prefix = ('-' if value < 0 else '') + str(whole)
    digits, seen = '', {}
    while remainder and remainder not in seen and len(digits) < 32:
        seen[remainder] = len(digits)
        digit, remainder = divmod(remainder * 10, value.denominator)
        digits += str(digit)
    if remainder not in seen:
        return str(value)
    start = seen[remainder]
    return dict(fraction=str(value), decimal_prefix=prefix + '.' + digits[:start], repeating_digits=digits[start:])
