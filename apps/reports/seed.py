from django.db import transaction
from django.utils import timezone

from apps.core.api import (
    City,
    Itinerary,
    Status,
    Traveler,
    TravelRequest,
    TravelType,
    approve_cost,
    transition,
)

from .services import dispatch


@transaction.atomic
def seed_demo(users: dict | None = None) -> None:
    """按当前流程配置创建一张已通过的虚构演示单据。"""
    if not users or TravelRequest.objects.filter(initiator=users["INITIATOR"]).exists():
        return
    from apps.core.api import WorkflowMode, current_workflow_mode

    mode = current_workflow_mode()
    today = timezone.localdate()
    req = TravelRequest.objects.create(
        initiator=users["INITIATOR"],
        initiator_department=users["INITIATOR"].department,
        contact_name="演示联系人",
        travel_type=TravelType.objects.get(code="MAINT_SERVICE"),
        starts_on=today,
        ends_on=today,
        objectives="演示任务",
    )
    Itinerary.objects.create(
        request=req,
        starts_on=today,
        ends_on=today,
        from_city=City.objects.get_or_create(name="演示城市")[0],
        to_city=City.objects.get_or_create(name="演示城市")[0],
    )
    for suffix in ("TRAVELER-1", "TRAVELER-2"):
        user = users[suffix]
        Traveler.objects.create(
            request=req, user=user, employee_code=user.username, name=user.display_name
        )
    if mode == WorkflowMode.APPROVAL:
        transition(req, Status.PENDING_COST_APPROVAL, users["INITIATOR"])
        approve_cost(req, users["CHECKER"], "演示费用审批通过")
    else:
        transition(req, Status.APPROVED, users["INITIATOR"], "演示：领导集合交集非空，自动跳过")
        dispatch(req)
