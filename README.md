# 印酷云 PrintFlow · 定制印刷业务应用

> 客户说“就按这个印”，必须对应**一份确定的文件、纸张和数量**。
> 本项目实现了一条带严格状态机的定制印刷业务链：
> **客户下单 → 客服整数分报价（含有效期）→ 客户接受后规格冻结 → 印前上传校样（新身份+内容摘要+字节校验）→ 内审与客户对同一当前版本双审 → 两方齐签生成一次性生产许可 → 车间争领一次并记录操作者/开工时刻 → 完工**，
> 以及规格变更（停工/重审）、**开工后变更办理（机器已开印后的改稿）**、开工后取消受理、并发竞争、下载权限、重启续办等完整受理结果。
>
> **开工后变更（本批新增）**：机器已印若干份后客户改电话号码等改稿，不能同名覆盖、也不能删掉真实已印账。
> 系统提供独立「变更单」——客户选择受影响工单、提交新文件与原因，**保留原签样、原生产许可与真实已印计数，变更单与原订单关联但不覆盖旧工单**；
> 本地印机按 **10 份/业务分钟** 模拟，支持可靠停机（原停止号可查、回执可迟到/丢失、恢复后旧回执自动失效不停错机器）、
> 开发者级两条停机路线（**收到即停后核价** / **先给最坏费用上限、客户接受再停机**，非客户按钮）、整数分费用结算与双方授权、
> 客户拒绝/撤回、原稿恢复、新稿再签，以及旧稿报废/部分交付/隔离的实物台账（报废不削减客户应得）。

技术栈：**React 18 + TypeScript + Vite**（四个完整业务页面 + 登录/身份切换）｜ **FastAPI + SQLite（显式事务）**｜ 本地受控附件目录（真实文件字节 + SHA-256）｜ Docker / Compose 一键启动。

> 按题目要求，不实现拼版与专业 PDF 渲染；校样样例为可在浏览器直接预览的 PNG，并附简单附件清单与真实下载权限。

---

## 1. 目录结构

```
/workspace/159
├── Dockerfile & docker-compose.yml      # 一键容器化（多阶段构建前端 + FastAPI 单端口托管）
├── README.md
├── backend/
│   ├── requirements.txt
│   ├── pytest.ini
│   ├── app/
│   │   ├── main.py                      # FastAPI 入口、异常处理、CORS、SPA 托管、启动播种
│   │   ├── config.py / db.py            # 配置、SQLite schema、连接与显式事务
│   │   ├── security.py                  # PBKDF2 密码哈希 + HMAC 无状态令牌（密钥持久化）
│   │   ├── storage.py / pngutil.py     # 受控附件存储/哈希校验 / 纯标准库 PNG 样例生成
│   │   ├── schemas.py / deps.py         # 请求模型 / 认证与角色依赖
│   │   ├── errors.py / audit.py         # 业务错误 / 审计事件与角色待办派生
│   │   ├── serializers.py               # 行→JSON、完整性报告、规格哈希
│   │   ├── workflow.py                  # 订单/报价/校样/许可/工单状态机与事务（核心）
│   │   ├── simclock.py                  # 虚拟业务时钟（手动推进/自动倍率）
│   │   ├── press.py                     # 本地印机模拟（10份/分钟）、真实计数与可靠停机指令
│   │   ├── revisions.py                 # 开工后变更单：两路线、费用结算、授权闸门、原稿恢复/新稿再签
│   │   ├── stock.py                     # 旧品报废/部分交付/隔离处置与订单数量台账
│   │   ├── seed.py                      # 6 个演示账号 + 覆盖全状态的订单与真实 PNG
│   │   ├── seed_revisions.py            # 开工后变更专题种子（两路线/回执丢失/撤回/拒费用/台账）
│   │   └── routers/                     # auth / orders / proofs / workshop / revisions / files
│   ├── tests/                           # 45 个 pytest 用例（含并发线程竞争与开工后变更专项）
│   └── scripts/demo_scenario.py         # 真实 HTTP 端到端时序/竞争/权限/开工后变更场景，产出时间线 JSON
└── frontend/
    ├── package.json / vite.config.ts / tsconfig.json
    └── src/
        ├── App.tsx / main.tsx / store.tsx / api.ts / types.ts / index.css
        ├── components/（ui.tsx 通用控件、business.tsx 规格/校样/时间线、revision.tsx 变更/印机/台账）
        └── pages/（Login、CustomerPage、ServicePage、PrepressPage、WorkshopPage）
```

