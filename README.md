# FBA Online Judge · 在线编程评测平台

基于 FastAPI + Redis 的轻量级 OJ（类似 LeetCode / 洛谷的标准输入输出刷题流程）。面向在线编程练习与集中代码提交，提供题库检索、Python 3 代码提交、异步判题、结果查询、个人提交历史和执行事件。重点解决耗时判题阻塞 HTTP 请求、评测结果反复读取和异步任务重复落库。此版本为本地教学与求职展示项目，不是生产级公共代码执行服务。

## 1. 业务与架构

```mermaid
flowchart LR
    Browser[题库 / 编辑器 / 提交历史] --> API[FastAPI + JWT/RBAC]
    API --> DB[(MySQL: Task / TaskEvent)]
    API --> Cache[(Redis: 终态缓存 / 空值缓存)]
    API --> Queue[(Redis: Celery Broker)]
    Queue --> Worker[Celery Worker]
    Worker --> Judge[本地独立 Judge HTTP 服务]
    Judge --> Sandbox[每用例独立 Docker 容器]
    Worker --> DB
    Worker --> Cache
```

- 复用原仓库 API-Service-CRUD、MySQL、Redis、Celery、JWT/RBAC、SQLAlchemy 条件更新与事务；不需要迁移旧表结构。建议使用新的 `fba_oj` 数据库，避免混入旧实验记录。
- 题库是服务端只读 JSON，支持分页和搜索；导入后的 APPS 题目可切换。仅公开题面和选定示例，不公开完整测试用例或参考答案。题库管理当前通过本地导入脚本，不提供网页 CRUD。
- 每次提交保存不可变代码、题目 ID、题库内容 SHA-256、语言及状态。为复用原表，结构化提交载荷存于 `tasks.text`，结果存于 `tasks.result`；`TaskEvent` 保存创建、排队、终态事件。旧通用任务路由默认不暴露，旧逻辑保留作回归测试。
- HTTP 提交先落库再发布消息，响应不等待 Docker 判题；消息发布未确认仍返回原提交 ID，可重新投递。数据库与消息队列并非一个原子事务，未实现事务 Outbox/自动补偿扫描。
- `created/queued/succeeded/failed` 表示系统任务状态；AC/WA/RE/TLE/OLE 表示业务判题结论。`succeeded` 不等于代码正确。系统失败可重试，已完成提交不可修改或重新判题。重复投递允许重复计算，条件更新确保同一个 dispatch ID 只提交一次最终结果及事件，不是 exactly-once 执行。
- 详情采用 Cache Aside，已完成且不可变的 OJ 记录可缓存；未完成/系统失败的记录不缓存。不存在 ID 用空值缓存和短 TTL；所有缓存命中仍校验资源归属。Redis 故障时回源 MySQL。写事务后主动失效，不承诺强一致性；负缓存并发回填等窗口仍受 TTL 约束。每套数据库使用独立缓存命名空间。
- 用户只能查看个人提交历史；管理员可通过已知 ID 检查其他提交。账号仍由管理员创建（Swagger `/docs` 的 `/api/v1/users`），没有开放注册。仅 Python 3、标准输入输出、固定输出比较；无 LeetCode 函数式判题、比赛、排行榜、特殊判题、多语言支持。

## 2. 本地启动（Linux / WSL2 推荐）

要求 Python 3.10+、Docker Engine/Desktop（WSL integration）、Docker Compose v2。以下命令均在仓库根目录执行。API、Worker、Judge 运行于同一个本地 Linux/WSL 环境；Compose 只启动 MySQL/Redis。请勿开放给不可信外部用户。

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
# 生成两个独立随机密钥并写入 .env（首次设置，不覆盖已有 .env）
python - <<'PY'
from pathlib import Path
from secrets import token_urlsafe
p=Path('.env'); s=p.read_text()
for key in ['JWT_SECRET','OJ_JUDGE_TOKEN']:
    s=s.replace(key+'=CHANGE_ME',key+'='+token_urlsafe(48))
p.write_text(s)
PY
# 检查 3307、6380、8091、8000 端口无冲突。
# 建议新 Compose 项目名，避免与旧 fba_lite 数据卷混用。
docker compose -p fba_oj up -d --wait
docker pull python:3.12-slim
python -m app.bootstrap
```

初始化会提示设置管理员 admin 的密码；已有账号不重置。三个终端分别激活 `.venv` 后运行：

```bash
# 终端 1：独立 Judge，默认只监听本地回环地址
python -m scripts.oj_judge --concurrency 2
```
```bash
# 终端 2：异步 Worker（并发不超过 Judge 并发）
celery -A app.worker:celery_app worker --loglevel=INFO --concurrency=2
```
```bash
# 终端 3：API + 前端
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

