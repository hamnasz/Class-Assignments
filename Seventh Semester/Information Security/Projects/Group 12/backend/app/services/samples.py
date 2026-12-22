"""Access to the bundled synthetic capture used to demonstrate the viewer."""

import hashlib
from pathlib import Path

SAMPLE_NAME = "SYNTHETIC_viewer_demo.pcap"
SAMPLE_PATH = Path(__file__).resolve().parents[3] / "sample_data" / SAMPLE_NAME


def is_synthetic(data: bytes) -> bool:
    """Recognise the bundled file by content, even after it is renamed."""
    if not SAMPLE_PATH.exists():
        return False
    return hashlib.sha512(data).digest() == hashlib.sha512(SAMPLE_PATH.read_bytes()).digest()
