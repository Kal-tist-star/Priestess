"""Prepare the owner's pinned HD pet atlas for an authorized private build.

No image processing, upscaling, API credentials, or source asset redistribution.
The existing program has a lower resolution fallback. Run this explicitly for
a private package, and leave the fetched PNG out of the public source tree.
"""
import argparse
import hashlib
import os
from pathlib import Path
import struct
import tempfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
REV = "28d5ed6c4dcf612f9c47d32fcb94d842bfb9b319"
URL = (
    "https://raw.githubusercontent.com/Kal-tist-star/Priestess-Pet/"
    + REV
    + "/anime/assets/spritesheet.png"
)
EXPECTED_SHA256 = "5ae48827b4c11a831d7f18f6cf415683e8d7363091b6a18a391c191fef13ac17"
EXPECTED_SIZE = 3468016
MAX_SIZE = 5 * 1024 * 1024
OUTPUT = ROOT / "assets" / "v2" / "pet-atlas-hd.png"


def verify(data):
    if len(data) != EXPECTED_SIZE or hashlib.sha256(data).hexdigest() != EXPECTED_SHA256:
        raise ValueError("Pet atlas differs from the pinned original; not using it.")
    if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        raise ValueError("Expected PNG")
    if struct.unpack(">IIBB", data[16:26]) != (1536, 2288, 8, 6):
        raise ValueError("Expected 1536×2288 8-bit RGBA atlas")
    return data


def prepare(source=None, output=OUTPUT):
    output = Path(output)
    if output.is_file():
        verify(output.read_bytes())
    else:
        if source:
            source = Path(source)
            if source.stat().st_size > MAX_SIZE:
                raise ValueError("Source too large")
            data = source.read_bytes()
        else:
            # Do not forward private model credentials or accept a modified
            # resource; the only payload is a public, pin-verified image.
            request = urllib.request.Request(
                URL, headers={"User-Agent": "Priestess-private-pet-preparation/2.1"}
            )
            with urllib.request.urlopen(request, timeout=60) as response:
                data = response.read(MAX_SIZE + 1)
        verify(data)
        output.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".pet-hd-", dir=output.parent)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, output)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    print(f"HD original: {output.name} {EXPECTED_SIZE} bytes SHA256 {EXPECTED_SHA256}")
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="Use an existing copy of the exact pinned atlas")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    prepare(args.source, args.output)
