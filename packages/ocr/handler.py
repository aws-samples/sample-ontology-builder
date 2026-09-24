"""Find the lines on a page image: their boxes and what OCR reads in them.

Only the boxes are trusted downstream: the page's text is read by a vision model and
paired with these lines (knoria_core.documents.layout.align). Every detected line is
kept, however unsure its reading, so no line loses its box.
"""

import io
import os

import boto3
import numpy as np
from PIL import Image
from rapidocr import LangDet, LangRec, ModelType, OCRVersion, RapidOCR

ENGINE = RapidOCR(
    params={
        "Global.text_score": 0.0,
        "Det.lang_type": LangDet.CH,
        "Det.model_type": ModelType.MOBILE,
        "Det.ocr_version": OCRVersion.PPOCRV5,
        "Rec.lang_type": LangRec.KOREAN,
        "Rec.model_type": ModelType.MOBILE,
        "Rec.ocr_version": OCRVersion.PPOCRV5,
    }
)
S3 = boto3.client("s3")


def handler(event, context):
    body = S3.get_object(Bucket=os.environ["KNORIA_DOCUMENT_BUCKET"], Key=event["key"])["Body"]
    image = Image.open(io.BytesIO(body.read())).convert("RGB")
    width, height = image.size
    found = ENGINE(np.array(image))
    lines = []
    # Nothing found leaves them None; boxes is an array when something is.
    boxes = [] if found.boxes is None else found.boxes
    for box, text, score in zip(boxes, found.txts or (), found.scores or (), strict=True):
        xs = [float(p[0]) for p in box]
        ys = [float(p[1]) for p in box]
        lines.append(
            {
                "box": [
                    min(xs) / width,
                    min(ys) / height,
                    (max(xs) - min(xs)) / width,
                    (max(ys) - min(ys)) / height,
                ],
                "text": text,
                "score": float(score),
            }
        )
    return {"lines": lines}
