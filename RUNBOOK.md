# 项目运行与复现说明

## 1. 前置条件

- 推荐 Windows 11 + WSL2 Ubuntu，或原生 Linux。
- Python 3.10+；项目实测 Python 3.12.16。
- Docker Engine、Docker Compose v2；本地独立执行需要可用的 Docker daemon。
- 判题镜像：`docker pull python:3.12-slim`。本机曾因 Windows 与 WSL 连接不同 Engine，需要确认 `.venv/bin/python -m scripts.oj_judge` 所用命令行能 `docker image inspect python:3.12-slim`。

不要把 API、Worker 或 Judge 暴露到公网。本项目授权与沙箱只适合本地受信环境。

## 2. 首次启动

在 WSL/Linux 仓库根目录：

```bash
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python -r requirements-dev.txt
cp .env.example .env
```

为 `.env` 的 `JWT_SECRET` 和 `OJ_JUDGE_TOKEN` 各生成独立随机值（至少 32 字符），不要提交 `.env`。

```bash
docker compose -p fba_oj up -d --wait
docker pull python:3.12-slim
.venv/bin/python -m app.bootstrap
```

`bootstrap` 交互创建管理员 `admin`；已有管理员不会被重置。Compose 使用全新的 `fba_oj_mysql_data` 与 `fba_oj_redis_data`，不会挂载旧 `fba-lite-*` 数据卷。

三个终端分别运行：

```bash
.venv/bin/python -m scripts.oj_judge --concurrency 2
```

```bash
.venv/bin/celery -A app.worker:celery_app worker --loglevel=INFO --concurrency=2
```

```bash
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

浏览 `http://127.0.0.1:8000`。`/health` 只表示 HTTP 存活，完整链路用真实 smoke 验证：

```bash
OJ_BENCH_USER=admin OJ_BENCH_PASSWORD='你的管理员密码' \
  .venv/bin/python -m scripts.smoke_oj
```

## 3. 测试

```bash
.venv/bin/python -m pytest -q
RUN_DOCKER_JUDGE_TESTS=1 .venv/bin/python -m pytest tests/test_docker_judge.py -q
.venv/bin/python -m compileall -q app scripts tests
node --check app/static/app.js
```

浏览器联调需要本机 Chrome 与 Python `playwright` 包：

```powershell
$env:OJ_BENCH_PASSWORD='你的管理员密码'
python scripts/browser_audit.py
```

## 4. 缓存与提交压测

只在本地测试环境打开 SQL 响应头：

```dotenv
BENCHMARK_SQL_METRICS=true
```

压测登录可用 `OJ_BENCH_PASSWORD`，也可交互输入。以下是正式实验使用的负载：

```bash
export OJ_BENCH_PASSWORD='管理员密码'
python -m scripts.benchmark_oj --mode hot --ids 1 --concurrency 16 \
  --requests 500 --rounds 3 --warmup 30 --label hot_on_c16 --out results/cache
python -m scripts.benchmark_oj --mode missing --concurrency 16 \
  --requests 500 --rounds 3 --warmup 30 --label missing_on_c16 --out results/cache
python -m scripts.benchmark_oj --mode mixed --ids 1 --concurrency 16 \
  --requests 500 --rounds 3 --warmup 30 --label mixed_on_c16 --out results/cache
```

关闭缓存后重启 API，再以 `hot_off_c16` 等标签重跑。缓存控制实验：

```bash
python -m scripts.benchmark_cache_controls --mode ttl --ids 1 2 3 4 \
  --label ttl_jitter10
python -m scripts.benchmark_cache_controls --mode stampede --ids 1 \
  --concurrency 64 --rounds 3 --label stampede_lock_on_c64
```

集中提交：

```bash
python -m scripts.benchmark_oj --mode submit --concurrency 8 \
  --requests 12 --rounds 1 --label submit_c8 --out results/submit
```

可靠性与权限：

```bash
python -m scripts.audit_oj_reliability --out results/reliability/reliability_audit_final.json
```

## 5. APPS 导入与验证

推荐从 APPS 官方仓库 README 指向的 Berkeley 原始归档下载。压缩包约 446 MB，解压后仅保留 train 目录即可：

```bash
curl -L --fail --retry 3 -o /tmp/APPS.tar.gz \
  https://people.eecs.berkeley.edu/~hendrycks/APPS.tar.gz
mkdir -p data/raw/apps
tar -xzf /tmp/APPS.tar.gz -C data/raw/apps --strip-components=2 APPS/train
.venv/bin/python -m scripts.import_apps data/raw/apps --split train --limit 100
```

也可以使用 Hugging Face streaming：

```bash
.venv/bin/python -m scripts.import_apps hf --split train --limit 100
```

随后用独立 Docker Judge 验证候选参考解。`--workers 2` 应与 Judge 并发槽一致：

```bash
.venv/bin/python -m scripts.verify_catalog \
  --catalog data/apps_problems.json \
  --refs data/raw/apps_reference_solutions.json \
  --accepted-catalog data/raw/apps_verified.json \
  --out results/apps_validation.json \
  --workers 2
```

只把 `verdict=AC` 且通过人工适用性审核的题目用于演示。切换 `OJ_CATALOG_PATH` 后必须同时重启 API 与 Judge；切换到已验证子集前，确认没有使用旧 catalog 的未完成任务。相关文件已被 `.gitignore` 排除，没有把握时不要公开分发。

## 6. 停止

先停止 API、Celery Worker 与 Judge，再：

```bash
docker compose -p fba_oj down
```

该命令不删除命名卷。不要使用 `down -v`，除非已确认可以丢弃本轮实验数据。
