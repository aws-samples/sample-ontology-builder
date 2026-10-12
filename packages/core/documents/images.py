"""Fit a model input without changing the stored source image."""

import io
from typing import Any

from PIL import Image

MODEL_BYTES = 3_500_000
MODEL_EDGE = 3200


def image_content(data: bytes) -> dict[str, Any]:
    with Image.open(io.BytesIO(data)) as image:
        format = (image.format or "").lower()
        if format == "jpg":
            format = "jpeg"
        if (
            format in {"png", "jpeg", "webp", "gif"}
            and len(data) <= MODEL_BYTES
            and max(image.size) <= MODEL_EDGE
        ):
            return {"image": {"format": format, "source": {"bytes": data}}}
        copy = image.convert("RGB")
        try:
            for edge in (MODEL_EDGE, 2400, 1600):
                copy.thumbnail((edge, edge))
                output = io.BytesIO()
                copy.save(output, format="JPEG", quality=90)
                encoded = output.getvalue()
                if len(encoded) <= MODEL_BYTES:
                    return {"image": {"format": "jpeg", "source": {"bytes": encoded}}}
        finally:
            copy.close()
    raise ValueError("Image exceeds the model input limit")
