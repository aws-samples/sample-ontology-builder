"""Convert one Office document in a bounded process, with no inherited AWS credentials."""

import os
import signal
import subprocess
import sys
from pathlib import Path

MAX_BYTES = 128 * 1024**2


def convert(source: Path, destination: Path, timeout: int = 240) -> None:
    if source.suffix.lower() not in {".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx"}:
        raise ValueError("Unsupported Office format")
    if not source.is_file() or not 0 < source.stat().st_size <= MAX_BYTES:
        raise ValueError("Office document size is outside the allowed range")
    # Debian's UNO module is built for its system Python, not the Lambda runtime Python.
    command = [
        "/usr/bin/python3",
        str(Path(__file__).with_name("uno_convert.py")),
        str(source.resolve()),
        str(destination.resolve()),
    ]
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
        env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "SAL_USE_VCLPLUGIN": "svp"},
    )
    try:
        _out, _err = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        raise TimeoutError("Office conversion exceeded its time limit") from None
    if process.returncode or not destination.is_file():
        # Converter output may contain document content; do not return it to logs/errors.
        raise ValueError("Office conversion failed")
    if not 0 < destination.stat().st_size <= MAX_BYTES:
        raise ValueError("Converted document size is outside the allowed range")
    with destination.open("rb") as stream:
        if stream.read(5) != b"%PDF-":
            raise ValueError("Office conversion did not produce a PDF")


if __name__ == "__main__":
    convert(Path(sys.argv[1]), Path(sys.argv[2]))
