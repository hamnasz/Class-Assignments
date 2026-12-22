"""TUF SecureLab backend.

Start it from the backend folder with:
    uvicorn app.main:app --host 127.0.0.1 --port 8000
"""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.api.routes import router
from app.validation.errors import InputError

logger = logging.getLogger("tuf_securelab")

FIELD_NAMES = {
    "text": "The message",
    "shift": "The shift",
    "keyword": "The keyword",
    "padding": "The padding count",
    "p": "The prime p",
    "g": "The generator g",
    "a": "The private value a",
    "b": "The private value b",
    "file": "The file",
    "original": "The original",
    "candidate": "The second input",
    "key": "The key",
    "right_half": "The right half R",
    "round_key": "The round key K",
}

app = FastAPI(title="TUF SecureLab API", version="1.0.0")
app.include_router(router)


def _error(status: int, message: str, field: str | None = None) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"message": message, "field": field}})


@app.exception_handler(InputError)
async def handle_input_error(_: Request, error: InputError) -> JSONResponse:
    return _error(422, error.message, error.field)


@app.exception_handler(RequestValidationError)
async def handle_validation_error(_: Request, error: RequestValidationError) -> JSONResponse:
    """Turn Pydantic's technical report into one readable sentence."""
    first = error.errors()[0]
    field = str(first["loc"][-1]) if len(first["loc"]) > 1 else None
    name = FIELD_NAMES.get(field or "", "The input")
    kind = str(first["type"])
    if kind == "missing":
        message = f"{name} is missing."
    elif kind.startswith("int"):
        message = f"{name} must be a whole number."
    elif kind == "string_too_long":
        message = f"{name} is too long."
    else:
        message = f"{name} is not in the expected format."
    return _error(422, message, field)


@app.exception_handler(HTTPException)
async def handle_http_error(_: Request, error: HTTPException) -> JSONResponse:
    return _error(error.status_code, str(error.detail))


@app.exception_handler(Exception)
async def handle_unexpected(_: Request, error: Exception) -> JSONResponse:
    logger.error("Unexpected error", exc_info=error)
    return _error(500, "Something went wrong while calculating. Please check the input and try again.")
