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
# How long the renderer's links are good for: past its own five minutes.
SIGNED_FOR_S = 600


def lambda_renderer(function_name: str, files: DocumentFiles) -> OfficeRenderer | None:
    """The renderer Lambda, given signed links for this document alone: the original (its
    version) to read, and where its rendering goes. Its own role reads no documents."""
    if not function_name:
        return None

    def render(document: Document, version: int) -> OfficeRender:
        suffix = OFFICE_TYPES[document.media_type]
        prefix = content_prefix(document.project_id, document.id, version)
        rendered_key = f"{prefix}/rendered.pdf"
        modern = MODERN_TYPES.get(suffix)
        native_key = f"{prefix}/converted{modern[1]}" if modern else ""
        found = lambdas.call(
            function_name,
            {
                "suffix": suffix,
                "source_url": files.view_url(
                    original_key(document), SIGNED_FOR_S, document.file_version
                ),
                "rendered_url": files.upload_url(rendered_key, "application/pdf", SIGNED_FOR_S),
                **(
                    {"converted_url": files.upload_url(native_key, modern[0], SIGNED_FOR_S)}
                    if modern
                    else {}
                ),
            },
            read_timeout=290,
        )
        return OfficeRender(
            pdf=files.read(rendered_key),
            reader=found["reader"],
            native=files.read(native_key) if modern else None,
            native_media_type=modern[0] if modern else "",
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
