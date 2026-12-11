"""Project a prebuilt micro-lesson's comparison table into a native stage."""

from .stage_registry import CURRENT_STAGE_PROTOCOL, validate_and_normalize_stages


def comparison_anatomy_script(comparison: dict, lead: str) -> dict | None:
    rows = comparison['rows']
    # The authored table can include a separate header for the dimension column.
    columns = comparison['columns'][-len(rows[0]['cells']):]
    slots = [{'id': f'column-{index}', 'label': label} for index, label in enumerate(columns)]
    parts = [
        {
            **slot,
            'highlight_ids': [slot['id']],
            'analogy': ' · '.join(f"{row['dimension']}：{row['cells'][index]}" for row in rows),
        }
        for index, slot in enumerate(slots)
    ]
    script = validate_and_normalize_stages({
        'schema_version': 'v2',
        'stages': [{
            'kind': 'diagram_anatomy',
            'layout': 'slots',
            'title': comparison['title'],
            'lead': lead,
            'canvas_data': {'slots': slots},
            'parts': parts,
        }],
    })
    if script is None:
        return None
    return {**script, 'protocol_version': CURRENT_STAGE_PROTOCOL, 'prefer_micro_lesson_view': True}
