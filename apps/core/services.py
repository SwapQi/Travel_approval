import re
import unicodedata
from collections.abc import Iterable

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import ProtectedError
from django.utils import timezone

from .enums import Relation, RoleCode, Status, TravelLevel, WorkflowMode
from .exceptions import AlreadyHandled, BusinessRuleError, InvalidTransition
from .models import (
    AuditLog,
    CostApproval,
    Department,
    ProcessLog,
    RequestSequence,
    TravelRequest,
    User,
    WorkflowConfiguration,
    WorkflowVersion,
)
from .selectors import checkers_of, has_role, relations_of

ALLOWED_TRANSITIONS = {
    Status.DRAFT: {Status.PENDING_COST_APPROVAL, Status.PENDING_APPROVAL, Status.APPROVED},
    Status.REVISION: {
        Status.PENDING_COST_APPROVAL,
        Status.PENDING_APPROVAL,
        Status.APPROVED,
        Status.CANCELLED,
    },
    Status.PENDING_COST_APPROVAL: {
        Status.PENDING_APPROVAL,
        Status.APPROVED,
        Status.REVISION,
        Status.CANCELLED,
        Status.CHANGING,
    },
    Status.PENDING_APPROVAL: {Status.APPROVED, Status.REVISION, Status.CANCELLED, Status.CHANGING},
    Status.CHANGING: {
        Status.PENDING_COST_APPROVAL,
        Status.PENDING_APPROVAL,
        Status.APPROVED,
        Status.REPORTING,
        Status.CANCELLED,
    },
    Status.APPROVED: {Status.REPORTING, Status.CANCELLED, Status.CHANGING},
    Status.REPORTING: {Status.CLOSED, Status.CANCELLED, Status.CHANGING},
    Status.CLOSED: set(),
    Status.CANCELLED: set(),
}


def require_active(actor: User) -> None:
    """拒绝匿名和停用账号。"""
    if not actor or not actor.is_authenticated or not actor.is_active:
        raise PermissionDenied


def require_approval_actor(actor: User, req: TravelRequest, relation: Relation) -> None:
    """审批要求本单关系权限，并默认禁止本人审批本人出差。"""
    require_active(actor)
    relations = relations_of(actor, req)
    if relation not in relations:
        raise PermissionDenied
    if not settings.ALLOW_SELF_APPROVAL and relations & {Relation.INITIATOR, Relation.TRAVELER}:
        raise BusinessRuleError("当前配置不允许审批本人相关单据。")


@transaction.atomic
def switch_workflow(mode: str, actor: User) -> WorkflowVersion:
    """超级管理员切换配置，创建不可变版本并记录审计。"""
    require_active(actor)
    if not actor.is_superuser:
        raise PermissionDenied
    if mode not in WorkflowMode.values:
        raise BusinessRuleError("无效的流程模式。")
    # 所有创建和切换路径使用相同的数据库锁，包含首次配置创建。
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(73190411)")
    current = WorkflowConfiguration.objects.select_for_update().filter(key="default").first()
    if current and current.current_version.mode == mode:
        return current.current_version
    version = WorkflowVersion.objects.create(mode=mode, created_by=actor)
    WorkflowConfiguration.objects.update_or_create(
        key="default", defaults={"current_version": version}
    )
    AuditLog.objects.create(
        actor=actor,
        action="core.workflow.switch",
        detail={
            "from_version": current.current_version_id if current else None,
            "to_version": version.pk,
            "mode": mode,
        },
    )
    return version


def _checksum(digits: str) -> str:
    return str(sum((i + 1) * int(value) for i, value in enumerate(digits)) % 10)


@transaction.atomic
def generate_request_no() -> str:
    """生成 TR + 年月 + 六位流水 + 校验位，数据库锁保证唯一。"""
    month = timezone.localdate().strftime("%Y%m")
    sequence, _ = RequestSequence.objects.get_or_create(month=month)
    sequence = RequestSequence.objects.select_for_update().get(pk=sequence.pk)
    if sequence.value >= 999999:
        raise BusinessRuleError("本月单据编号已用尽。")
    sequence.value += 1
    sequence.save(update_fields=["value"])
    digits = f"{month}{sequence.value:06d}"
    return f"TR{digits}{_checksum(digits)}"


