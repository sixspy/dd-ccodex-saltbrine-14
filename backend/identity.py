"""登录与会话身份。"""
from __future__ import annotations

import hashlib
import secrets
import time
from dataclasses import dataclass
from typing import Dict, Optional

from backend.bindings import StoreBindingMixin
from backend.store import SaltbrineStore

_SESSION_TTL_SEC = 8 * 3600
_active_sessions: Dict[str, "SessionTicket"] = {}


def hash_password(plain: str) -> str:
    digest = hashlib.sha256(plain.encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def verify_password(plain: str, stored: str) -> bool:
    if stored.startswith("sha256:"):
        return stored == hash_password(plain)
    return stored == plain


@dataclass
class OperatorProfile:
    id: int
    username: str
    role: str
    display_name: str


@dataclass
class SessionTicket:
    token: str
    operator: OperatorProfile
    issued_at: float
    expires_at: float

    def alive(self) -> bool:
        return time.time() < self.expires_at


class IdentityService(StoreBindingMixin):
    def __init__(self, store: Optional[SaltbrineStore] = None) -> None:
        super().__init__(store)

    def authenticate(self, username: str, password: str) -> Optional[SessionTicket]:
        row = self.store.fetch_one(
            """
            SELECT id, username, password_hash, role, display_name, active
            FROM sb_operator WHERE username=? COLLATE NOCASE
            """,
            (username,),
        )
        if not row or not row["active"]:
            return None
        if not verify_password(password, row["password_hash"]):
            return None
        profile = OperatorProfile(
            id=row["id"],
            username=row["username"],
            role=row["role"],
            display_name=row["display_name"],
        )
        token = secrets.token_urlsafe(32)
        now = time.time()
        ticket = SessionTicket(
            token=token,
            operator=profile,
            issued_at=now,
            expires_at=now + _SESSION_TTL_SEC,
        )
        _active_sessions[token] = ticket
        self.store.audit("login", "operator", profile.id, profile.username, {"role": profile.role})
        return ticket

    def resolve_token(self, token: Optional[str]) -> Optional[SessionTicket]:
        if not token:
            return None
        ticket = _active_sessions.get(token)
        if not ticket:
            return None
        if not ticket.alive():
            _active_sessions.pop(token, None)
            return None
        return ticket

    def logout(self, token: str) -> None:
        ticket = _active_sessions.pop(token, None)
        if ticket:
            self.store.audit("logout", "operator", ticket.operator.id, ticket.operator.username, {})

    def require_writer(self, ticket: Optional[SessionTicket]) -> OperatorProfile:
        if not ticket:
            raise PermissionError("未登录")
        if ticket.operator.role != "writer":
            raise PermissionError("只读账号禁止写入")
        return ticket.operator

    def require_any(self, ticket: Optional[SessionTicket]) -> OperatorProfile:
        if not ticket:
            raise PermissionError("未登录")
        return ticket.operator

    def clear_sessions_for_tests(self) -> None:
        _active_sessions.clear()