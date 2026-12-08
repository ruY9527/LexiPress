"""EvidenceTutor local API; errors are scoped to this router."""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from ..tutor import TutorError, TutorService
from ..tutor_models import TutorQuery

router = APIRouter(prefix="/api/tutor", tags=["tutor"])
MAX_BODY_BYTES = 128 * 1024


def envelope(data, message: str = ""):
    return {"ok": True, "data": data, "message": message}


def error(status: int, code: str, message: str):
    return JSONResponse(status_code=status, content={"ok": False, "data": {"error_code": code}, "message": message})


@router.get("/capabilities")
async def capabilities(request: Request):
    service: TutorService = request.app.state.tutor_service
    data = service.capabilities()
    message = "" if data.available else "配置模型后可使用即时问答；静态问答和已保存内容仍可使用"
    return envelope(data.model_dump(), message)


@router.post("/query")
async def query(request: Request):
    body = await request.body()
    if len(body) > MAX_BODY_BYTES:
        return error(413, "REQUEST_TOO_LARGE", "请求超过 128 KiB，请缩短问题或历史")
    try:
        payload = TutorQuery.model_validate_json(body)
    except ValidationError as exc:
        return error(422, "INVALID_REQUEST", str(exc.errors(include_url=False)))
    try:
        answer = await request.app.state.tutor_service.query(payload)
        return envelope(answer.model_dump(mode="json"))
    except TutorError as exc:
        return error(exc.status_code, exc.code, exc.message)
