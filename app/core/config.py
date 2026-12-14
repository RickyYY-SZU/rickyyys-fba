from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', extra='ignore')

    database_url: str = 'sqlite:///./fba_lite.db'
    celery_broker_url: str = 'redis://127.0.0.1:6380/0'
    redis_cache_url: str = 'redis://127.0.0.1:6380/1'
    task_cache_ttl: int = Field(default=120, ge=1, le=3600)
    task_empty_ttl: int = Field(default=60, ge=1, le=300)
    jwt_secret: str
    jwt_expire_minutes: int = Field(default=60, ge=1, le=1440)

    @field_validator('jwt_secret')
    @classmethod
    def validate_secret(cls, value: str) -> str:
        if len(value.encode()) < 32 or value.startswith('CHANGE_ME'):
            raise ValueError('请设置随机 JWT_SECRET（至少32字节）')
        return value


settings = Settings()
