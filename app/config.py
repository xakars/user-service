from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file='.env',
        env_file_encoding='utf-8',
        case_sensitive=False,
        extra='ignore',
    )

    # Application
    APP_ENV: str = "development"
    LOG_LEVEL: str = "INFO"
    SERVICE_NAME: str = "user-service"
    # Дублировать логи в файл (всегда JSON) — локально его читает Alloy
    # из ../observability. В k8s не задаётся: Alloy читает stdout подов.
    LOG_FILE: str | None = None

    # Database
    DATABASE_URL: str
    DATABASE_POOL_SIZE: int = 20
    DATABASE_MAX_OVERFLOW: int = 10
    DATABASE_POOL_TIMEOUT: int = 30

    # Security
    JWT_SECRET_KEY: str
    JWT_PUB_KEY: str
    JWT_ALGORITHM: str = "ES256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    JWT_REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # Internal API (вызовы от других сервисов, например safar-tour).
    # Не задан — /internal/* отключены.
    INTERNAL_API_KEY: str | None = None

    # Сотрудники (админка). Access короче, чем у покупателей: снятая роль
    # перестаёт действовать не позже чем через это время.
    STAFF_ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    STAFF_INVITATION_EXPIRE_HOURS: int = 72
    STAFF_PASSWORD_RESET_EXPIRE_MINUTES: int = 60
    # Две вкладки админки одновременно обновляют сессию одним refresh-токеном.
    # Повтор в этом окне — гонка, а не кража: отвечаем 409 без новых токенов и не
    # отзываем сессию, пока в ней есть действующий токен.
    STAFF_REFRESH_REUSE_GRACE_SECONDS: int = 30
    # Адрес админки: туда ведут ссылки из приглашений и сброса пароля сотрудников.
    ADMIN_URL: str = "http://localhost:3001"

    # Email
    EMAIL_VERIFY_TOKEN_EXPIRE_HOURS: int = 24
    EMAIL_RESEND_COOLDOWN_SECONDS: int = 60
    MAIL_FROM: str = "Safar <no-reply@safar.local>"
    SMTP_HOST: str = "localhost"
    SMTP_PORT: int = 1025
    SMTP_USERNAME: str | None = None
    SMTP_PASSWORD: str | None = None
    SMTP_STARTTLS: bool = False
    SMTP_TIMEOUT: int = 10

    # Monitoring
    ENABLE_METRICS: bool = True
    METRICS_ENDPOINT: str = "/metrics"
    ENABLE_TRACING: bool = False
    TRACING_SAMPLE_RATE: float = 0.1
    # OTLP gRPC приёмник (Grafana Alloy, otelcol.receiver.otlp)
    OTLP_ENDPOINT: str = "http://localhost:4317"


@lru_cache
def get_settings() -> Settings:
    return Settings()
