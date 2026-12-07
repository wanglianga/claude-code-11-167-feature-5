# 建设企业合同条款协商平台

面向建设工程合同的多角色条款协商与文书交换系统：采购经办起草、法务记录内部风险与修改意见（私域）、
业务批准人批准后才能把正式回稿发给对方模拟账号；对方在本地收件模拟端理解并处理
**整稿（FULL）** 与 **变更包（DELTA）** 两种规范，可提条款修改、整稿接受或拒绝。
系统以**稳定条款 id** 为条款身份、以**具名变量**和**显式条款引用标记**组织合同，
提供内容差异 + 受影响引用同屏对照、原子化多操作回包、双方同稿接受快照绑定、
历史接受完整稿还原、撤回/退出与完整事实时间线。

在此基础上新增**跨岗位议题办理**：经办围绕确切条款/变量/引用发起内部议题，法务、财务、业务负责人
各写独立建议（主张、可共享理由、**只限本岗位可见**的让步底线），经办明确选用或调和成唯一候选、
相关岗在同一份最终文字+前提上确认，候选经确认后才写入工作稿；外部账号、其它岗位、导出附注与错误信息
都读不到岗位私密底线。平台只实现「独立建议」协作模式（不做共同稿模式）。

> 边界声明：平台内全部合同条款、主体、金额、期限与交易安排均为**虚构商业约定**，
> 不推断任何真实法律效力；系统不接入、不调用任何电子签服务。数据存储于本机 SQLite，
> 内置五个本地模拟账号，不连接外部网络业务系统（仅安装依赖时使用配置的镜像源）。

---

## 一、一键启动

### 方式 A：Docker Compose（推荐，交付物已包含 Dockerfile / docker-compose.yml）

```bash
# 在项目根目录（含 Dockerfile 与 docker-compose.yml）执行
docker compose up --build
# 浏览器打开
http://localhost:8000
```

- 容器内多阶段构建：Node 22 构建 React+TS 前端 → Python 3.12 + FastAPI 运行；
  FastAPI 直接托管 `frontend/dist`，单端口 8000 提供页面与 `/api`。
- SQLite 数据与协商事实持久化在宿主机 `./data/platform.db`（compose 卷挂载 `/app/data`）。
- 容器自带健康检查 `GET /api/health`。
- 停止：`docker compose down`（数据保留在 `./data`）；彻底重置：`rm -f data/platform.db*` 后重新启动。

### 方式 B：本地开发/运行（容器内已预装指定运行时）

```bash
# 一键脚本：建 venv、装依赖、类型检查+构建前端、启动 FastAPI（监听 0.0.0.0:8000）
bash scripts/start_local.sh
# 然后访问 http://localhost:8000
```

或手动分步：

```bash
# 后端（Python 3.12）
cd backend
/opt/python-3.12/bin/python3 -m venv .venv
.venv/bin/pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
.venv/bin/uvicorn app.main:app --app-dir . --host 0.0.0.0 --port 8000

# 前端（另开终端；Node 22）
cd frontend
/opt/node-22/bin/npm install --registry=https://registry.npmmirror.com \
  --cache /tmp/cc-npm-cache --no-audit --no-fund
/opt/node-22/bin/npm run typecheck   # 可选：TS 严格检查
/opt/node-22/bin/npm run build       # 产出 dist，由 FastAPI 托管
# 开发热更新模式：npm run dev（Vite 5173，已把 /api 代理到 127.0.0.1:8000）
```

> 本环境 npm 默认缓存 `/home/node/.npm` 对当前用户只读时，安装请加 `--cache /tmp/cc-npm-cache`。

启动后：

- 平台首页（React）：<http://localhost:8000/>
- FastAPI 自动 OpenAPI 文档（本项目为全栈，非强制，但已附带）：<http://localhost:8000/docs>
- 健康检查：<http://localhost:8000/api/health>

---

## 二、测试账号（本地模拟，密码统一 `demo1234`）

