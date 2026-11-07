ARG POSTGRES_IMAGE=postgres:17-alpine@sha256:266d3c257594e195b309ae9d1805e54c788f1d7b375f56bf6c367aac6c917e7b
FROM ${POSTGRES_IMAGE} AS build
RUN apk add --no-cache build-base
ADD --checksum=sha256:69f4019389af05dc1c9548deb8628e62878e6e207c03907f2b8af2016472cdaa https://codeload.github.com/pgvector/pgvector/tar.gz/refs/tags/v0.8.2 /tmp/pgvector.tar.gz
RUN tar -xzf /tmp/pgvector.tar.gz -C /tmp && \
    make -C /tmp/pgvector-0.8.2 -j2 with_llvm=no OPTFLAGS="" && \
    make -C /tmp/pgvector-0.8.2 with_llvm=no DESTDIR=/vector install

FROM ${POSTGRES_IMAGE}
COPY --from=build /vector/usr/local/ /usr/local/
