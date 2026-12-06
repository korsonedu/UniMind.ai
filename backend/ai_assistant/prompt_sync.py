import logging
from pathlib import Path
from typing import Optional

from django.conf import settings


logger = logging.getLogger(__name__)


def _base_dir() -> Path:
    return Path(getattr(settings, 'BASE_DIR', Path(__file__).resolve().parent.parent))


def get_bots_prompt_dir() -> Path:
    return _base_dir() / 'prompts' / 'ai_assistant' / 'bots'


def get_bot_prompt_dir(bot) -> Path:
    """根据 bot 的 bot_type 获取 prompt 目录。"""
    from ai_assistant.bot_registry import get_bot_profile
    profile = get_bot_profile(bot.bot_type)
    return get_bots_prompt_dir() / profile.prompt_dir


def read_prompt_file(bot, filename: str) -> Optional[str]:
    """读取 bot prompt 目录下的指定文件。"""
    path = get_bot_prompt_dir(bot) / filename
    if not path.exists():
        return None
    try:
        return path.read_text(encoding='utf-8').strip()
    except Exception:
        logger.exception('读取 Prompt 文件失败: %s', path)
        return None


def load_system_prompt(bot) -> str:
    """加载 bot 的完整 system prompt（文件优先，fallback 到 DB）。"""
    content = read_prompt_file(bot, 'system_prompt.txt')
    if content:
        return content
    return bot.system_prompt or '你是 UniMind.ai 的学习 Agent。'


def load_tool_guide(bot) -> str:
    """加载 bot 的 tool guide。"""
    content = read_prompt_file(bot, 'tool_guide.txt')
    if content:
        return f"\n\n{content}"
    return ''


def load_xiaoyu_image_prompt() -> str:
    if not settings.UNIMIND_XIAOYU_HTML_ARTIFACTS_ENABLED:
        return ''
    path = get_bots_prompt_dir() / 'xiaoyu' / 'code_image.txt'
    return '\n\n' + path.read_text(encoding='utf-8').strip()


# 向后兼容：保留旧接口
def get_bot_prompt_template_name(bot) -> str:
    """返回 bot prompt 文件的相对模板路径（供教研配置页面使用）。"""
    from ai_assistant.bot_registry import get_bot_profile
    profile = get_bot_profile(bot.bot_type)
    return f'bots/{profile.prompt_dir}/system_prompt.txt'


def sync_bot_prompt(bot):
    """把已有源码 Prompt 同步至数据库备份。"""
    file_content = read_prompt_file(bot, 'system_prompt.txt')
    if file_content is not None:
        if bot.system_prompt != file_content:
            bot.system_prompt = file_content
            bot.save(update_fields=['system_prompt'])