| 角色 | 用户名 | 密码 | 显示名/身份 | 主要权限 |
| --- | --- | --- | --- | --- |
| 采购经办 | `officer` | `demo1234` | 王立业 · 采购部 | 起草/编辑条款与变量、**发起议题、组稿唯一候选、落稿**、提交审核、发送正式稿、撤回提案、采纳回稿、我方接受、定稿 |
| 法务 | `legal` | `demo1234` | 李慎言 · 法务部 | 记录内部私域风险与修改意见、法务结论；**议题责任岗**（建议+私密底线，仅本岗可见） |
| 财务 | `finance` | `demo1234` | 孙予安 · 财务中心 | **付款/金额议题责任岗**（建议+私密底线，仅本岗可见） |
| 业务负责人 | `approver` | `demo1234` | 赵宏图 · 工程管理中心 | 批准/要求修改（批准绑定工作代次+内容哈希）、确认定稿；**议题责任岗**（业务建议，仅本岗底线可见；可回收离岗岗位权限） |
| 对方模拟账号 | `counterparty` | `demo1234` | 陈慕白 · 宏基建设集团（本地收件模拟端） | 查看来件、回读核验、原子应用整稿/变更包、构建回稿、接受/拒绝、清除基线/请求补整稿、还原接受稿 |

登录页提供五张角色卡片，点击即可一键登录；前端把 `account_id` 存于 localStorage 并以
`X-Account-Id` 请求头标识会话（纯本地模拟，无真实鉴权体系）。账号可被「岗位离职权限回收」置为离岗，
之后登录/读取/确认均被 403 拒绝（既有建议作为岗位档案保留）。

**建议人工走查路径（主任务）**：用 `officer` 打开种子合同 → 提交审核 → 换 `legal` 记录风险并清风险 →
换 `approver` 批准 → 回 `officer` 发送整稿/变更包 → 换 `counterparty` 应用、查看差异、回稿或接受 →
双方接受同一哈希稿 → 定稿并在「定稿预览」还原历史接受。

**建议人工走查路径（跨岗位议题）**：在工作台用「协商合同」模板新建，系统自动开启「付款触发与期限」
与「保密义务披露例外」两个议题，并预置财务（验收后三十日）、业务（发货后十日）两条相冲建议与法务风险提示。
依次换 `legal` / `finance` / `approver` 打开「跨岗位议题」页：各看本岗私密底线、互相看不到别人的底线；
回 `officer` 用「组稿 / 选用唯一候选」调和成唯一验收触发候选；三岗在「相关岗确认」页对同一份文字确认；
经办「写入工作稿」后回到主任务重新走整稿审核批准，才能对外发送。
也可直接进入顶部「演示与自检」页一键复现全部规定场景。

---

## 三、题目要求的落实方式（对照）

### 1. 稳定条款身份、显式引用与具名变量

- 每条条款有合同内稳定 `id`（如 `cl_pay`、`cl_def`），页面上的“第 N 条”永远由**当前顺序**推导。
  插条、上下移、重排都不改旧 id。
- 正文只认两种显式标记，结构化解析，**不做全文同义词搜索猜测**：
  - 变量：`⟦v:key⟧`，渲染为“值+单位”；金额/期限变量在模型与校验中保证**只有一个明确值与单位**。
  - 引用：`⟦r:条款id⟧`，渲染为“第N条《标题》”，N 实时按顺序计算；重排后标签变化被显式列为受影响引用。
- 删除被引用定义不会静默清理引用：残留 `⟦r:已删id⟧` 产生 `E_DANGLING_REF`，提交/发送被阻断。

### 2. 两种文书交换规范（`app/protocol.py`）

- **整稿包 `format=full`**：自足携带规范化完整 Doc + `document_hash`；对方无需旧文件即可核全文。
- **变更包 `format=delta`**：只携带 `baseline` 与稳定操作 `ops`（add/update/delete/reorder/var_set）及 `result_hash`；
  任一不合法 → `ATOMIC_APPLY_FAILED(422)` 并列全部问题，**原稿与基线不变**。
