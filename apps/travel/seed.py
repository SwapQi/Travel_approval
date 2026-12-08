"""演示数据：travel 模块。"""


def seed_demo(users: dict) -> None:
    """按角色各造几笔单据，供界面演示。"""
    from apps.core.api import Status, Traveler, TravelRequest, TravelType

    kind = TravelType.objects.filter(active=True).first()
    if not kind:
        return

    dept = users["INITIATOR"].department

    # 1. 一笔草稿
    req, _ = TravelRequest.objects.get_or_create(
        initiator=users["INITIATOR"],
        status=Status.DRAFT,
        defaults={
            "initiator_department": dept,
            "contact_name": users["INITIATOR"].display_name,
            "travel_type": kind,
            "starts_on": "2026-12-15",
            "ends_on": "2026-12-16",
            "objectives": "这是一个草稿，还没提交。",
        },
    )
    Traveler.objects.get_or_create(
        request=req,
        user=users["TRAVELER-1"],
        employee_code=users["TRAVELER-1"].username,
        defaults={"name": users["TRAVELER-1"].display_name, "assignment": "随行协助"},
    )
    Traveler.objects.get_or_create(
        request=req,
        user=users["TRAVELER-2"],
        employee_code=users["TRAVELER-2"].username,
        defaults={"name": users["TRAVELER-2"].display_name, "assignment": "技术支持"},
    )
