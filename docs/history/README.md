# rickyyys-fba · 异步任务管理后端

面向 Python 后端实习 / 校招的精简实战。参考 [FastAPI Best Architecture](https://github.com/fastapi-practices/fastapi-best-architecture) 的分层思想独立编写，不是原项目的完整 fork。仅用一个文本分析业务串起 **三层架构、数据库事务、JWT、RBAC、中间件、Celery**，并保留已学的 **Redis 业务缓存（防缓存穿透）**。附带原生 HTML/CSS/JavaScript 演示管理台（无需 Node.js）；不含 LLM、RAG、插件、微服务、监控平台或复杂框架封装。

## 1. 六个核心知识点与 Redis 缓存落在哪里

| 知识点 | 主要文件 | 可讲的工程点 |
|---|---|---|
| 三层架构 | `app/api/tasks.py` → `app/service/tasks.py` → `app/crud/tasks.py` | 接口、业务规则、数据访问分离 |
| 数据库事务 | `app/service/tasks.py` | 任务 + 事件一起写入，失败一起回滚 |
| JWT | `app/core/security.py`、`app/api/deps.py` | 密码哈希、签名、过期校验 |
| RBAC | `app/models.py`、`app/api/deps.py` | 用户 → 角色 → 权限，另加资源归属判断 |
| 中间件 | `app/core/middleware.py` | Request ID、耗时、状态码、统一兜底 |
| Celery | `app/worker.py`、`app/service/processor.py` | Redis Broker、后台执行、有限重试、条件更新防重复落库 |
| Redis 缓存 | `app/core/cache.py`、`app/service/tasks.py:get` | Cache Aside、TTL、空值缓存、防缓存穿透 |

```mermaid
flowchart LR
    A[HTTP / Swagger] --> M[请求日志中间件]
    M --> J[JWT + RBAC]
    J --> B[API]
    B --> S[Service]
    S -->|详情查询| K[(Redis 缓存 DB 1)]
    S --> C[CRUD]
    C --> D[(MySQL)]
    S -->|事务提交后发布| R[(Redis Broker)]
    R --> W[Celery Worker]
    W --> P[Processor]
    P --> C
```

## 2. 启动（Python 3.11+，推荐 3.12）

在解压后的 `rickyyys-fba` 根目录执行。需要 Python、Docker Desktop 或 Docker Compose v2。数据库、Redis 由 Docker 运行；API、Worker 分别用两个本地终端启动。

### 第一步：安装依赖并配置

```bash
python -m venv .venv
```

激活虚拟环境：macOS/Linux `source .venv/bin/activate`；Windows PowerShell `.\.venv\Scripts\Activate.ps1`。

```bash
python -m pip install -r requirements.txt
```

将 `.env.example` 复制为 `.env`（macOS/Linux: `cp .env.example .env`；PowerShell: `Copy-Item .env.example .env`）。生成随机 JWT 密钥：

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

把输出替换 `.env` 中的 `CHANGE_ME`。不要把 `.env` 提交到 Git。其余默认值用于本地教学。

### 第二步：启动数据库和 Redis

```bash
docker compose up -d --wait
python -m app.bootstrap
```

初始化脚本建表、写入角色权限，并提示你设置 admin 密码；不会删除旧数据，也不会重置已存在管理员的密码。容器映射到本机 3307、6380，以减少与原有 MySQL/Redis 冲突。若使用你已有的服务，修改 `.env` 连接地址即可。

可选轻量模式：把 `.env` 的 `DATABASE_URL` 改成 `sqlite:///./fba_lite.db`，只执行 `docker compose up -d redis`，然后 `python -m app.bootstrap`。SQLite 仅建议用于快速体验/测试；正式展示推荐 MySQL。切换数据库后需重新初始化。API 和 Worker 必须使用同一数据库、同一 Broker、同一 Redis 缓存地址、同一项目目录。旧版升级时在 `.env` 补充 `REDIS_CACHE_URL=redis://127.0.0.1:6380/1`（默认已提供）、`TASK_CACHE_TTL=120`、`TASK_EMPTY_TTL=60`；无需新容器或改表。若之前使用自定义 Redis 地址，请同步修改缓存连接地址。

### 第三步：启动 API

终端 A（虚拟环境已激活）：

```bash
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

打开 http://127.0.0.1:8000/ 进入网页管理台，或 http://127.0.0.1:8000/docs 查看 Swagger。

### 第四步：启动 Celery Worker

终端 B（同一个项目根目录、同样激活虚拟环境）：

```bash
python -m celery -A app.worker:celery_app worker -l INFO --pool=solo
```

`solo` 为跨平台的本地演示方式。Linux/macOS 可改为 `--pool=prefork --concurrency=2`（需支持 prefork）。不要把这两种方式混为实际性能测试。Windows 上 Celery 没有官方完整支持；如本地 Worker 异常，推荐在 WSL2/Linux 中运行完整项目。

## 3. 网页 Demo（推荐用于面试展示）

API 和 Worker 启动后，浏览器打开 **http://127.0.0.1:8000/**，用初始化时设置的 `admin` 密码登录。

1. 点击「创建任务」→「填入示例」→「创建任务」，页面显示待执行。
2. 点击「执行任务」，状态变为排队/执行中；页面每 2.5 秒自动轮询当前页排队任务，成功后显示文本统计与任务事件。
3. 修改名称、查看事件；执行完成后可逻辑删除任务。
4. 管理员在下方创建普通用户（member），退出登录并切换该账号，展示管理员能看所有任务、普通用户只能看自己的任务。权限校验由后端完成，不依赖前端隐藏按钮。
5. 页面底部显示最近一次 API 请求的 Request ID、耗时和 HTTP 状态，展示中间件。右上角可打开 Swagger。

前端只有 `app/static/index.html`、`styles.css`、`app.js` 三个文件，通过 `app/main.py` 的 StaticFiles 与后端同源提供服务；不需要单独运行前端服务器，不需要 npm、Vue、React 或 CORS。JWT 仅保存在页面内存，刷新页面或退出后需重新登录；退出不代表服务器撤销 Token。页面展示真实 API 返回的数据，没有伪造成功状态。Worker 未启动时任务可能一直排队，需按前面的启动说明运行 Worker；发布失败时可重新投递。

### Swagger 备选实操

1. `POST /api/v1/auth/login`：输入 admin 与你设置的密码，复制响应中的 `access_token`。
2. 点击 Swagger 右上角 **Authorize**，填入原始 token（无需自行加 Bearer 前缀）。
3. `POST /api/v1/users`：创建普通用户，例如 `{"username":"alice","password":"Alice_1234","role":"member"}`（演示密码）。
4. `POST /api/v1/tasks`：提交 `{"title":"文本分析","text":"hello world\nhello"}`，得到任务 ID，状态 `created`。
5. `POST /api/v1/tasks/{task_id}/run`：返回 202，表示接受执行请求，而非已经成功。Worker 会统计字符数、以空白分隔的词数和行数。
6. `GET /api/v1/tasks/{task_id}`：最终状态 `succeeded`，结果 `{"characters":17,"words":3,"lines":2}`（示例输入）。
7. `GET /api/v1/tasks/{task_id}/events`：检查 `created → queued → succeeded` 事件。可以修改标题、查询分页、逻辑删除。
8. 切换 Alice 的 token，尝试读取 admin 的任务（404）、创建新用户（403）；Alice 可以创建自己的任务。管理员能查看所有任务。

真实联调快捷方式：API 与 Worker 都启动后，在第三个终端执行 `python scripts/smoke.py`，输入管理员密码。脚本创建任务、发送、轮询并断言结果；会保留一条测试任务记录。

### Redis 缓存穿透演示（新增）

只在 `GET /api/v1/tasks/{id}` 使用 Redis，列表、事件查询及写入操作仍直接查库。Broker 使用 Redis DB 0，缓存使用同一实例 DB 1；两个用途分开。真实任务缓存默认 120 秒，空值缓存默认 60 秒，排队中任务不缓存，便于及时看到执行结果。

调用链：`app/api/tasks.py:get` → `app/service/tasks.py:get` → `app/core/cache.py` / `app/crud/tasks.py:get`。

- Redis 未命中才查任务表，存在则缓存 JSON，不存在则缓存字符串 `null` 并返回 404。
- 命中空值直接返回 404；同一个不存在的 ID 在 TTL 内不再访问任务表（认证、权限仍需要查用户表）。
- 命中正常数据也检查 owner_id 和 task:all 权限；越权的 404 不会写入空值缓存。
- 创建、修改、删除、提交执行及 Worker 写入终态后，在数据库事务成功提交后删除对应缓存。Redis 异常时回退数据库，不因缓存故障阻断 CRUD。

实际运行（API 和 Redis 启动即可，不要求 Worker）：

```bash
python -m scripts.cache_smoke
```

脚本用管理员账号创建一个测试任务，检查真实 Redis 的 JSON 和 TTL、修改后失效、逻辑删除后连续五次 404 及空值 TTL。只操作该测试任务，不清空 Redis。脚本会留下逻辑删除的测试记录。

也可在 Swagger 重复查询不存在的任务 ID，再执行（替换 999999 为你查询的实际 ID）：

```bash
docker compose exec redis redis-cli -n 1 GET fba-lite:task:detail:999999
docker compose exec redis redis-cli -n 1 TTL fba-lite:task:detail:999999
```

预期第一个输出 `null` 字符串，第二个输出剩余有效秒数（应在 60 秒内，过期返回 -2）。不是 SQL 注入防护；它减少同一不存在 ID 的重复数据库查询，不能防御大量不同随机 ID，也不保证缓存击穿或雪崩防护。

## 4. 接口速查

所有业务接口前缀 `/api/v1`，除登录外均需要 JWT。

| 方法与路径 | 功能 |
|---|---|
| POST `/auth/login` | 登录并签发 JWT |
| GET `/auth/me` | 当前用户、角色及权限 |
| POST `/users` | 管理员创建用户并分配角色 |
| POST `/tasks` | 创建任务 |
| GET `/tasks?offset=0&limit=20` | 分页列表 |
| GET `/tasks/{id}` | 查询详情 |
| PUT `/tasks/{id}` | 修改标题 |
| DELETE `/tasks/{id}` | 逻辑删除（排队中不可删） |
| POST `/tasks/{id}/run` | 发布后台任务；失败/排队中可再次调用 |
| GET `/tasks/{id}/events` | 查询任务事件 |

`GET /health` 只检查 HTTP 服务是否存活。

## 5. 测试与验证范围

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

自动测试使用独立临时 SQLite，不会清空你本地的 MySQL。覆盖 JWT 过期/无效、密码哈希、RBAC、跨用户越权、CRUD、事务回滚、中间件、任务发布失败恢复、重复消费及并发条件更新。测试使用替换的发布函数，直接执行 Processor，**不是**真实 Celery/Redis 联调。

本版 16 项自动化测试全部通过（原有 10 项 + 新增 6 项 Redis 缓存测试），详见 `TEST_REPORT.md`。缓存测试使用内存 Redis 替身，直接统计任务查询函数调用次数并模拟 TTL。原版浏览器隔离测试通过，前端代码在本版未修改。本次环境没有真实 Redis、Celery、MySQL，依赖 redis 安装未成功；实际联调需在本地运行 `python -m scripts.cache_smoke` 和 `python scripts/smoke.py`。不要把测试替身当成真实服务测试。

## 6. 设计边界（面试时实话实说）

- 为精简而使用 SQLAlchemy 同步 Session + FastAPI `def` 路由（线程池），不照搬原 FBA 的异步 ORM。没有 Alembic，`create_all` 只适用于初次建表。
- RBAC 为单用户单角色、角色多权限，内置 admin/member 两个角色；没有动态角色编辑、刷新 Token、登出撤销、密码找回。JWT 只包含身份，权限每次从数据库加载。
- `queued` 表示等待或正在执行，不额外维护易卡死的 `running` 状态。任务 ID 与执行 ID 分离。Worker 允许重复计算，但只允许当前执行 ID 成功写入一次终态与事件，不保证外部副作用 exactly-once。
- DB 与 Broker 不是同一个事务。先提交 DB 再发消息，发布失败返回 503 并保留 `queued`，允许手动再次调用 run，使用相同执行 ID。数据库暂时不可用时 Celery 有限重试，超过次数可能仍为 queued；本项目未实现 Outbox 或自动补偿扫描。
- Redis 同时用于 Broker 和任务详情旁路缓存，结果的权威来源仍是数据库。先提交 DB 再删除缓存是最终一致性方案，极端并发读写或 Redis 删除失败可能产生短时旧缓存，由 TTL 限制；未实现严格一致性、延迟双删、分布式锁、布隆过滤器。不同数据库环境不要共用同一个 Redis 缓存 DB。中间件不记录请求体、密码、Token。当前没有生产级限流、HTTPS、密钥轮换或安全审计；仅用于本地学习和作品展示。
- 项目采用真实文本统计，不是 LLM/Agent 平台。可在未来替换处理函数，但涉及外部副作用时需要额外幂等设计。

## 7. 学习与简历

阅读 `INTERVIEW.md` 的六条核心源码路线及 Redis 缓存补充，自己运行一遍网页 Demo、Swagger 和真实 Worker，然后尝试不看代码新增一个接口。建议把项目称作「参考 FBA 架构实现的异步任务管理后端」，不要称为独立发明 FBA 或已上线的商业项目。

参考来源：[FBA master 的 Service 示例](https://github.com/fastapi-practices/fastapi-best-architecture/blob/master/backend/app/admin/service/dept_service.py)、[CRUD 示例](https://github.com/fastapi-practices/fastapi-best-architecture/blob/master/backend/app/admin/crud/crud_dept.py)、[Celery 官方任务文档](https://docs.celeryq.dev/en/stable/userguide/tasks.html)。本项目代码为独立的教学实现。
