"""工时报价子系统的兼容入口。

主实现位于 :mod:`domain.work_quotes`；本模块只做同名再导出与少量函数别名，
方便按 ``domain.quotes`` 或 ``domain.work_quote`` 习惯导入的调用方使用。
命令总线（``runtime.dispatch`` / HTTP ``POST /commands/<name>``）才是推荐
集成面，命令名见 ``domain.commands.OPERATIONS``。
"""
from domain.work_quotes import (  # noqa: F401
    QUOTE_TABLE,
    MACHINE_TABLE,
    DOWN_TABLE,
    build_candidates,
    rank_candidates,
    is_quotable,
    candidate_view,
    quote_view,
    normalize_quote_body,
    effective_terms,
    issue,
    current_quote,
    browse_quotes,
    quote_revisions,
    withdraw_quote,
    record_downtime,
    get_downtime,
    browse_downtime,
    evaluate_replacements,
    register_quote_machine,
    current_quote_machine,
    browse_quote_machines,
    quote_machine_revisions,
    withdraw_quote_machine,
)

# 函数级别名。
create_quote = issue
open_quote = issue
create_work_quote = issue
quote_work_hours = issue
add_downtime_record = record_downtime
record_loom_downtime = record_downtime
find_replacements = evaluate_replacements
review_quote = evaluate_replacements
quote_replacements = evaluate_replacements