- 首轮发送强制整稿建立共同基线；对方清除基线后增量被拦，必须补送自足完整稿。
- 所有包都经过“真实生成 → 序列化 → 重新解析 → 应用/重建 → 哈希比对”的回读核验。

### 3. 审核闸门与私域隔离

- 状态机：`drafting → negotiating → ready_to_finalize（双方同哈希接受齐备）→ finalized`，另有 `terminated`。
- 发送硬闸门：① 工作稿完整性无 error；② 存在与**当前 `work_revision` + 当前内容哈希**匹配的 `approved` 审核轮次。
- 法务备注/审核记录只在内部详情接口返回；对方视角接口只含交换包、公开接受/拒绝与外部事实时间线。

### 4. 接受绑定确定稿、历史可还原、改稿另开协商

- 接受必须指向一方持有的、哈希自洽且校验通过的完整快照；下载/查看包只写 `package_downloaded` 事实。
- 就绪判定取最新快照哈希 `H*`，要求两侧都存在对 `H*` 的接受；定稿绑定两侧接受与定稿哈希。
- 任一方之后发送新版/回稿或采纳回稿并编辑，状态回到 `negotiating`；旧接受标记 `superseded` 但事实不删。
- 「定稿预览」页列出全部接受记录，每条可凭 `snapshot_id` 打开当时的完整合同并做哈希核验。

### 5. 并发与撤回/退出

- 发包接口用 `BEGIN IMMEDIATE` + 合同 `work_revision` 乐观锁（请求带 `base_revision`）：
  两个会话同时出具正式版恰好一个成功，另一个收到 `409 WORK_REVISION_CONFLICT`。
- 我方可在双方未齐备接受时撤回 outbound 提案（`withdrawn`）；撤回后包不能再应用，事实保留。
- 任一账号可退出协商，合同 `terminated` 后所有写操作冻结。

### 6. 规定规模与字数口径（真实计量，非估算）

100 条、每条 Python 码点长度恰好 100 的语料，五轮每轮改两条：

| 路径 | 初稿 | 五轮 | 条款文字合计 | 包元数据 |
| --- | --- | --- | --- | --- |
| 整稿 FULL | 10000 字（1 个自足包） | 每轮整稿 10000 字 ×5 | **60000 字** | 每轮序列化包约 15550 字符（单独统计） |
| 增量 DELTA | 10000 字整稿 | 每轮仅 2 条改文 200 字 ×5 = **1000 字** | **11000 字** | 每轮变更包约 1730 字符（单独统计） |

### 7. 跨岗位议题办理（本轮新增，`app/topics.py` + `app/services.py`）

**只实现一种协作模式：独立建议。** 样例时间口径明确写在议题与页面上：法务与财务各需 10 分钟写初稿；
共同稿方式为法务先写 10 分钟、财务在共同稿上审改 10 分钟共 20 分钟，但改字会使另一岗正在审的依据变化、
需要重看并等待；独立方式为两岗同时 10 分钟、经办对不同付款触发再用 5 分钟形成唯一候选共 15 分钟，
但多一次组合检查。**时间为可推进任务：实际争议未解则继续待协商，不承诺一定 15 分钟完成。**
平台不实现共同稿模式。

- **分岗表达**：法务/财务/业务各自提交建议卡（标题主张、期望文字、互斥备选、可共享理由、前提、
  触发/金额）；建议互不覆盖，不采用「最后保存者胜出」。
- **私域底线**：私密字段（让步底线、可交换条件、私密理由/取舍顺序）独立存 `topic_proposals.private_json`，
  只对**提出该建议的本岗位**在读取建议卡时返回。经办、其它岗位、对方账号、`/export`、`/export/with-attachments`、
  `/probe`、错误信息一律不含；对方/越权探查返回 403 并写入 `audit_log`。
  「可共享给相关岗位的建议文字与理由」与「岗位私密理由」在数据结构与响应上都明确分开。
