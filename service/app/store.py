"""Таблицы соответствий «маска ↔ исходное значение».

Решение по хранению описано в docs/ADR-001-mapping-storage.md: для первой версии
таблицы живут в памяти процесса. Остальной код работает через MappingStore,
поэтому вариант с отдельным кэшем (Redis/Valkey) подключается без переделки шлюза.
"""

import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class MappingTable:
    """Соответствия одной сессии одного клиента."""

    by_marker: dict = field(default_factory=dict)  # PERSON_1 -> «Анна Петрова»
    by_key: dict = field(default_factory=dict)  # (PERSON, нормализованное значение) -> PERSON_1
    counters: dict = field(default_factory=dict)
    # Формы, в которых маска встретилась в текущем запросе, по порядку:
    # PERSON_1 -> [«Роман Белов», «Р. С. Белов»]. Нужны, чтобы вернуть каждое упоминание как было.
    surfaces: dict = field(default_factory=dict)

    def marker_for(self, label, keys, value):
        """Маска для объекта; keys: все нормализованные варианты значения."""
        for key in keys:
            if (label, key) in self.by_key:
                marker = self.by_key[(label, key)]
                break
        else:
            self.counters[label] = self.counters.get(label, 0) + 1
            marker = f"{label}_{self.counters[label]}"
            self.by_marker[marker] = value
        for key in keys:
            self.by_key.setdefault((label, key), marker)
        return marker

    def original(self, marker, occurrence=0):
        forms = self.surfaces.get(marker)
        if forms:
            return forms[min(occurrence, len(forms) - 1)]
        return self.by_marker.get(marker)

    def wipe(self):
        self.by_marker.clear()
        self.by_key.clear()
        self.counters.clear()
        self.surfaces.clear()


class MappingStore(Protocol):
    def get_or_create(self, tenant: str, session_id: str) -> MappingTable: ...

    def drop(self, tenant: str, session_id: str) -> None: ...


class InMemoryMappingStore:
    """Хранение в памяти процесса со сроком жизни и изоляцией по клиенту.

    Ключ таблицы: (клиент, сессия). Клиент, знающий чужой идентификатор сессии,
    получит свою пустую таблицу, а не чужие данные. Срок жизни продлевается
    при каждом обращении. При переполнении удаляется самая старая сессия.
    """

    def __init__(self, ttl_seconds=900, max_sessions=10_000, clock=time.monotonic):
        self.ttl = ttl_seconds
        self.max_sessions = max_sessions
        self.clock = clock
        self._items = OrderedDict()  # (tenant, session) -> (expires_at, table)
        self._lock = threading.Lock()

    def get_or_create(self, tenant, session_id):
        key = (tenant, session_id)
        with self._lock:
            self._purge_expired()
            item = self._items.pop(key, None)
            table = item[1] if item else MappingTable()
            self._items[key] = (self.clock() + self.ttl, table)
            while len(self._items) > self.max_sessions:
                _, (_, oldest) = self._items.popitem(last=False)
                oldest.wipe()
            return table

    def drop(self, tenant, session_id):
        with self._lock:
            item = self._items.pop((tenant, session_id), None)
            if item:
                item[1].wipe()

    def __len__(self):
        with self._lock:
            self._purge_expired()
            return len(self._items)

    def _purge_expired(self):
        now = self.clock()
        for key in [k for k, (expires_at, _) in self._items.items() if expires_at <= now]:
            self._items.pop(key)[1].wipe()
