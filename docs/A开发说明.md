# A 的 core / reports 实现说明

## 交付范围

- core：工号账号、角色、部门与领导集合、类型映射、审批书、行程、人员清单、流程日志、站内通知、流程配置、集中式权限矩阵及公共布局。
- reports：按人员派发、差后激活、本人填写、逐份签署、单份驳回、全部完成闭环。
- 公共骨架：五个 app 注册、存在 urls 时自动挂载、PostgreSQL 配置、初始迁移、独立虚拟环境、测试和容器部署文件。
- B/C 的目录和业务实现未改动。其 api、urls、menu 未提供时不假装可用；启动仍可使用当前五个 app 目录。版本管理不会保留空目录，B/C 提交各自骨架后才能从仓库完整重建。

## 模型与接口

入口为 `apps/core/api.py` 和 `apps/reports/api.py`，原有函数参数保持不变。新增费用审批状态和接口已获 A 确认并写入《接口契约》。

- `User.username` 是字符串工号，UUID 为用户主键，不用姓名匹配身份。
- `Department.parent` 可表示二级 / 三级组织，`in_scope` 控制范围；领导集合从数据库维护。
- `TravelType.cost_department` 为类型对应费用部门；审批书保存时联动，不能接受人为指定其他部门。
- `TravelRequest` 保存联系人、日期、项目、任务来源、工作目标、计划和意见字段；行程与人员各有独立子表。
- 新单据只能是草稿。状态、编号和流程版本只能经服务入口更新；普通 save 禁止绕过状态机。
- 人员和行程只允许在草稿 / 驳回待修改阶段编辑。已派发报告后的换人规则未实现，不静默增减待办。
- `WorkflowVersion` 不可修改；配置切换创建新版本并留审计日志。首次提交绑定版本，重提沿用。
- `CostApproval` 每单每次提交至多一条通过记录；任一有效审核员同意即可。旧意见按 revision 保留审计，不作为本次通过依据。
- 报告用 `schema_version=1` 的 JSON 保存地点、EAS 两个编号、来源单位、报告事项；汇报人、部门、类型、日期和本应用编号从关联单据派生，不能由本人冒填。
- 领导效果评估及每次签署 / 驳回意见独立保存；报告每次提交最多一条处理决定。
- 报告与人员清单必须非空、一一对应且全部签署才允许 CLOSED；闭环记录 `closed_at`。

## 权限与页面

- 页面和 section_context 都在服务端按权限裁剪，不把 TravelRequest ORM 对象放进报告模板上下文。
- 关系角色取并集；报告个人页仅返回本人报告，查询其他人报告返回 403。
- 待确认的 † 权限默认不开放：`ENABLE_PROVISIONAL_VISIBILITY=False`。确认后统一调整 `core/selectors.py` 的矩阵，不在页面散改权限。
- 自审默认禁止：`ALLOW_SELF_APPROVAL=False`，对应开放项 #26；不要作为已确认业务口径。
- 基础数据、账号、角色和密码重置由超级管理员在 Django 后台维护；系统管理员角色的前台账号列表只读，避免默认赋予超级管理员提权能力。
- 流程配置页仅超级管理员可用，普通 staff 或 SYSTEM_ADMIN 角色均不能切换流程。
- 报告激活暂采用牵头人在工作台点击确认（开放项 #22），必须 POST + CSRF；不会猜测 EAS 执行状态。
- 演示身份切换需同时启用 DEBUG 和 ENABLE_IDENTITY_SWITCH，并仅允许管理员切换演示账号；生产默认关闭。
- 本地静态库：Bootstrap 5.3.3、HTMX 2.0.4、Lucide 静态 SVG 0.468.0。运行页面不使用 CDN，不加载统计图表。

## 编号候选格式

当前实现为 `TR` + `YYYYMM` + 六位月流水 + 一位校验码。流水通过 PostgreSQL 行锁分配；提取时做 NFKC 全角归一化，允许编号内空格，检查校验码。

这是 A 的工程候选格式，仍需上线前确认冻结并让 C 的 EAS 匹配按同一入口处理。不要擅自修改已生成编号。

## 员工导入

员工 Excel 不进入代码仓库或 Docker 镜像。工具默认只检查、只输出数量，不输出真实名单。

```bash
python manage.py import_employees "docs/员工信息维护_20261126144118.xlsx"
python manage.py import_employees "<受控员工表路径>" --department-map "<受控部门映射JSON路径>" --apply
```

映射 JSON 使用 Excel 组织名称作为键、已维护 Department.code 作为值；优先三级组织，再用二级组织。未映射时默认拒绝写库；确需暂不分配部门时显式加 `--allow-unassigned`。

导入保持工号前导零，不创建初始密码，不赋予 staff / superuser / 角色，不根据职位文字猜测出差资格。新增员工默认 eligible_traveler=False；由管理员核对范围及部门后维护。更新账号只同步姓名、职位、部门，保留密码和角色。

## 本机验证

```bash
.venv/bin/python scripts/verify.py -q
```

该命令生成临时运行密钥，在当前账号拥有的 PostgreSQL 数据库内建立随机命名的独立 schema，执行迁移检查、ruff 和 pytest，并在结束时删除仅本次创建的 schema。search_path 不包含 public，不修改现有业务表；不需要为 ta 授予 CREATEDB。并发测试使用真实 PostgreSQL 连接和行锁，不用 SQLite。

服务器现有 Python 为 3.14；容器使用规范要求的 Python 3.12。已完成本机测试，不代表 Python 3.12 容器运行已经验收。

## 初始化与部署

先在受控环境配置 `.env.example` 所列变量。配置文件不会由 Django 自动加载，本机启动前需由 shell 或服务管理器注入环境。不能使用示例中的空密钥 / 空密码直接上线。

```bash
python manage.py migrate
python manage.py createsuperuser
python manage.py collectstatic --noinput
gunicorn config.wsgi:application --bind 127.0.0.1:8000
```

容器部署：

```bash
docker compose up -d db
docker compose run --rm web python manage.py migrate
docker compose run --rm web python manage.py createsuperuser
docker compose run --rm web python manage.py collectstatic --noinput
docker compose up -d
```

生产只有 Caddy 对外暴露 HTTP/HTTPS；web/db 不发布主机端口。生产启用安全 Cookie、HTTPS 跳转、HSTS 和会话超时。Caddy 是唯一可信代理，需在部署环境继续限制后台来源。

仅开发环境可运行 `python manage.py seed_demo`。演示账号无初始密码；登录前由 `changepassword` 单独设置，或使用明确启用的测试身份切换。不要在生产生成演示数据。

## 待确认与验收边界

- 费用审批驳回规则未定，不提供驳回入口；审核员为空时不自动通过，需管理员维护。
- 新增部门意见字段只存储，不据此增加审批节点。
- 取消 / 撤回 / 作废、差中换人、停用账号待办转交、附件、历史数据等仍需业务确认。
- 费用公式、重提余额冲回、EAS 导出格式和月度回冲由 B/C 对接，不在本次 A 的代码中替代实现。
- B/C 需阅读新版《接口契约》。本次没有自动发消息、提交 Git 或创建 PR。
- 已验证登录页浏览器渲染、本地静态库、表单触控尺寸和服务端报告页面；375 / 768 / 1280 三档及各移动浏览器尚需正式视觉验收。
- 尚未部署到现有业务库，未自动导入真实员工。Docker 启动、来源限制、登录失败限流、70 并发压测、备份恢复和完整 S1/S2/S5 联调仍需上线前验收。
