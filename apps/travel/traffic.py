"""出差交通费自动计算：通过隔离运行的 mcp-server-12306 sidecar 查询高铁票价。

sidecar 为独立 Python 3.13 环境中的独立进程，暴露 HTTP JSON-RPC/SSE 接口；
本模块只用标准库 ``urllib`` 调用，不向 Django 引入任何新依赖，也不与 12306 直接耦合。

取价口径（已确认）：
- 只取 G 字头高铁的二等座票价，取目标日期该区间最高价；
- 无直达时回退 12306 官方中转方案，按各段二等座票价求和，优先全 G 字头方案；
- 多段行程「串联单向 + 末尾返程」：各段按该段出发日期（``starts_on``）取价，
  末尾按末段离开日期（``ends_on``）从最后到达城市返回出发城市；末段已回到
  出发城市时行程本身闭环，不再重复补返程；
- 汇总为「1 人往返」交通费，直接写入 ``TravelRequest.traffic_fee``。

查询失败（网络异常、无 G 字头票价、日期已过等）时返回 ``ok=False`` 并给出说明，
调用方保留原有金额，不虚构票价。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from decimal import Decimal, InvalidOperation

from django.conf import settings

CENTS = Decimal("0.01")

# 会话在进程内复用，减少每次查询的握手开销；失效时重建一次。
_session_id: str | None = None


class TrafficError(Exception):
    """12306 查询失败：无票价、站点缺失、服务不可用等。"""


def _rpc(payload: dict, session_id: str | None = None) -> tuple[dict | None, str | None]:
    """发送一条 JSON-RPC 消息，返回 (响应消息, 会话 ID)。"""
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": settings.TRAFFIC_MCP_PROTOCOL,
    }
    if session_id:
        headers["Mcp-Session-Id"] = session_id
    request = urllib.request.Request(
        settings.TRAFFIC_MCP_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=settings.TRAFFIC_MCP_TIMEOUT) as response:
            body = response.read().decode("utf-8", "replace")
            returned_session = response.headers.get("Mcp-Session-Id")
            content_type = response.headers.get("Content-Type", "")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise TrafficError("12306 查询服务不可用") from exc
    if not body.strip():
        return None, returned_session
    if "text/event-stream" in content_type:
        return _parse_sse(body), returned_session
    try:
        return json.loads(body), returned_session
    except json.JSONDecodeError as exc:
        raise TrafficError("12306 返回格式异常") from exc


def _parse_sse(body: str) -> dict | None:
    """从 SSE 响应中提取 JSON-RPC 消息体。"""
    data_lines = []
    for line in body.splitlines():
        if line.startswith("data:"):
            data_lines.append(line[len("data:") :].lstrip())
    if not data_lines:
        return None
    try:
        return json.loads("\n".join(data_lines))
    except json.JSONDecodeError as exc:
        raise TrafficError("12306 返回格式异常") from exc


def _initialize() -> str:
    """建立 MCP 会话，返回会话 ID。"""
    global _session_id
    message, session_id = _rpc(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": settings.TRAFFIC_MCP_PROTOCOL,
                "capabilities": {},
                "clientInfo": {"name": "travel-approval", "version": "1.0"},
            },
        }
    )
    if not session_id:
        raise TrafficError("12306 查询服务未返回会话")
    _session_id = session_id
    _rpc({"jsonrpc": "2.0", "method": "notifications/initialized"}, session_id)
    return session_id


def _call_tool(name: str, arguments: dict) -> str:
    """调用 MCP 工具并返回其文本结果；会话失效时重建一次。"""
    global _session_id
    for attempt in (0, 1):
        session_id = _session_id or _initialize()
        message, _ = _rpc(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
            session_id,
        )
        result = (message or {}).get("result")
        content = (result or {}).get("content") if isinstance(result, dict) else None
        if content:
            return content[0].get("text", "")
        # 会话可能已过期或工具调用异常：丢弃会话后重试一次。
        _session_id = None
        if attempt == 1:
            raise TrafficError("12306 工具调用失败")
    raise TrafficError("12306 工具调用失败")


def query_tickets(from_code: str, to_code: str, train_date: str) -> dict:
    """查询两站指定日期的车次，返回解析后的字典。"""
    text = _call_tool(
        "query-tickets",
        {"from_station": from_code, "to_station": to_code, "train_date": train_date},
    )
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise TrafficError("12306 返回数据解析失败") from exc


def query_transfers(from_code: str, to_code: str, train_date: str) -> dict:
    """查询两站指定日期的官方中转换乘方案，返回解析后的字典。"""
    text = _call_tool(
        "query-transfer",
        {"from_station": from_code, "to_station": to_code, "train_date": train_date},
    )
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise TrafficError("12306 返回数据解析失败") from exc


def _direct_best(data: dict) -> tuple[Decimal, str] | None:
    """直达车次中最高的 G 字头二等座票价，没有则返回 None。"""
    best: tuple[Decimal, str] | None = None
    for train in data.get("trains") or []:
        if not str(train.get("train_no", "")).upper().startswith("G"):
            continue
        raw = (train.get("prices") or {}).get("二等座")
        if raw is None:
            continue
        try:
            price = Decimal(str(raw))
        except (InvalidOperation, ValueError):
            continue
        if best is None or price > best[0]:
            best = (price, str(train.get("train_no", "")))
    return best


def _transfer_plan(segments: list[dict]) -> tuple[Decimal, str, bool] | None:
    """计算一个中转方案的二等座总价，返回 (总价, 车次组合, 是否全 G 字头)。"""
    total = Decimal("0.00")
    codes = []
    all_g = True
    for segment in segments:
        raw = (segment.get("prices") or {}).get("二等座")
        if raw is None:
            return None
        try:
            total += Decimal(str(raw))
        except (InvalidOperation, ValueError):
            return None
        code = str(segment.get("train_code", ""))
        codes.append(code)
        if not code.upper().startswith("G"):
            all_g = False
    if not codes:
        return None
    return total, "+".join(codes), all_g


def _station_ref(city) -> str:
    """查询用站名：优先车站三字码，其次站名，最后城市名，交由 12306 解析。"""
    return city.station_code or city.station_name or city.name


def _no_station_hint(from_city, to_city) -> str:
    """没有车站三字码的城市可能在 12306 无客运站，失败时给出提示。"""
    names = [c.name for c in (from_city, to_city) if not c.station_code]
    return f"（{'、'.join(names)} 未匹配到火车站）" if names else ""


def best_transfer_price(from_city, to_city, day) -> tuple[Decimal, str] | None:
    """无直达时取官方中转方案，优先全 G 字头，其次混编方案中的最高二等座总价。"""
    try:
        data = query_transfers(_station_ref(from_city), _station_ref(to_city), day.isoformat())
    except TrafficError:
        return None
    if not data.get("success", True):
        return None
    best_g: tuple[Decimal, str] | None = None
    best_any: tuple[Decimal, str] | None = None
    for transfer in data.get("transfers") or []:
        plan = _transfer_plan(transfer.get("segments") or [])
        if plan is None:
            continue
        total, codes, all_g = plan
        if all_g and (best_g is None or total > best_g[0]):
            best_g = (total, codes)
        if best_any is None or total > best_any[0]:
            best_any = (total, codes)
    return best_g or best_any


def max_g_second_class_price(from_city, to_city, day) -> tuple[Decimal, str]:
    """取某段区间当日最高的 G 字头二等座票价，返回 (票价, 车次号)。

    直达无 G 字头二等座（或该线路无直达）时自动回退官方中转方案，
    车次号形如 ``G1234+G5678``。城市没有车站三字码时按站名/城市名查询，
    12306 仍未匹配到车站则在错误信息中指明。
    """
    data = query_tickets(_station_ref(from_city), _station_ref(to_city), day.isoformat())
    best = _direct_best(data)
    if best is not None:
        return best
    best = best_transfer_price(from_city, to_city, day)
    if best is not None:
        return best
    hint = _no_station_hint(from_city, to_city)
    if not data.get("success", True):
        raise TrafficError(f"{from_city.name}→{to_city.name} {day} 查询无结果{hint}")
    raise TrafficError(f"{from_city.name}→{to_city.name} {day} 无 G 字头二等座票价{hint}")


def build_legs(departure, rows: list[dict]) -> list[dict]:
    """按「串联单向 + 末尾返程」拼出需要计价的单程段。

    ``rows`` 每项含 ``from_city``/``to_city``（City 实例）、``starts_on``/``ends_on``。
    去程按各段出发日期（``starts_on``）计价，末段按离开日期（``ends_on``）从最后
    到达城市返回出发城市；末段已回到出发城市时不再重复补返程。
    """
    if not rows:
        return []
    ordered = sorted(rows, key=lambda row: row["starts_on"])
    legs = [
        {
            "from_city": row["from_city"],
            "to_city": row["to_city"],
            "date": row["starts_on"],
        }
        for row in ordered
    ]
    last = ordered[-1]
    return_city = departure or ordered[0]["from_city"]
    if last["to_city"].pk == return_city.pk:
        return legs
    legs.append({"from_city": last["to_city"], "to_city": return_city, "date": last["ends_on"]})
    return legs


def estimate_round_trip(departure, rows: list[dict]) -> dict:
    """计算 1 人往返交通费：逐段取 G 字头二等座最高价并求和。"""
    if not settings.TRAFFIC_FEE_ENABLED:
        return {
            "ok": False,
            "total": Decimal("0.00"),
            "legs": [],
            "error": "交通费自动计算未启用",
        }
    legs = build_legs(departure, rows)
    if not legs:
        return {"ok": False, "total": Decimal("0.00"), "legs": [], "error": "缺少行程"}
    total = Decimal("0.00")
    details = []
    errors = []
    for leg in legs:
        try:
            price, train_no = max_g_second_class_price(
                leg["from_city"], leg["to_city"], leg["date"]
            )
        except TrafficError as exc:
            errors.append(str(exc))
            details.append(
                {
                    "from": leg["from_city"].name,
                    "to": leg["to_city"].name,
                    "date": leg["date"].isoformat(),
                    "price": None,
                    "train_no": "",
                    "error": str(exc),
                }
            )
            continue
        total += price
        details.append(
            {
                "from": leg["from_city"].name,
                "to": leg["to_city"].name,
                "date": leg["date"].isoformat(),
                "price": str(price.quantize(CENTS)),
                "train_no": train_no,
                "error": "",
            }
        )
    return {
        "ok": not errors,
        "total": total.quantize(CENTS),
        "legs": details,
        "error": "；".join(errors) or None,
    }


def request_rows(req) -> list[dict]:
    """读取单据当前行程，转换为计价所需结构。"""
    return [
        {
            "from_city": row.from_city,
            "to_city": row.to_city,
            "starts_on": row.starts_on,
            "ends_on": row.ends_on,
        }
        for row in req.itineraries.select_related("from_city", "to_city").order_by(
            "starts_on", "id"
        )
    ]


def estimate_for_request(req) -> dict:
    """按单据行程计算 1 人往返交通费。"""
    return estimate_round_trip(req.departure_city, request_rows(req))


def apply_to_request(req) -> dict:
    """计算并写回 ``travel_fee``；仅在全部行程取价成功时覆盖，避免留下错误金额。"""
    from apps.core.api import TravelRequest

    result = estimate_for_request(req)
    if result["ok"]:
        TravelRequest.objects.filter(pk=req.pk).update(traffic_fee=result["total"])
        req.traffic_fee = result["total"]
    return result
