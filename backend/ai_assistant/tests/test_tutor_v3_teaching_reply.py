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


def test_followup_explanation_and_student_constraints_directives():
    # Conceptual follow-up + emotion + negative equation constraint
    msg = "I'm really confused — why does equilibrium shift here? Please explain intuitively without equations."
    instr = teaching_turn_instructions(msg)
    assert '完整讲解模式' in instr
    assert '严格格式约束' in instr
    assert '共情提示' in instr

    # Hint mode takes precedence over follow-up explanation words
    hint_msg = "I'm stuck and confused, why did I get it wrong? Give me only a hint, don't tell me the answer."
    hint_instr = teaching_turn_instructions(hint_msg)
    assert '完整讲解模式' not in hint_instr
    assert '把当前小问的选项、最终数值' in hint_instr
    assert '共情提示' in hint_instr

    # Contrast cue
    contrast_msg = 'Can you explain why B is right and why the other options are wrong?'
    contrast_instr = teaching_turn_instructions(contrast_msg)
    assert '完整讲解模式' in contrast_instr
    assert '对比提示' in contrast_instr

    # Backward-compatible 1-arg call
    assert '本轮教学要求：' in teaching_instructions('hint')
    assert teaching_instructions(None) == ''
    assert REASONING_CHECK not in hint_instr
    assert REASONING_CHECK in teaching_turn_instructions('请完整推导')
    assert REASONING_CHECK in teaching_turn_instructions('只核对这一步')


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
    assert '规划推进与卡片引导保持简洁' in dsh
    # Personality removes blanket contradiction while keeping warmth
    assert '严格镜像学生提问的语言' in personality
    assert '先结论，再依据' not in personality
    # Visual grounding protocol exists and covers literal audit + verification + constraints
    assert 'Literal Visual Audit' in visual
    assert 'Independent Verification' in visual
