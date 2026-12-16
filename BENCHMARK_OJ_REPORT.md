# Online Judge 实测与性能报告

> 本报告只记录 2026-12-16 在本机真实运行产生的数据。旧 `docs/history/` 中的短文实验数据没有用于本报告。

## 1. 结论与数据边界

已在隔离的 `fba_oj` Compose 项目、真实 MySQL 8.4、Redis 7.4、Celery 5.7、独立 Docker Judge 和真实 Chrome 浏览器上完成联调与实验。缓存开启后，在真实 APPS train 题目 `apps-train-1604` 的 16 并发、每轮 500 请求对照中：

- 热点详情 QPS 提升 **26.7%**，平均延迟降低 **21.0%**，P99 降低 **23.9%**。
- 不存在 ID 的空值防穿透场景 QPS 提升 **33.9%**，平均延迟降低 **25.3%**。
- 80% 热点 + 20% 无效 ID 混合负载 QPS 提升 **30.8%**，P99 降低 **26.1%**。
- 每请求的 `tasks` 表 SELECT 从 1 次降为 0 次（**100%**）；包含 JWT/RBAC 的全部 API SELECT 从 3 次降为 2 次（**33.3%**）。
- 实测错误率均为 **0%**，缓存命中率在开启后为 **100%**。

**APPS 数据边界：** Hugging Face 入口仍不可达后，改从 APPS 官方仓库 README 指向的 Berkeley 原始压缩包下载，得到 446,695,050 字节官方归档；随后导入 100 道 stdin/stdout 兼容候选题，共 996 个用例。100 道候选题均带 1–3 个官方参考解，经真实 Docker Judge 共执行 132 次解答尝试，**81 道 AC、19 道未接受**，没有基础设施异常。性能复测使用这 81 题子集中的真实提交 #46。该验证是本地有界裁判的适用性筛选，不是官方 APPS 分数，也不会公开分发原始 APPS 题目、答案或测试。

## 2. 环境和一致性控制

机器的完整快照见 `results/environment.json`：

| 项目 | 实测值 |
|---|---|
| 主机 | Windows 11 Pro，Intel i5-12400F，31.8 GB RAM |
| WSL | WSL2，Linux 6.18.58.1，Python 3.12.16 |
| MySQL | 8.4.13，独立卷 `fba_oj_mysql_data` |
| Redis | 7.4.12，独立卷 `fba_oj_redis_data`，DB0 Broker / DB1 Cache |
| Celery | 5.7.0，prefork concurrency=2 |
| API | 1 个 Uvicorn 进程，127.0.0.1:8000 |
| Judge | 独立 HTTP 进程，concurrency=2，127.0.0.1:8091，Linux/WSL |
| 判题镜像 | `python:3.12-slim`；WSL Docker Engine 实际镜像 ID `sha256:f4a31709...` |
| Docker | Windows Engine 29.9.3 运行数据服务；WSL Engine 26.1.3 运行沙箱 |

初始实测发现 Windows Docker Engine 已有判题镜像，而 WSL 命令行连接的是另一套较旧 Engine，导致首轮 Docker 测试返回 125。将同一镜像导出并加载到 WSL Engine 后，全部沙箱测试通过；这属于环境差异，判题代码未跳过或放宽测试。

缓存开关对比仅切换 `TASK_CACHE_ENABLED` 并重启 API，数据、账号、并发数、请求数、warmup 与轮数保持一致。压测前后不并行运行其他压测。

## 3. 指标口径

- **QPS**：当前轮成功发出的全部 HTTP 请求数除以客户端墙钟耗时；**成功 QPS** 只计无错误请求。
- **平均延迟 / P95 / P99**：每个 HTTP 请求从客户端发起至完整响应；P95/P99 使用 nearest-rank。
- **错误率**：超时、连接错误或非预期状态码。空值模式预期 404，因此 404 不算错误；热点模式预期 200。
- **缓存命中率**：API 响应头 `X-Cache-Status` 中正向或负向命中数除以真实缓存查询数。Redis `keyspace_hits` 同时保存在原始 JSON 中作交叉验证。
- **SQL 次数**：仅统计 API 请求内 SELECT，不含 Worker SQL、Redis、数据库内部操作。`X-SQL-Selects` 含 JWT/RBAC，`X-Task-Selects` 只计 `FROM tasks`。
- **内存**：Redis `INFO memory` 与 DB1 `DBSIZE`。Redis 的 `used_memory` 是整个进程值，含 DB0 Broker 和基础开销，不是单条缓存对象大小。
- **异步完成 QPS**：从首批提交开始至最后一个终态被客户端观察，完成作业数除以该墙钟时间。它与提交接口 QPS 分开汇报。