def extract_request_no(text: str) -> str | None:
    """从 EAS 自由文本提取有效编号，兼容全角字符和编号内空格。"""
    normalized = unicodedata.normalize("NFKC", text).upper()
    for match in re.finditer(r"(?<![A-Z0-9])T\s*R(?:\s*\d){13}(?!\s*\d)", normalized):
        value = re.sub(r"\s+", "", match.group())
        if _checksum(value[2:-1]) == value[-1]:
            return value
    return None


def _freeze_submission(req: TravelRequest) -> None:
    if not req.workflow_version_id:
        current = WorkflowConfiguration.objects.select_for_update().filter(key="default").first()
        if not current:
            raise BusinessRuleError("请超级管理员先配置费用审核流程。")
        req.workflow_version = current.current_version
    req.submitted_at = req.submitted_at or timezone.now()
    req.request_no = req.request_no or generate_request_no()
    req.revision += 1


@transaction.atomic
def transition(req: TravelRequest, to_status: str, actor: User, reason: str = "") -> None:
    """唯一单据状态入口：校验权限、行锁、记录流程并原子流转。"""
    require_active(actor)
    locked = (
        TravelRequest.objects.select_for_update(of=("self",))
        .select_related("travel_type", "cost_department", "workflow_version")
        .get(pk=req.pk)
    )
    previous = locked.status
    log_kind = "core.transition"
    change_auto = False
    if previous == to_status:
        raise AlreadyHandled("该单已被处理。")
    if to_status not in ALLOWED_TRANSITIONS.get(previous, set()):
        raise InvalidTransition("不允许的单据状态流转。")
    if to_status == Status.CANCELLED and not reason.strip():
        raise BusinessRuleError("取消出差必须填写原因。")
    if to_status == Status.CANCELLED:
        # 撤回或取消整单：仅本单牵头人可发起，目标为终态。
        if actor.pk != locked.initiator_id:
            raise PermissionDenied
    elif to_status == Status.CHANGING:
        # 发起变更申请：仅本单牵头人可进入变更编辑，记录原状态与预算基准。
        if actor.pk != locked.initiator_id:
            raise PermissionDenied
        from apps.budget.api import estimate

        locked.change_from_status = previous
        locked.change_base_estimate = estimate(locked)
        locked.change_reason = reason.strip()
        locked.change_started_at = timezone.now()
        log_kind = "core.change.start"
    elif previous in {Status.DRAFT, Status.REVISION}:
        if actor.pk != locked.initiator_id:
            raise PermissionDenied
        if not locked.cost_department.in_scope or not locked.travelers.exists():
            raise BusinessRuleError("请检查费用部门范围并至少填写一名出差人员。")
        if not locked.travel_type.active or locked.travel_type.code not in {
            "MAINT_SERVICE",
            "RND_TECH",
            "SCI_PROJECT",
            "BIZ_MGMT",
            "PROCESS_MFG",
        }:
            raise BusinessRuleError("请选择五种有效出差类型之一。")
        if not checkers_of(locked.travel_type):
            raise BusinessRuleError("该出差类型尚未配置有效费用审核员，请联系管理员。")
        for traveler in locked.travelers.select_related("user"):
            traveler.full_clean()
        _freeze_submission(locked)
        if locked.workflow_version.mode == WorkflowMode.APPROVAL:
            if to_status != Status.PENDING_COST_APPROVAL:
                raise BusinessRuleError("费用审批模式必须先进入待费用审批。")
        elif to_status == Status.PENDING_COST_APPROVAL:
            raise BusinessRuleError("只读查验模式不进入费用审批。")
    elif previous == Status.PENDING_COST_APPROVAL:
        require_approval_actor(actor, locked, Relation.CHECKER)
        decision = CostApproval.objects.filter(request=locked, revision=locked.revision).first()
        if (
            not decision
            or decision.actor_id != actor.pk
            or decision.approved != (to_status != Status.REVISION)
        ):
            raise BusinessRuleError("必须先记录对应的费用审批决定。")
        if to_status == Status.REVISION and not reason.strip():
            raise BusinessRuleError("驳回必须填写原因。")
    elif previous == Status.PENDING_APPROVAL:
        require_approval_actor(actor, locked, Relation.COST_LEADER)
        if to_status == Status.REVISION and not reason.strip():
            raise BusinessRuleError("驳回必须填写原因。")
    elif previous == Status.APPROVED:
        if actor.pk != locked.initiator_id:
            raise PermissionDenied
    elif previous == Status.REPORTING:
        if to_status == Status.CANCELLED:
            if actor.pk != locked.initiator_id:
                raise PermissionDenied
        else:
            require_approval_actor(actor, locked, Relation.COST_LEADER)
            # reports 服务必须先锁单据并完成最后一份签署，再调用此入口。
            from apps.reports.api import all_signed

            if not all_signed(locked):
                raise BusinessRuleError("所有出差人员报告签署后才能闭环。")
            locked.closed_at = timezone.now()
            # 闭环结算：释放在途预占，按报告 EAS 差旅金额计入已报销。
            from apps.budget.api import settle

            settle(locked)
    elif previous == Status.CHANGING:
        # 提交变更：预算相对基准增加则重走审批，否则免审恢复至变更前状态。
        from apps.budget.api import estimate

        increased = estimate(locked) > (locked.change_base_estimate or 0)
        if increased:
            if locked.workflow_version and locked.workflow_version.mode == WorkflowMode.APPROVAL:
                if to_status != Status.PENDING_COST_APPROVAL:
                    raise BusinessRuleError("预算增加的变更必须重新进入费用审批。")
            elif to_status not in {Status.PENDING_APPROVAL, Status.APPROVED}:
                raise BusinessRuleError("预算增加的变更必须重新进入审批。")
            locked.revision += 1
            log_kind = "core.change.restart"
        else:
            restore = locked.change_from_status or Status.PENDING_APPROVAL
            if to_status != restore:
                raise BusinessRuleError("预算未增加的变更应恢复到变更前的状态。")
            locked.revision += 1
            change_auto = True
            log_kind = "core.change.skip"
            reason = "变更后费用未增加，自动通过并恢复到变更前状态。"
    if to_status in {Status.APPROVED, Status.PENDING_APPROVAL} and (
        previous in {Status.DRAFT, Status.REVISION, Status.PENDING_COST_APPROVAL}
        or (previous == Status.CHANGING and not change_auto)
    ):
        cost_ids = set(
            locked.cost_department.leaders.filter(is_active=True).values_list("pk", flat=True)
        )
        dept_ids = set(
            locked.initiator_department.leaders.filter(is_active=True).values_list("pk", flat=True)
        )
        overlap = bool(cost_ids & dept_ids)
        if overlap != (to_status == Status.APPROVED):
            raise BusinessRuleError("派差流转必须符合领导集合比对结果。")
        if overlap:
            log_kind = "core.approval.skip"
            reason = "领导集合交集非空，派差审批已自动跳过；无派差审批意见。"
    if to_status == Status.APPROVED and not (previous == Status.CHANGING and change_auto):
        # 差前最终通过：先释放旧预占再按最新人员与天数重新预占。
        from apps.budget.api import release, reserve

        release(locked)
        reserve(locked)
    if to_status == Status.CANCELLED:
        # 取消出差：释放尚未实现的预算预占，作废全部报告并通知相关人员留痕。
        from apps.budget.api import release
        from apps.reports.api import void_reports

        release(locked)
        # 仅有报告的单据需要作废；草稿/驳回/审批中取消无需触及报告。
        # 变更申请中撤回时，按变更前的状态判断是否已有报告（PENDING_APPROVAL 尚无报告）。
        if previous in {Status.APPROVED, Status.REPORTING} or (
            previous == Status.CHANGING
            and locked.change_from_status in {Status.APPROVED, Status.REPORTING}
        ):
            void_reports(locked, actor, reason)
        recipients = set(locked.travelers.values_list("user_id", flat=True))
        recipients.add(locked.initiator_id)
        recipients |= set(locked.cost_department.leaders.values_list("pk", flat=True))
        notify(recipients, "travel.cancelled", locked, "单据已取消出差，相关报告全部作废。")
        log_kind = "core.request.cancel"
    # 直接 SQL 更新集中在本入口，避免 Model.save 的禁止状态修改保护。
    TravelRequest.objects.filter(pk=locked.pk).update(
        status=to_status,
        workflow_version=locked.workflow_version,
        submitted_at=locked.submitted_at,
        request_no=locked.request_no,
        revision=locked.revision,
        closed_at=locked.closed_at,
        change_from_status=locked.change_from_status,
        change_base_estimate=locked.change_base_estimate,
        change_reason=locked.change_reason,
        change_started_at=locked.change_started_at,
        updated_at=timezone.now(),
    )
    ProcessLog.objects.create(
        request=locked,
        actor=actor,
        from_status=previous,
        to_status=to_status,
        reason=reason,
        kind=log_kind,
    )
    req.refresh_from_db()


