# OCR line detection for scanned pages and images: PP-OCRv5 (Korean recognition) on
# ONNX Runtime. The models are fetched here, at build time, so the function never
# downloads at run time.
# The base by digest, the packages by hash: a build takes what was reviewed, not what the
# tag or the index says today. requirements.txt is compiled from requirements.in:
#   uv pip compile requirements.in --override overrides.txt --generate-hashes \
#     --python-platform aarch64-manylinux_2_28 --python-version 3.14 -o requirements.txt
# (overrides.txt leaves out opencv-python, which rapidocr names: the headless one serves.)
FROM public.ecr.aws/lambda/python:3.14@sha256:38d7110a1d5648c249b47e077e59d3753e2cd65f7c772f3ae3455f706d000cc1

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --require-hashes --no-deps -r /tmp/requirements.txt \
 && rm /tmp/requirements.txt

COPY handler.py ${LAMBDA_TASK_ROOT}/
# Loading the engine once downloads its models into the image.
RUN cd ${LAMBDA_TASK_ROOT} && KNORIA_DOCUMENT_BUCKET=unused AWS_DEFAULT_REGION=ap-northeast-2 \
    python -c "import handler"

CMD ["handler.handler"]
