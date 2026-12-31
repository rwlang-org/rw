# rwc with everything it needs: clang, the Boehm GC, and git for `rwc fetch`.
#
#   docker run --rm -v "$PWD:/work" ghcr.io/rwlang-org/rw run hello.rw

FROM ubuntu:24.04@sha256:541f4bc68ba6724c7bbf055e3f8e9fd1be134f690a5521a22e7904249ed82f09 AS build
COPY --from=ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f /uv /usr/local/bin/uv
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 clang make libgc-dev pkg-config
WORKDIR /opt/rw
COPY . .
RUN make -C runtime && find runtime -name '*.o' -delete \
 && uv sync --frozen --no-dev --python /usr/bin/python3 --no-cache \
 && .venv/bin/rwc run examples/hello.rw

FROM ubuntu:24.04@sha256:541f4bc68ba6724c7bbf055e3f8e9fd1be134f690a5521a22e7904249ed82f09
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 clang libgc-dev pkg-config git ca-certificates \
 && rm -rf /var/lib/apt/lists/*
COPY --from=build /opt/rw /opt/rw
RUN ln -s /opt/rw/.venv/bin/rwc /usr/local/bin/rwc
# Writable also with `docker run --user`.
ENV XDG_CACHE_HOME=/tmp/.cache
WORKDIR /work
ENTRYPOINT ["rwc"]
CMD ["--help"]