@transaction.atomic
def approve_cost(req: TravelRequest, actor: User, comment: str = "") -> None:
    """记录任一费用审核员通过意见并进入派差环节。"""
    locked = TravelRequest.objects.select_for_update().get(pk=req.pk)
    require_approval_actor(actor, locked, Relation.CHECKER)
    if locked.status != Status.PENDING_COST_APPROVAL:
        raise AlreadyHandled("该单已被处理。")
    CostApproval.objects.create(
        request=locked, revision=locked.revision, actor=actor, approved=True, comment=comment
    )
    cost_ids = set(
        locked.cost_department.leaders.filter(is_active=True).values_list("pk", flat=True)
    )
    dept_ids = set(
        locked.initiator_department.leaders.filter(is_active=True).values_list("pk", flat=True)
    )
    target = Status.APPROVED if cost_ids & dept_ids else Status.PENDING_APPROVAL
    transition(locked, target, actor, comment)
    if target == Status.APPROVED:
        from apps.reports.api import dispatch

        dispatch(locked)
    req.refresh_from_db()


@transaction.atomic
def reject_cost(req: TravelRequest, actor: User, reason: str) -> None:
    """费用审核员驳回到牵头人修改，必填理由且保留本次审批记录。"""
    locked = TravelRequest.objects.select_for_update().get(pk=req.pk)
    require_approval_actor(actor, locked, Relation.CHECKER)
    if locked.status != Status.PENDING_COST_APPROVAL:
        raise AlreadyHandled("该单已被处理。")
    reason = reason.strip()
    if not reason or len(reason) > 5000:
        raise BusinessRuleError("驳回必须填写有效原因。")
    CostApproval.objects.create(
        request=locked, revision=locked.revision, actor=actor, approved=False, comment=reason
    )
    transition(locked, Status.REVISION, actor, reason)
    notify([locked.initiator_id], "core.cost_rejected", locked, "费用审核已驳回，请修改审批书。")
    req.refresh_from_db()