运行期数据默认在仓库 `data/`（SQLite `printshop.db`、`attachments/`、`scenario-timeline.json`、`.secret_key`）；
容器内由 `PRINT_DATA_DIR=/data` 指向命名卷。

---

## 2. 一键启动（Docker / Compose，推荐）

环境需安装 Docker 与 Docker Compose 插件。在仓库根目录：

```bash
docker compose up --build
# 首次构建约 3–8 分钟（Node 构建前端 + pip 安装后端依赖）
```

启动后：

- 业务平台（前端 + API 同端口）：<http://localhost:8000>
- Swagger / OpenAPI 3.x 文档：<http://localhost:8000/docs>（`/openapi.json`）
- 健康检查：<http://localhost:8000/api/health>

数据持久化在 Docker 卷 `printshop-data`；首次启动自动建表并写入演示账号与样例。
停止：`docker compose down`；连同数据清除：`docker compose down -v`。

> 本交付所在的验证容器内**没有 Docker CLI / 守护进程**，因此 Docker 镜像未在该环境实际构建；
> 已用下方“本地开发”方式对同一套代码完成全部运行与验证（见第 6 节真实结果）。Dockerfile 与 Compose 按标准多阶段/卷/健康检查编写，可直接在带 Docker 的环境执行。

---

## 3. 本地开发启动（已在本环境实际执行）

预装运行时（题目环境固定入口）：Python `/opt/python-3.12/bin/python3`（3.12.10）、Node `/opt/node-22/bin/node`（22.14.0）。

### 3.1 后端