- **互斥处理与组稿冲突**：经办可「明确选用某岗位原文」或「调和成新折中（逐字包含所选原文+追加条件）」。
  组稿时强制检查：① 未采建议必须保留原因；② 所选建议的互斥备选须逐条 `chosen/not_chosen` 并给理由
  （只在卡上打勾不行，`chosen` 的备选必须真出现在最终文字）；③ 不同建议的前提（如 `payment_days=30` vs `10`）
  不能共存时显式冲突；④ 同一稳定条款被多岗写入互斥文字时 `E_CLAUSE_WRITE_CONFLICT`；
  ⑤ 不能把两个不同前提的原文同时装进候选；⑥ 候选不能改写所选岗位原文（否则 `E_TEXT_REWRITE`）。
- **经办完整组稿**：候选记录 `origin=adopt/custom`、包含的建议、每岗未采原因、备选决策、前提变量，
  形成有哈希的完整候选稿；落稿时把候选写入工作稿条款并同步声明的前提变量。
- **相关岗最终确认**：确认绑定 `candidate_hash + 最终文字 + 必要前提 + 条款/引用锚点`，
  不是在各自建议卡上打勾；候选一变旧确认全部失效；缺失任一相关岗确认不能完成议题；
  与最终文字无关的岗位不能强行确认扩大范围。`确认`只覆盖本议题文字，**不等于全约接受，也不等于主任务批准**。
- **重核与不取消**：验收定义（`cl_def`）被改/删时，引用它的付款议题被置 `needs_rerun` 并清除旧确认；
  与验收/付款无关的保密议题保持 `open`，不无故取消。经办「标记已重核」后相关岗须重新确认才能落稿。
- **外发与双来源**：落稿后工作代次变化使既有业务批准失效，外发仍走主任务「提交→法务→业务批准」并在
  发送时校验批准哈希；外部对方完整接受由对方独立作出。对方回稿与内部未完建议同时到达时，两者分别保留，
  内部未完意见不会自动并入已发稿，内部妥协不等于对方同意。
- **离职回收**：业务负责人可把法务/财务/业务负责人账号置为离岗；该账号不能再登录/读取/确认任何议题，
  未完成确认失效，既有建议与可共享理由保留在议题档案中。

### 8. 页面交付

- `Login` 五角色登录；`Contracts` 工作台/新建（故事/协商/百条/空白模板）与状态总览。
- `Editor`：稳定条款列表、变量、引用与校验、法务私域、交换记录与撤回、差异对照、发送弹窗、退出；
  顶部入口「跨岗位议题」。
- `Topics`（新增）：议题列表；每议题的「岗位建议」「组合冲突与前提」「经办组稿与唯一候选」「相关岗确认」
  「落稿与最终确认范围」五个页签；最终外发预览、导出共享建议、本岗位私密底线、岗位离职回收演示。
- `Review`：审核轮次、法务结论、业务批准（绑定代次哈希）。
- `Inbox`（角色自适应）：对方端基线/应用/回稿/接受/拒绝；我方侧回稿对照、稳定 id 三方合并或整份替换。
- `Compare`：任意两快照对照、字符级差异、重排、变量变更、受影响引用。
- `Final`：双方接受卡片、定稿横幅、完整合同渲染、历史接受还原。
- `Demo`：一键运行 **106 项**后端检查、双路计量卡片、16 个场景逐项明细与演示合同跳转。

---

## 四、验证方式与**实际执行结果**

本仓库交付前已在当前容器内实际执行以下验证（结论只描述实际跑过的结果）：

