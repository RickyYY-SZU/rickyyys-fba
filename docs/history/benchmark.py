"""Reproduce the Redis cache experiments reported in BENCHMARK_REPORT.md.

The script expects an empty, dedicated MySQL database whose name ends with
``_bench``. It downloads the public UCI SMS Spam Collection when no local
dataset is provided, starts isolated FastAPI modes, runs the HTTP benchmarks,
and writes the raw measurements as JSON.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import math
import os
import re
import secrets
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from urllib.request import Request, urlopen

import httpx


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
sys.dont_write_bytecode = True

DATASET_URL = (
    "https://archive.ics.uci.edu/static/public/228/"
    "sms+spam+collection.zip"
)
MISSING_TASK_ID = 50_000_001
SERVER_PORTS = (18101, 18102, 18103, 18104, 18105, 18106)


def configure_environment(
    database_url: str,
    redis_url: str,
    jwt_secret: str | None = None,
) -> None:
    os.environ["DATABASE_URL"] = database_url
    os.environ["REDIS_CACHE_URL"] = redis_url
    os.environ["CELERY_BROKER_URL"] = "redis://127.0.0.1:6380/3"
    os.environ["JWT_SECRET"] = jwt_secret or os.environ.get(
        "JWT_SECRET", "benchmark-only-secret-" + "x" * 48
    )
    os.environ["TASK_CACHE_TTL"] = "120"
    os.environ["TASK_EMPTY_TTL"] = "60"
    os.environ["JWT_EXPIRE_MINUTES"] = "60"
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"


def percentile(sorted_values: list[float], fraction: float) -> float:
    if not sorted_values:
        return 0.0
    rank = max(1, math.ceil(fraction * len(sorted_values)))
    return sorted_values[min(rank - 1, len(sorted_values) - 1)]


def load_dataset(dataset_path: Path | None) -> tuple[list[str], list[str]]:
    if dataset_path is not None:
        raw = dataset_path.read_bytes()
    else:
        request = Request(
            DATASET_URL,
            headers={"User-Agent": "rickyyys-fba-benchmark/1.0"},
        )
        with urlopen(request, timeout=120) as response:
            archive = response.read()
        with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
            candidates = [
                name
                for name in bundle.namelist()
                if Path(name).name == "SMSSpamCollection"
            ]
            if len(candidates) != 1:
                raise RuntimeError(
                    "Downloaded archive does not contain one "
                    "SMSSpamCollection file"
                )
            raw = bundle.read(candidates[0])

    labels: list[str] = []
    texts: list[str] = []
    for raw_line in raw.decode("utf-8-sig", errors="replace").splitlines():
        if not raw_line:
            continue
        label, text = raw_line.split("\t", 1)
        labels.append(label)
        texts.append(text)
    if len(texts) != 5574:
        raise RuntimeError(f"Expected 5,574 dataset rows, got {len(texts)}")
    return labels, texts


def check_benchmark_database(database_url: str) -> None:
    from sqlalchemy.engine import make_url

    database = make_url(database_url).database or ""
    if not database.endswith("_bench"):
        raise RuntimeError(
            "Refusing to load benchmark rows into a database whose name "
            f"does not end with '_bench': {database!r}"
        )


def check_benchmark_redis(redis_url: str) -> None:
    from urllib.parse import urlparse

    path = urlparse(redis_url).path.lstrip("/")
    database = int(path or "0")
    if database == 0:
        raise RuntimeError(
            "Refusing to flush Redis DB 0. Set the URL to a dedicated "
            "nonzero DB, such as redis://127.0.0.1:6380/2."
        )


def prepare_database(
    database_url: str,
    labels: list[str],
    texts: list[str],
    admin_username: str,
    admin_password: str,
) -> dict:
    check_benchmark_database(database_url)

    from sqlalchemy import func, insert, select

    from app.bootstrap import initialize
    from app.core.database import SessionLocal
    from app.models import Task, User

    initialize(admin_password, username=admin_username)
    with SessionLocal() as db:
        existing = db.scalar(select(func.count()).select_from(Task))
        if existing:
            raise RuntimeError(
                "Benchmark database already contains tasks. Recreate the "
                "dedicated *_bench database before rerunning."
            )
        admin_id = db.scalar(
            select(User.id).where(User.username == admin_username)
        )
        if admin_id is None:
            raise RuntimeError("Benchmark admin was not initialized")

        now = datetime.now(timezone.utc).replace(tzinfo=None)
        rows = [
            {
                "owner_id": admin_id,
                "title": f"sms-{index:04d}-{labels[index - 1]}",
                "text": texts[index - 1],
                "status": "created",
                "dispatch_id": None,
                "result": None,
                "deleted": False,
                "created_at": now,
                "updated_at": now,
            }
            for index in range(1, len(texts) + 1)
        ]
        db.execute(insert(Task), rows)
        db.commit()

    lengths = [len(text) for text in texts]
    sorted_lengths = sorted(lengths)
    median_length = percentile(sorted_lengths, 0.5)
    hot_index = min(
        range(len(texts)),
        key=lambda index: abs(lengths[index] - median_length),
    )
    return {
        "rows": len(texts),
        "hot_task_id": hot_index + 1,
        "hot_task_chars": lengths[hot_index],
        "text_chars": {
            "min": min(lengths),
            "average": round(statistics.mean(lengths), 2),
            "p50": percentile(sorted_lengths, 0.5),
            "p95": percentile(sorted_lengths, 0.95),
            "max": max(lengths),
        },
        "ham": labels.count("ham"),
        "spam": labels.count("spam"),
    }


def serve(mode: str, port: int) -> None:
    import uvicorn
    from sqlalchemy import event
    from starlette.responses import JSONResponse

    from app.core import cache
    from app.core.database import engine
    from app.main import app

    def noop(*args, **kwargs):
        return None

    if mode == "direct":
        cache.read_task = lambda task_id: None
        cache.save_task = noop
        cache.save_empty = noop
        cache.invalidate_task = noop
    elif mode in ("cache", "negative_cache"):
        pass
    elif mode == "no_negative_cache":
        cache.save_empty = noop
    else:
        raise ValueError(f"Unknown benchmark mode: {mode}")

    lock = threading.Lock()
    counters = {"select_total": 0, "select_tasks": 0}
    task_select = re.compile(r"\bfrom\s+`?tasks`?(?:\s|$)")

    @event.listens_for(engine, "before_cursor_execute")
    def count_sql(conn, cursor, statement, parameters, context, executemany):
        normalized = " ".join(statement.lower().split())
        is_select = normalized.startswith("select ") or normalized.startswith(
            "with "
        )
        if not is_select:
            return
        with lock:
            counters["select_total"] += 1
            if task_select.search(normalized):
                counters["select_tasks"] += 1

    @app.middleware("http")
    async def benchmark_control(request, call_next):
        if request.url.path == "/__bench/stats" and request.method == "GET":
            with lock:
                return JSONResponse({"mode": mode, **counters})
        if request.url.path == "/__bench/reset" and request.method == "POST":
            with lock:
                counters["select_total"] = 0
                counters["select_tasks"] = 0
            return JSONResponse({"ok": True})
        return await call_next(request)

    uvicorn.run(
        app,
        host="127.0.0.1",
        port=port,
        access_log=False,
        log_level="warning",
        workers=1,
    )


def start_server(
    mode: str,
    port: int,
    temp_dir: Path,
    child_env: dict[str, str],
) -> tuple[subprocess.Popen, object]:
    log_path = temp_dir / f"server-{mode}.log"
    log = log_path.open("w", encoding="utf-8")
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    process = subprocess.Popen(
        [
            sys.executable,
            str(Path(__file__).resolve()),
            "--serve",
            mode,
            "--port",
            str(port),
        ],
        cwd=PROJECT_ROOT,
        env=child_env,
        stdout=log,
        stderr=subprocess.STDOUT,
        creationflags=creation_flags,
    )
    base = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if process.poll() is not None:
            log.close()
            raise RuntimeError(
                f"Benchmark server {mode} exited early:\n"
                f"{log_path.read_text(encoding='utf-8', errors='replace')}"
            )
        try:
            response = httpx.get(f"{base}/health", timeout=1)
            if response.status_code == 200:
                return process, log
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    process.kill()
    log.close()
    raise RuntimeError(f"Benchmark server {mode} did not become ready")


def stop_server(process: subprocess.Popen, log) -> None:
    try:
        if os.name == "nt":
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.run(
                [
                    "taskkill.exe",
                    "/PID",
                    str(process.pid),
                    "/T",
                    "/F",
                ],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creation_flags,
            )
            process.wait(timeout=8)
        else:
            process.terminate()
            process.wait(timeout=8)
    except (subprocess.TimeoutExpired, OSError):
        process.kill()
        process.wait(timeout=8)
    finally:
        log.close()


async def warm_requests(
    base: str,
    token: str,
    task_id: int,
    expected_status: int,
    count: int,
    concurrency: int,
) -> None:
    headers = {"Authorization": f"Bearer {token}"}
    limits = httpx.Limits(
        max_connections=concurrency,
        max_keepalive_connections=concurrency,
    )
    async with httpx.AsyncClient(
        base_url=base,
        headers=headers,
        limits=limits,
        timeout=15,
    ) as client:
        semaphore = asyncio.Semaphore(concurrency)

        async def one():
            async with semaphore:
                response = await client.get(f"/api/v1/tasks/{task_id}")
                if response.status_code != expected_status:
                    raise RuntimeError(
                        f"Warmup returned {response.status_code}, "
                        f"expected {expected_status}"
                    )

        await asyncio.gather(*(one() for _ in range(count)))


async def load_requests(
    base: str,
    token: str,
    task_id: int,
    expected_status: int,
    concurrency: int,
    duration: float,
) -> dict:
    headers = {"Authorization": f"Bearer {token}"}
    limits = httpx.Limits(
        max_connections=concurrency,
        max_keepalive_connections=concurrency,
    )
    latencies_ms: list[float] = []
    statuses: dict[str, int] = {}
    completion_times: list[float] = []
    errors: list[str] = []
    ready = asyncio.Event()
    common_start = 0.0
    deadline = 0.0

    async with httpx.AsyncClient(
        base_url=base,
        headers=headers,
        limits=limits,
        timeout=20,
    ) as client:

        async def worker():
            nonlocal common_start, deadline
            await ready.wait()
            while time.perf_counter() < deadline:
                started = time.perf_counter()
                try:
                    response = await client.get(f"/api/v1/tasks/{task_id}")
                    finished = time.perf_counter()
                    key = str(response.status_code)
                    statuses[key] = statuses.get(key, 0) + 1
                    if response.status_code != expected_status:
                        errors.append(
                            f"status={response.status_code} "
                            f"body={response.text[:120]}"
                        )
                    latencies_ms.append((finished - started) * 1000)
                    completion_times.append(finished)
                except Exception as exc:
                    finished = time.perf_counter()
                    errors.append(f"{type(exc).__name__}: {exc}")
                    latencies_ms.append((finished - started) * 1000)
                    completion_times.append(finished)

        workers = [
            asyncio.create_task(worker()) for _ in range(concurrency)
        ]
        await asyncio.sleep(0.1)
        common_start = time.perf_counter()
        deadline = common_start + duration
        ready.set()
        await asyncio.gather(*workers)

    elapsed = max(completion_times) - common_start
    ordered = sorted(latencies_ms)
    return {
        "requests": len(latencies_ms),
        "errors": len(errors),
        "error_sample": errors[:3],
        "elapsed_s": round(elapsed, 4),
        "qps": round(len(latencies_ms) / elapsed, 2),
        "avg_ms": round(statistics.mean(latencies_ms), 3),
        "p50_ms": round(percentile(ordered, 0.50), 3),
        "p95_ms": round(percentile(ordered, 0.95), 3),
        "p99_ms": round(percentile(ordered, 0.99), 3),
        "statuses": statuses,
    }


def create_token(base: str, username: str, admin_password: str) -> str:
    response = httpx.post(
        f"{base}/api/v1/auth/login",
        json={"username": username, "password": admin_password},
        timeout=15,
    )
    response.raise_for_status()
    return response.json()["access_token"]


def reset_stats(base: str) -> None:
    response = httpx.post(f"{base}/__bench/reset", timeout=10)
    response.raise_for_status()


def get_stats(base: str) -> dict:
    response = httpx.get(f"{base}/__bench/stats", timeout=10)
    response.raise_for_status()
    return response.json()


async def run_mode(
    *,
    mode: str,
    port: int,
    task_id: int,
    expected_status: int,
    concurrency: int,
    duration: float,
    repeats: int,
    warmup_count: int,
    redis_client,
    admin_username: str,
    admin_password: str,
    temp_dir: Path,
    child_env: dict[str, str],
) -> list[dict]:
    process, log = start_server(mode, port, temp_dir, child_env)
    base = f"http://127.0.0.1:{port}"
    trials: list[dict] = []
    try:
        token = create_token(base, admin_username, admin_password)
        for repeat in range(1, repeats + 1):
            redis_client.flushdb()
            await warm_requests(
                base,
                token,
                task_id,
                expected_status,
                warmup_count,
                concurrency=max(1, min(8, concurrency)),
            )
            reset_stats(base)
            measured = await load_requests(
                base,
                token,
                task_id,
                expected_status,
                concurrency,
                duration,
            )
            if measured["errors"]:
                raise RuntimeError(
                    f"{mode} repeat {repeat} produced "
                    f"{measured['errors']} errors: "
                    f"{measured['error_sample']}"
                )
            stats = get_stats(base)
            requests = measured["requests"]
            measured.update(
                {
                    "mode": mode,
                    "repeat": repeat,
                    "select_total": stats["select_total"],
                    "select_tasks": stats["select_tasks"],
                    "task_select_per_request": round(
                        stats["select_tasks"] / requests, 4
                    ),
                    "total_select_per_request": round(
                        stats["select_total"] / requests, 4
                    ),
                }
            )
            trials.append(measured)
            print(
                json.dumps(
                    {
                        "mode": mode,
                        "task_id": task_id,
                        "concurrency": concurrency,
                        "repeat": repeat,
                        "qps": measured["qps"],
                        "avg_ms": measured["avg_ms"],
                        "p95_ms": measured["p95_ms"],
                        "select_tasks": stats["select_tasks"],
                        "requests": requests,
                    }
                ),
                flush=True,
            )
    finally:
        stop_server(process, log)
    return trials


def summarize(trials: list[dict]) -> dict:
    keys = [
        "qps",
        "avg_ms",
        "p50_ms",
        "p95_ms",
        "p99_ms",
        "task_select_per_request",
        "total_select_per_request",
    ]
    summary = {
        "repeats": len(trials),
        "requests": sum(item["requests"] for item in trials),
        "errors": sum(item["errors"] for item in trials),
    }
    for key in keys:
        values = [item[key] for item in trials]
        summary[key] = {
            "mean": round(statistics.mean(values), 4),
            "min": round(min(values), 4),
            "max": round(max(values), 4),
            "stdev": (
                round(statistics.stdev(values), 4)
                if len(values) > 1
                else 0.0
            ),
        }
    return summary


def package_version(package: str) -> str | None:
    try:
        return version(package)
    except PackageNotFoundError:
        return None


async def run_benchmarks(
    args,
    meta: dict,
    redis_client,
    admin_username: str,
    admin_password: str,
    temp_dir: Path,
    child_env: dict[str, str],
) -> dict:
    specs = [
        {
            "name": "hot_latency",
            "task_id": meta["hot_task_id"],
            "expected_status": 200,
            "concurrency": 1,
            "duration": args.latency_seconds,
            "repeats": args.repeats,
            "warmup_count": 100,
            "modes": [
                ("direct", SERVER_PORTS[0]),
                ("cache", SERVER_PORTS[1]),
            ],
        },
        {
            "name": "hot_throughput",
            "task_id": meta["hot_task_id"],
            "expected_status": 200,
            "concurrency": args.throughput_concurrency,
            "duration": args.throughput_seconds,
            "repeats": args.repeats,
            "warmup_count": 300,
            "modes": [
                ("direct", SERVER_PORTS[2]),
                ("cache", SERVER_PORTS[3]),
            ],
        },
        {
            "name": "penetration",
            "task_id": MISSING_TASK_ID,
            "expected_status": 404,
            "concurrency": args.penetration_concurrency,
            "duration": args.penetration_seconds,
            "repeats": args.repeats,
            "warmup_count": 200,
            "modes": [
                ("no_negative_cache", SERVER_PORTS[4]),
                ("negative_cache", SERVER_PORTS[5]),
            ],
        },
    ]

    output = {
        "metadata": {
            "started_at_utc": datetime.now(timezone.utc).isoformat(),
            "python": sys.version.split()[0],
            "platform": sys.platform,
            "cpu_count": os.cpu_count(),
            "packages": {
                name: package_version(name)
                for name in (
                    "fastapi",
                    "uvicorn",
                    "sqlalchemy",
                    "pymysql",
                    "redis",
                    "httpx",
                )
            },
        },
        "dataset": meta,
        "experiments": {},
    }

    for spec in specs:
        modes_output = {}
        for mode, port in spec["modes"]:
            print(
                f"START experiment={spec['name']} mode={mode} "
                f"concurrency={spec['concurrency']} "
                f"duration={spec['duration']}s",
                flush=True,
            )
            trials = await run_mode(
                mode=mode,
                port=port,
                task_id=spec["task_id"],
                expected_status=spec["expected_status"],
                concurrency=spec["concurrency"],
                duration=spec["duration"],
                repeats=spec["repeats"],
                warmup_count=spec["warmup_count"],
                redis_client=redis_client,
                admin_username=admin_username,
                admin_password=admin_password,
                temp_dir=temp_dir,
                child_env=child_env,
            )
            modes_output[mode] = {
                "trials": trials,
                "summary": summarize(trials),
            }
        output["experiments"][spec["name"]] = {
            "task_id": spec["task_id"],
            "expected_status": spec["expected_status"],
            "concurrency": spec["concurrency"],
            "duration_s": spec["duration"],
            "repeats": spec["repeats"],
            "modes": modes_output,
        }

    output["metadata"]["finished_at_utc"] = (
        datetime.now(timezone.utc).isoformat()
    )
    return output


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run rickyyyys-fba Redis cache benchmarks.",
    )
    parser.add_argument("--serve", choices=("direct", "cache",
                                            "no_negative_cache",
                                            "negative_cache"))
    parser.add_argument("--port", type=int)
    parser.add_argument(
        "--database-url",
        default=os.environ.get(
            "DATABASE_URL",
            "mysql+pymysql://fba:fba_local_password@127.0.0.1:3307/"
            "fba_bench?charset=utf8mb4",
        ),
    )
    parser.add_argument(
        "--redis-url",
        default=os.environ.get(
            "BENCHMARK_REDIS_URL", "redis://127.0.0.1:6380/2"
        ),
    )
    parser.add_argument("--dataset", type=Path)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("benchmark-results.json"),
    )
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--latency-seconds", type=float, default=6.0)
    parser.add_argument("--throughput-seconds", type=float, default=12.0)
    parser.add_argument("--throughput-concurrency", type=int, default=16)
    parser.add_argument("--penetration-seconds", type=float, default=6.0)
    parser.add_argument("--penetration-concurrency", type=int, default=16)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.serve:
        if args.port is None:
            raise SystemExit("--port is required with --serve")
        serve(args.serve, args.port)
        return
    if args.repeats < 1:
        raise SystemExit("--repeats must be at least 1")

    admin_username = "bench_" + secrets.token_hex(6)
    admin_password = "BenchAdmin_" + secrets.token_urlsafe(18) + "!9"
    jwt_secret = secrets.token_hex(48)
    configure_environment(args.database_url, args.redis_url, jwt_secret)
    check_benchmark_redis(args.redis_url)

    import redis

    labels, texts = load_dataset(args.dataset)
    meta = prepare_database(
        args.database_url,
        labels,
        texts,
        admin_username,
        admin_password,
    )
    redis_client = redis.Redis.from_url(args.redis_url, decode_responses=True)
    if not redis_client.ping():
        raise RuntimeError("Redis benchmark database is unreachable")
    redis_client.flushdb()

    child_env = os.environ.copy()
    with tempfile.TemporaryDirectory(
        prefix="rickyyys-fba-benchmark-"
    ) as temp_name:
        result = asyncio.run(
            run_benchmarks(
                args,
                meta,
                redis_client,
                admin_username,
                admin_password,
                Path(temp_name),
                child_env,
            )
        )

    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Wrote benchmark results to {args.output}")


if __name__ == "__main__":
    main()
