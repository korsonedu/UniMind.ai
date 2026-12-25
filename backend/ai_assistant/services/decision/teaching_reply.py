"""Per-turn teaching intent, format constraints, and spoiler-guard utilities for XiaoYu."""
import re

from quizzes.services.question_normalizer import normalize_objective_answer, normalize_options


_REQUESTS = (
    ('hint', re.compile(
        r'只(?:要|给|想要).{0,6}提示|给(?:我)?(?:一[个点]|点|些)?提示|提示(?:我)?一下|'
        r'别(?:直接)?(?:告诉我|给出|给我)答案|不要(?:直接)?(?:告诉我|给出|给我)答案|'
        r'\b(?:only (?:a )?hint|(?:give me|need|want) (?:a |one )?hint|'
        r"(?:do not|don't) (?:give|tell|reveal).{0,22}(?:answer|solution))\b",
        re.I,
    )),
    ('check', re.compile(
        r'(?:核对|检查|验证).{0,12}(?:这一步|这步|这一小问|我的(?:这步|计算|推导))|'
        r'\b(?:check|verify) (?:just )?(?:this|my) (?:step|calculation|working)\b',
        re.I,
    )),
    ('explain', re.compile(
        r'完整(?:地)?(?:讲解|解答|推导|解题|算一遍)|(?:给出|展示)完整(?:过程|解法|答案)|'
        r'\b(?:full|complete) (?:solution|derivation|walkthrough|explanation)\b',
        re.I,
    )),
)
_DECLINED_HINT = re.compile(
    r'(?:不要|不用|无需|不必|别)(?:再)?(?:给(?:我)?(?:一[个点]|点|些)?)?提示|'
    r"\b(?:no hints?|(?:do not|don't) give (?:me )?(?:a )?hint)\b",
    re.I,
)
REASONING_CHECK = (
    '只评价原答明确写出的理由，未展示的步骤不判对错。改写保留原意、时间和否定关系。'
    '推导沿用题设记号，等式两边须指同一对象。核验优先用题设数据。条件不足时只写能确定的关系和缺少的条件，不补设数值、大小关系或范围。'
    '比较时保持题设范围不变，只解释产生差异的关键关系。反例须满足原前提。引用判据写明成立条件（如分母非零），区分充分与必要。答到所问即止。'
)
_MODE_INSTRUCTIONS = {
    'hint': '只给一个学生可以立刻尝试的下一步。把当前小问的选项、最终数值及直接得出它的末步计算留给学生。',
    'check': '单步核对只写判断和依据。推论不成立时，给出满足原前提的简短反例，验证反例后立即结束。'
             '不延伸到如何补充条件才能成立，也不继续后续步骤。',
    'explain': '逐项回答所问。选一条直接的解法，写全关键步骤、成立条件和必要的单位。多组数据分别代入，给出每组用于判断的中间量和结论，可用表格。每个结论只说一次，可用一句话代入核验，不再重复汇总。',
}
TEACHING_POLICY = (
    '\n结合上下文辨别本轮实际委托、讨论对象和限制，按最新更正理解各分句。'
    '引用、翻译、假设、否定、撤回或回顾中的动作本身不构成请求。工具可用不代表要执行。'
    '尊重对内容、结构和节奏的限制。拒绝分步时用连贯短文直接讲清，省去编号、分级标题和停顿。只要提示时仅给所问处的一条线索，保留答案及关键末步。'
    '只核对一步时给判断和依据，必要时给反例，不继续代做。追问先解答疑点，明确要求完整解法时给全推导。'
    '尊重学生对公式、例子和对比范围的要求。困惑时针对卡点换讲法。' + REASONING_CHECK
)

_ANNOUNCED_ANSWER = re.compile(
    r'(?:^|[，。！？,.!?\n]|\bthe\s+)\s*(?:(?:所以|因此|综上)[，, ]*)?'
    r'(?:正确(?:的)?(?:选项|答案)|答案|answer|correct (?:answer|option)|应(?:该)?选(?:择)?)'
    r'\s*(?:(?:是|为|选|is)\s*)?[:：=]?\s*',
    re.I,
)
_OPTION_LABEL = re.compile(r'(?:选项|option\s*)?[（(]?([A-Z])(?=[）)\s.、:：,，。！!]|$)', re.I)
_CONFIRMED_OPTION = re.compile(r'(?:选项|option\s+)([A-Z])\s*(?:才?是正确(?:的)?|正确|is (?:correct|right))', re.I)


def teaching_mode(message: str | None) -> str | None:
    """Estimate resource needs only. A mention does not authorize a teaching action."""
    if not message:
        return None
    cleaned = _DECLINED_HINT.sub('', message)
    return next((mode for mode, request in _REQUESTS if request.search(cleaned)), None)


def teaching_instructions(mode: str | None, message: str | None = None) -> str:
    if message is not None:
        return teaching_turn_instructions(message)
    if mode not in _MODE_INSTRUCTIONS:
        return ''
    return '\n本轮教学要求：' + _MODE_INSTRUCTIONS[mode] + ('' if mode == 'hint' else REASONING_CHECK)


def teaching_turn_instructions(message: str | None) -> str:
    return TEACHING_POLICY if message else ''


def exposes_exercise_answer(reply: str, question: dict | None) -> bool:
    """Catch a declared option before publishing a hint for a saved objective task."""
    if not question:
        return False
    options = normalize_options(question.get('options'))
    correct = normalize_objective_answer(question.get('correct_answer'), options)
    if not correct or not options.get(correct):
        return False
    text = re.sub(r'[*_`＄$]', '', reply or '')
    if (label := _OPTION_LABEL.fullmatch(text.strip(' \n\t()（）.。'))) and label[1].upper() in options:
        return True
    if any(match[1].upper() in options for match in _CONFIRMED_OPTION.finditer(text)):
        return True
    expected = options[correct].strip().casefold()
    for match in _ANNOUNCED_ANSWER.finditer(text):
        tail = text[match.end():].lstrip('「“"')
        if (label := _OPTION_LABEL.match(tail)) and label[1].upper() in options:
            return True
        if expected and tail.casefold().startswith(expected):
            return True
    return False
