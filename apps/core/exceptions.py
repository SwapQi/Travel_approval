class BusinessRuleError(Exception):
    """违反业务规则，消息可以直接展示给用户。"""


class InvalidTransition(BusinessRuleError):
    """单据不能执行指定流转。"""


class AlreadyHandled(BusinessRuleError):
    """其他操作已完成该任务。"""
