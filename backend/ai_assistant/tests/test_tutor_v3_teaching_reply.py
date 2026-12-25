"""Regression tests for XiaoYu Tutor v3.1 intent routing, visual grounding, and prompt guards."""
from pathlib import Path

from ai_assistant.services.decision.teaching_reply import (
    REASONING_CHECK,
    exposes_exercise_answer,
    teaching_instructions,
    teaching_mode,
    teaching_turn_instructions,
)
from ai_assistant.services.facts.chat_images import chat_image_messages, tutoring_image_messages

PROMPTS = Path(__file__).resolve().parents[2] / 'prompts/ai_assistant/bots/xiaoyu'


def test_teaching_mode_detects_explicit_modes_and_declined_hints():
    assert teaching_mode('只给我一个提示，别直接告诉我答案') == 'hint'
    assert teaching_mode("Don't reveal the answer, just give me a hint") == 'hint'
    assert teaching_mode('帮我核对这一步计算') == 'check'
    assert teaching_mode('Please verify my calculation') == 'check'
    assert teaching_mode('请完整讲解这道题') == 'explain'
    assert teaching_mode('Show me the full solution') == 'explain'
    # Declining hints must not trigger hint mode
    assert teaching_mode('不用提示了，直接完整解答') == 'explain'
    assert teaching_mode("No hints, give me the complete walkthrough") == 'explain'


def test_mrbench_mid_problem_attempts_stay_in_strict_socratic_default():
    """Bare wrong answers/attempts in active problem-solving must NOT escalate to full explanation."""
    for student_turn in (
        'a octogon',
        'Meg has 46 pencils.',
        'Hi Teacher We need to use subtraction to find the difference between the number of biscuits and butter cookies',
        'Sure. I started by figuring out how many steps Elliott had taken before his jog.',
    ):
        assert teaching_mode(student_turn) is None
        instr = teaching_turn_instructions(student_turn)
        assert '完整讲解模式' not in instr


def test_mentions_do_not_become_system_directives():
    policy = teaching_turn_instructions('只给我提示')
    assert REASONING_CHECK in policy
    for text in ('不要分三步，一次讲完', '老师写了“不要公式”，但我想看公式',
                 '请翻译“给我一个提示”', '为什么要完整讲解？只核对这一步',
                 "Don't explain, just translate 'no equations'."):
        assert teaching_turn_instructions(text) == policy
        assert teaching_instructions(teaching_mode(text), text) == policy
    assert '本轮教学要求：' in teaching_instructions('hint')
    assert teaching_instructions(None) == ''


def test_tutoring_image_messages_prepends_visual_grounding_protocol():
    assert tutoring_image_messages([]) == []
    assert tutoring_image_messages(None) == []

    sample = [{'url': 'https://cdn.example.com/diagram.png'}]
    raw_blocks = chat_image_messages(sample)
    assert len(raw_blocks) == 1 and raw_blocks[0]['type'] == 'image_url'

    tutoring_blocks = tutoring_image_messages(sample)
    assert len(tutoring_blocks) == 2
    assert tutoring_blocks[0]['type'] == 'text'
    assert 'Visual Grounding' in tutoring_blocks[0]['text']
    assert 'Literal Visual Audit' in tutoring_blocks[0]['text']
    assert tutoring_blocks[1] == raw_blocks[0]


def test_exposes_exercise_answer_catches_spoiled_option():
    question = {
        'options': {'A': '10%', 'B': '12%', 'C': '15%', 'D': '20%'},
        'correct_answer': 'B',
    }
    assert exposes_exercise_answer('所以正确答案是 B', question) is True
    assert exposes_exercise_answer('Option B is correct because...', question) is True
    assert exposes_exercise_answer('先核对一下分母里有没有乘以 (1-T) 税盾？', question) is False


def test_xiaoyu_prompt_files_preserve_dual_gate_invariants():
    dsh = (PROMPTS / 'dsh_system_prompt.txt').read_text(encoding='utf-8')
    personality = (PROMPTS / 'personality.txt').read_text(encoding='utf-8')
    visual = (PROMPTS / 'visual_answer.txt').read_text(encoding='utf-8')

    # Socratic default + strict language mirroring preserved
    assert '回复语言必须严格与学生提问一致' in dsh
    assert '严格禁止直接泄露最终答案或替学生算完最后一步' in dsh
    assert '四步引导法' not in dsh
    assert '规划推进与卡片引导保持简洁' in dsh
    # Personality removes blanket contradiction while keeping warmth
    assert '严格镜像学生提问的语言' in personality
    assert '先结论，再依据' not in personality
    # Visual grounding protocol exists and covers literal audit + verification + constraints
    assert 'Literal Visual Audit' in visual
    assert 'Independent Verification' in visual
