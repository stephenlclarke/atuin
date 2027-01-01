#!/usr/bin/env bash
# Install the pinned cargo-dist archive on an Actions runner. Check the
# published archive digest before extracting or executing any of its files.
set -euo pipefail

version=0.31.0
case "${RUNNER_OS}-${RUNNER_ARCH}" in
  Linux-X64)
    target=x86_64-unknown-linux-gnu
    sha=cd355dab0b4c02fb59038fef87655550021d07f45f1d82f947a34ef98560abb8 ;;
  Linux-ARM64)
    target=aarch64-unknown-linux-gnu
    sha=382cc29ff91ef12a5bf78ad8ee1804661d24e2fbe64b1bdedd6078723b677ae5 ;;
  macOS-ARM64)
    target=aarch64-apple-darwin
    sha=decb01c64c12501931c3cac3111b368a7f48adf8d9e65455c08e5757b9a1fd6f ;;
  macOS-X64)
    target=x86_64-apple-darwin
    sha=fd4d8f9f07802359cbcdc52bac3abd7d5201c4b73a7cbcdd6faca2232a389f0c ;;
  Windows-X64 | Windows-ARM64)
    # This release ships only the x64 Windows executable.
    target=x86_64-pc-windows-msvc
    sha=a14e17557b269b101405e0cc6b647581d56313c954a51c7fddd423bba21e17b2 ;;
  *) echo "Unsupported runner: $RUNNER_OS-$RUNNER_ARCH" >&2; exit 1 ;;
esac

archive="cargo-dist-$target.tar.xz"
if [[ $RUNNER_OS == Windows ]]; then archive="cargo-dist-$target.zip"; fi
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
curl --proto '=https' --tlsv1.2 -fsSL --retry 3 -o "$archive" \
  "https://github.com/axodotdev/cargo-dist/releases/download/v$version/$archive"
if [[ $RUNNER_OS == macOS ]]; then
  printf '%s  %s\n' "$sha" "$archive" | shasum -a 256 -c -
else
  printf '%s  %s\n' "$sha" "$archive" | sha256sum -c -
fi
mkdir -p "$HOME/.cargo/bin"
if [[ $RUNNER_OS == Windows ]]; then
  # Windows' built-in bsdtar supports zip. Git Bash's GNU tar does not.
  /c/Windows/System32/tar.exe -xf "$archive" dist.exe
  cp dist.exe "$HOME/.cargo/bin/"
else
  tar -xJf "$archive" "cargo-dist-$target/dist"
  install -m 700 "cargo-dist-$target/dist" "$HOME/.cargo/bin/dist"
fi
