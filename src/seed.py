"""演示数据初始化

在应用启动时注入一些模拟数据，方便前端展示和测试。
注意：业务数据现已持久化（Postgres / SQLite），重启后不丢失；
演示数据仅在数据库为空时注入，重复启动不会重复生成。
"""

import logging
import time

from src.db.engine import _decode_pg_error
from src.ticket.models import (
    TicketCategory,
    TicketCreateRequest,
    TicketListFilter,
    TicketPriority,
    TicketStatus,
    TicketUpdateRequest,
)
from src.ticket.store import get_default_store

logger = logging.getLogger(__name__)


def seed_demo_data():
    """注入演示数据"""
    try:
        _seed_tickets()
        _seed_satisfaction()
        _seed_customers()
        logger.info("Demo data seeded successfully")
    except Exception as e:
        logger.warning("Failed to seed demo data: %s", _decode_pg_error(e))


def _seed_tickets():
    """生成示例工单"""
    store = get_default_store()
    # 如果已经有工单则不重复生成
    existing = store.list(TicketListFilter(tenant_id="default", limit=1))
    if existing:
        return

    samples = [
        {
            "title": "企业版 API 配额申请",
            "description": "现有每月 10 万次调用额度不够用，希望申请提升配额。",
            "category": TicketCategory.API,
            "priority": TicketPriority.HIGH,
            "user_id": "user_001",
            "assignee": "admin",
            "status": TicketStatus.IN_PROGRESS,
            "tags": ["企业版", "API"],
        },
        {
            "title": "飞书机器人无响应",
            "description": (
                "飞书应用配置完成后，群内 @ 机器人没有任何回复，回调地址已核对无误。"
            ),
            "category": TicketCategory.TECHNICAL,
            "priority": TicketPriority.URGENT,
            "user_id": "user_002",
            "assignee": "admin",
            "status": TicketStatus.OPEN,
            "tags": ["飞书", "机器人"],
        },
        {
            "title": "知识库 PDF 解析卡住",
            "description": "上传 PDF 后解析进度停在 80%，多次重试仍然如此。",
            "category": TicketCategory.TECHNICAL,
            "priority": TicketPriority.MEDIUM,
            "user_id": "user_003",
            "assignee": None,
            "status": TicketStatus.OPEN,
            "tags": ["知识库", "PDF"],
        },
        {
            "title": "企业版报价咨询",
            "description": "想了解 500 人规模企业版的年费标准与部署方式。",
            "category": TicketCategory.BILLING,
            "priority": TicketPriority.LOW,
            "user_id": "user_004",
            "assignee": "admin",
            "status": TicketStatus.RESOLVED,
            "tags": ["报价", "企业版"],
        },
        {
            "title": "SSO 单点登录接入指引",
            "description": "需要对接内部 OIDC 服务的配置文档与接入示例。",
            "category": TicketCategory.SSO,
            "priority": TicketPriority.MEDIUM,
            "user_id": "user_005",
            "assignee": "admin",
            "status": TicketStatus.CLOSED,
            "tags": ["SSO", "OIDC"],
        },
    ]

    for s in samples:
        t = store.create(
            TicketCreateRequest(
                tenant_id="default",
                user_id=s["user_id"],
                title=s["title"],
                description=s["description"],
                category=s["category"],
                priority=s["priority"],
                tags=s["tags"],
            )
        )
        # 修改状态和分配人
        update = TicketUpdateRequest(
            status=s["status"],
            assignee=s["assignee"],
        )
        store.update(t.id, "default", update)


def _seed_satisfaction():
    """生成示例满意度记录"""
    from src.db.repositories import satisfaction_create, satisfaction_list

    if satisfaction_list(limit=1):
        return

    samples = [
        {
            "session_id": "sess_001",
            "user_id": "user_001",
            "score": 5,
            "tags": ["响应快", "已解决"],
            "comment": "非常满意，AI 直接解决了我的问题。",
            "agent_id": None,
        },
        {
            "session_id": "sess_002",
            "user_id": "user_002",
            "score": 4,
            "tags": ["专业"],
            "comment": "人工客服很专业，就是等待时间长了点。",
            "agent_id": "admin",
        },
        {
            "session_id": "sess_003",
            "user_id": "user_003",
            "score": 3,
            "tags": ["一般"],
            "comment": "基本解决了，但流程有点繁琐。",
            "agent_id": None,
        },
        {
            "session_id": "sess_004",
            "user_id": "user_004",
            "score": 5,
            "tags": ["耐心", "讲解详细"],
            "comment": "客服讲解清楚，采购方案已经确认。",
            "agent_id": "admin",
        },
        {
            "session_id": "sess_005",
            "user_id": "user_005",
            "score": 2,
            "tags": ["未解决"],
            "comment": "转了几次都没解决，问题仍然存在。",
            "agent_id": None,
        },
    ]

    now = time.time()
    for i, s in enumerate(samples):
        satisfaction_create(
            {
                "id": f"SAT-SEED-{i + 1}",
                "session_id": s["session_id"],
                "user_id": s["user_id"],
                "score": s["score"],
                "tags": s["tags"],
                "comment": s["comment"],
                "agent_id": s["agent_id"],
                "created_at": now - i * 3600 * 6,
            }
        )


def _seed_customers():
    """生成示例客户"""
    from src.api.customers import _ensure_customer

    samples = [
        {
            "user_id": "user_001",
            "username": "张三",
            "email": "zhangsan@example.com",
            "company": "未来科技",
            "plan": "enterprise",
            "tags": ["重点客户", "API"],
        },
        {
            "user_id": "user_002",
            "username": "李四",
            "email": "lisi@example.com",
            "company": "创新工场",
            "plan": "pro",
            "tags": ["飞书", "技术支持"],
        },
        {
            "user_id": "user_003",
            "username": "王五",
            "email": "wangwu@example.com",
            "company": "智慧教育",
            "plan": "free",
            "tags": ["知识库"],
        },
        {
            "user_id": "user_004",
            "username": "赵六",
            "email": "zhaoliu@example.com",
            "company": "蓝海集团",
            "plan": "enterprise",
            "tags": ["采购咨询"],
        },
        {
            "user_id": "user_005",
            "username": "孙七",
            "email": "sunqi@example.com",
            "company": "星网科技",
            "plan": "pro",
            "tags": ["SSO"],
        },
    ]

    now = time.time()
    for s in samples:
        c = _ensure_customer(s["user_id"], s["username"])
        c.update(
            {
                "email": s["email"],
                "company": s["company"],
                "plan": s["plan"],
                "tags": s["tags"],
                "last_seen_at": now - (hash(s["user_id"]) % 86400),
            }
        )
