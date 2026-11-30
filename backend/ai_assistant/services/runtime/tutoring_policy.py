"""The modality and disclosure decision for one authenticated learning turn."""
from dataclasses import dataclass
import re

from ai_assistant.services.learning_experiments import EXPERIMENT_BUILDERS


DRAWING_TOOLS = EXPERIMENT_BUILDERS | {'present_learning_visual'}

# Recognize explicit output directives. Descriptions of source data, including
# "plain text", have no effect unless used as the requested response format.
_TEXT_FORMAT = (
    'text only', 'text-only', 'words only', 'only in text', 'only in words', 'only text', 'only words',
    'just in text', 'just text', 'verbally only',
    '只用纯文本', '只用文字', '只用文本', '只要文字', '只写文字', '仅用文字', '仅用文本', '仅以文字',
    '仅限文字', '只用正文', '仅用正文', '纯文字回答', '纯文本回答', '用纯文本回答',
)
_TEXT_PREFERENCE = ('in plain text', 'in text')
_WRITE = ('describe', 'explain', 'reply', 'respond', 'answer', 'write', 'summarize')
_EXCLUDE = (
    'do not', "don't", 'no need to', 'never', 'without', 'no',
    '不需要', '不要', '不用', '不必', '无需', '别',
)
_MAKE = (
    'draw', 'plot', 'sketch', 'create', 'generate', 'make', 'replace', 'switch', 'render', 'visualize',
    '绘制', '画', '生成', '制作', '做一张', '给我', '改成', '换成', '改用', '替换为', '切换为',
)
_PRESENT = ('give', 'show', 'include', 'use')
_OBJECT_MODIFIERS = {'me', 'us', 'a', 'an', 'any', 'the', 'new', 'updated', 'simple', 'small', 'line',
                     'bar', 'pie', 'scatter', 'another', 'one'}
_VISUAL = (
    'diagram', 'figure', 'graph', 'chart', 'sketch', 'plot', 'diagrams', 'figures', 'graphs', 'charts',
    'sketches', 'plots', 'illustration', 'illustrations', '图示', '图解', '示意图', '图表', '折线', '曲线', '草图',
    '作图', '配图', '插图', '图',
)
_RESET = ('but', 'instead', 'then', 'afterwards', '但是', '而是', '然后', '再', '，', '。', ',', '.', '!', '?', ';', '！', '？', '；', '\n')
_PRONOUN = ('it', 'this', 'them')


def _lexicon(terms):
    return '|'.join(r'(?<![a-z])' + re.escape(term) + r'(?![a-z])' if term[0].isascii() and term[0].isalpha()
                    else re.escape(term) for term in sorted(terms, key=len, reverse=True))


_OUTPUT_TERMS = re.compile(r'(?P<data>\([^()\n]*\)|\[[^\[\]\n]*\])|' + '|'.join(
    f'(?P<{name}>{_lexicon(terms)})' for name, terms in (
    ('text', _TEXT_FORMAT), ('text_preference', _TEXT_PREFERENCE), ('exclude', _EXCLUDE),
    ('make', _MAKE), ('present', _PRESENT), ('write', _WRITE), ('visual', _VISUAL),
    ('reset', _RESET), ('pronoun', _PRONOUN),
)))
_SCOPE_TERMS = re.compile('|'.join(f'(?P<{name}>{_lexicon(terms)})' for name, terms in (
    ('hint', ('提示', '启发', '别剧透', '别直接告诉', 'hint', 'hints', 'clue', 'nudge', 'no spoilers')),
    ('verification', ('核对', '验算', '检查', '哪里错', '对不对', '是否正确', '算得对', '算对了吗',
                      'check', 'verify', 'confirm', 'is this correct', 'am i right', 'went wrong', 'spot the error')),
    ('full_review', ('完整解法', '完整解析', '完整推导', '详细解答', '详细解析', '完整答案', '复盘',
                     'full solution', 'complete solution', 'full explanation', 'complete derivation',
                     'work it out', 'show all steps')),
    ('exclude', _EXCLUDE + ('not',)), ('reset', _RESET),
)))


