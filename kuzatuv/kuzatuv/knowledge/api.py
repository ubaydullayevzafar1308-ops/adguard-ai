"""HTTP API модуля knowledge (раздел 7.3 ТЗ).

Все пути требуют токен (подключение в api/main.py с ``require_auth``). Чтение и правка черновиков —
любая роль (``created_by`` = пользователь токена). Утверждение правил, вывод активного правила из действия
и публикация набора — только ``admin`` (утверждает другой пользователь: ``approved_by ≠ created_by``).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Query, Response, UploadFile, status

from kuzatuv.core.db import SessionDep
from kuzatuv.core.security import AdminDep, AuthDep, Principal, Role

from . import pdf_import, service
from .schemas import (
    DictionaryIn,
    DictionaryOut,
    DictionaryPatch,
    DocumentOut,
    LegalImportReport,
    LegalTextIn,
    LegalTextOut,
    LegalTextPatch,
    LegalTextSearchHit,
    OrgGroupIn,
    OrgGroupOut,
    PublishIn,
    RuleIn,
    RuleOut,
    RulePatch,
    RuleSetOut,
    RuleSetSummary,
    TermIn,
    TermOut,
    TermPatch,
    TermsReport,
)

router = APIRouter(tags=["knowledge"])

MSG_ADMIN_TO_RETIRE = "Вывести активное правило из действия может только роль admin"
MSG_NO_RULE_SET = "Набор правил ещё не опубликован"


@contextmanager
def _errors() -> Iterator[None]:
    """Ошибки service → HTTP: 404 / 409 / 403 / 422 (тексты — на русском)."""
    try:
        yield
    except service.NotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except service.ConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except service.ForbiddenError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc


def _require_admin(principal: Principal, detail: str) -> None:
    if principal.role != Role.admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=detail)


# --------------------------------------------------------------------------- legal texts


@router.get("/v1/legal-texts", response_model=list[LegalTextOut])
async def list_legal_texts(
    session: SessionDep,
    principal: AuthDep,
    law: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[LegalTextOut]:
    return await service.list_legal_texts(session, law=law, limit=limit, offset=offset)


@router.get("/v1/legal-texts/search", response_model=list[LegalTextSearchHit])
async def search_legal_texts(
    session: SessionDep,
    principal: AuthDep,
    q: Annotated[str, Query(min_length=1, description="Запрос в синтаксисе websearch_to_tsquery")],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[LegalTextSearchHit]:
    with _errors():
        return await service.search_legal_texts(session, q, limit=limit)


@router.get("/v1/documents", response_model=list[DocumentOut], summary="Что уже есть в базе знаний")
async def list_documents(session: SessionDep, principal: AuthDep) -> list[DocumentOut]:
    return await service.list_documents(session)


@router.get("/v1/legal-texts/{legal_text_id}", response_model=LegalTextOut)
async def get_legal_text(legal_text_id: int, session: SessionDep, principal: AuthDep) -> LegalTextOut:
    found = await service.get_legal_text(session, legal_text_id)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=service.MSG_LEGAL_NOT_FOUND)
    return found


@router.post("/v1/legal-texts", response_model=LegalTextOut, status_code=status.HTTP_201_CREATED)
async def create_legal_text(body: LegalTextIn, session: SessionDep, principal: AuthDep) -> LegalTextOut:
    with _errors():
        return await service.create_legal_text(session, body)


@router.post("/v1/legal-texts/import", response_model=LegalImportReport, summary="Загрузить закон из PDF")
async def import_legal_pdf(
    session: SessionDep,
    principal: AuthDep,
    file: Annotated[UploadFile, File(description="PDF с текстом закона")],
    law: Annotated[str | None, Form(max_length=300, description="Название; по умолчанию — из файла")] = None,
    url: Annotated[str | None, Form(max_length=500, description="Ссылка на lex.uz; по умолчанию — из файла")] = None,
) -> LegalImportReport:
    data = await file.read(pdf_import.MAX_PDF_BYTES + 1)
    if len(data) > pdf_import.MAX_PDF_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, detail="Файл больше 20 МБ")
    with _errors():
        return await pdf_import.import_pdf(session, data, filename=file.filename or "", law=law, url=url)


@router.patch("/v1/legal-texts/{legal_text_id}", response_model=LegalTextOut)
async def update_legal_text(
    legal_text_id: int, body: LegalTextPatch, session: SessionDep, principal: AuthDep
) -> LegalTextOut:
    with _errors():
        return await service.update_legal_text(session, legal_text_id, body)


@router.delete("/v1/legal-texts/{legal_text_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_legal_text(legal_text_id: int, session: SessionDep, principal: AuthDep) -> Response:
    with _errors():
        await service.delete_legal_text(session, legal_text_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------------------------------- проверенные организации


@router.get("/v1/org-groups", response_model=list[OrgGroupOut])
async def list_org_groups(session: SessionDep, principal: AuthDep) -> list[OrgGroupOut]:
    return await service.list_org_groups(session)


@router.post("/v1/org-groups", response_model=OrgGroupOut, status_code=status.HTTP_201_CREATED)
async def create_org_group(body: OrgGroupIn, session: SessionDep, principal: AuthDep) -> OrgGroupOut:
    with _errors():
        return await service.save_org_group(session, body, principal.user)


@router.put("/v1/org-groups/{group_id}", response_model=OrgGroupOut)
async def update_org_group(group_id: int, body: OrgGroupIn, session: SessionDep, principal: AuthDep) -> OrgGroupOut:
    with _errors():
        return await service.save_org_group(session, body, principal.user, group_id)


@router.delete("/v1/org-groups/{group_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_org_group(group_id: int, session: SessionDep, principal: AuthDep) -> Response:
    with _errors():
        await service.delete_org_group(session, group_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------------------------------- dictionaries


@router.get("/v1/dictionaries", response_model=list[DictionaryOut], response_model_exclude_none=True)
async def list_dictionaries(session: SessionDep, principal: AuthDep, code: str | None = None) -> list[DictionaryOut]:
    return await service.list_dictionaries(session, code=code)


@router.get("/v1/dictionaries/{dictionary_id}", response_model=DictionaryOut)
async def get_dictionary(dictionary_id: int, session: SessionDep, principal: AuthDep) -> DictionaryOut:
    found = await service.get_dictionary(session, dictionary_id, with_terms=True)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=service.MSG_DICT_NOT_FOUND)
    return found


@router.post("/v1/dictionaries", response_model=DictionaryOut, status_code=status.HTTP_201_CREATED)
async def create_dictionary(body: DictionaryIn, session: SessionDep, principal: AuthDep) -> DictionaryOut:
    with _errors():
        return await service.create_dictionary(session, body)


@router.patch("/v1/dictionaries/{dictionary_id}", response_model=DictionaryOut, response_model_exclude_none=True)
async def update_dictionary(
    dictionary_id: int, body: DictionaryPatch, session: SessionDep, principal: AuthDep
) -> DictionaryOut:
    with _errors():
        return await service.update_dictionary(session, dictionary_id, body)


@router.delete("/v1/dictionaries/{dictionary_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_dictionary(dictionary_id: int, session: SessionDep, principal: AuthDep) -> Response:
    with _errors():
        await service.delete_dictionary(session, dictionary_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/v1/dictionaries/{dictionary_id}/terms", response_model=list[TermOut])
async def list_terms(
    dictionary_id: int, session: SessionDep, principal: AuthDep, lang: str | None = None
) -> list[TermOut]:
    found = await service.get_dictionary(session, dictionary_id, with_terms=False)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=service.MSG_DICT_NOT_FOUND)
    return await service.get_dictionary_terms(session, found.code, lang=lang)


@router.post("/v1/dictionaries/{dictionary_id}/terms", response_model=TermOut, status_code=status.HTTP_201_CREATED)
async def add_term(dictionary_id: int, body: TermIn, session: SessionDep, principal: AuthDep) -> TermOut:
    with _errors():
        return await service.add_term(session, dictionary_id, body)


@router.post("/v1/dictionaries/{dictionary_id}/terms/bulk", response_model=TermsReport)
async def add_terms(dictionary_id: int, body: list[TermIn], session: SessionDep, principal: AuthDep) -> TermsReport:
    with _errors():
        return await service.add_terms(session, dictionary_id, body)


@router.patch("/v1/dictionaries/{dictionary_id}/terms/{term_id}", response_model=TermOut)
async def update_term(
    dictionary_id: int, term_id: int, body: TermPatch, session: SessionDep, principal: AuthDep
) -> TermOut:
    with _errors():
        return await service.update_term(session, dictionary_id, term_id, body)


@router.delete("/v1/dictionaries/{dictionary_id}/terms/{term_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_term(dictionary_id: int, term_id: int, session: SessionDep, principal: AuthDep) -> Response:
    with _errors():
        await service.delete_term(session, dictionary_id, term_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------------------------------- rules


@router.get("/v1/rules", response_model=list[RuleOut])
async def list_rules(
    session: SessionDep,
    principal: AuthDep,
    status_: Annotated[str | None, Query(alias="status")] = None,
    feature: str | None = None,
    code: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[RuleOut]:
    with _errors():
        return await service.list_rules(session, status=status_, feature=feature, code=code, limit=limit, offset=offset)


@router.get("/v1/rules/{rule_id}", response_model=RuleOut)
async def get_rule(rule_id: int, session: SessionDep, principal: AuthDep) -> RuleOut:
    found = await service.get_rule(session, rule_id)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=service.MSG_RULE_NOT_FOUND)
    return found


@router.post("/v1/rules", response_model=RuleOut, status_code=status.HTTP_201_CREATED)
async def create_rule(body: RuleIn, session: SessionDep, principal: AuthDep) -> RuleOut:
    with _errors():
        return await service.create_rule(session, body, created_by=principal.user)


@router.patch("/v1/rules/{rule_id}", response_model=RuleOut)
async def update_rule(rule_id: int, body: RulePatch, session: SessionDep, principal: AuthDep) -> RuleOut:
    """Правка черновика на месте; правка активного правила создаёт новую версию-черновик (другой id)."""
    with _errors():
        current = await service.get_rule(session, rule_id)
        if current is None:
            raise service.NotFoundError(service.MSG_RULE_NOT_FOUND)
        changes = body.model_dump(exclude_unset=True)
        if current.status == "active" and changes.get("status") == "retired":
            _require_admin(principal, MSG_ADMIN_TO_RETIRE)
        return await service.update_rule(session, rule_id, body, actor=principal.user)


@router.delete("/v1/rules/{rule_id}", response_model=RuleOut | None)
async def delete_rule(rule_id: int, session: SessionDep, principal: AuthDep) -> Response | RuleOut:
    """Черновик удаляется (204); активное правило выводится из действия (только admin, 200 с правилом)."""
    with _errors():
        current = await service.get_rule(session, rule_id)
        if current is None:
            raise service.NotFoundError(service.MSG_RULE_NOT_FOUND)
        if current.status == "active":
            _require_admin(principal, MSG_ADMIN_TO_RETIRE)
            return await service.retire_rule(session, rule_id, by=principal.user)
        await service.delete_rule(session, rule_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/v1/rules/{rule_id}/approve", response_model=RuleOut)
async def approve_rule(rule_id: int, session: SessionDep, principal: AdminDep) -> RuleOut:
    with _errors():
        return await service.approve_rule(session, rule_id, approved_by=principal.user)


# --------------------------------------------------------------------------- rule sets


@router.post("/v1/rule-sets/publish", response_model=RuleSetOut, status_code=status.HTTP_201_CREATED)
async def publish_rule_set(session: SessionDep, principal: AdminDep, body: PublishIn | None = None) -> RuleSetOut:
    body = body or PublishIn()
    with _errors():
        return await service.publish_rule_set(
            session, published_by=principal.user, thresholds=body.thresholds, comment=body.comment
        )


@router.get("/v1/rule-sets/active", response_model=RuleSetOut)
async def get_active_rule_set(session: SessionDep, principal: AuthDep) -> RuleSetOut:
    found = await service.get_active_rule_set(session)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=MSG_NO_RULE_SET)
    return found


@router.get("/v1/rule-sets", response_model=list[RuleSetSummary])
async def list_rule_sets(
    session: SessionDep,
    principal: AuthDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[RuleSetSummary]:
    return await service.list_rule_sets(session, limit=limit, offset=offset)


@router.get("/v1/rule-sets/{version}", response_model=RuleSetOut)
async def get_rule_set(version: int, session: SessionDep, principal: AuthDep) -> RuleSetOut:
    found = await service.get_rule_set(session, version)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"Набор правил версии {version} не найден")
    return found
