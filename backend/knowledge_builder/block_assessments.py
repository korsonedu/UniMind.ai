"""Read historical block assessments from retained project tasks."""
from ai_assistant.models import ProjectLearningEvent, ProjectLearningTask
from ai_assistant.services.learning_tasks import task_data


def latest(project, block, version):
    return ProjectLearningEvent.objects.filter(project=project, kind='block_assessment',
        content__block_id=block.pk, content__version_id=version.pk).order_by('-pk').first()


def assessment_passed(manifest, ratios):
    core = [ratios[item['task_id']] for item in manifest if item['membership_type'] == 'core']
    return bool(core and min(core) >= .75 and sum(ratios.values()) / len(ratios) >= .75)


def assessment_data(event, *, sync_results=False):
    if not event:
        return None
    tasks = {str(task.pk): task for task in ProjectLearningTask.objects.filter(project=event.project,
        pk__in=[item['task_id'] for item in event.content['items']]).select_related('project', 'exam')}
    items = [{**item, 'task': task_data(tasks[item['task_id']], sync_results=sync_results)}
             for item in event.content['items'] if item['task_id'] in tasks]
    complete = len(items) == len(event.content['items']) and all(item['task']['status'] == 'completed' for item in items)
    ratios = {item['task_id']: item['task']['summary']['total_score'] / item['task']['summary']['max_score'] for item in items
              if item['task']['summary'] and item['task']['summary']['max_score'] and item['task']['status'] == 'completed'}
    accuracy = sum(ratios.values()) / len(ratios) if complete and ratios else None
    passed = complete and len(ratios) == len(items) and assessment_passed(event.content['items'], ratios)
    from .block_retention import assessment_review
    review = assessment_review(event.project, event.content['build_id'], event.content['block_id']) if passed else None
    return {'id': event.pk, 'block_id': event.content['block_id'], 'mode': event.content['mode'], 'items': items,
            'complete': complete, 'accuracy': accuracy, 'passed': passed,
            'review_due_at': review.content['due_at'] if review and not review.content.get('mastered_at') else None}
