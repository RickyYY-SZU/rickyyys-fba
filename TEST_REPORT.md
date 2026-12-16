# 本次交付验证报告

验证日期：2026-12-16。下列结果来自本轮真实运行；旧历史实验未计入。

## 已通过

### 自动化测试

- `python -m pytest -q`：**31 passed, 14 skipped**。14 个跳过项是显式 opt-in 的 Docker 测试，不是失败。
- `RUN_DOCKER_JUDGE_TESTS=1 python -m pytest tests/test_docker_judge.py -q`：**14 passed**。
- Docker 用例覆盖 AC、WA、RE、TLE、OLE、非 root UID 65534、无网络、只读根文件系统、受限可写 tmpfs、零 capabilities、NoNewPrivs、无 Docker socket/宿主挂载、内存限制、PID 限制和超时容器清理。
- 新增缓存回归：TTL 抖动边界、冷缺失合并、同步端点返回 `X-Cache-Status` 不回传丢失。
- 原始输出：`results/pytest_full.txt`、`results/pytest_docker.txt`。

### 真实服务与链路

- 使用全新 Compose project `fba_oj`、独立 MySQL/Redis 卷、WSL Python 3.12、真实 Docker 判题。
- 真实 `HTTP → Redis Broker → Celery → Judge HTTP → Docker → MySQL → Redis Cache` 冒烟：提交 #1，3/3 AC，事件 `created/queued/succeeded`，观察耗时约 3.06 秒。见 `results/smoke_oj_baseline.json`。
- 自编题库 8/8 在真实沙箱中用参考解通过，共 25 个用例；不是 APPS 成绩。见 `results/demo_catalog_validation.json`。
- APPS 官方 Berkeley 归档已下载并解压出 5,000 个 train 题目目录；导入 100 道 stdin/stdout 兼容候选题，共 996 个用例。132 次官方参考解尝试得到 **81 道 AC、19 道未接受**，无基础设施错误；81 题子集已用于 API、Worker、Judge 同一 catalog 的端到端验证。
- APPS `apps-train-1604` 真实提交 #46 完成 6/6 AC，事件为 `created/queued/succeeded`，耗时约 4.12 秒。见 `results/apps_smoke_oj.json`。
- 异步集中提交共 36 个真实提交、108 次用例容器执行，36/36 AC、0 基础设施失败。原始文件在 `results/submit/`。

### 性能与缓存

- 热点、无效 ID、80/20 混合负载均完成缓存关/开对照、三轮重复和逐请求 CSV 保存。
- 16 并发 500 请求：热点 QPS +37.5%，无效 ID +43.4%，混合 +44.7%；错误率均为 0%，开启后命中率 100%。
- 使用真实 APPS 提交 #46 复测同一配置：热点 QPS +26.7%、平均延迟 -21.0%，无效 ID QPS +33.9%，混合 QPS +30.8%；命中率 100%、错误率 0%、`tasks` SELECT -100%。原始文件在 `results/apps_benchmark/cache/`。
- 完成 1/8/16/32/64 并发热点梯度。
- 互斥锁与 TTL 抖动完成真实 Redis 对照；综合考虑后锁保留为可选默认关闭，TTL 抖动默认开启。
- 完整数字和计算方法见 `BENCHMARK_OJ_REPORT.md` 及 `results/cache/`、`results/cache_controls/`。

### 故障、一致性与权限

- 实际停止 Redis：已完成详情从 MySQL 回源返回 200；新提交先落库并返回 `dispatch_confirmed=false`；恢复后原 ID 重试确认并 AC。
- 对同一提交并发发送 4 次重复 retry：终态事件只有 1 次 `succeeded`，总事件仍为 created=1、queued=1、succeeded=1。
- 双普通账号交叉访问详情、事件、retry 均为 404，历史列表不泄露；管理员可按 ID 查看。
- API、MySQL、Redis 的终态 status/result/owner 一致。
- 真实 InnoDB 双写后主动抛错，Task 与 TaskEvent 计数均回滚。
- 原始记录：`results/reliability/`。

### 浏览器联调

- Chrome 159 真实完成登录、题库、选题、提交、轮询 AC、历史列表和详情查看。
- 最终审计控制台错误 0、页面异常 0、失败请求 0、4xx/5xx 资源 0。
- 截图：`results/screenshots/01-problem-library.png`、`02-accepted-submission.png`、`03-history-detail.png`。
- 机器可读结果：`results/browser_audit.json`。

## 本轮发现并修复

1. `X-Cache-Status` 最初始终为 `none`：缓存结果写在 ContextVar 中，FastAPI 同步端点线程的 set 不会回传异步中间件。改为共享每请求可变统计字典，并新增回归测试。
2. 浏览器真实访问产生 `/favicon.ico` 404。增加无内容 favicon 响应，下一轮浏览器审计确认零错误。
3. 增加可选 Redis 互斥锁和只增加、不缩短 TTL 的抖动，并做真实对照；根据结果锁默认关闭、抖动默认开启。
4. 压测脚本补充 HTTP 缓存结果、逐轮 Redis 命中/内存快照、SQL 总数与 tasks 数、异步终态与完成 QPS，避免用提交 QPS 冒充判题吞吐。
5. 首次 Docker 测试全部退出 125，原因是 Windows Docker 与 WSL Docker 是两套 Engine。把相同镜像加载到 WSL Engine 后，14 项真实隔离测试全部通过。

失败轮和诊断数据保存在 `results/diagnostics/`，未混入正式数值。

## 未完成项与环境限制

- APPS 已成功从官方 Berkeley 归档导入并实测 100 道客户端 I/O 兼容候选题，但其中 19 道在当前严格输出比较/执行边界下未接受，应人工审查或排除；81 道通过是本项目适用性筛选，不是官方 APPS 分数。当前未批量验证全部 5,000 道 train 或 test split。
- 已知不足：重复消息允许重复计算昂贵 Docker 判题，只保证终态数据库更新与终态事件唯一；缓存仍是 Cache-Aside，不是强一致；本地 Docker 沙箱不是公网多租户生产级隔离；未做长时间 soak、Redis Cluster 或大规模 APPS 分布测试。
- 未推送 GitHub，未删除旧历史数据。
