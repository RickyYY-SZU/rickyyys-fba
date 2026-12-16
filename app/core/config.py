from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', extra='ignore')

    database_url: str = 'sqlite:///./fba_oj.db'
    celery_broker_url: str = 'redis://127.0.0.1:6380/0'
    redis_cache_url: str = 'redis://127.0.0.1:6380/1'
    task_cache_ttl: int = Field(default=120, ge=1, le=3600)
    task_empty_ttl: int = Field(default=60, ge=1, le=300)
    task_cache_ttl_jitter_pct: int = Field(default=10, ge=0, le=30)
    # Optional. Enable only when cold-miss DB amplification is measured as a problem.
    task_cache_lock_enabled: bool = False
    task_cache_lock_ttl_ms: int = Field(default=2000, ge=100, le=30000)
    task_cache_lock_wait_ms: int = Field(default=300, ge=0, le=5000)
    task_cache_enabled: bool = True
    task_cache_namespace: str = "fba-oj-v2"
    benchmark_sql_metrics: bool = False
    oj_catalog_path: str = "data/oj_problems.json"
    oj_judge_url: str = "http://127.0.0.1:8091"
    oj_judge_token: str = ""
    jwt_secret: str
    jwt_expire_minutes: int = Field(default=60, ge=1, le=1440)

    @field_validator('jwt_secret')
    @classmethod
    def validate_secret(cls, value: str) -> str:
        if len(value.encode()) < 32 or value.startswith('CHANGE_ME'):
            raise ValueError('请设置随机 JWT_SECRET（至少32字节）')
        return value


settings = Settings()