## 4. 自编题缓存开关基线（16 并发）

此组是在 APPS 尚未下载时完成的对照，继续保留用于说明相同实现跨题目类型表现稳定。每轮 500 请求、3 轮、预热 30 次，取三轮均值。原始文件位于 `results/cache/{hot,missing,mixed}_{on,off}_c16_*`。

| 负载 | 缓存 | QPS | 成功 QPS | 平均 ms | P95 ms | P99 ms | 错误率 | 命中率 | API SELECT | tasks SELECT |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 热点 100% | 关 | 225.494 | 225.494 | 70.284 | 95.501 | 111.858 | 0% | 0% | 1500 | 500 |
| 热点 100% | 开 | 309.981 | 309.981 | 51.153 | 70.866 | 81.264 | 0% | 100% | 1000 | 0 |
| 无效 ID 100% | 关 | 230.157 | 230.157 | 68.970 | 96.501 | 109.136 | 0% | 0% | 1500 | 500 |
| 无效 ID 100% | 开 | 329.964 | 329.964 | 48.071 | 65.937 | 73.823 | 0% | 100% | 1000 | 0 |
| 80% 热点 + 20% 无效 | 关 | 220.984 | 220.984 | 72.066 | 103.469 | 123.833 | 0% | 0% | 1500 | 500 |
| 80% 热点 + 20% 无效 | 开 | 319.864 | 319.864 | 49.528 | 69.713 | 79.139 | 0% | 100% | 1000 | 0 |

绝对提升：

| 负载 | QPS 提升 | 平均延迟下降 | P95 下降 | P99 下降 | tasks SELECT 下降 |
|---|---:|---:|---:|---:|---:|
| 热点 | +37.5% | 27.2% | 25.8% | 27.4% | 100% |
| 无效 ID | +43.4% | 30.3% | 31.7% | 32.4% | 100% |
| 混合 | +44.7% | 31.3% | 32.6% | 36.1% | 100% |

缓存命中后仍需查询用户、角色和权限，所以全部 API SELECT 只下降 33.3%，而不是 100%。这是实际统计，未把鉴权 SQL 排除在总 SQL 之外。

### 4.1 APPS 真实题目缓存复测

APPS 官方数据导入并筛选出 81 道可接受题后，使用 `apps-train-1604` 的真实完成提交 #46（6/6 AC）重新执行完全相同的 16 并发、500 请求、3 轮、预热 30 配置。API、Worker、Judge 启动时使用同一个 `data/raw/apps_verified.json` catalog。原始文件：`results/apps_benchmark/cache/apps_{hot,missing,mixed}_{on,off}_c16_*`。

| APPS 负载 | 缓存 | QPS | 成功 QPS | 平均 ms | P95 ms | P99 ms | 错误率 | 命中率 | API SELECT | tasks SELECT |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 热点 100% | 关 | 234.461 | 234.461 | 67.530 | 92.649 | 111.696 | 0% | 0% | 1500 | 500 |
| 热点 100% | 开 | 297.067 | 297.067 | 53.365 | 75.345 | 84.974 | 0% | 100% | 1000 | 0 |
| 无效 ID 100% | 关 | 229.969 | 229.969 | 68.990 | 97.924 | 113.020 | 0% | 0% | 1500 | 500 |
| 无效 ID 100% | 开 | 308.025 | 308.025 | 51.518 | 71.293 | 83.021 | 0% | 100% | 1000 | 0 |
| 80% 热点 + 20% 无效 | 关 | 232.733 | 232.733 | 68.075 | 93.121 | 109.668 | 0% | 0% | 1500 | 500 |
| 80% 热点 + 20% 无效 | 开 | 304.339 | 304.339 | 52.073 | 73.051 | 81.059 | 0% | 100% | 1000 | 0 |

| APPS 负载 | QPS 提升 | 平均延迟下降 | P95 下降 | P99 下降 | tasks SELECT 下降 |
|---|---:|---:|---:|---:|---:|
| 热点 | +26.7% | 21.0% | 18.7% | 23.9% | 100% |
| 无效 ID | +33.9% | 25.3% | 27.2% | 26.5% | 100% |
| 混合 | +30.8% | 23.5% | 21.6% | 26.1% | 100% |

