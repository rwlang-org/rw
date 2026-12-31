#!/bin/sh
# Install a release build of rwc for the current user.
#
#   curl -fsSL https://raw.githubusercontent.com/rwlang-org/rw/main/install.sh | sh
#
# Settings, as environment variables:
#   RW_VERSION      the version to install, e.g. 0.1.1 (default: the latest release)
#   RW_INSTALL_DIR  where versions are kept (default: ~/.local/share/rw)
#   RW_BIN_DIR      where the `rwc` link goes (default: ~/.local/bin)
#
# It writes only to these two directories and does not change shell settings.
# To uninstall, delete the first one and the link.

set -eu

say() { printf '%s\n' "$*"; }
die() { printf 'install.sh: %s\n' "$*" >&2; exit 1; }

fetch() { # URL FILE
    curl --proto '=https,file' --tlsv1.2 -fsSL --retry 3 -o "$2" "$1" || die "cannot download $1"
}

platform() {
    os=$(uname -s) arch=$(uname -m)
    # A shell under Rosetta says x86_64 on an Apple silicon Mac.
    if [ "$os" = Darwin ] && [ "$(sysctl -n hw.optional.arm64 2>/dev/null || true)" = 1 ]; then
        arch=arm64
    fi
    case "$os $arch" in
        "Darwin arm64") echo macos-arm64 ;;
        "Linux x86_64" | "Linux amd64") echo linux-x86_64 ;;
        "Linux aarch64" | "Linux arm64") echo linux-arm64 ;;
        *) die "there is no release build for $os $arch; see INSTALL.md to build from source" ;;
    esac
}

sha256() {
    if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1"; else shasum -a 256 "$1"; fi | cut -d ' ' -f 1
}

# The whole script is a function called on the last line, so a download that
# stops half way runs nothing.
main() {
    command -v curl >/dev/null 2>&1 || die "curl is required"
    command -v tar >/dev/null 2>&1 || die "tar is required"

    repo=https://github.com/rwlang-org/rw
    base=${RW_BASE_URL:-$repo/releases/download} # for tests
    install_dir=${RW_INSTALL_DIR:-$HOME/.local/share/rw}
    bin_dir=${RW_BIN_DIR:-$HOME/.local/bin}
    platform=$(platform)

    version=${RW_VERSION:-}
    if [ -z "$version" ]; then
        # The page of the latest release redirects to .../tag/vX.Y.Z.
        url=$(curl --proto '=https' --tlsv1.2 -fsSLI -o /dev/null -w '%{url_effective}' "$repo/releases/latest") \
            || die "cannot find the latest release; set RW_VERSION"
        version=${url##*/}
    fi
    version=${version#v}
    case "$version" in
        *[!0-9A-Za-z.-]* | [!0-9]* | "") die "'$version' is not a version" ;;
    esac

    name=rw-$version-$platform
    mkdir -p "$install_dir" "$bin_dir"
    tmp=$(mktemp -d "$install_dir/.tmp.XXXXXX")
    trap 'rm -rf "$tmp"' EXIT
    trap 'exit 1' HUP INT TERM

    say "downloading $name"
    fetch "$base/v$version/$name.tar.gz" "$tmp/rw.tar.gz"
    fetch "$base/v$version/$name.tar.gz.sha256" "$tmp/rw.sha256"
    want=$(cut -d ' ' -f 1 "$tmp/rw.sha256")
    got=$(sha256 "$tmp/rw.tar.gz")
    [ -n "$want" ] && [ "$want" = "$got" ] || die "checksum mismatch for $name.tar.gz: expected $want, got $got"

    tar -xzf "$tmp/rw.tar.gz" -C "$tmp"
    "$tmp/$name/rwc" --version >/dev/null || die "the downloaded rwc does not run on this system"

    link=$bin_dir/rwc
    if [ -e "$link" ] && [ ! -L "$link" ]; then
        die "$link exists and is not a link; move it away or set RW_BIN_DIR"
    fi
    rm -rf "${install_dir:?}/$version"
    mv "$tmp/$name" "$install_dir/$version"
    ln -sfn "$install_dir/$version/rwc" "$link"
    say "installed $("$link" --version) to $install_dir/$version"

    case ":$PATH:" in
        *":$bin_dir:"*) ;;
        *) say "add it to your PATH:  export PATH=\"$bin_dir:\$PATH\"" ;;
    esac
    if ! command -v clang >/dev/null 2>&1 && ! command -v cc >/dev/null 2>&1; then
        say "rwc needs a C compiler to link programs: install clang"
    fi
    say "rwc also needs the Boehm GC: brew install bdw-gc, or apt install libgc-dev"
}

main "$@"
