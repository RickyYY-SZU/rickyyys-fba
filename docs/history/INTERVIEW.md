# 六个核心知识点 + Redis 缓存 · 源码路线与面试复习

只学习六个核心知识点和已学过的 Redis 缓存；不需要先阅读全部 Python 文件。建议边跑项目边读，每次只跟一条调用链。

| 顺序 | 看代码 | 必须能独立解释 / 操作 |
|---|---|---|
| 1 三层架构 | `app/main.py` → `app/api/tasks.py:create` → `app/service/tasks.py:create` → `app/crud/tasks.py:create` | 修改任务标题接口；为什么 API 不直接写 SQL |
| 2 数据库事务 | `app/service/tasks.py:create` → `app/crud/tasks.py:add_event` | `with db.begin()` 何时提交、回滚；运行 `python -m pytest -q -k atomic_rollback` |
| 3 JWT | `app/api/users.py:login` → `app/service/users.py:login` → `app/core/security.py` → `app/api/deps.py:current_user` | 401；JWT 签名不是加密；密码盐和哈希；过期 Token |
| 4 RBAC | `app/bootstrap.py` → `app/models.py` → `app/crud/users.py:get_access` → `app/api/deps.py:require_permission` → `app/service/tasks.py:_visible` | 权限检查与资源归属检查的区别；Alice 访问他人任务为何是 404 |
| 5 中间件 | `app/core/middleware.py:request_log` → `app/main.py` | 请求进入/返回、Request ID、耗时、错误兜底；在 Swagger 响应头找到 ID |
| 6 Celery | `app/service/tasks.py:run` → `publish` → `app/worker.py:analyze_task` → `app/service/processor.py:process_task` | 202、Redis Broker、独立 Worker、ACK、重试与幂等；运行真实 smoke 脚本 |

| Redis 补充 | `app/service/tasks.py:get` → `app/core/cache.py` → `app/crud/tasks.py:get` | Cache Aside、空值与 TTL；运行 `python -m pytest -q -k cache_penetration` |

## 高频面试追问与参考回答

**1. 为什么使用三层架构？** API 只负责参数接收和返回，Service 负责业务判断和事务边界，CRUD 负责 SQL 和持久化，不在 CRUD 内自行 commit。这样一段业务能复用多个 CRUD 操作并统一提交。

**2. 怎么证明事务生效？** 创建 Task 时先 flush 得到 ID，然后写 TaskEvent。测试故意让 add_event 抛异常，断言数据库中任务和事件都没有新增。flush 不是 commit，失败会回滚。

**3. JWT 如何认证？** 登录验证带随机盐的 PBKDF2 密码哈希，签发包含 sub、iat、exp 的 HS256 Token。请求中验证签名和过期时间，再加载用户。JWT 不是加密，不能把密码写到 payload；本项目没有刷新及撤销功能。

**4. RBAC 能防止所有越权吗？** 不能。角色权限判断用户能否执行某种操作；资源归属判断能否操作具体记录。我们用用户角色表关系及 `require_permission` 做前者，用 owner_id 条件和 `task:all` 做后者，普通用户无法读取、修改或触发他人的任务。

**5. 中间件的作用？** 对请求统一生成 Request ID、统计耗时、记录状态码；不用每个接口复制日志代码。业务异常使用 AppError 处理，未预期错误记录日志并返回通用 500，不泄露堆栈和敏感信息。

**6. 为什么用 Celery？** 将可异步完成的任务交给独立 Worker，API 返回 202，用户查询数据库状态。普通查询不经过队列。

**7. 消息重复怎么办？** 任务 ID 标识业务记录，执行 ID 标识某次执行。同一执行的消息可能重复消费，数据库条件更新限制只有当前执行 ID 且状态为 queued 才能写入终态，结果与事件原子提交。计算可能执行多次，外部副作用需要额外幂等措施。

**8. 数据库提交了但消息没发出去呢？** 本项目保留 queued，API 返回 503，允许再次调用 run，以原执行 ID 重发。不宣称数据库与 Redis 原子提交。生产级可增加 transactional outbox、投递扫描和告警，本项目为精简故意不实现。

**9. 如果 Worker 崩溃？** 使用晚 ACK、worker lost 重投配置和数据库条件更新。数据库操作错误最多自动重试三次，若仍失败可能保留 queued，需人工重新投递。不能保证任何故障都不会丢任务。

**10. 如何防止缓存穿透？** 详情接口先查 Redis，缓存未命中查数据库。不存在则存 `null` 60 秒，后续相同 ID 直接 404；存在则缓存 JSON 120 秒。权限判断仍执行，越权不能写空值。测试连续五次请求不存在任务，任务查询函数只调用一次；TTL 到期再查询。大量随机不存在 ID 仍可能穿透，不能声称完全防御。

**11. 数据库和 Redis 如何保持一致？** 采用 Cache Aside，创建、更新、逻辑删除、提交任务、Worker 终态提交成功后删除对应缓存；回滚不删除。排队中的任务不缓存。Redis 故障时普通 CRUD 回退数据库，失效失败和并发回填可能产生短时旧数据，TTL 限制其生命周期，不承诺强一致。

## 简历表述参考（自己完成运行和修改之后再使用）

**异步任务管理后端（个人项目）**｜FastAPI、SQLAlchemy、MySQL、Redis、Celery、JWT

- 参考 FBA 设计 API / Service / CRUD 三层架构，实现任务创建、查询、更新、逻辑删除及事件记录；通过事务保证任务和事件数据一致性。
- 实现 JWT 认证和数据库驱动的 RBAC 权限校验，结合资源归属约束防止跨用户越权；通过中间件统一记录请求 ID 与耗时。
- 使用 Celery 与 Redis 分离后台任务执行和 HTTP 请求，通过执行 ID 和条件更新避免重复写入结果，设计发布失败后的可重投流程；编写自动化测试覆盖事务回滚、越权和重复消费。

- 任务详情使用 Redis Cache Aside 缓存，结合 TTL 和空值缓存减少热点及不存在 ID 的重复任务表查询；数据库事务提交后删除缓存，保留资源权限校验。

只有在自己验证相应功能后再写入简历；不要虚构 QPS、用户数、生产上线或独立开发经历。
