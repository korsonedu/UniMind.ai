from django.apps import AppConfig


class InterviewsConfig(AppConfig):
    name = 'interviews'
    verbose_name = '历史模拟面试'

    def ready(self):
        from . import signals  # noqa: F401
