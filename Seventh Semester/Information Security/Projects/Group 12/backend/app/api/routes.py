"""HTTP endpoints. Each one validates its input and calls a single algorithm."""

from fastapi import APIRouter, File, HTTPException, UploadFile

from app.algorithms import caesar, columnar, des_key_schedule, des_round, diffie_hellman, hashing, playfair
from app.algorithms.traffic_analysis import parse_capture
from app.models import requests as models
from app.services import samples, test_cases
from app.services.digest_comparison import compare_digests
from app.services.files import CAPTURE_FILE_LIMIT, HASH_FILE_LIMIT, read_upload
from app.validation.errors import InputError
from app.validation.inputs import MAX_TEXT_LENGTH

router = APIRouter(prefix="/api")


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "application": "TUF SecureLab"}


# --- Module A: traffic analysis -------------------------------------------------


@router.post("/traffic/parse")
async def parse_traffic(file: UploadFile = File(...)) -> dict[str, object]:
    data = await read_upload(file, CAPTURE_FILE_LIMIT, "file")
    return {**parse_capture(data, file.filename or "capture"), "synthetic": samples.is_synthetic(data)}


@router.get("/traffic/sample")
def parse_sample() -> dict[str, object]:
    if not samples.SAMPLE_PATH.exists():
        raise InputError("The synthetic sample is missing. Run tools/make_synthetic_capture.py to create it.", "file")
    return {**parse_capture(samples.SAMPLE_PATH.read_bytes(), samples.SAMPLE_NAME), "synthetic": True}


# --- Module B: hashing ----------------------------------------------------------


def _hash_input(text: str, field: str) -> bytes:
    # Empty text is allowed: the hash of an empty message is well defined.
    if len(text) > MAX_TEXT_LENGTH:
        raise InputError(f"The text is too long (the limit is {MAX_TEXT_LENGTH} characters).", field)
    return text.encode("utf-8", "surrogatepass")


@router.post("/hash/text")
def hash_text(body: models.TextRequest) -> dict[str, object]:
    data = _hash_input(body.text, "text")
    return {"source": "text", "name": None, "size": len(data), "digests": hashing.hash_data(data)}


@router.post("/hash/file")
async def hash_file(file: UploadFile = File(...)) -> dict[str, object]:
    data = await read_upload(file, HASH_FILE_LIMIT, "file")
    return {"source": "file", "name": file.filename, "size": len(data), "digests": hashing.hash_data(data)}


@router.post("/hash/compare")
def compare_text(body: models.CompareTextRequest) -> dict[str, object]:
    return hashing.compare_data(_hash_input(body.original, "original"), _hash_input(body.candidate, "candidate"))


@router.post("/hash/compare-files")
async def compare_files(original: UploadFile = File(...), candidate: UploadFile = File(...)) -> dict[str, object]:
    first = await read_upload(original, HASH_FILE_LIMIT, "original")
    second = await read_upload(candidate, HASH_FILE_LIMIT, "candidate")
    return hashing.compare_data(first, second)


@router.post("/hash/compare-digests")
def compare_digest_values(body: models.CompareDigestRequest) -> dict[str, object]:
    return compare_digests(body.first, body.second)


# --- Module C: classical ciphers --------------------------------------------------


@router.post("/ciphers/caesar")
def caesar_cipher(body: models.CaesarRequest) -> dict[str, object]:
    return caesar.run_caesar(body.text, body.shift, body.mode)


@router.post("/ciphers/columnar")
def columnar_cipher(body: models.ColumnarRequest) -> dict[str, object]:
    return columnar.run_columnar(body.text, body.keyword, body.mode, body.padding)


@router.post("/ciphers/playfair")
def playfair_cipher(body: models.PlayfairRequest) -> dict[str, object]:
    return playfair.run_playfair(body.text, body.keyword, body.mode)


# --- Modules D, E and F -----------------------------------------------------------


@router.post("/des/round")
def des_round_function(body: models.DesRoundRequest) -> dict[str, object]:
    return des_round.run_round_function(body.right_half, body.round_key)


@router.post("/des/keys")
def des_keys(body: models.DesKeyRequest) -> dict[str, object]:
    return des_key_schedule.run_key_schedule(body.key)


@router.post("/diffie-hellman")
def key_agreement(body: models.DiffieHellmanRequest) -> dict[str, object]:
    return diffie_hellman.run_diffie_hellman(body.p, body.g, body.a, body.b)


# --- Testing Center ---------------------------------------------------------------


@router.get("/tests")
def list_tests() -> list[dict[str, object]]:
    return [test_cases.describe(case) for case in test_cases.UNIVERSITY_TESTS.values()]


@router.post("/tests/{test_id}/run")
def run_test(test_id: str) -> dict[str, object]:
    case = test_cases.UNIVERSITY_TESTS.get(test_id.upper())
    if case is None:
        raise HTTPException(404, "There is no test with this ID.")
    if case.run is None:
        raise InputError("T1 is verified by hand in Wireshark and cannot be run automatically.")
    return test_cases.execute(case)
