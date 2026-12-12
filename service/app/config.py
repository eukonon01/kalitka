"""Настройки сервиса из переменных окружения."""

import os
from dataclasses import dataclass, field


def _keys(value):
    return frozenset(k.strip() for k in value.split(",") if k.strip())


def _flag(value, default=False):
    """Булево значение из переменной окружения: 1/true/yes/on."""
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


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
    # Верхняя граница длины всех текстовых полей запроса. Детектор обрабатывает
    # текст за один проход, и очень большой запрос занимает процесс надолго.
    max_input_chars: int = 200_000
    # Боевой режим: сервис без ключей клиентов и без настоящей модели не стартует.
    # В режиме разработки (false) принимается любой токен и работает заглушка.
    strict: bool = False
    # Страница /demo для наглядной демонстрации. По умолчанию выключена:
    # на стенде её быть не должно. Ключ клиента в неё вводится вручную.
    demo_page: bool = False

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
            max_input_chars=int(env.get("KALITKA_MAX_INPUT_CHARS", cls.max_input_chars)),
            strict=_flag(env.get("KALITKA_STRICT"), cls.strict),
            demo_page=_flag(env.get("KALITKA_DEMO_PAGE"), cls.demo_page),
        )

    def problems(self):
        """Небезопасные сочетания настроек для боевого режима."""
        found = []
        if self.strict and not self.client_keys:
            found.append("KALITKA_CLIENT_KEYS пуст: любой клиент прошёл бы авторизацию")
        if self.strict and self.upstream != "openai":
            found.append("KALITKA_UPSTREAM не openai: заглушка не заменяет настоящую модель")
        if self.strict and self.upstream == "openai" and not self.upstream_api_key:
            found.append("KALITKA_UPSTREAM_API_KEY пуст: модели нечем авторизоваться")
        if self.default_mode not in ("restore", "masked"):
            found.append("KALITKA_DEFAULT_MODE: допустимо restore или masked")
        if self.mapping_ttl_seconds <= 0:
            found.append("KALITKA_MAPPING_TTL_SECONDS должен быть больше нуля")
        if self.max_input_chars <= 0:
            found.append("KALITKA_MAX_INPUT_CHARS должен быть больше нуля")
        return found