APPS 复测的缓存开启轮中，Redis `used_memory` 为 1,954,992–2,060,840 bytes，`used_memory_rss` 为 9,740,288 bytes，DB1 最大 2 个 key；命中率仍为 100%、错误率 0%、无淘汰。绝对性能低于自编 A+B，因为响应中的 APPS 题面/代码/结果载荷更大，但优化方向和 SQL 降幅一致。

## 5. 并发梯度

1/8/32/64 并发为每轮 300 请求、2 轮、预热 20；16 并发引用上面的 500×3 正式轮。原始文件 `results/cache/hot_{off,on}_c*_grad_*`（16 并发为该组 c16 文件）。

| 并发 | 缓存关 QPS | 缓存开 QPS | QPS 提升 | 关 平均/P95/P99 ms | 开 平均/P95/P99 ms | 错误率 |
|---:|---:|---:|---:|---|---|---:|
| 1 | 193.88 | 248.47 | +28.2% | 5.13 / 6.32 / 7.17 | 4.00 / 5.02 / 5.57 | 0% / 0% |
| 8 | 232.32 | 301.65 | +29.8% | 34.24 / 52.50 / 60.49 | 26.37 / 35.98 / 48.58 | 0% / 0% |
| 16 | 225.49 | 309.98 | +37.5% | 70.28 / 95.50 / 111.86 | 51.15 / 70.87 / 81.26 | 0% / 0% |
| 32 | 251.55 | 280.34 | +11.4% | 123.05 / 154.94 / 183.85 | 110.68 / 143.14 / 153.93 | 0% / 0% |
| 64 | 234.63 | 294.26 | +25.4% | 252.19 / 366.44 / 403.88 | 201.55 / 263.29 / 294.72 | 0% / 0% |

QPS 在高并发趋于平台，延迟随排队增加；32/64 并发仍没有错误。不同轮负载大小略有差别（16 并发每轮 500，其余 300），因此只比较同一并发下的开/关，不把不同并发 QPS 当精确容量曲线。

## 6. 命中率、内存与 SQL

7 组开启缓存的正式轮中：

- HTTP 缓存命中率：热点、空值、混合均为 100%；Redis `keyspace_hits/keyspace_misses` 增量与响应头一致。
- Redis DB1 key 数：热点/空值各 1 条，混合 2 条，最大 `DBSIZE=2`。
- Redis `used_memory` 观测范围：1,809,200–2,321,064 bytes（约 1.81–2.32 MB）。
- Redis `used_memory_rss` 观测范围：10,002,432–10,002,432 bytes（约 10.00 MB）。
- `expired_keys` 增量在核心轮为 0；无淘汰（`evicted_keys=0`）。
- 6 组、每组 3 轮、每轮 500 请求的正式核心对照共 9,000 次请求；缓存关产生 13,500 次 API SELECT，开启产生 9,000 次；其中 `tasks` SELECT 分别为 4,500 与 0。

这些内存是实际本地小规模数据，只能说明该数据集下的常驻开销；未据此外推大规模缓存容量。

## 7. 随机 TTL 与互斥锁评估

### 7.1 随机 TTL 防雪崩

实现为只在原 TTL 上增加 0–10% 抖动，保证配置的最小 TTL 不缩短。对 4 条真实完成记录写入 Redis 后读取 `TTL`：

| 配置 | 实际 TTL | 极差 |
|---|---|---:|
| jitter=0 | 120, 120, 120, 120 秒 | 0 秒 |
| jitter=10% | 129, 131, 132, 132 秒 | 3 秒 |

原始文件：`results/cache_controls/ttl_jitter0.json`、`ttl_jitter10.json`。4 条样本足以验证真实 TTL 被分散，但不足以量化长期雪崩概率；该功能成本低、保持最小 TTL，保留为默认开启。

### 7.2 互斥锁防击穿

每轮先删除真实完成提交的缓存键，再让 64 请求同时冷读；3 轮均值：

| 配置 | QPS | 平均 ms | P95 ms | P99 ms | tasks SELECT/轮 |
|---|---:|---:|---:|---:|---:|
| 锁关闭 | 237.28 | 233.45 | 261.65 | 264.55 | 2.67 |
| 锁开启 | 262.09 | 207.79 | 236.06 | 241.28 | 1.00 |

开启后本轮 QPS +10.5%、平均延迟 -11.0%、P99 -8.8%、`tasks` SELECT -62.5%。原因是当前 MySQL 查询很快，请求到达时序让无锁重复查询只有 1–5 次，收益有轮次波动；锁对更慢数据库的价值会更高。代码保留该可选能力，但基于当前实测，默认关闭，避免给常态热路径增加额外 Redis 命令。