@transaction.atomic
def comment_cost(req: TravelRequest, actor: User, comment: str) -> None:
    """费用审核员独立留言，不产生审批决定，也不推进单据状态。"""
    locked = TravelRequest.objects.select_for_update().get(pk=req.pk)
    require_approval_actor(actor, locked, Relation.CHECKER)
    if locked.status != Status.PENDING_COST_APPROVAL:
        raise AlreadyHandled("该单已离开费用审核环节。")
    comment = comment.strip()
    if not comment or len(comment) > 5000:
        raise BusinessRuleError("评论不能为空且不能超过 5000 字。")
    ProcessLog.objects.create(
        request=locked,
        actor=actor,
        from_status=locked.status,
        kind="core.cost.comment",
        reason=comment,
    )
    notify([locked.initiator_id], "core.cost_commented", locked, "费用审核员添加了评论。")


@transaction.atomic
def withdraw_request(req: TravelRequest, actor: User) -> None:
    """牵头人在无人审批前撤回，撤回等同取消整单，需重新填写申请。"""
    locked = TravelRequest.objects.select_for_update().get(pk=req.pk)
    require_active(actor)
    if actor.pk != locked.initiator_id:
        raise PermissionDenied
    if locked.status not in {
        Status.REVISION,
        Status.PENDING_COST_APPROVAL,
        Status.PENDING_APPROVAL,
        Status.CHANGING,
    }:
        raise InvalidTransition("只有待审批、已驳回或变更申请中的单据可以撤回。")
    transition(locked, Status.CANCELLED, actor, "牵头人撤回申请，整单取消，如需出差请重新填写申请")
    req.refresh_from_db()


def notify(user_ids: Iterable, kind: str, req: TravelRequest, message: str) -> None:
    """仅发送站内通知，渠道扩展保持在此入口内。"""
    from .models import Notification

    if not re.fullmatch(r"(core|travel|reports|budget|monthly)\.[a-z_]+", kind):
        raise BusinessRuleError("通知类型须使用模块前缀。")
    ids = User.objects.filter(pk__in=set(user_ids), is_active=True).values_list("pk", flat=True)
    Notification.objects.bulk_create(
        [Notification(user_id=pk, kind=kind, request=req, message=message) for pk in ids]
    )


