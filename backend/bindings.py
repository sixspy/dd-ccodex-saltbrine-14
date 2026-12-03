"""延迟绑定当前 SaltbrineStore，避免 import 时钉死错误库路径。"""
from __future__ import annotations

from typing import Optional

from backend.store import SaltbrineStore, get_store


class StoreBindingMixin:
    def __init__(self, store: Optional[SaltbrineStore] = None) -> None:
        self._store_override = store

    @property
    def store(self) -> SaltbrineStore:
        if self._store_override is not None:
            return self._store_override
        return get_store()