浏览器访问 http://127.0.0.1:8000，登录管理员，选择 A + B，输入：
```python
a, b = map(int, input().split())
print(a + b)
```
提交后应出现 AC，测试用例 3/3；历史页面可查看原始代码和执行事件。该结果是预期，不是本交付环境真实 Docker 执行记录。API 文档：http://127.0.0.1:8000/docs 。`/health` 仅表示 HTTP 进程存活。

关闭服务：先停止 API/Worker/Judge，再 `docker compose -p fba_oj down`（不删除数据卷）。不要在运行判题时更改题库。首次启动建议在无敏感文件的专用开发 VM/WSL 实例使用；Docker 进程应采用受限账户或 rootless 模式并保持安全更新。

## 3. API

| 方法 | 路径（/api/v1） | 说明 |
|---|---|---|
| POST | /auth/login | JWT 登录 |
| GET | /auth/me | 当前角色与权限 |
| POST | /users | 管理员创建用户 |
| GET | /problems?offset=0&limit=20&q= | 公开题库分页 |
| GET | /problems/{id} | 题面、公开示例、版本 |
| POST | /submissions | 创建提交并异步投递 |
| GET | /submissions | 个人历史，分页；不返回完整代码 |
| GET | /submissions/{id} | 权限校验、详情与评测结果 |
| GET | /submissions/{id}/events | 执行事件 |
| POST | /submissions/{id}/retry | 未完成/系统失败提交重新投递 |

提交体：`{"problem_id":"sum-two","language":"python3","code":"a,b=map(int,input().split());print(a+b)"}`。
响应包含 `id`、`status`、`dispatch_confirmed`。代码限制 10000 UTF-8 字节且序列化载荷不超过 10000 字符；不接受 NUL、空代码、其他语言或客户端指定所有者。完成态为 `status=succeeded, result.judge.verdict=AC/WA/RE/TLE/OLE`。

## 4. 判题隔离边界

Judge 使用独立本地 HTTP 服务，随机共享 token 鉴权；不在 API/Worker/宿主 Python 中执行用户代码。每个测试用例启动独立容器，禁网、只读根文件系统、非 root (65534)、删除 capabilities、no-new-privileges、128 MiB 内存/交换限制、0.5 CPU、32 PID、64 文件描述符、16 MiB 临时文件系统；每用例墙钟 5 秒（含 Docker 启动），stdout/stderr 合计 64 KiB，最多 10 个用例，失败即停止。正常退出对比去除首尾空白和行尾空格后的输出；系统异常不算 WA。不会向客户端回传隐藏测试输入输出或 stderr。无宿主路径挂载或 Docker socket 挂载。超时/输出超限时尝试终止并清理容器。

**安全边界：** Docker 本身不是足够的敌对多租户安全沙箱；当前版本未经过安全审计、没有完整的用户级配额/限流、自动异常容器清理巡检、远程 TLS 或 gVisor/Firecracker。不要用于公共互联网或敌对提交；仅在独立、无敏感资产的开发环境测试。Docker daemon / CLI 故障时可能需人工检查残留 `fba-oj-*` 容器。容器启动开销计入超时，OOM 可能表现为 RE，125–127 退出码可能被归为基础设施异常，当前未单独区分 MLE/CE。不得把这些边界描述为已达到生产级安全或绝对隔离。

## 5. 数据集

参见 [data/README.md](data/README.md)。默认 8 道自编演示题、25 个用例。推荐 APPS 10,000 道编程题，先导入并用 Docker 判题验证 100 道标准输入输出题，实际导入/通过数量以日志为准。提供本地目录和 HF 流式导入两种方式，以及参考解答验证脚本。数据集及答案均未下载或打包。

## 6. 测试与性能实验

```bash
python -m pytest -q
node --check app/static/app.js  # 可选，Node.js
# 仅在本地专用 Docker 环境启用真实判题测试
RUN_DOCKER_JUDGE_TESTS=1 python -m pytest tests/test_docker_judge.py -q
# 真实 API -> Broker -> Worker -> Docker -> DB 链路，使用自编 A+B
python -m scripts.smoke_oj
# 真实题库参考解答验证（默认 8 道演示题）
python -m scripts.verify_catalog
```

`pytest` 默认使用临时 SQLite、内存 Redis 替身、模拟 Broker 和判题返回值，保留旧后端回归测试；真实 MySQL/Redis/Celery/Docker 联调不能被替代。当前交付测试结果见 `TEST_REPORT.md`。

性能测试详情见 [BENCHMARK_OJ_GUIDE.md](BENCHMARK_OJ_GUIDE.md)，本地 Codex 执行任务见 [CODEX_OJ_TASK.md](CODEX_OJ_TASK.md)。旧文本任务原始实验材料保存在 `docs/history/`，不是新版 OJ 实验数据。请勿直接使用历史百分比作为 OJ 成果。