原始请求行：`results/cache_controls/stampede_lock_{on,off}_c64_requests.csv`。

## 8. Redis 故障降级与恢复

先完成提交 #1，再实际停止 `fba_oj-redis-1`：

- 连续两次 GET #1 均返回 200，响应头 `X-Cache-Status=error`，每请求 `tasks SELECT=1`，从 MySQL 成功回源；耗时分别 20.26 ms、12.95 ms。
- 两个不存在的 ID 均返回预期 404；Redis 不可用时不能写入空值缓存。
- 新提交 #2 先落 MySQL，HTTP 仍返回原 ID 与 `queued`，`dispatch_confirmed=false`；Broker 连接等待约 6.84 秒后明确降级，没有返回伪造成功。
- 重启 Redis 并健康检查通过后，对原 ID #2 调用 retry：85.16 ms 内确认投递，约 2.18 秒后 AC；事件仍为一次 `created → queued → succeeded`。

原始文件：`results/reliability/redis_outage_probe.json`、`redis_recovery_retry.json`。

## 9. 并发提交与异步判题吞吐

每次并发提交 12 个真实 A+B 解答，每个提交经 3 个独立 Docker 用例，Worker=2、Judge=2。无预热。

| 提交并发 | HTTP QPS | 平均 ms | P95 ms | P99 ms | 提交错误率 | 终态/总数 | 完成 QPS（端到端） | AC | 基础设施失败 |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 4 | 66.46 | 55.25 | 67.08 | 67.08 | 0% | 12/12 | 1.102 | 12 | 0 |
| 8 | 81.27 | 77.15 | 104.43 | 104.43 | 0% | 12/12 | 1.100 | 12 | 0 |
| 16 | 90.32 | 109.29 | 125.10 | 125.10 | 0% | 12/12 | 1.107 | 12 | 0 |

HTTP 提交只持久化并投递，因此可达到 66–90 QPS；真正 Judge 受 2 个并发槽与每个提交 3 次容器启动约束，端到端约 1.10 作业/秒。两种 QPS 不可混为同一指标。原始文件：`results/submit/submit_c{4,8,16}_*`。

## 10. 正确性、隔离、重复消费和权限

- 自编题库 8/8 在真实 Docker Judge 中由参考解全部通过，共 3–4 个用例/题；见 `results/demo_catalog_validation.json`。这不是 APPS 成绩。
- APPS 官方归档解压出 5,000 个 train 题目目录，导入前 100 道 stdin/stdout 兼容候选题，共 996 个用例；132 次真实参考解尝试得到 81 道 AC、19 道未接受，基础设施异常 0。见 `results/apps_validation.json`、`results/apps_validation_summary.json`。
- 将 catalog 切换为同一份 81 题子集后，真实提交 #46（`apps-train-1604`）经 API → Redis → Celery → Judge → Docker → MySQL 完成，6/6 AC，事件完整，耗时约 4.12 秒。见 `results/apps_smoke_oj.json`。
- Docker 实测 14 项通过，覆盖 AC/WA/RE/TLE/OLE、UID 65534、无网络、只读根文件系统、可写受限 tmpfs、CapEff=0、NoNewPrivs=1、无 Docker socket/宿主挂载、256 MiB 分配受内存限制、线程爆炸受 PID 限制、超时后容器清理。
- 对提交 #44 同时发送 4 个重复 retry：4 个请求都确认投递，但 MySQL 只有一个 `succeeded` 终态事件，完整事件数为 created=1、queued=1、succeeded=1。实现允许重复计算，不宣称 exactly-once。
- 账号 A 提交 #44 后，账号 B 查详情、查事件、retry 均为 404，B 的历史列表为空；A 可查详情和历史，管理员可通过 ID 查看。详见 `results/reliability/reliability_audit_final.json`。
- API、MySQL、Redis 三处对 #44 的 status/result/owner 一致，缓存探针为 `hit`。
- 在真实 MySQL InnoDB 上插入 Task 与 TaskEvent 后主动抛错，事务回滚后两项计数分别保持 43/43 与 129/129，没有半提交记录。

## 11. 浏览器联调

真实 Chrome 159、1440×1000 完成登录、题库加载、选题、提交、轮询 AC、历史列表和详情查看。最终审计：8 道题、提交 #43 为 AC 3/3、事件完整，控制台错误 0、页面异常 0、失败请求 0、4xx/5xx 资源 0。

- `results/screenshots/01-problem-library.png`
- `results/screenshots/02-accepted-submission.png`
- `results/screenshots/03-history-detail.png`
- 机器可读记录：`results/browser_audit.json`

