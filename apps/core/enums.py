from django.db.models import TextChoices


class Status(TextChoices):
    DRAFT = "DRAFT", "草稿"
    PENDING_COST_APPROVAL = "PENDING_COST_APPROVAL", "待费用审批"
    PENDING_APPROVAL = "PENDING_APPROVAL", "待派差审批"
    REVISION = "REVISION", "已驳回待修改"
    CHANGING = "CHANGING", "变更申请中"
    APPROVED = "APPROVED", "差前已通过"
    REPORTING = "REPORTING", "报告中"
    CLOSED = "CLOSED", "已闭环"
    CANCELLED = "CANCELLED", "已取消出差"


class WorkflowMode(TextChoices):
    APPROVAL = "APPROVAL", "费用审批"
    CHECK_ONLY = "CHECK_ONLY", "只读查验"


class RoleCode(TextChoices):
    CHECKER = "CHECKER", "费用审核员"
    COST_LEADER = "COST_LEADER", "费用承担部门领导"
    BUSINESS_ADMIN = "BUSINESS_ADMIN", "业务管理员"
    COST_STAFF = "COST_STAFF", "财务预算管理员"
    SYSTEM_ADMIN = "SYSTEM_ADMIN", "系统管理员"


class TravelLevel(TextChoices):
    A = "A", "A级"
    B = "B", "B级"
    C = "C", "C级"


class Relation(TextChoices):
    INITIATOR = "INITIATOR", "出差牵头人"
    TRAVELER = "TRAVELER", "出差人员"
    CHECKER = "CHECKER", "费用审核员"
    COST_LEADER = "COST_LEADER", "费用承担部门领导"


class Section(TextChoices):
    FORM = "FORM", "审批书"
    TIMELINE = "TIMELINE", "流程"
    CHECK_RESULT = "CHECK_RESULT", "查验和审批结果"
    BUDGET_FULL = "BUDGET_FULL", "完整预算"
    BUDGET_BRIEF = "BUDGET_BRIEF", "费用基本情况"
    ALERT_NOTICE = "ALERT_NOTICE", "提醒"
    REPORT_OWN = "REPORT_OWN", "本人报告"
    REPORT_STATUS = "REPORT_STATUS", "报告状态"
    REPORT_CONTENT = "REPORT_CONTENT", "报告内容"
