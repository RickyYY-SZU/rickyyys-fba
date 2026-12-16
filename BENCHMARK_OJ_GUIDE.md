# OJ 性能评测方案（无预填成绩）

## 准备
在独立本地 MySQL + Redis + Celery + Docker 环境完成 README 启动。记录 CPU/内存/OS、Docker 版本与镜像 digest、Python/MySQL/Redis 版本、API worker 数、Celery 并发、网络、Git commit、题库大小与用例数。保持两组测试配置相同，仅切换缓存开关。不要把旧短信压测当作新版结果。

`.env` 开启 `BENCHMARK_SQL_METRICS=true` 后重启 API，响应包含 X-SQL-Selects、X-Task-Selects。前者统计每次 HTTP 请求中的 SELECT（含 JWT/RBAC），后者统计 FROM tasks 的 SELECT；不含 Worker SQL、其他 SQL 类型或数据库内部操作。只在本地实验启用。用 `python -m scripts.smoke_oj` 生成真实 AC 提交，记录 ID；也可从同账号历史中选若干真实完成记录。确认 missing ID 未被使用。脚本预检会读取 ID/缺失 ID，所以默认是预热测试；冷启动必须单独记录（改脚本跳过预检或使用新 namespace，明确计数边界）。

## A. 缓存开关对照

先设置 `TASK_CACHE_ENABLED=false` 并重启 API；Worker 不参与只读查询实验。执行（把 1 2 3 替换成真实存在的完成提交 ID）：

```bash
python -m scripts.benchmark_oj --mode hot --ids 1 2 3 --concurrency 16 --requests 500 --rounds 3 --warmup 30 --label hot_off_c16
python -m scripts.benchmark_oj --mode missing --concurrency 16 --requests 500 --rounds 3 --warmup 30 --label missing_off_c16
python -m scripts.benchmark_oj --mode mixed --ids 1 2 3 --concurrency 16 --requests 500 --rounds 3 --warmup 30 --label mixed_off_c16
```

再设置 `TASK_CACHE_ENABLED=true`，使用新的 `TASK_CACHE_NAMESPACE`（API 和 Worker 同步更新，重启相关进程），保持数据、账号、并发、请求总数、warmup 与环境相同，分别执行 `hot_on_c16`、`missing_on_c16`、`mixed_on_c16`。注意 TTL 可能在长轮次中过期，需记录和解释；不要人为延长 TTL 只为了提升数字。重复并发 1/8/16/32/64（按机器负载决定上限）。缺失查询预期 404，不算 HTTP 异常；非预期状态、连接错误等计入 error_rate。混合模式为 80% 热点+20% 同一无效 ID，并非真实线上分布。原始每请求 CSV、每轮 JSON 在 results/；报告中区分均值、P95/P99、总 QPS 与成功 QPS。

## B. 并发代码提交与判题完成
```bash
python -m scripts.benchmark_oj --mode submit --concurrency 8 --requests 12 --rounds 1 --label submit_c8
```

仅本地小负载逐步增大。默认 A+B 参考代码；如果改用 APPS，必须提供真实题目 ID 与其正确解答（`--problem`、`--code`）。脚本保存创建接口延迟/QPS/错误率、提交 ID、后续轮询的终态及时间，最长轮询 600 秒；未完成单列，不视作成功。HTTP QPS 不等于实际判题吞吐。依据创建/完成 UTC 时间和负载起止窗口单独计算任务完成吞吐及端到端延迟，并记录 AC/其他 verdict 与基础设施失败数。避免无限排队。同步执行基线如需增加，必须在安全 Docker judge 中完成，不能直接在 API 进程 exec/eval 代码。

## C. 正确性与可靠性
- `RUN_DOCKER_JUDGE_TESTS=1` 验证 AC、WA、RE、TLE、OLE、非 root；另检查网络、只读文件系统、内存/PID 限制、Docker 清理，记录真实容器配置和结果。
- `python -m scripts.verify_catalog` 验证自编题；APPS 按 data/README 导入并逐题验证。不得把最多 10 个用例的子集成绩当作官方 APPS 分数。
- 两个普通账号交叉查询（冷/热缓存）均应 404；重复消息只产生一条终态事件；Broker 故障、Redis 缓存故障和 Judge 故障分别验证重试/回源。注意重复消费可能重复判题，不得宣称 exactly-once。

## D. 生成真实报告
编写 `BENCHMARK_OJ_REPORT.md`：记录所有轮次（包括失败），原始文件路径、测试环境、请求与数据规模、平均值/方差、绝对数值、提升比例、错误率。QPS 提升 = (on-off)/off，延迟下降 = (off-on)/off，百分比乘 100。基线为 0 时不能计算百分比。按请求/场景明确 SQL 统计口径。若结果不提升，原样记录并定位问题。简历仅使用经核验的数据。
