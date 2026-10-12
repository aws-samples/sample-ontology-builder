"""A pinned Office document rendered by our converter, locally or in its own Lambda."""

import os
import re
import subprocess
import tempfile
import uuid
from collections.abc import Callable
from pathlib import Path

from adapters.execution import lambdas
from application.documents.document_store import DocumentFiles, content_prefix, original_key
from core.documents.model import Document
from core.documents.rendering import MODERN_TYPES, OFFICE_TYPES, OfficeRender

OfficeRenderer = Callable[[Document, int], OfficeRender]


def lambda_renderer(function_name: str, files: DocumentFiles) -> OfficeRenderer | None:
    if not function_name:
        return None

    def render(document: Document, version: int) -> OfficeRender:
        found = lambdas.call(
            function_name,
            {
                "project_id": document.project_id,
                "document_id": document.id,
                "key": original_key(document),
                "file_version": document.file_version,
                "content_version": version,
            },
            read_timeout=290,
        )
        prefix = content_prefix(document.project_id, document.id, version) + "/"
        key = found["key"]
        native_key = found.get("native_key", "")
        if key != prefix + "rendered.pdf" or (
            native_key and not native_key.startswith(prefix + "converted.")
        ):
            raise ValueError("Rendered Office content is outside its document")
        return OfficeRender(
            pdf=files.read(key),
            reader=found["reader"],
            native=files.read(native_key) if native_key else None,
            native_media_type=found.get("native_media_type", ""),
        )

    return render


def docker_renderer(image: str, files: DocumentFiles) -> OfficeRenderer | None:
    if not image:
        return None
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9./:@_-]*", image):
        raise ValueError("Invalid renderer image name")

    def render(document: Document, _version: int) -> OfficeRender:
        suffix = OFFICE_TYPES[document.media_type]
        image_id = subprocess.run(
            ["docker", "image", "inspect", image, "--format", "{{.Id}}"],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        ).stdout.strip()
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id):
            raise ValueError("Cannot identify the local Office renderer")
        with tempfile.TemporaryDirectory(prefix="knoria-render-") as directory:
            root = Path(directory)
            source, output = root / "input", root / "output"
            source.mkdir()
            output.mkdir()
            (source / ("source" + suffix)).write_bytes(
                files.read(original_key(document), document.file_version)
            )
            name = "knoria-render-" + uuid.uuid4().hex
            command = [
                "docker",
                "run",
                "--rm",
                "--pull=never",
                "--name",
                name,
                # Not root inside the container either (Lambda runs it as its own user).
                "--user",
                f"{os.getuid()}:{os.getgid()}",
                "--network",
                "none",
                "--read-only",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges",
                "--memory=3g",
                "--pids-limit=64",
                "--cpus=2",
                "--tmpfs",
                "/tmp:rw,noexec,nosuid,size=1073741824",
                "--mount",
                f"type=bind,source={source},target=/input,readonly",
                "--mount",
                f"type=bind,source={output},target=/output",
                "--entrypoint",
                "python",
                image_id,
                "/var/task/convert.py",
                "/input/source" + suffix,
                "/output/rendered.pdf",
            ]
            try:
                result = subprocess.run(command, capture_output=True, timeout=300)
            except subprocess.TimeoutExpired:
                subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=20)
                raise TimeoutError("Local Office conversion exceeded its time limit") from None
            if result.returncode or not (output / "rendered.pdf").is_file():
                raise ValueError("Local Office page rendering failed")
            modern = MODERN_TYPES.get(suffix)
            native = output / ("rendered" + modern[1]) if modern else None
            return OfficeRender(
                pdf=(output / "rendered.pdf").read_bytes(),
                reader=image_id,
                native=native.read_bytes() if native and native.is_file() else None,
                native_media_type=modern[0] if modern else "",
            )

    return render