# ---------------------------------------------------------------------------
# 员工数据维护：批量导入、超级管理员增删改、出差级别维护，全部写审计日志。
# ---------------------------------------------------------------------------

# 高管行（二级/三级组织为空）统一挂到默认部门，保证费用承担部门推断有依据。
DEFAULT_DEPARTMENT_CODE = "WEIBAO-HQ"
DEFAULT_DEPARTMENT_NAME = "维保事业部"


def require_superuser(actor: User) -> None:
    require_active(actor)
    if not actor.is_superuser:
        raise PermissionDenied


def _employee_snapshot(user: User) -> dict:
    """员工字段快照，用于审计日志的修改前后对比。"""
    return {
        "username": user.username,
        "display_name": user.display_name,
        "position": user.position,
        "department": user.department.name if user.department_id else None,
        "travel_level": user.travel_level,
        "eligible_traveler": user.eligible_traveler,
        "is_active": user.is_active,
        "must_change_password": user.must_change_password,
        "roles": sorted(user.roles.values_list("code", flat=True)),
    }


def _record_employee_audit(
    actor: User, action: str, target: str, before: dict | None = None, after: dict | None = None
) -> None:
    AuditLog.objects.create(
        actor=actor, action=action, detail={"target": target, "before": before, "after": after}
    )


def _clean_cell(value) -> str:
    """全角转半角并去首尾空白，兼容 Excel 数字与文本单元格。"""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return unicodedata.normalize("NFKC", str(value)).strip()


def parse_employee_rows(source) -> list[dict]:
    """读取员工信息 xlsx，返回带行号的字段字典；表头缺失时报业务错误。"""
    from openpyxl import load_workbook

    workbook = load_workbook(source, read_only=True, data_only=True)
    sheet = workbook.active
    rows = list(sheet.iter_rows(values_only=True))
    workbook.close()
    if not rows:
        raise BusinessRuleError("员工数据文件为空。")
    header = [_clean_cell(value) for value in rows[0]]
    for required in ("员工编码", "姓名", "出差级别"):
        if required not in header:
            raise BusinessRuleError(f"员工数据文件缺少必需的表头列：{required}。")

    def cell(row, name):
        index = header.index(name)
        return row[index] if index < len(row) else None

    return [
        {
            "row": offset,
            "code": cell(row, "员工编码"),
            "name": cell(row, "姓名"),
            "position": cell(row, "职位"),
            "second_org": cell(row, "二级组织"),
            "third_org": cell(row, "三级组织"),
            "level": cell(row, "出差级别"),
        }
        for offset, row in enumerate(rows[1:], start=2)
    ]


def _ensure_departments(second: str, third: str, root: Department) -> Department | None:
    """二级组织挂到事业部根部门，三级组织挂到二级；都为空时返回 None。"""
    parent = None
    if second:
        # 二级组织名称与根部门同名时直接复用根部门，避免产生同名重复部门。
        if second == root.name:
            parent = root
        else:
            parent, created = Department.objects.get_or_create(
                code=second[:40], defaults={"name": second, "parent": root}
            )
            if not created and parent.parent_id is None:
                parent.parent = root
                parent.save(update_fields=["parent"])
    if third:
        dept, created = Department.objects.get_or_create(
            code=third[:40], defaults={"name": third, "parent": parent}
        )
        # 兼容历史数据：把未挂接的三级组织补到二级组织下；自身即父级时不重复挂接。
        if not created and parent is not None and dept.pk != parent.pk:
            if dept.parent_id != parent.pk:
                dept.parent = parent
                dept.save(update_fields=["parent"])
        return dept
    return parent


