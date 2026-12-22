"""Request bodies accepted by the API."""

from typing import Literal

from pydantic import BaseModel, Field

CipherMode = Literal["encrypt", "decrypt"]


class TextRequest(BaseModel):
    text: str


class CompareTextRequest(BaseModel):
    original: str
    candidate: str


class CompareDigestRequest(BaseModel):
    first: str = Field(max_length=300)
    second: str = Field(max_length=300)


class CaesarRequest(BaseModel):
    text: str
    shift: int
    mode: CipherMode = "encrypt"


class ColumnarRequest(BaseModel):
    text: str
    keyword: str
    mode: CipherMode = "encrypt"
    padding: int = 0


class PlayfairRequest(BaseModel):
    text: str
    keyword: str
    mode: CipherMode = "encrypt"


class DesRoundRequest(BaseModel):
    right_half: str = Field(max_length=200)
    round_key: str = Field(max_length=200)


class DesKeyRequest(BaseModel):
    key: str = Field(max_length=300)


class DiffieHellmanRequest(BaseModel):
    p: int
    g: int
    a: int
    b: int
