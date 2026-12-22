from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException


class Health(BaseModel):
    status: Literal["ok"] = "ok"
    service: Literal["rag-api"] = "rag-api"
    stage: Literal["p0"] = "p0"


class ErrorDetail(BaseModel):
    code: str
    message: str
    details: list[dict[str, str]] = Field(default_factory=list)


class ErrorResponse(BaseModel):
    error: ErrorDetail
    trace_id: str


def error_response(request: Request, status: int, code: str, message: str, headers=None):
    request.state.error_code = code
    body = ErrorResponse(
        error=ErrorDetail(code=code, message=message),
        trace_id=request.state.trace_id,
    )
    return JSONResponse(body.model_dump(), status_code=status, headers=headers)


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(application: FastAPI):
        for route in application.routes:
            if isinstance(route, APIRoute):
                if (route.openapi_extra or {}).get("x-access") not in ('public', 'session'):
                    raise RuntimeError(f"Missing or unsupported access policy: {route.path}")
                if (route.openapi_extra or {}).get('x-access') == 'session':
                    from rag_api.security import current_principal
                    if not any(dep.call is current_principal for dep in route.dependant.dependencies):
                        raise RuntimeError(f'Missing session enforcement: {route.path}')
        yield

    application = FastAPI(
        title="RAG Knowledge Base",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    from rag_api.request_logs import RequestLogMiddleware
    from rag_api.security import UploadBodyGuard
    application.add_middleware(UploadBodyGuard)
    application.add_middleware(RequestLogMiddleware)

    @application.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        codes = {
            401: ("unauthorized", "Authentication required."),
            403: ("forbidden", "Access denied."),
            404: ("not_found", "Resource not found."),
            405: ("method_not_allowed", "Method not allowed."),
        }
        code, message = codes.get(exc.status_code, ("request_failed", "Request failed."))
        extra = {409: ('conflict', 'Request conflicts with current state.'),
                 413: ('upload_too_large', 'File exceeds upload limit.'),
                 415: ('unsupported_file_type', 'Unsupported file type.'),
                 429: ('quota_exceeded', 'Too many requests.')}
        code, message = extra.get(exc.status_code, (code, message))
        if exc.status_code == 401 and exc.detail == 'invalid_credentials':
            code, message = 'invalid_credentials', 'Incorrect username or password.'
        if exc.status_code == 409 and exc.detail == 'upload_document_deleted':
            code, message = 'upload_document_deleted', 'The previous upload was deleted. Submit it as a new upload.'
        if exc.status_code == 409 and exc.detail == 'document_edit_conflict':
            code, message = 'document_edit_conflict', 'Document changed. Open the editor again.'
        if exc.status_code == 409 and exc.detail == 'upload_version_expired':
            code, message = 'upload_version_expired', 'The previous version expired. Submit it as a new upload.'
        if exc.status_code == 409 and exc.detail == 'document_review_required':
            code, message = 'document_review_required', 'Review the document version before publishing.'
        if exc.status_code == 422 and exc.detail == 'model_api_key_required':
            code, message = 'model_api_key_required', 'An API key is required for this model connection.'
        if exc.status_code == 422 and exc.detail == 'question_context_too_large':
            code, message = 'question_context_too_large', 'The question exceeds the configured model context budget.'
        if exc.status_code == 503 and exc.detail == 'embedding_service_unavailable':
            code, message = 'embedding_service_unavailable', 'The embedding service is temporarily unavailable.'
        if exc.status_code == 503 and exc.detail == 'provider_unavailable':
            code, message = 'provider_unavailable', 'The model service is temporarily unavailable.'
        if exc.status_code == 503 and exc.detail == 'generation_model_not_configured':
            code, message = 'generation_model_not_configured', 'No generation model is configured.'
        if exc.status_code == 503 and isinstance(exc.detail, str):
            model_errors = {
                'model_connection_timeout': 'The model service did not respond in time.',
                'model_connection_unreachable': 'Could not connect to the model service.',
                'model_connection_auth_failed': 'The model service rejected the credentials.',
                'model_connection_not_found': 'The model service could not find the route or model.',
                'model_connection_incompatible': 'The model service interface or response is incompatible.',
                'model_connection_upstream_error': 'The model service returned an error.',
            }
            if exc.detail in model_errors:
                code, message = exc.detail, model_errors[exc.detail]
        return error_response(request, exc.status_code, code, message, exc.headers)

    @application.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        return error_response(request, 422, "validation_error", "Invalid request.")

    @application.get(
        "/api/v1/health",
        response_model=Health,
        operation_id="getHealth",
        openapi_extra={"x-access": "public"},
        responses={500: {"model": ErrorResponse}},
    )
    async def health() -> Health:
        return Health()

    from rag_api.identity import router as identity_router
    from rag_api.knowledge import router as knowledge_router
    from rag_api.model_config import router as models_router
    from rag_api.questions import conversation_router
    from rag_api.questions import router as questions_router
    from rag_api.request_logs import router as request_logs_router
    from rag_api.retrieval.routes import router as retrieval_router
    application.include_router(identity_router)
    application.include_router(knowledge_router)
    application.include_router(models_router)
    application.include_router(questions_router)
    application.include_router(conversation_router)
    application.include_router(request_logs_router)
    application.include_router(retrieval_router)
    return application


app = create_app()