@transaction.atomic
def import_employees(source, actor: User) -> dict:
    """批量导入员工：校验、去重、初始密码=工号、首登强制改密，并写审计。"""
    require_superuser(actor)
    rows = parse_employee_rows(source)
    default_dept, _ = Department.objects.get_or_create(
        code=DEFAULT_DEPARTMENT_CODE, defaults={"name": DEFAULT_DEPARTMENT_NAME}
    )
    result = {"total": len(rows), "created": 0, "updated": 0, "skipped": []}
    seen: set[str] = set()
    for row in rows:
        code = _clean_cell(row["code"])
        name = _clean_cell(row["name"])
        level = _clean_cell(row["level"]).upper()
        if not code.isdigit():
            result["skipped"].append({"row": row["row"], "reason": "员工编码缺失或不是纯数字"})
            continue
        if not name:
            result["skipped"].append({"row": row["row"], "reason": f"工号 {code} 缺少姓名"})
            continue
        if code in seen:
            result["skipped"].append({"row": row["row"], "reason": f"工号 {code} 在文件内重复"})
            continue
        if level and level not in TravelLevel.values:
            result["skipped"].append({"row": row["row"], "reason": f"出差级别 {level} 不是 A/B/C"})
            continue
        seen.add(code)
        department = (
            _ensure_departments(
                _clean_cell(row["second_org"]), _clean_cell(row["third_org"]), default_dept
            )
            or default_dept
        )
        user = User.objects.filter(username=code).first()
        if user is None:
            user = User.objects.create(
                username=code,
                display_name=name,
                position=_clean_cell(row["position"]),
                department=department,
                travel_level=level or TravelLevel.C,
                # 需求口径：导入员工全部默认可填报出差。
                eligible_traveler=True,
                must_change_password=True,
            )
            user.set_password(code)
            user.save(update_fields=["password"])
            result["created"] += 1
        else:
            user.display_name = name
            user.position = _clean_cell(row["position"])
            user.department = department
            if level:
                user.travel_level = level
            # 从未修改过密码的存量账号保持初始密码=工号；已改密账号不动。
            if user.must_change_password:
                user.set_password(code)
            user.save()
            result["updated"] += 1
    AuditLog.objects.create(
        actor=actor,
        action="core.employee.import",
        detail={
            "total": result["total"],
            "created": result["created"],
            "updated": result["updated"],
            "skipped": result["skipped"],
        },
    )
    return result


@transaction.atomic
def create_employee(form, actor: User) -> User:
    """超级管理员新增员工：工号登录、初始密码=工号、首登强制改密。"""
    require_superuser(actor)
    user = form.save(commit=False)
    user.set_password(user.username)
    user.must_change_password = True
    user.save()
    form.save_m2m()
    _record_employee_audit(
        actor, "core.employee.create", user.username, None, _employee_snapshot(user)
    )
    return user


@transaction.atomic
def update_employee(form, actor: User) -> User:
    """超级管理员编辑员工资料（不含密码），保留前后对比审计。"""
    require_superuser(actor)
    # ModelForm 校验会原地修改 form.instance，before 快照必须从数据库重新读取。
    before = _employee_snapshot(User.objects.get(pk=form.instance.pk))
    user = form.save()
    _record_employee_audit(
        actor, "core.employee.update", user.username, before, _employee_snapshot(user)
    )
    return user


@transaction.atomic
def reset_employee_password(target: User, actor: User) -> None:
    """超级管理员把员工密码重置为工号，并要求下次登录修改密码。"""
    require_superuser(actor)
    before = _employee_snapshot(target)
    target.set_password(target.username)
    target.must_change_password = True
    target.save(update_fields=["password", "must_change_password"])
    _record_employee_audit(
        actor, "core.employee.reset-password", target.username, before, _employee_snapshot(target)
    )


@transaction.atomic
def delete_employee(target: User, actor: User) -> None:
    """超级管理员删除员工账号；存在关联单据时提示改用停用。"""
    require_superuser(actor)
    if target.pk == actor.pk:
        raise BusinessRuleError("不能删除本人账号。")
    before = _employee_snapshot(target)
    username = target.username
    try:
        target.delete()
    except ProtectedError:
        raise BusinessRuleError("该员工存在关联单据，无法删除，可改为停用。") from None
    _record_employee_audit(actor, "core.employee.delete", username, before, None)


@transaction.atomic
def set_travel_level(target: User, level: str, actor: User) -> None:
    """财务预算管理员（COST_STAFF）维护员工出差级别，仅允许 A/B/C。"""
    require_active(actor)
    if not (actor.is_superuser or has_role(actor, RoleCode.COST_STAFF)):
        raise PermissionDenied
    if level not in TravelLevel.values:
        raise BusinessRuleError("出差级别只能为 A、B、C。")
    before = _employee_snapshot(target)
    if target.travel_level != level:
        target.travel_level = level
        target.save(update_fields=["travel_level"])
        _record_employee_audit(
            actor, "core.employee.level", target.username, before, _employee_snapshot(target)
        )
