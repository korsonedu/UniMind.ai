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
    '反例须满足原前提。引用判据写明成立条件（如分母非零），区分充分与必要。答到所问即止。'
)
_MODE_INSTRUCTIONS = {
    'hint': '只给一个学生可以立刻尝试的下一步。把当前小问的选项、最终数值及直接得出它的末步计算留给学生。',
    'check': '单步核对只写判断和依据。推论不成立时，给出满足原前提的简短反例，验证反例后立即结束。'
             '不延伸到如何补充条件才能成立，也不继续后续步骤。',
    'explain': '逐项回答所问。选一条直接的解法，写全关键步骤、成立条件和必要的单位。多组数据分别代入，给出每组用于判断的中间量和结论，可用表格。每个结论只说一次，可用一句话代入核验，不再重复汇总。',
}
_EXPLAIN_FOLLOWUP_RE = re.compile(
    r"\b(?:explain|why (?:is|are|does|do|did|would|not|isn't|aren't|can't|couldn't)|how (?:does|do|did|is|are|to)|"
    r'walk (?:me )?through|clarify|help me understand|what (?:does|do|is|are) .{1,40}(?:mean|work|represent|differ)|'
    r"what(?:'s| is) the difference between|can you (?:show|explain|clarify|break down|give an example)|"
    r'could you (?:show|explain|clarify|break down|give an example)|'
    r'debug|fix (?:my|this) code|why did (?:my|this) (?:code|function))\b|'
    r'为什么|怎么理解|解释一下|讲讲|帮我看看这段代码|有什么区别',
    re.I,
)
_NO_MATH_RE = re.compile(
    r'\b(?:no (?:math|equations?|formulas?|calculations?)|without (?:using )?(?:math|equations?|formulas?|calculations?)|'
    r"(?:do not|don't) (?:use|include|show) (?:any )?(?:math|equations?|formulas?|calculations?)|"
    r'intuitive(?:ly)?(?:\s+explanation)?\s+without)\b|不用公式|不要公式|别写公式|不要计算',
    re.I,
)
_EMOTION_RE = re.compile(
    r"\b(?:confus(?:ed|ing)|frustrat(?:ed|ing)|stuck|lost|overwhelm(?:ed|ing)|don't (?:get|understand)|"
    r'struggl(?:ing|e)|makes no sense|not sure why|hard to understand|anxious|worried)\b|'
    r'看不懂|搞不懂|好难|焦虑|崩溃|迷糊|不确定|困惑',
    re.I,
)
_WHY_OTHER_RE = re.compile(
    r'\b(?:other options?|wrong options?|each option|instead of|why not [A-D])\b|为什么不选|其他选项',
    re.I,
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
    """Detect explicit per-turn teaching mode (`hint`, `check`, `explain`) from a student message."""
    if not message:
        return None
    cleaned = _DECLINED_HINT.sub('', message)
    return next((mode for mode, request in _REQUESTS if request.search(cleaned)), None)


def teaching_instructions(mode: str | None, message: str | None = None) -> str:
    """Build per-turn pedagogical mode and student-constraint directives.

    Keeps strict Socratic guidance untouched for bare mid-problem attempts, while activating
    complete verified explanation and explicit format/empathy/contrast cues when requested.
    """
    parts: list[str] = []
    if mode and mode in _MODE_INSTRUCTIONS:
        parts.append('本轮教学要求：' + _MODE_INSTRUCTIONS[mode])
    elif message and _EXPLAIN_FOLLOWUP_RE.search(message):
        parts.append(
            '本轮教学要求（完整讲解模式）：学生正在追问原因、请求解释概念/图示或排查代码。'
            '请先核对题干与图示依据，再给出完整、清晰、经核验的推导、对比或可运行示例，不要为凑反问删减关键步骤。'
        )
    if mode in ('check', 'explain'):
        parts.append(REASONING_CHECK)
    if message:
        if _NO_MATH_RE.search(message):
            parts.append(
                '严格格式约束：学生明确要求不使用数学公式或计算，请完全用直觉、概念与日常类比解释，严禁出现任何公式或代数演算。'
            )
        if _EMOTION_RE.search(message):
            parts.append('共情提示：学生表达了困惑或困难，开头请先用一句真诚、温和的话共情并安抚学生，再展开讲解。')
        if _WHY_OTHER_RE.search(message):
            parts.append('对比提示：请明确说明为何其他选项或替代做法不成立。')
    return ('\n' + '\n'.join(parts)) if parts else ''


def teaching_turn_instructions(message: str | None) -> str:
    """Convenience helper combining `teaching_mode` and `teaching_instructions` for a user turn."""
    return teaching_instructions(teaching_mode(message), message)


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
