# AI 规则汇编

> 本文件由 `scripts/sync_ai_rules.py` 从 `.cursor/rules/` 自动生成，**请勿手改**。
> 使用 Cursor 的人不需要读它；使用其他 AI 工具时，请按你正在修改的文件，对照每一节的「适用于」。

## django-style

- 适用于：`**/*.py`
- 说明：Django 编码约定（视图、模型、模板、跨模块）

- 业务逻辑放 `services.py`，读取放 `selectors.py`；视图只做参数校验、权限校验和调用，不在视图或模板里写业务规则。
- 跨 app 只能 `from apps.<其他app>.api import ...`，不得 import 对方的 models / services / views / selectors。
- 模型字段：金额用 `DecimalField`，时间用带时区的 `DateTimeField`，枚举用 `TextChoices`。
- 列表页避免 N+1：用 `select_related` / `prefetch_related`。
- 每个视图先检查登录和 section 权限，默认拒绝；不要只靠前端隐藏按钮。
- 表单输入一律经 Django Form 校验，不拼接 SQL。
- 模板放各自 app 的 `templates/<app>/`，不要往别的 app 的模板目录里写文件。
- 不新增依赖，不改已有迁移文件。

## frontend

- 适用于：`**/templates/**,**/static/**`
- 说明：前端页面、样式、图表规则（精选自公司前端规范）

- 先读 `docs/前端规范.md`。技术栈：Django 模板 + Bootstrap 5.3 + HTMX 2 + Lucide 图标（静态 SVG，用 `{% icon "名称" %}` 内联）+ ECharts（只在月度统计页加载）。不引入 Vue、React、jQuery、Tailwind，不使用 CDN；前端库放 `apps/core/static/vendor/`。
- 颜色、圆角、间距只引用 `tokens.css` 的变量，不写死色值。状态用 `t-badge-ok / warn / danger / info / neutral`，并且必须显示文字。
- 样式放自己 app 的 `static/<app>/<app>.css`，类名加前缀 `t-<app>-`；不修改 `apps/core/static/` 和 `apps/core/templates/`，需要新组件先问 A。
- 审批类页面手机优先：单列、触控目标不小于 44px，列表在手机上改成卡片；手机上输入框字号 16px。按 375 / 768 / 1280 三档自查。
- 一个区域只放一个主按钮；驳回必须填写原因；金额右对齐、等宽数字，负数红色，格式 `¥1,234.00`。
- 每个列表和面板都要有加载中、空数据、出错状态；没有权限的 section 不渲染、不显示提示。
- 图表用 ECharts 浅色主题和令牌里的色板；每个图表都要有同数据的表格和「导出 Excel」；图表数据由带权限校验的 JSON 视图提供。
- 不用 Emoji 当图标；仅有图标的按钮要有 `aria-label`；动效只用 150–200ms 过渡。
- 模板里的数据必须来自服务端已按 section 裁剪后的上下文，不得在模板里再查询或靠条件隐藏敏感内容。

## slice-budget

- 适用于：`apps/budget/**,apps/monthly/**`
- 说明：C 负责的 budget 与 monthly 模块：预算计算与月度统计

负责人：C。

budget 交付物：
- 余额池、费用标准、预警阈值的后台页面（业务管理员 / 成本人员使用）。
- `reserve`（预估、扣减、两级预警互斥且不阻断）、`release`、`panel_context`（完整 / 简版两个面板）。
- 把计算写成不依赖 Django 的纯函数，并先写测试；并发扣减要有专项测试。

monthly 交付物：EAS Excel 导入、三类统计页（含导出）、三级回冲。
- 导入格式依赖开放项 #13 和 EAS 导出样例，拿到样例前只做纯函数部分。

边界：不要自己判断「谁能看到预算」，可见性由 `core.api.sections_for()` 决定；你只负责按 level 生成面板数据。

## slice-core

- 适用于：`apps/core/**,apps/reports/**`
- 说明：A 负责的 core 与 reports 模块：交付物与边界

负责人：A（项目负责人）。你正在改的是全员依赖的内核，改动要保守。

core 交付物：
- 用户（工号为用户名）、角色与基础数据：类型→审核员、类型→费用承担部门、费用承担部门→领导集合、全量部门→领导集合，用 Django 后台维护。
- 审批书模型 TravelRequest（字段见 V3.4 §2.1（六））、行程、人员清单；状态机与流程日志。
- 费用审核双流程配置仅超级管理员可切换并留审计日志；单据首次提交固定流程版本，在途及驳回重提沿用原版本。默认费用审批，任一审核员同意即可；另一模式为只读查验、不阻断。A 已确认 PENDING_COST_APPROVAL，状态和接口见《接口契约》；费用驳回仍见开放项 #27。
- `relations_of` / `sections_for`、通知、公共布局与菜单汇总、`seed_demo` 命令、测试环境的「切换身份」。
- 第 1 周内冻结 v0.1，并为所有 app 提交 `api.py` 桩。

reports 交付物：报告待办派发、本人报告填写、领导逐份签署、AND-join 与闭环。报告字段见 V3.4 §2.1（六）；意见字段是否新增审批节点见开放项 #28，不自行假设。