def _requested_output(message):
    # A format directive can be revised later in the same request. Interpret
    # action and output object together before changing the turn permission.
    output = 'chart_allowed'
    action, excluded, start = None, False, 0
    for term in _OUTPUT_TERMS.finditer(message):
        kind = term.lastgroup
        if term.start() - start > 48 or kind == 'reset':
            action, excluded = None, False
        if kind == 'text':
            output = 'text_only'
            action, excluded = None, False
        elif kind == 'text_preference':
            if output != 'chart_requested' and (action in _WRITE or term.start() == 0):
                output = 'text_only'
            action, excluded = None, False
        elif kind == 'exclude':
            action, excluded, start = None, True, term.end()
        elif kind == 'make':
            # "Plot" and "sketch" can also complete the preceding directive
            # as nouns, as in "no plot" and "draw a sketch".
            if term[0] in _VISUAL and (action or excluded):
                if action not in _WRITE:
                    output = 'text_only' if excluded else 'chart_requested'
                action, excluded = None, False
            else:
                action, start = term[0], term.end()
        elif kind == 'present':
            action, start = term[0], term.end()
        elif kind == 'write':
            action, excluded, start = term[0], False, term.end()
        elif kind in ('visual', 'pronoun') and (action or excluded):
            direct_object = action not in _PRESENT or all(
                word in _OBJECT_MODIFIERS for word in message[start:term.start()].split())
            if (kind == 'visual' and direct_object and action not in _WRITE) or action in ('draw', 'plot', 'sketch'):
                output = 'text_only' if excluded else 'chart_requested'
                action, excluded = None, False
    return output


def _disclosure_requests(message):
    requests = set()
    excluded_until = 0
    for term in _SCOPE_TERMS.finditer(message):
        kind = term.lastgroup
        if kind == 'exclude':
            excluded_until = term.end() + 32
        elif kind == 'reset':
            excluded_until = 0
        elif term.start() >= excluded_until:
            requests.add(kind)
        elif kind == 'full_review':
            requests.add('no_full_review')
    return requests


@dataclass(frozen=True)
class TutoringTurnPolicy:
    input_medium: str
    allowed_output_modalities: str
    disclosure_scope: str
    formal_task: bool
    submission_verified: bool
    explicit_scope: bool

    def allows_tool(self, name):
        return name not in DRAWING_TOOLS or (
            not self.formal_task and self.allowed_output_modalities != 'text_only')

    @property
    def promotes_chart_tool(self):
        return self.allows_tool('present_learning_visual') and (
            self.allowed_output_modalities == 'chart_requested' or self.input_medium != 'plain_text')

    @property
    def instruction(self):
        guidance = []
        if self.allowed_output_modalities == 'text_only':
            guidance.append('本轮按学生要求用正文回答，不生成图示或交互演示。')
        if self.formal_task and not self.submission_verified:
            guidance.append('当前正式任务尚未核验提交。学生要求核对已完成步骤时可以给明确判断、第一处分歧和一步修正提示。完整答案留到提交后复盘。')
        if self.explicit_scope or self.formal_task:
            guidance.append({
                'hint': '本轮按提示尺度辅导，先给一项具体、可独立完成的操作。',
                'verification': '本轮按核对尺度辅导，先判断学生展示的作答或步骤。',
                'full_review': '本轮按完整解析尺度辅导，先给核验后的结论，再解释依据和推导。',
            }[self.disclosure_scope])
        return '\n'.join(guidance)

    @property
    def token_budget(self):
        if self.explicit_scope or self.formal_task:
            return {'hint': 384, 'verification': 768, 'full_review': 2048}[self.disclosure_scope]
        return None

    def payload(self):
        return {'input_medium': self.input_medium, 'allowed_output_modalities': self.allowed_output_modalities,
                'disclosure_scope': self.disclosure_scope}


def resolve_tutoring_turn(message, *, attached_visual=False, formal_task=False, submission_verified=False):
    normalized = message.casefold().replace('’', "'")
    medium = ('mixed' if message.strip() else 'attached_image') if attached_visual else 'plain_text'
    requests = _disclosure_requests(normalized)
    requested = next((scope for scope in ('hint', 'full_review', 'verification') if scope in requests), None)
    if 'no_full_review' in requests and requested in (None, 'full_review'):
        requested = 'hint'
    disclosure = requested or 'hint'
    if disclosure == 'full_review' and formal_task and not submission_verified:
        disclosure = 'verification' if 'verification' in requests else 'hint'
    return TutoringTurnPolicy(medium, _requested_output(normalized), disclosure,
                              formal_task, submission_verified, requested is not None)
