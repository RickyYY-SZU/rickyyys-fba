# 交付验证报告

实际执行：`python -m pytest -q`，结果 `9 passed in 4.08s`（Python 3.13.5，FastAPI 0.128.2，SQLAlchemy 2.0.50，PyJWT 2.13.0）。另执行 `python -m compileall -q app tests scripts`，无语法错误。

| 测试 | 结果 |
|---|---|
| JWT 登录、无效/过期 Token、密码哈希 | PASS |
| RBAC 与跨用户资源权限 | PASS |
| 任务 CRUD 与事件记录 | PASS |
| 事务异常回滚 | PASS |
| 模拟消息发布、重复消费幂等性 | PASS |
| 模拟发布失败及重新投递 | PASS |
| 失败任务重新执行、旧执行 ID 拦截 | PASS |
| 请求中间件与参数验证 | PASS |
| 两线程模拟同一消息并发执行，只写一次终态 | PASS |

边界：测试使用临时 SQLite 和发布函数替身，直接调用实际任务处理逻辑。环境未安装 Celery、PyMySQL，也没有可用 Docker / MySQL / Redis 服务；尝试安装依赖未成功，因此没有完成真实 Broker、Celery Worker、MySQL 联调。交付代码已编译检查，但不等于运行过真实 Worker。解压后按照 README 启动服务，执行 `python scripts/smoke.py` 完成真实链路验证。没有进行生产安全审计或压力测试。

## 网页 Demo 增量验证

实际执行 `python -m pytest -q`：**10 passed in 4.36s**（原有 9 项 + 静态页面和 API 路由共存测试）；`node --check app/static/app.js` 与 Python compileall 均通过。

另用 Chromium / Playwright 对实际 HTML、CSS、JS 做交互验证：错误密码、正常登录、创建任务、提交执行、轮询结果、事件显示、修改名称、管理员创建普通用户、退出切换用户、资源隔离、删除、390px 窄屏页面无横向溢出，未发现未捕获 JS 异常。由于当前浏览器环境禁止直接访问本地 HTTP，浏览器测试将 fetch 转接到 FastAPI TestClient，使用临时 SQLite，并以延迟调用实际 Processor 的方式替代消息发布。未验证真实浏览器网络传输及 Redis/Celery/MySQL 联调，需在本地按 README 完成。预览截图来自该隔离浏览器测试，并非生产运行截图。


## Redis 缓存增量验证（本版）

实际执行 `python -m pytest -q`：**16 passed in 6.22s**。新增 6 项：

| 测试 | 结果 |
|---|---|
| 同一不存在任务连续五次查询，只调用一次真实任务 DAO；空值 TTL 过期后重新查询 | PASS |
| 正常数据缓存、TTL、冷热缓存越权校验、不污染共享空值 | PASS |
| 创建（清除预先缓存的空值）、更新、删除后缓存失效 | PASS |
| 提交异步任务与 Worker 终态后缓存失效，排队中不缓存 | PASS |
| Redis 不可用时 CRUD 回退数据库 | PASS |
| 数据库事务回滚后原有缓存不被删除 | PASS |

测试运行真实 FastAPI 与 SQLite，Redis 由内存替身模拟 get/set/delete/TTL；Celery 仍由原发布替身和实际 Processor 验证。未安装 redis-py（尝试安装未成功），无 Redis/MySQL/Docker 服务，未做真实 Redis 网络联调、真实 Celery Worker 联调或压测。本版未重新做浏览器交互测试，前端资源未修改。新增 `python -m scripts.cache_smoke` 可在本地验证真实 Redis 连接、TTL、缓存更新和重复 404；原 smoke 脚本用于验证 Worker。缓存不提供强一致性或全量随机 ID 攻击防护。