边界：不要替 travel / budget / monthly 写它们的业务逻辑；它们需要的能力通过 `api.py` 对接。

## slice-travel

- 适用于：`apps/travel/**`
- 说明：B 负责的 travel 模块：差前全流程页面与逻辑

负责人：B。

交付物：
- 出差牵头人：新建 / 编辑审批书（类型联动带出费用承担部门并只读，行程和人员手机上用卡片）、我发起的列表。
- 费用审核员：根据单据固定流程版本提供费用审批或只读查验入口。默认费用审批、任一审核员同意即可；只读查验可标记「发现有误」、只提醒不阻断。页内展示预算完整面板。
- 费用承担部门领导：待我审批列表、派差审批页（审批书 + 前一级结果 + 费用基本情况）。
- 单据详情页的统一组装：按 `sections_for()` 取区块，include `budget` 和 `reports` 提供的模板片段。
- `submit` / `approve` / `reject` 的编排：只读查验模式为 reserve → 建查验任务 → 比对领导集合 → 跳过或进入 PENDING_APPROVAL；费用审批模式先进入 PENDING_COST_APPROVAL，费用审核员调用 core.api.approve_cost 后进入派差。状态和接口已由 A 确认并记录在《接口契约》；费用驳回仍见开放项 #27。

依赖：`budget.api`、`reports.api`、`core.api`。对方未完成时使用桩，不要自己去实现对方的逻辑。
手机优先：审批类页面单列布局、大按钮。

## testing

- 适用于：`tests/**,**/tests/**,**/test_*.py`
- 说明：测试规则：规则用例、可见性矩阵、端到端冒烟

- 使用 pytest-django；测试数据用 factory 和各 app 的 `seed.py` 生成，不使用真实名单和真实金额。
- 必测用例：
  - 领导集合有交集 / 无交集 / 任一集合为空，三种路径；
  - 预估计算；负余额预警与阈值预警互斥，且都不阻断；
  - 驳回回 REVISION 后重新提交；
  - N 份报告的 AND-join，单份驳回不影响其他份；
  - 月度回冲三级路径，项目号为空时降级；
  - 并发扣减同一余额池后，总额一致。
- `tests/visibility/`：对每个角色断言能看到和不能看到的内容（出差人员的响应里不含任何预算字段）。
- `tests/contract/`：各 `api.py` 的函数签名与 `docs/接口契约.md` 一致。
- `tests/e2e/`：联调冒烟，覆盖「自动跳过 → 闭环」和「人工驳回 → 修改 → 通过」两条路径。
- 测试失败时先判断是代码错还是用例错；**不得为了让测试通过而修改断言或业务规则**。
- 写测试和写实现尽量分开会话。

## visibility

- 适用于：`apps/**/views.py,apps/**/selectors.py,apps/**/api.py,apps/**/templates/**`
- 说明：角色可见性：按 section 在服务端裁剪数据，改页面或接口前必读

- 先读 `docs/角色与可见性.md`。视图里第一步：`sections = core.api.sections_for(request.user, req)`。
- 没有某个 section 的权限，就**不要查询、不要放进模板上下文、不要通过 JSON 返回**。
- 出差人员相关页面的上下文里**不得出现任何预算字段**（余额、预估、扣减、阈值）。
- 费用承担部门领导看到的是 `BUDGET_BRIEF`（预估合计、人数、城市），不是余额和阈值。
- 禁止用 CSS 或前端条件隐藏数据来代替服务端裁剪。
- 新增页面时，同步在 `tests/visibility/` 为每个相关角色加断言：有权限的角色能看到，无权限的角色响应中不含该内容。
- 菜单由各 app 的 `menu.py` 贡献，不要在 `core` 里硬写别的 app 的菜单。

## workflow-budget

- 适用于：`apps/core/**,apps/budget/**,apps/reports/**,apps/monthly/**`
- 说明：状态机、余额扣减与回冲的强制规则

状态机：
- 状态流转只经 `core.api.transition()`，禁止直接赋值 `status`；每次流转写流程日志（谁、何时、从哪到哪、原因）。状态与流转表见 `docs/接口契约.md`。
- 费用审核按首次提交固定的流程版本执行：默认费用审批、任一审核员同意即可；只读查验模式不阻断。超级管理员切换配置只影响之后首次提交的单据，在途及驳回重提沿用原版本。A 已确认 PENDING_COST_APPROVAL，流转表见《接口契约》；费用驳回尚待确认，见开放项 #27。
- 驳回回到 REVISION，重新提交后重新走预估、扣减、预警；旧扣减怎么冲回见开放项 #18，未定论前留 `TODO(open-item #18)`，不要自行实现。
- 差后 N 份报告是 AND-join：全部签署完才能 CLOSED；某份被驳回只影响该份。

余额：
- 扣减、回冲都在事务内，用 `select_for_update()` 锁定该费用承担部门的余额池后再改。
- 金额全程 `Decimal`；`reserve` 必须幂等（同一单据重复触发不重复扣）。
- 预警：负余额预警与阈值预警互斥，均不阻断流程；阈值取自后台配置，不写死。
- 每单只保留一条预占金额，用于月度回冲时替换预估；不建费用归集台账，不做偏差统计。
