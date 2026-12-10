# 维保事业部差旅审批系统

面向维保事业部的差旅审批应用：出差申请（审批表）、费用审核与派差审批、差后报告签署闭环、部门预算池与两级预警，以及基于 EAS 数据的月度统计分析。约 290 名用户，手机与 PC 共用同一套响应式页面。

当前版本：`1.2.0`（见仓库根 `VERSION`）。

## 技术栈

- Python 3.12 / Django 5.2 LTS，PostgreSQL
- Django 模板 + Bootstrap 5 响应式，少量 HTMX，Lucide 图标
- ECharts 5.5.1（统计页图表）
- gunicorn + Caddy + Docker Compose 部署

不引入 BPMN 引擎、Redis、消息队列与前后端分离 SPA。

## 模块划分

| 目录 | 职责 |
| --- | --- |
| `apps/core` | 用户与角色、基础数据、审批书模型、状态机、流程日志、可见性、通知、公共布局 |
| `apps/reports` | 差后报告：派发、填写、逐份签署、AND-join 闭环 |
| `apps/travel` | 差前全流程：填写审批书、查验、派差审批、单据详情 |
| `apps/budget` | 余额池、预估、扣减、预警、费用标准、预算面板 |
| `apps/monthly` | EAS 导入、统计报表、余额三级回冲 |

跨模块调用只允许经过对方的 `api.py`，不直接 import 其他 app 的 models / services / views / selectors。

## 本地运行

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt

cp .env.example .env        # 填入 DJANGO_SECRET_KEY、PGPASSWORD 等本机配置
python manage.py migrate
python manage.py seed_demo  # 生成演示账号与数据（可选）
python manage.py runserver
```

`.env`、虚拟环境、缓存与备份文件均已在 `.gitignore` 中排除，不要提交任何密钥或真实名单。

## 测试

```bash
python scripts/verify.py
```

`verify.py` 会在临时 PostgreSQL schema 中执行 `manage.py check`、迁移一致性检查、`ruff` 与 `pytest`，不触碰现有业务表。

## 文档

- `docs/已确认业务口径_20261129.md`：当前确认的差前审批、预算与报告规则
- `docs/角色与可见性.md`：各角色可见范围
- `docs/接口契约.md`：模块间函数签名与单据状态
- `docs/前端规范.md`：页面颜色、组件与图表规范
- `docs/开发记录.md`：每阶段改动、验证与预览启动说明
