"""Настройки сервиса из переменных окружения."""

import os
from dataclasses import dataclass, field


def _keys(value):
    return frozenset(k.strip() for k in value.split(",") if k.strip())


@dataclass(frozen=True)
class Settings:
    # Детектор в формате module:function, тот же контракт, что у evaluation.predict.
    # По умолчанию гибридный (нужна natasha); без неё: baseline.regex_detector:detect.
    detector: str = "hybrid.detector:detect"
    # stub: локальная заглушка вместо нейросети; openai: совместимый с OpenAI сервер.
    upstream: str = "stub"
    upstream_base_url: str = "https://api.openai.com/v1"
    # Мастер-ключ сервиса для доступа к модели. Клиенты его не видят.
    upstream_api_key: str = ""
    upstream_timeout_seconds: float = 60.0
    # Токены клиентов. Пустой набор: режим разработки, принимается любой токен.
    client_keys: frozenset = field(default_factory=frozenset)
    mapping_ttl_seconds: int = 900
    max_sessions: int = 10_000
    # restore: вернуть исходные данные на место; masked: отдать текст с масками.
    default_mode: str = "restore"

    @classmethod
    def from_env(cls):
        env = os.environ
        return cls(
            detector=env.get("KALITKA_DETECTOR", cls.detector),
            upstream=env.get("KALITKA_UPSTREAM", cls.upstream),
            upstream_base_url=env.get("KALITKA_UPSTREAM_BASE_URL", cls.upstream_base_url).rstrip("/"),
            upstream_api_key=env.get("KALITKA_UPSTREAM_API_KEY", ""),
            upstream_timeout_seconds=float(env.get("KALITKA_UPSTREAM_TIMEOUT_SECONDS", cls.upstream_timeout_seconds)),
            client_keys=_keys(env.get("KALITKA_CLIENT_KEYS", "")),
            mapping_ttl_seconds=int(env.get("KALITKA_MAPPING_TTL_SECONDS", cls.mapping_ttl_seconds)),
            max_sessions=int(env.get("KALITKA_MAX_SESSIONS", cls.max_sessions)),
            default_mode=env.get("KALITKA_DEFAULT_MODE", cls.default_mode),
        )
