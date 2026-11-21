"""Convert one Office document in a bounded process, with no inherited AWS credentials."""

import ctypes
import os
import signal
import subprocess
import sys
from pathlib import Path

MAX_BYTES = 128 * 1024**2
PR_SET_DUMPABLE = 4


def hide_credentials() -> None:
    """A clean env is not enough: a same-user child reads /proc/<parent>/environ, where the
    Lambda's AWS keys are, unless this process is not dumpable (in the image: readable
    before, PermissionError after). Lambda refuses the call; the keys are then readable, but
    the renderer's role holds no access to any document (handler: signed links alone), so
    the conversion goes on, said in the log."""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
        print(
            "converter: credentials not hidden (prctl errno "
            f"{ctypes.get_errno()}); the role reads no documents",
            file=sys.stderr,
        )


def convert(source: Path, destination: Path, timeout: int = 240) -> None:
    if source.suffix.lower() not in {".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx"}:
        raise ValueError("Unsupported Office format")
    if not source.is_file() or not 0 < source.stat().st_size <= MAX_BYTES:
        raise ValueError("Office document size is outside the allowed range")
    hide_credentials()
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
    said = [
        line.decode(errors="replace")
        for line in (_err or b"").splitlines()
        if line.startswith(b"converter: ")
    ]
    for line in said:
        print(line, file=sys.stderr)
    if process.returncode or not destination.is_file():
        # Converter output may contain document content: only its own lines are told.
        raise ValueError("Office conversion failed" + (f" ({said[-1]})" if said else ""))
    if not 0 < destination.stat().st_size <= MAX_BYTES:
        raise ValueError("Converted document size is outside the allowed range")
    with destination.open("rb") as stream:
        if stream.read(5) != b"%PDF-":
            raise ValueError("Office conversion did not produce a PDF")


if __name__ == "__main__":
    convert(Path(sys.argv[1]), Path(sys.argv[2]))
