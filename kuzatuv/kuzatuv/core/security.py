"""Безопасность MVP (раздел 6.4, 10 ТЗ).

* ``Authorization: Bearer <token>``; токены из env сопоставлены ролям ``inspector`` и ``admin``.
  Роли не иерархичны: решение по делу принимает только ``inspector`` (ЗРУ-1115, раздел 2),
  утверждение правил — только ``admin``.
* ``hash_phone(raw)`` = HMAC-SHA256(PHONE_HMAC_SECRET, «998XXXXXXXXX») — телефон в открытом виде
  нигде, кроме сырого текста поста, не хранится.
* ``mask_phone(raw)`` -> ``+998 90 ***-**-12`` — для экранов и API-ответов.

Использование в роутере модуля::

    from kuzatuv.core.security import InspectorDep, Principal

    @router.post("/v1/cases/{case_id}/decision")
    async def decide(case_id: int, principal: InspectorDep, session: SessionDep): ...

Все роутеры модулей подключаются в api/main.py с ``Depends(require_auth)`` — любой эндпоинт,
кроме /health и /docs, без токена отвечает 401.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from kuzatuv.core.config import get_settings


class Role(StrEnum):
    inspector = "inspector"
    admin = "admin"


@dataclass(frozen=True, slots=True)
class Principal:
    """Кто сделал запрос. ``user`` — идентификатор для полей by_user/decided_by/approved_by."""

    user: str
    role: Role


MSG_NO_TOKEN = "Требуется токен авторизации (заголовок Authorization: Bearer <токен>)"
MSG_BAD_TOKEN = "Недействительный токен"
MSG_FORBIDDEN = "Недостаточно прав: требуется роль {roles}"

_bearer = HTTPBearer(auto_error=False, description="Статический токен роли inspector или admin")


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED, detail=detail, headers={"WWW-Authenticate": "Bearer"}
    )


def principal_for_token(token: str) -> Principal | None:
    """Сопоставить токен роли (сравнение за постоянное время). Пустые токены не принимаются."""
    if not token:
        return None
    settings = get_settings()
    found: Principal | None = None
    for role, secret in (
        (Role.inspector, settings.api_token_inspector.get_secret_value()),
        (Role.admin, settings.api_token_admin.get_secret_value()),
    ):
        if secret and hmac.compare_digest(token.encode(), secret.encode()):
            found = Principal(user=role.value, role=role)
    return found


async def require_auth(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    """Любой валидный токен. 401 — нет токена или он неверный."""
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise _unauthorized(MSG_NO_TOKEN)
    principal = principal_for_token(credentials.credentials)
    if principal is None:
        raise _unauthorized(MSG_BAD_TOKEN)
    return principal


def require_role(*roles: Role):
    """Зависимость: токен обязателен (иначе 401) и роль из ``roles`` (иначе 403)."""
    if not roles:
        raise ValueError("require_role: укажите хотя бы одну роль")
    allowed = frozenset(roles)

    async def dependency(principal: Annotated[Principal, Depends(require_auth)]) -> Principal:
        if principal.role not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=MSG_FORBIDDEN.format(roles=" или ".join(sorted(r.value for r in allowed))),
            )
        return principal

    dependency.__name__ = f"require_role_{'_'.join(sorted(r.value for r in allowed))}"
    return dependency


AuthDep = Annotated[Principal, Depends(require_auth)]
InspectorDep = Annotated[Principal, Depends(require_role(Role.inspector))]
AdminDep = Annotated[Principal, Depends(require_role(Role.admin))]


# --------------------------------------------------------------------------- телефоны

#: Телефон Узбекистана в тексте (регулярка из 7.5 ТЗ).
UZ_PHONE_RE = re.compile(r"\+?998[\s\-]?\(?\d{2}\)?[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}")


def normalize_phone(raw: str) -> str:
    """Привести номер к виду ``998XXXXXXXXX`` (12 цифр).

    Принимает ``+998 90 123-45-67``, ``998901234567``, ``(90) 123 45 67`` (9 цифр — без кода страны),
    ``8 90 123 45 67`` (старый внутренний формат). Иначе — ``ValueError``.
    """
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 12 and digits.startswith("998"):
        return digits
    if len(digits) == 9:
        return "998" + digits
    if len(digits) == 10 and digits.startswith("8"):
        return "998" + digits[1:]
    raise ValueError("Некорректный номер телефона Узбекистана")


def hash_phone(raw: str) -> str:
    """HMAC-SHA256(PHONE_HMAC_SECRET, нормализованный номер) в hex (64 символа)."""
    secret = get_settings().phone_hmac_secret.get_secret_value().encode()
    return hmac.new(secret, normalize_phone(raw).encode(), hashlib.sha256).hexdigest()


def mask_phone(raw: str) -> str:
    """``+998 90 ***-**-12``: виден код оператора и две последние цифры."""
    n = normalize_phone(raw)
    return f"+998 {n[3:5]} ***-**-{n[-2:]}"


def mask_phones_in_text(text: str) -> str:
    """Заменить все телефоны UZ в тексте маской (для логов и ответов вне сырого текста поста)."""

    def _sub(match: re.Match[str]) -> str:
        try:
            return mask_phone(match.group(0))
        except ValueError:
            return "***"

    return UZ_PHONE_RE.sub(_sub, text)


#: Номера без кода страны («90 123 45 67», «98.1234567») — в объявлениях их пишут чаще, чем с +998.
_LOCAL_PHONE_RE = re.compile(
    r"(?<![\d$.,])\(?(?:20|33|50|55|7[0-9]|77|88|9[0-9])\)?[\s.\-/]{0,2}\d{3}[\s.\-]?\d{2}[\s.\-]?\d{2}(?![\d$])"
)


def phone_hashes_in_text(text: str) -> set[str]:
    """HMAC всех телефонов UZ в тексте, с кодом страны и без него: сравнить с реестром, не храня номера."""
    found = [m.group(0) for m in UZ_PHONE_RE.finditer(text)]
    found += [m.group(0) for m in _LOCAL_PHONE_RE.finditer(UZ_PHONE_RE.sub(" ", text))]
    out = set()
    for raw in found:
        try:
            out.add(hash_phone(raw))
        except ValueError:
            continue
    return out


def mask_phones_for_display(text: str) -> str:
    """Телефоны людей на экране — только маской (раздел 2 ТЗ). Сырой текст в БД и пакете доказательств не меняется."""
    return _LOCAL_PHONE_RE.sub(
        lambda m: f"{re.sub(r'[^0-9]', '', m.group(0))[:2]} ***-**-**", mask_phones_in_text(text)
    )


_BEARER_RE = re.compile(r"(?i)(bearer\s+)[^\s'\"]+")


def redact(message: str) -> str:
    """Замаскировать телефоны UZ, Bearer-токены и значения секретов из настроек.

    Для логов (``core.logging``) и для всего, что сохраняется вне сырого текста поста
    (например, ``core.outbox.last_error``).
    """
    settings = get_settings()
    out = _BEARER_RE.sub(r"\1***", message)
    for secret in (settings.api_token_inspector, settings.api_token_admin, settings.phone_hmac_secret):
        value = secret.get_secret_value()
        if value and len(value) >= 6:
            out = out.replace(value, "***")
    return mask_phones_in_text(out)


def secure_compare(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())