1. **后端进程内协议/场景电池**
   ```bash
   cd backend && .venv/bin/python -m app.verifier
   # 结果：overall_ok=True，106/106 checks 通过，16 个场景全部 PASS，退出码 0
   ```
   覆盖：规模双路字数与回读/基线补全（20）、偷换交付日定义+原子反例（8）、删定义悬空拦截与解决（6）、
   插条旧位置稳定合并（7）、并发出具乐观锁（3）、泄露扫描与越权（5）、接受后再改/还原/再定稿（10）、
   撤回与退出（5）；跨岗位议题：独立建议/组稿冲突/同一文字确认（10）、落稿与主任务批准隔离（4）、
   私域底线不外流与作用域确认不可替代批准（8）、定义变化重核与不相干议题不取消（6）、
   改字使另一岗依据变化（2）、两岗同改金额/摘掉条件半句/删除引用偏差（4）、岗位离职回收（4）、对方回稿与内部建议双来源（4）。

2. **HTTP 端到端（对运行中的 uvicorn，含真实外部视角）**
   ```bash
   # 先启动后端（见上），再：
   /opt/python-3.12/bin/python3 scripts/verify_http.py http://127.0.0.1:8000
   # 结果：45/45 PASS，HTTP_VERIFY_ALL_PASS，退出码 0
   ```
   含：健康检查、无账号 401、五账号登录与错误密码 401、`/api/demo/verify` 106/106、
   以 `counterparty` 扫描泄露演示合同全部表面无 `LEAK-MARKER`、越权 403；跨岗位议题 HTTP 视角：
   创建协商合同、列表两议题、财务本人可见本岗底线而法务/经办不可见、导出无底线、
   对方探查底线 403、对方读议题 403、外发预览提示主任务批准、带私密附注导出 403、SPA 托管 200。

3. **前端工程**
   ```bash
   cd frontend && npm run typecheck   # tsc --noEmit，退出码 0
   cd frontend && npm run build       # vite build 成功：index.js ~336 kB(gzip ~108 kB)，CSS ~24.9 kB
   ```
   构建产物由 FastAPI 托管并经 curl 验证 `/`、`/assets/index-*.js` 可访问。

4. **后端编译**：`python -m compileall backend/app` 通过；Docker Compose 配置为标准 v3 兼容语法
   （本评测容器内无 docker 二进制，**未在本机执行 `docker compose build`**）。

> 说明：交付时 `data/` 已清空；首次启动会自动建表并播种五个账号与种子故事合同
> （仅 1 份 `CT-2026-001`，不含演示合同）。「演示与自检」的场景合同都带 `demo_tag`，
> 运行全部自检只重置这些演示合同，不影响种子合同与手工创建的合同；
> 删除 `data/platform.db*` 重启即恢复仅种子状态。

---

## 五、目录结构

```
/workspace/167
├── Dockerfile                 # 多阶段构建（前端 build + FastAPI 运行）
├── docker-compose.yml         # 一键启动 + 数据卷 + 健康检查
├── .dockerignore / .gitignore
├── README.md
├── scripts/
│   ├── start_local.sh         # 本地一键启动（venv+npm+build+uvicorn）
│   └── verify_http.py         # HTTP 端到端验证（stdlib，零额外依赖）
├── data/                      # SQLite 事实库（运行时生成，compose 卷挂载）
├── backend/
│   ├── requirements.txt       # fastapi / uvicorn[standard] / pydantic
│   └── app/
│       ├── main.py            # FastAPI 路由、异常处理、SPA 托管、/docs
│       ├── db.py              # SQLite schema（含议题/确认/时间/审计）、账号与种子、迁移
│       ├── protocol.py        # 协议引擎：标记/校验/渲染/diff/包生成/原子应用/三方合并/规模语料
│       ├── topics.py          # 议题建议卡规范化、组合冲突/前提共存/锚点落款校验（纯函数）
│       ├── services.py        # 业务状态机、议题办理、权限闸门、角色塑形、接受/定稿
│       └── verifier.py        # 106 项自检电池（16 场景 + 双路计量）
└── frontend/
    ├── package.json / vite.config.ts / tsconfig.json / index.html
    └── src/
        ├── main.tsx / App.tsx / auth.tsx / api.ts / protocol.ts / download.ts / types.ts / styles.css
        ├── components/        # ui、DiffView、Toast
        └── pages/             # Login Contracts Editor Topics Review Inbox Compare Final Demo
```

