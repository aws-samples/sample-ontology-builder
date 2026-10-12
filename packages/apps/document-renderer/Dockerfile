FROM public.ecr.aws/docker/library/python:3.14-slim@sha256:a2b82f3c48559aa0a8446d9af49826b6e2b2016f4cd2afabfe6013ec53729170 AS runtime-build
RUN apt-get update && apt-get install -y --no-install-recommends \
    g++ make cmake libcurl4-openssl-dev \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --require-hashes --target /opt/runtime -r /tmp/requirements.txt

FROM public.ecr.aws/docker/library/python:3.14-slim@sha256:a2b82f3c48559aa0a8446d9af49826b6e2b2016f4cd2afabfe6013ec53729170
RUN apt-get update && apt-get install -y --no-install-recommends \
    libreoffice-writer libreoffice-impress libreoffice-calc python3-uno \
    fonts-noto-cjk fonts-noto-core libseccomp2 libcurl4t64 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=runtime-build /opt/runtime /opt/runtime
ENV PYTHONPATH=/opt/runtime
WORKDIR /var/task
COPY handler.py convert.py uno_convert.py ./
RUN soffice --version > renderer-version.txt
ENTRYPOINT ["python", "-m", "awslambdaric"]
CMD ["handler.handler"]