联调时发现 `/favicon.ico` 产生浏览器 404，已增加无内容 favicon 响应并在下一轮确认控制台零错误。失败轮截图保存在 `results/diagnostics/`。

## 12. 原始文件索引

- `results/cache/*_summary.json`：每轮 QPS、分位数、错误、缓存结果、Redis 前后快照、SQL。
- `results/cache/*_requests.csv`：每个 HTTP 请求的延迟、状态、缓存结果和 SQL 头。
- `results/apps_benchmark/cache/*`：真实 APPS 提交 #46 的缓存开关逐轮 JSON 和逐请求 CSV。
- `results/apps_download_official.json`、`results/apps_validation.json`、`results/apps_validation_summary.json`、`results/apps_smoke_oj.json`：APPS 官方归档、100 题筛选、81 题通过及端到端验证证据。
- `results/submit/*`：并发提交逐请求 CSV、汇总与逐 ID 终态。
- `results/cache_controls/*`：锁与 TTL 对照。
- `results/reliability/*`：Redis 故障恢复、重复消费、权限、缓存一致性、事务回滚。
- `results/smoke_oj_baseline.json`、`results/demo_catalog_validation.json`：真实链路冒烟与真实沙箱验证。
- `results/pytest_full.txt`、`results/pytest_docker.txt`：测试原始输出。
- `results/environment.json`、`results/apps_download_attempt.txt`：环境与 APPS 获取阻塞证据。
- `results/diagnostics/*`：实现问题首轮失败数据；保留但不作为优化后正式成绩。

## 13. 可用于简历的 STAR 亮点

1. **S**：OJ 详情查询在热点与无效 ID 场景反复访问 MySQL，并存在空值穿透风险。**T**：在保证鉴权与缓存一致性的前提下降低数据库压力。**A**：实现 Cache-Aside、正/负缓存、资源归属校验和可观测响应头，并在真实 APPS 题、MySQL/Redis 上做 16 并发对照。**R**：热点 QPS 提升 26.7%、平均延迟下降 21.0%，混合 QPS 提升 30.8%，`tasks` SELECT 下降 100%，总 API SELECT 下降 33.3%。
2. **S**：重复投递、Redis 中断可能导致重复结果或状态不明。**T**：保证同一 dispatch 只落一次终态并支持恢复。**A**：使用条件更新、持久化原 dispatch ID、终态唯一事件和缓存主动失效；实际停机 Redis 后再恢复。**R**：4 个并发重复消息只产生 1 个 succeeded 事件；Redis 中断时查询回源 MySQL、提交不丢 ID，恢复后原 ID 重试约 2.2 秒 AC。
3. **S**：集中提交时同步 Docker 判题会阻塞 HTTP。**T**：实现提交与判题解耦，并选择不夸大性能的指标。**A**：Celery 晚确认、Worker/Judge 并发对齐、每用例独立受限容器，分别测提交 QPS 与端到端完成 QPS。**R**：真实链路完成 36/36 提交、36/36 AC；HTTP 提交达 90.3 QPS，2 并发 Docker Judge 端到端稳定约 1.10 作业/秒。
4. **S**：缓存击穿、同步过期和 Redis 故障需要可量化取舍。**T**：评估锁、TTL 抖动与降级，而不是只增加配置。**A**：实现可选互斥锁和只增加不缩短的 TTL 抖动，记录命中率、内存、SQL 与故障行为。**R**：64 并发冷读时 `tasks SELECT` 从平均 2.67 降到 1、QPS +10.5%；TTL 极差由 0 增至 3 秒；根据实测将锁默认关闭、抖动默认开启。

## 14. 已知不足

- APPS 已导入 100 道候选并实测 81 道适用，但 19 道在本项目固定输出比较与执行边界下未接受；这些题应继续人工审查，不能计入可用题集。当前没有对 APPS 全部 5,000 train 题或 test split 执行批量验证，81/100 也不是官方 APPS 分数。
- 单机 2C Worker/Judge 的数据不能外推到集群；Docker 沙箱仍是本地教学隔离，不是面向公网多租户的生产安全边界。
- 重复消费只保证终态事件唯一，不保证昂贵判题只运行一次；若需要可声明 claim/lease。
- Cache-Aside 的 DB 提交与 Redis 失效之间仍存在极小窗口，只能由短 TTL 限制，不是强一致。
- 无线上真实 APPS 分布、无故障注入下的长期 soak 和高内存容量测试。
