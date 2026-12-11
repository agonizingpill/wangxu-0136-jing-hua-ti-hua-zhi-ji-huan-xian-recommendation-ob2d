"""单数模块名兼容入口，实现见 :mod:`domain.work_quotes`。"""
from domain.work_quotes import *  # noqa: F401,F403
from domain.work_quotes import issue, evaluate_replacements, record_downtime  # noqa: F401
