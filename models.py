"""Download the exact upstream model archives and verify their SHA-256 digests."""

import hashlib
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

PIPER = "https://huggingface.co/rhasspy/piper-voices/resolve/670c4b326e8dfbdbbe6c14a9c5f56d4bb93dcd05/vi/vi_VN/vais1000/medium/vi_VN-vais1000-medium.onnx"
ASR = "https://alphacephei.com/vosk/models/vosk-model-small-vn-0.4.zip"
FILES = [
    (
        "vi.onnx",
        PIPER,
        "0567643f67b8329a46b3f0b549befc58e1e7e21ef558677768068d23a41d8471",
    ),
    (
        "vi.onnx.json",
        PIPER + ".json",
        "19240ab1eb13e5eb9c7dd00f9d1de5db08ff88d591c5008cbd24f1a25f51e13a",
    ),
    (
        "asr.zip",
        ASR,
        "efe5c8494212110471a79befc48c79da679e5b1fc52a4ffb500222ff86d622e5",
    ),
]


def prepare(root):
    root.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=root) as tmp:
        for name, url, digest in FILES:
            final = root / name
            if not (
                final.exists()
                and hashlib.sha256(final.read_bytes()).hexdigest() == digest
            ):
                part = Path(tmp) / name
                with urlopen(url, timeout=120) as src, part.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
                if hashlib.sha256(part.read_bytes()).hexdigest() != digest:
                    raise ValueError("Checksum mismatch: " + name)
                part.replace(final)
        with ZipFile(root / "asr.zip") as archive:
            archive.extractall(root)


if __name__ == "__main__":
    prepare(Path("models"))