```bash
cd /workspace/159/backend
/opt/python-3.12/bin/python3 -m venv .venv
.venv/bin/pip install -r requirements.txt \
  -i https://pypi.tuna.tsinghua.edu.cn/simple
.venv/bin/python -m app.seed                 # 可选：手动建库+播种（服务启动时也会自动播种，幂等）
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

> 若以 `node` 用户运行且 `/home/node/.npm` 等目录不可写，pip 不受影响；前端 npm 可加
> `--cache /tmp/npm-cache`。pip 已配置清华源，npm 已配置 npmmirror。

### 3.2 前端（两种方式）

方式 A —— 开发服务器（热更新，`/api` 代理到 8000）：

```bash
cd /workspace/159/frontend
/opt/node-22/bin/npm install
/opt/node-22/bin/npm run dev                 # http://127.0.0.1:5173
```

方式 B —— 构建后由 FastAPI 单端口托管（与 Docker 一致）：

```bash
cd /workspace/159/frontend
/opt/node-22/bin/npm run build               # 产出 frontend/dist
# 再启动后端，访问 http://127.0.0.1:8000 即为完整应用
```

---

## 4. 测试账号（密码均为 `demo1234`）

登录页提供六张“一键切换身份”卡片；顶栏头像菜单也可随时切换演示身份（页面按用户 id 重新加载其权限与待办）。

| 用户名 | 姓名 | 角色 | 说明 / 演示重点 |
| --- | --- | --- | --- |
| `customer` | 王晓明 | 客户 | 14 个种子单的主要客户：待接受报价（含 1 个已过期报价）、待批校样、换稿失效历史、变更/取消 |
| `customer2` | 李婉 | 客户 | 第二客户，用于验证**跨客户下载 403** 与自有订单 |
| `service` | 林客服 | 客服 | 待报价队列、变更报价/驳回、取消受理（通过即停工旧工单） |
| `prepress` | 陈印前 | 印前 | 上传校样、字节完整性、内审通过/退改、送客户（串行/并行两种节奏） |
| `workshop` | 赵机长 | 车间（WS-01） | 可领许可、领取开工、完工；种子中持有进行中工单 |
| `workshop2` | 孙岗 | 车间（WS-02） | 与 `workshop` 并发争领同一许可的“第二浏览器” |

种子数据覆盖：待报价、已报价待接受、过期报价、规格冻结、审批中（客户已查看未批准）、
同名换稿导致旧批准失效（ORD-000006）、双审通过待领取（ORD-000001 等）、已开工工单、
开工后变更已接受导致旧工单停工（ORD-000013）、开工后变更待报价（ORD-000007）、
取消已受理（ORD-000008）、取消待受理（ORD-000010）、刚上传待内审（ORD-000011）、
内审已过待送客户（ORD-000012）、客户二自有订单（ORD-000014），以及开工后变更专题：
**ORD-000015 路线一停在 40（旧品报废/部分交付+结算 292 元+授权新稿再签）、
ORD-000016 路线二停在 90 后客户拒费用恢复原稿、ORD-000017 停机回执丢失后撤回**。

---

## 5. 业务规则与关键实现（对照题目）

1. **确定的文件/纸张/数量**：订单规格字段（纸张、尺寸名、毫米尺寸、单双面、整数份数、交付日）随需求提交；
   客服报价行 `quote_lines` 全部以**整数分** `amount_fen` 存储，报价带 `valid_from/valid_until` 与状态。
   客户接受报价即在事务内写入 `frozen_spec_json` 快照与规范化 SHA-256，订单进入 `frozen`。
2. **改规格走变更申请**：冻结后初始报价关闭（`ORDER_NOT_QUOTABLE`）；客户提交 `change_requests`（含新规格）
   → 客服出具变更报价 → 客户接受时 `spec_version+1`、更新冻结快照；同一事务内把旧规格校样的未完成请求
   置 `withdrawn`、旧批准 `valid=0`、未领取许可 `revoked`、已领取工单 `stopped` 并写停工原因。
   系统保证“旧价已接受”与“工单用新数量”不可能并存——许可绑定 `spec_version + spec_hash`，领取时双重核对。
3. **校样身份与字节**：每次上传都生成新 `proof_uuid`、订单内递增 `version_no` 与主文件 SHA-256；
   **文件名相同、字节不同仍是新版本**。文件写入受控目录（服务端内容寻址键，用户文件名只用于展示/下载头，杜绝路径穿越）。
   审批与合并/领取前对主文件、预览、全部附件做真实字节+摘要校验；**附件缺失或字节被改返回 409 `FILE_INTEGRITY_FAILED` 并阻止审批**。
   上传支持 `Idempotency-Key`，重复提交/网络重试返回同一校样身份；并发同键由 `BEGIN IMMEDIATE` 串行化裁决。
4. **一种送审组织，两条办理轨道**：每个校样版本固定有 `internal` 与 `customer` 两条 `review_tasks`。
   内审任务在上传时建立（真实请求时刻）；客户任务在印前点击“送客户”时激活（`requested_at`）。
   因此**串行**（先内审通过→再送客户→客户批）与**并行**（上传即送→两方各自办理）是同一模型的两种操作顺序，没有两套代码。
5. **合并放行条件**：仅当同一 `proof_version` `is_current=1`、属于当前 `spec_version`、字节完整，
   且两条任务均 `status=approved AND valid=1`（客户任务必须已送审）时，在审批事务内生成唯一 `permits`
   （`proof_version_id UNIQUE`，许可号 `PMT-{proof_id:06d}`）。客户打开图片只写 `viewed_at`（界面明确标注“查看≠批准”），
   任何“已查看”都不能替代显式批准。
6. **并行遇修改**：上传新版即取代同规格旧版——旧版 pending 任务撤回、已批准任务置失效；
   旧通知/旧版本页面展示历史样与“不可审批”遮罩，对旧任务的迟到办理返回 `409 REVIEW_NOT_PENDING`，客户必须对新版重审。
7. **车间一次性领取与并发**：`POST /api/workshop/permits/{id}/claim` 在 `BEGIN IMMEDIATE` 内复核
   订单未取消、许可 `issued`、规格哈希一致、同版双审有效、字节完整、无活动工单，
   再执行条件更新 `UPDATE permits ... WHERE id=? AND status='issued'`，以 `rowcount==1` 作为争领最终裁决；
   胜者创建 `work_orders`（`WO-{permit_id:06d}`），记录操作者 `operator_name`、工位、`claimed_at/started_at`（领取即确认开工）。
   败者收到 `409 ALREADY_CLAIMED` 及胜者姓名/时刻/工位。
8. **开工后不覆盖工单**：存在 `active` 工单时上传新校样直接 `409 ACTIVE_WORK_ORDER`；
   客户改稿/取消经申请→报价/受理后，旧工单保留为 `stopped` 记录（含原因与时刻），新规格走全新双审与新许可、新领取。
9. **权限分离与下载控制**：四类角色 + 客户数据归属。文件接口支持 `Authorization: Bearer` 与 `?access_token=`（供 `<img>`），
   客户只能下载本人订单文件，跨客户 403、匿名/伪造令牌 401；客服/印前/车间为生产协作角色可访问。
   所有越权角色调用返回 403。
10. **重启续办**：SQLite 文件 + WAL + 持久化 HMAC 密钥（`data/.secret_key`）；报价、待审、退改、许可、工单、
    幂等键、审计事件均落库。重启后待办由数据库状态实时派生，已领取工单可继续完工/被停工。
11. **真实请求与待办**：`audit_events` 记录每个动作（含操作者、角色、JSON 明细、UTC 毫秒时间），
    订单详情与各页面“流转记录”展示；`/api/auth/todos` 按角色从真实任务/申请状态派生待办（报价接受、客户审批、
    内审、待送客户、退改、变更报价、取消受理、可领许可、进行中/停工工单），不依赖按钮默认值制造取舍。
12. **开工后变更不覆盖旧工单**：机器已开印后改稿走独立 `revision_orders`。客户选择**受影响工单**、上传新文件并填原因；
    系统在受理瞬间结算并固化**真实已印快照**（`printed_at_request`，只增不减），原签样、原生产许可、原工单全部保留，
    变更单与订单关联但绝不替换旧记录。同名新文件也是受控存储里的独立文件身份。
13. **本地印机模拟（10 份/业务分钟）与可靠停机**：每个工单一条 `production_runs`，按虚拟业务时钟 `sim_state` 推算
    真实已印与小数进位，计数单调递增；暂停不生产、恢复则生产代 `generation+1` 并累计机器等待分钟。
    停机指令 `stop_commands` 独立存续：**原停止号可查询、回执可丢失/迟到**；只有生产代匹配且工单运行中才能停机，
    机器恢复后同号旧回执自动判 `obsolete`，**不会停错新一代机器**。停机以印机回报的“最后完成序号”为准。
14. **两条停机路线（开发者/客服系统级设定，客户界面无先停/后停按钮）**：
    - 路线一 `stop_first`：收到格式有效变更即停机再核价。100 份已印 40、速率 10/分时，受理即停 **停在 40**；
    - 路线二 `cap_first`：先给受“当前计数→订单总数”约束的**最坏费用上限**，客户接受上限才发停机；估价期已印数可能继续增长，
      第 5 分钟才停机则 **停在 90**。最终明细一律按实际停止点核算，**最终费用超过已接受上限不得继续开新稿**（`FINAL_EXCEEDS_CAP`）。
    两路都支持客户拒绝费用/撤回、查询停机结果、原稿恢复与新稿再签。
15. **整数分费用规则与双方授权**：费用规则由订单在初始报价时预先列明（旧稿每份实际成本 `unit_cost_fen`、
    一次换版费 `plate_change_fee_fen`、新印每份成本 `new_unit_cost_fen`，均可显式传入，缺省按报价合计/数量推算）。
    最终结算 = 已印旧稿×实际成本 + 换版费 + 新稿×新印成本（新稿数量=订单总数−客户已接受的旧稿交付，**报废/隔离不抵扣**）。
    结算须**客服与客户双方确认**；未付/未授权部分不发新生产许可——许可签发前的授权闸门会拦截未确认变更单。
16. **旧品实物处置与数量台账**：车间可对停工旧稿登记**报废 / 客户接受部分交付 / 隔离待定**，均带数量与批准依据
    （报废、隔离由客服批准；部分交付由客户本人接受），处置数量不得超过真实印出且未处置份数。
    台账分列客户应得、旧稿合格交付、新稿合格交付、废品、隔离、待处置与未做，**报废与隔离绝不削减客户应得**。
    新稿仍走基础内审 + 客户同稿批准；停机未知时禁止派新稿占用同一工单（`ACTIVE_WORK_ORDER` + 授权闸门双重保证）。

---

## 6. 验证方式与**实际执行结果**（本环境真实运行）

### 6.1 后端自动化测试（45 个用例，全部通过）

```bash
cd /workspace/159/backend
.venv/bin/python -m pytest tests/ -q
# 结果：45 passed
```

覆盖：登录/角色隔离、参数校验、整数分报价与合计、接受冻结、过期/被取代报价、变更全流程与重复申请、
取消受理、客户隔离；串行/并行合并、退改必填意见与 rework 待办、同名换稿新身份+旧批准失效+旧许可撤销、
pending 请求撤回与迟到批准拒绝、**字节篡改/附件缺失阻止审批**、幂等上传、冻结前上传拦截；
**两线程争领同一许可仅一个成功**、并发批准与换稿一致性、开工后上传拦截、变更接受后旧工单停工+新规格重审领取、
开工后取消停机、完工；**跨客户下载 403 / 匿名 401 / query token 预览 / PNG 魔数与摘要头一致**；
新连接与新 TestClient 持久化、六角色待办派生。

新增 `test_revisions.py`（13 个用例）专测开工后变更：**路线一停在 40、路线二第 5 分钟停在 90**、
停机回执丢失后按原停止号查询并重投、恢复后旧回执判 obsolete 不停错机器、撤回/拒费用后原稿恢复（生产代+1）、
整数分结算（40×200+5000+90×180=29200 分）、**未双方确认前新稿双审也不发许可的授权闸门**、超已接受上限拦截、
处置数量不得超真实印数、原稿全部印完后拒绝变更、**两客服并发结算幂等只生成一张结算报价**、策略为系统级客户不可选、
停机未知时禁止派新稿占用同一工单。

### 6.2 真实 HTTP 端到端场景脚本（37/37 断言通过）

先启动后端（第 3.1 节），然后：

```bash
cd /workspace/159/backend
.venv/bin/python scripts/demo_scenario.py http://127.0.0.1:8000
# 产物：data/scenario-timeline.json（真实时间线事件 + 37 条断言）
```

脚本对运行中的服务发真实请求，并用 **1 秒真实睡眠代表 1 个业务分钟（60 倍压缩）**，时间戳全部取自服务端记录：

- **S1 串行无改样单**：上传后内审 2 分钟批准（此时客户未送审、不放行）→ 送客户 → 客户 5 分钟批准 → 齐签；
  实测上传→放行 **7.41s 墙钟（映射 ≈7 逻辑分钟）**，客户请求→批准 5.12s。
- **S2 并行无改样单**：上传即同版送客户；内审第 2 分钟批准（不放行）；客户第 5 分钟批准 → 合并；
  实测上传→放行 **5.36s（映射 ≈5 逻辑分钟）**，与串行形成对照。
- **S3A 并行第 2 分钟内审发现错字**：客户在第 ~1.5 分钟已明确批准 v1（真实记录），内审退改后同名上传 v2
  → 核验旧客户批准 `status=approved, valid=false`（失去当前效力）、旧任务再批准 `409 REVIEW_NOT_PENDING`、v2 双审后许可绑定新稿。
- **S3B**：客户仅查看（`viewed_at` 记录、未批准）即换稿 → 旧客户任务 `withdrawn`，迟到批准被拒，v2 正常放行。
- **R1 双浏览器争领**：`workshop`(WS-01) 与 `workshop2`(WS-02) 用屏障并发领取同一许可 →
  实测 **workshop2（孙岗）200 领取成功，workshop 收到 409 ALREADY_CLAIMED 并带回胜者信息**。
- **RV1 路线一（先停机）**：100 份、已印 40，受理格式有效变更即停机，回执即时送达**停在第 40 份**；
  旧品 30 报废（客服批）+10 客户接受部分交付（客户批）；结算 **29200 分**、新稿应印 90 份；双方确认后授权，台账
  应得 100/报废 30/旧稿交付 10/未做 90。
- **RV2 路线二（先核上限）**：受理时已印 40，先给最坏上限不停机；估价期再走 5 分钟，客户接受上限后停机**停在 90**；
  客户拒绝费用 → 变更驳回、原稿恢复运行且生产代=2。
- **RV3 回执丢失/未知**：首次回执 `lost=true` 后指令仍 `issued`、机器继续印到 40；按原停止号 `STP-xxxxxx`
  查询到当前已印后重投，在第 40 份停机；撤回恢复后同号旧回执迟到被判 `obsolete`，不停错机器。
- **P1 下载权限**：本人 200 且字节为真实 PNG（`\x89PNG` 魔数）、`X-Content-SHA256` 与库内一致；
  跨客户 403、匿名 401、`?access_token=` 预览 200。

### 6.3 前端构建与联调

```bash
cd /workspace/159/frontend
/opt/node-22/bin/npm run build     # tsc --noEmit 严格类型检查 + vite build 成功
# 产物 dist/index.html + assets/index-*.js (≈215 KB) + css (≈16 KB)
```

构建后由 FastAPI 托管验证（实际 curl）：`GET /` 返回前端入口、`/assets/index-*.js` 200（223 KB）、
`/api/health` 200、`/api/service/queues` 200（4 待报价 / 1 变更 / 1 取消）、`/docs` 与 `/openapi.json` 200。

此外用 jsdom 加载**生产构建产物**并桥接真实后端做了运行时交互冒烟（10/10 通过、零控制台错误）：
六个演示账号卡片均能登录并渲染对应工作台（客户/客服/印前/车间/车间二）；
客户在 UI 上打开 ORD-000003 并点击“明确批准校样”→ 弹窗确认 → 后端合并放行并弹出“两方齐签”；
印前在 ORD-000011 上完成“内审通过”并点击“送客户审阅”成功；客服切换变更队列正常；
车间在看板点击“领取并开工”领取 ORD-000001 成功（记录操作者/工位/开工时刻）。
（验证容器无系统 Chromium 依赖且非 root，故未做像素级浏览器截图；React 严格类型检查 + 生产构建 + 上述 DOM 交互冒烟共同覆盖前端运行时。）

### 6.4 重启续办实测

停止并重新启动 uvicorn 后：`workshop2` 仍能查到争领胜出的 `WO-000012 active（孙岗 WS-02）`，
种子工单 WO-000002/000003 active、WO-000004 stopped 均在；客户待办（报价、客户审批、取消受理）完整可继续办理。

> 说明：本环境无 Docker CLI，故未执行镜像构建；无系统浏览器，UI 运行时以 `tsc` 严格检查、生产构建、
> FastAPI 静态托管 HTTP 冒烟与接口级/场景级自动化验证覆盖。若在有 Docker 的机器执行 `docker compose up --build`，
> 即得到可访问的完整应用。

---

## 7. 主要 API（OpenAPI 见 `/docs`）

- 认证：`POST /api/auth/login`、`GET /api/auth/me`、`GET /api/auth/todos`
- 订单：`POST/GET /api/orders`、`GET /api/orders/{id}`、`GET /api/orders/{id}/timeline`
- 报价：`POST /api/orders/{id}/quotes`（客服）、`POST /api/quotes/{id}/accept`（客户，初始/变更通用）
- 变更：`POST /api/orders/{id}/change-requests`、`POST /api/change-requests/{id}/quote|reject|withdraw`
- 取消：`POST /api/orders/{id}/cancel-requests`、`POST /api/cancel-requests/{id}/handle`
- 客服队列：`GET /api/service/queues`
- 校样：`POST /api/proofs/upload`（multipart，`Idempotency-Key` 可选）、`GET /api/proofs/{id}`、
  `POST /api/proofs/{id}/send-customer|view`、`POST /api/reviews/{taskId}/decide`
- 车间：`GET /api/workshop/permits`、`POST /api/workshop/permits/{id}/claim`、
  `GET /api/workshop/work-orders`、`POST /api/workshop/work-orders/{id}/complete`
- 印机模拟：`GET/POST /api/workshop/sim`、`POST /api/workshop/sim/advance|auto`、
  `GET /api/workshop/runs`、`GET /api/workshop/runs/by-work-order/{woId}`
- 可靠停机：`POST /api/workshop/stops/{stopNo}/deliver?lost=true|false`、`GET /api/workshop/stops/{stopNo}`
- 开工后变更：`GET/POST /api/revisions`（multipart 新文件+工单+原因）、`GET/POST /api/revisions/strategy`、
  `POST /api/revisions/{id}/accept-cap|stop-receipt|settle|confirm/{service|customer}|reject|withdraw|decline|restore-original`、
  `GET /api/revisions/{id}/stop-result`
- 旧品与台账：`POST /api/dispositions`、`POST /api/dispositions/{id}/decide`、
  `GET /api/dispositions/queue`、`GET /api/orders/{id}/dispositions`、`GET /api/orders/{id}/ledger`
- 文件：`GET /api/files/{id}/content?inline=1|download=1&access_token=`

错误统一为 `{"error": {"code": "...", "message": "...", ...}}`，关键 code：
`BAD_CREDENTIALS / UNAUTHORIZED / FORBIDDEN / ROLE_FORBIDDEN / VALIDATION_ERROR /
QUOTE_EXPIRED / QUOTE_SUPERSEDED / ORDER_NOT_QUOTABLE / SPEC_NOT_FROZEN / CHANGE_ALREADY_OPEN /
CANCEL_ALREADY_OPEN / FILE_INTEGRITY_FAILED / NOT_SENT_TO_CUSTOMER / REVIEW_NOT_PENDING /
ACTIVE_WORK_ORDER / ALREADY_CLAIMED / SPEC_MISMATCH / ORDER_CANCELLED / IDEMPOTENCY_CONFLICT /
REVISION_ALREADY_OPEN / REVISION_RUN_COMPLETED / REVISION_NOT_STOPPED / REVISION_NOT_SETTLED /
FINAL_EXCEEDS_CAP / NO_STOP_COMMAND / CAP_NOT_OPEN / DISPOSITION_EXCEEDS_PRINTED /
DISPOSITION_BAD_KIND / BAD_STRATEGY / RUN_NOT_PAUSED`。

---

## 8. 演示建议路径（约 5 分钟走完全链路）

1. 登录页点 **王晓明（客户）**：看待办与 ORD-000004 的 ¥920.00 报价行 → 接受 → 规格冻结；
   打开 ORD-000003（已查看未批准）对校样点“明确批准”或“退改”。
2. 顶栏切换 **陈印前（印前）**：在 ORD-000011 上传一张 PNG（可改字/换色后用同名再传一次）→
   内审通过 → 点“送客户”（串行）；或在新单上传后直接“送客户”（并行）。
3. 切换 **王晓明**：对新校样批准 → 出现生产许可。
4. 切换 **赵机长（车间 WS-01）**：在看板领取许可并开工；可再开一个无痕窗口登录 **孙岗（WS-02）** 争领同一许可，看到 409 结果。
5. 切换 **林客服**：处理 ORD-000010 取消受理（ORD-000010 尚在待报价）或 ORD-000007 的变更报价；
   接受变更后到车间页查看 ORD-000013/ORD-000007 的停工工单与重新放行流程。
6. **开工后变更专题（本批新增，种子单 ORD-000015/16/17）**：
   - 客服页「开工后变更」标签可切换系统级停机策略（路线一收到即停 / 路线二先核上限，客户界面无此按钮）。
   - 车间页用「模拟时钟」推进业务分钟（10 份/分钟），在「印机生产运行」看真实已印、生产代与等待分钟，
     在停机回执区按原停止号 `STP-xxxxxx` 查询、模拟丢失或送达。
   - 客户页打开 ORD-000015（路线一，停在 40）：看变更单、最终 292 元结算、双方确认与数量台账
     （应得 100、报废 30、旧稿交付 10、未做 90）；ORD-000016（路线二停在 90 后拒费用、原稿恢复）；
     ORD-000017（回执丢失后撤回）。车间可对停工工单登记报废/隔离/部分交付，客服或客户分别批准。
7. 运行 `scripts/demo_scenario.py` 可一键复现 7/5 分钟时序、争领竞争与 RV1/RV2/RV3 开工后变更断言，
   查看 `data/scenario-timeline.json`。
