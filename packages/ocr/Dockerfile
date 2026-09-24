# OCR line detection for scanned pages and images: PP-OCRv5 (Korean recognition) on
# ONNX Runtime. The models are fetched here, at build time, so the function never
# downloads at run time.
FROM public.ecr.aws/lambda/python:3.14

RUN pip install --no-cache-dir rapidocr==3.9.2 onnxruntime boto3 \
 && pip uninstall -y opencv-python \
 && pip install --no-cache-dir opencv-python-headless

COPY handler.py ${LAMBDA_TASK_ROOT}/
# Loading the engine once downloads its models into the image.
RUN cd ${LAMBDA_TASK_ROOT} && KNORIA_DOCUMENT_BUCKET=unused AWS_DEFAULT_REGION=ap-northeast-2 \
    python -c "import handler"

CMD ["handler.handler"]
