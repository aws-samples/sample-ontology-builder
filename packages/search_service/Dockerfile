# The search service (Rust, LanceDB) as a Lambda container image: built on Amazon Linux
# 2023, the runtime's own glibc, for arm64. Dependencies build in a layer of their own so
# a change of src/ rebuilds only the crate. Lindera fetches its Korean and Japanese
# dictionaries while building (they are embedded in the binary).
FROM public.ecr.aws/amazonlinux/amazonlinux:2023@sha256:5c6ed3b38335b2aa424a045f1e564c8c508409ead0ff3f8bf5e62c31b94082cb AS build
RUN dnf install -y gcc gcc-c++ make protobuf-compiler protobuf-devel openssl-devel tar gzip xz && dnf clean all
RUN curl -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal --default-toolchain 1.96.1
ENV PATH=/root/.cargo/bin:$PATH
WORKDIR /src
COPY Cargo.toml Cargo.lock ./
RUN mkdir src && echo 'fn main() {}' > src/main.rs && touch src/lib.rs \
    && cargo build --release --locked && rm -rf src
COPY src src
RUN touch src/main.rs src/lib.rs && cargo build --release --locked --bin knoria-search

FROM public.ecr.aws/lambda/provided:al2023@sha256:5a37b8e2fea3e6d53fe6d5d909b3180e88110409acaa175c1ba2d20cd38c33b3
COPY --from=build /src/target/release/knoria-search ${LAMBDA_RUNTIME_DIR}/bootstrap
CMD ["bootstrap"]
