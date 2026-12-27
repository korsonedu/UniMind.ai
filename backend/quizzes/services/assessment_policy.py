"""Shared interpretation of assessment conditions and frozen grading standards. No ORM."""
EVIDENCE_SCHEMA = 'exam-points-assistance-v1'
ASSISTANCE_WEIGHTS = {
    "independent": 1.0,
    "hint": 0.35,
    "guided": 0.0,
    "unknown": 0.0,
}


def block_assessment_passed(manifest, ratios):
    core = [ratios[item['task_id']] for item in manifest if item['membership_type'] == 'core']
    return bool(core and min(core) >= .75 and sum(ratios.values()) / len(ratios) >= .75)


def format_rubric(rubric):
    if rubric and isinstance(rubric, list) and len(rubric) > 0:
        lines = []
        for i, item in enumerate(rubric, 1):
            if isinstance(item, dict):
                point = item.get('point', item.get('criteria', str(item)))
                score = item.get('score', item.get('max_score', ''))
                if score:
                    lines.append(f"{i}. {point}（{score}分）")
                else:
                    lines.append(f"{i}. {point}")
            else:
                lines.append(f"{i}. {item}")
        return '\n'.join(lines)
    return ''


def grading_standards(snapshot, question_hash):
    if snapshot['q_type'] == 'objective':
        return [['answer_key', question_hash]]
    rubric = snapshot.get('rubric')
    if isinstance(rubric, list) and rubric:
        return rubric
    return snapshot.get('criteria') or [snapshot.get('grading_points')]