---

## 六、主要 API（完整契约见 `/docs` OpenAPI）

- 认证：`GET /api/accounts`、`POST /api/auth/login`、`GET /api/me`（请求头 `X-Account-Id`）
- 合同：`GET/POST /api/contracts`、`GET /api/contracts/{id}`、`POST .../exit`、`GET .../timeline`、`GET .../readiness`、`GET .../acceptances`
- 编辑：`POST .../clauses`、`PATCH/DELETE .../clauses/{clid}`、`POST .../clauses/{clid}/move`、`POST .../clauses/reorder`、
  `POST/PATCH/DELETE .../variables[...]`、`GET .../validation`、`GET .../working-diff`
- 审核私域：`POST .../review/submit`、`POST .../notes`、`PATCH /api/notes/{nid}`、
  `POST /api/reviews/{rid}/legal-decide`、`POST /api/reviews/{rid}/approve`
  （审批 body 带 `topic_id` 会返回 `409 TOPIC_SCOPE_NOT_SUBSTITUTE`：议题内确认不能替代整稿批准）
- 交换：`POST .../packages`、`GET /api/packages/{pid}`、`GET .../download`、`POST .../apply`、
  `POST .../inbox/clear-baseline`、`POST .../baseline-request`、`POST .../counter-reply`、`POST .../full-reply`、
  `POST /api/packages/{pid}/reject`、`POST /api/packages/{pid}/adopt`、`POST .../withdraw/{pid}`
- 接受/定稿：`POST .../accept`、`POST .../finalize`；版本：`GET .../snapshots`、`GET /api/snapshots/{sid}`、`GET .../compare/{left}/{right}`
- **跨岗位议题**：`GET/POST /api/contracts/{cid}/topics`、`GET /api/topics/{tid}`、
  `POST /api/topics/{tid}/proposals`、`POST .../proposals/{pid}/withdraw`、`POST .../assemble`、`POST .../confirm`、
  `POST .../close`、`POST .../deploy`、`POST .../recheck`、`GET .../export`、`GET .../export/with-attachments`、
  `GET .../outbound-preview`、`GET .../private`、`POST .../probe`；
  岗位：`POST /api/accounts/offboard`、`POST /api/accounts/{account_id}/reactivate`
- 议题时间记账：`POST /api/topics/{tid}/clock`（body `{role, minutes, note}`，可推进任务分钟数，不承诺完成时间）
- 自检：`POST /api/demo/reset`、`POST /api/demo/verify`、`POST /api/demo/scenario/{name}`

错误响应统一为 `{ok:false,error:{code,message,details}}`，典型状态码：401 未登录、403 角色越权/批准缺失/离岗/私密不可见、
404 不存在、409 并发冲突/基线缺失/议题冲突/待重核/确认不齐、422 完整性阻断或原子应用失败。

---

## 七、故障排查

- **8000 端口被占**：`pkill -f "uvicorn app.main:app"` 或换端口 `bash scripts/start_local.sh 8010`。
- **npm EACCES（/home/node/.npm 属主 root）**：所有 npm 命令加 `--cache /tmp/cc-npm-cache`。
- **pip 慢**：已按环境配置使用清华源；Dockerfile 内通过 `PIP_INDEX_URL` 指定。
- **想重置全部演示数据**：页面「演示与自检」→ 运行全部自检（只清 `demo_tag` 合同）；
  或停止服务后删除 `data/platform.db*`，重启自动建表并播种五个账号与种子故事合同。
- **财务账号被离岗回收后登录失败**：属演示中的权限回收；用业务负责人账号调用
  `POST /api/accounts/acc_finance/reactivate` 或在自检中会自动恢复演示状态。
- **前端开发模式跨域**：`npm run dev` 的 Vite 已配置 `/api → http://127.0.0.1:8000` 代理。
