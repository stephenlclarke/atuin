FROM mcr.microsoft.com/devcontainers/rust:1-bookworm

# --- system + build deps ---
# protobuf-compiler: atuin daemon (tonic/prost) needs protoc at build time.
# mold: fast linker, big win on iterative Rust builds.
RUN apt-get update && apt-get install -y --no-install-recommends \
      openssh-server zsh tmux ripgrep fd-find jq \
      protobuf-compiler mold clang \
      sqlite3 libssl-dev pkg-config && \
    rm -rf /var/lib/apt/lists/* && \
    mkdir -p /run/sshd && \
    rustup component add rust-analyzer clippy rustfmt && \
    rustup toolchain install nightly --profile minimal --component rustfmt && \
    cargo install cargo-nextest --locked && \
    # Cargo reads the shared CARGO_HOME for root, dev and vscode.
    printf '%s\n' '[target.x86_64-unknown-linux-gnu]' 'linker = "clang"' \
        'rustflags = ["-C", "link-arg=-fuse-ld=mold"]' >> "${CARGO_HOME:-/usr/local/cargo}/config.toml" && \
    useradd --create-home --shell /usr/bin/zsh --groups sudo dev && \
    echo 'dev ALL=(root) NOPASSWD:ALL' > /etc/sudoers.d/dev && \
    chmod 0440 /etc/sudoers.d/dev && \
    visudo -c -f /etc/sudoers.d/dev && \
    chsh -s /usr/bin/zsh root

COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

# Everything past this point runs as dev, so per-user installs land in
# /home/dev rather than /root.
USER dev
# HOME is set explicitly: Kubernetes does not always derive it from the image
# USER, and claude/git/gh all resolve their config through it.
ENV HOME=/home/dev

# --- claude code ---
# Binary only. Credentials are NEVER baked in: this image is published to a
# shared registry, so anything in a layer is readable by anyone who can pull it.
# Auth arrives at runtime via CLAUDE_CODE_OAUTH_TOKEN (see the sandbox template).
# The native installer puts the launcher in ~/.local/bin, so it needs to be in
# PATH for non-login shells (kubectl exec).
RUN curl -fsSL https://claude.ai/install.sh | bash
ENV PATH="/home/dev/.local/bin:${PATH}"

ENTRYPOINT ["/entrypoint.sh"]
