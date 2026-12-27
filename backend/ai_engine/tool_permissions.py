"""按用户能力限制工具，机构套餐不再授予学习或管理能力。"""

TOOL_FEATURES = {
    **dict.fromkeys(("read_learning_project", "plan_learning_project", "record_learning_progress", "set_learning_followup", "find_learning_resources", "manage_learning_resources", "manage_learning_strategies", "manage_learning_knowledge", "manage_learning_tasks"), "ai.assistant"),
    'register_session_tool': 'ai.assistant', 'read_session_tool': 'ai.assistant',
    'build_learning_experiment': 'ai.assistant', 'compose_learning_component': 'ai.assistant',
    'read_learning_experiment': 'ai.assistant',
    'search_workbench_sources': 'ai.assistant', 'read_workbench_source_chunks': 'ai.assistant',
    'search_knowledge_tree': 'quiz.exam', 'get_user_weak_points': 'full.report',
    'get_user_wrong_questions': 'wrong.review', 'lookup_question': 'quiz.exam',
    'search_courses': 'course.video', 'search_asr': 'course.video',
    'read_web_article': 'ai.assistant', 'search_articles': 'course.video', 'get_learning_stats': 'basic.stats',
    'get_knowledge_mastery_map': 'full.report', 'get_due_reviews': 'memorix.review',
    'get_knowledge_difficulty_analysis': 'memorix.review',
    'get_practice_questions': 'quiz.exam', 'get_exam_history': 'full.report',
    'get_recent_practice_result': 'quiz.exam',
    'get_learning_sessions': 'basic.stats',
    'render_visual': 'ai.assistant', 'grade_student_answer': 'quiz.exam',
    'run_diagnostic': 'quiz.exam', 'get_report_card': 'full.report',
    'search_similar_questions': 'quiz.exam',
}


def set_permitted_tools(tool_executor, tools) -> None:
    """保存意图路由前的用户许可集合及完整参数 Schema。"""
    definitions = {
        item['function']['name']: item
        for item in tools
        if item.get('function', {}).get('name')
    }
    tool_executor._permitted_tool_names = set(definitions)
    tool_executor._permitted_tool_definitions = definitions


def filter_tools(bot_type: str, institution, all_tools: list, user=None) -> list:
    """保留三参数调用兼容；缺少用户身份时不授予工具。"""
    from users.permissions import is_platform_admin
    from users.learning import is_course_student
    from users.feature_access import learning_features

    if not user or not user.is_authenticated or not user.is_active:
        return []
    if bot_type not in ('planner', 'exam_generator'):
        return []
    if is_platform_admin(user):
        return all_tools
    if bot_type != 'planner':
        return []
    features = set(learning_features(user))
    course_student = is_course_student(user)
    return [tool for tool in all_tools
            if TOOL_FEATURES.get(tool['function']['name']) in features
            and (course_student or (TOOL_FEATURES.get(tool['function']['name']) == 'ai.assistant'
                 or tool['function']['name'] in ('search_courses', 'search_asr')))]
