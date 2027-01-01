#!/bin/sh
# Run the test suite on Alpine (musl). Meant for a fresh Alpine container with
# the repository mounted read-only at /src:
#
#   docker run --rm -v "$PWD":/src:ro alpine:3.23 sh /src/scripts/test-alpine.sh [pytest args]
#
# llvmlite has no musl wheel, so it is built against Alpine's LLVM 15.
set -eu

apk add -q bash clang curl make pkgconf gc-dev musl-dev git procps openssl \
    python3 python3-dev py3-pip g++ llvm15-dev llvm15-static

python3 -m venv /venv
# llvmlite 0.44's setup.py does not work with newer setuptools.
echo 'setuptools<75' > /tmp/constraints.txt
PIP_CONSTRAINT=/tmp/constraints.txt LLVM_CONFIG=/usr/bin/llvm15-config \
    /venv/bin/pip install -q --disable-pip-version-check llvmlite==0.44.0 pytest 'hypothesis<7'

# Work on a copy: objects built on the host are for another libc.
mkdir /work
cd /src
tar cf - --exclude=./.venv --exclude=./.git --exclude='*.o' --exclude='*.a' . | tar xf - -C /work
cd /work
/venv/bin/pip install -q --disable-pip-version-check -e .
make -s -C runtime
[ $# -gt 0 ] || set -- -v
exec /venv/bin/python -m pytest "$@"
