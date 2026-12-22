"""Safe reading of uploaded files. Files stay in memory and are never saved."""

from fastapi import UploadFile

from app.validation.errors import InputError

HASH_FILE_LIMIT = 5 * 1024 * 1024
CAPTURE_FILE_LIMIT = 20 * 1024 * 1024


async def read_upload(upload: UploadFile, limit: int, field: str) -> bytes:
    """Read at most ``limit`` bytes and refuse anything larger."""
    data = await upload.read(limit + 1)
    if len(data) > limit:
        raise InputError(f"The file is too large. The limit is {limit // (1024 * 1024)} MB.", field)
    return data
