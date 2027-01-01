"""Generate the fork's release workflow with verified tools and scoped permissions.

Run from the repository root with the pinned dist on PATH. The default checks
for drift. Pass --write to update the workflow after changing its inputs.
"""

import argparse
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

WORKFLOW = Path(".github/workflows/release.yml")
CONFIG = Path("dist-workspace.toml")


def generate():
    # Isolate dist's writes from the real checkout, even on a failed check.
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        files = subprocess.check_output(["git", "ls-files", "-z"])
        for name in files.split(b"\0"):
            path = Path(os.fsdecode(name))
            if path.is_file() and path != WORKFLOW:
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, root / path, follow_symlinks=False)

        config = CONFIG.read_text().replace('allow-dirty = ["msi", "ci"]', 'allow-dirty = ["msi"]')
        (root / CONFIG).write_text(config)
        subprocess.run(["dist", "generate", "--mode", "ci"], cwd=root, check=True)
        return (root / WORKFLOW).read_text()


def replace_block(text, start, end, replacement):
    # Treat a changed template as an error rather than patching a different job.
    if text.count(start) != 1:
        raise ValueError(f"Check the dist template for {start!r}")
    before, rest = text.split(start)
    return before + replacement + rest[rest.index(end):]


def harden(text):
    text = replace_block(text, "\npermissions:\n", "# This task", '\npermissions:\n  contents: read\n\n')
    text = replace_block(text, "  host:\n", "    needs:", "  host:\n    permissions:\n      contents: write\n")
    install = """      - name: Install verified dist
        shell: bash
        run: bash .github/dist-install.sh
"""
    text = replace_block(text, "      - name: Install dist\n        #", "      - name: Cache dist", install + """      - name: Check release workflow
        run: python3 .github/dist-workflow.py
""")
    text = replace_block(text, "      - name: Install dist\n", "      # Get the dist-manifest", install)
    # No target uses a container. Fail early if a future runner lacks the toolchain.
    text = replace_block(text, "      - name: Install Rust non-interactively", '      - name: "Install Node"', """      - name: Check the container toolchain
        if: ${{ matrix.container }}
        shell: bash
        run: cargo --version
""")
    text = text.replace("      # - install-dist: expression to run to install dist on the runner\n", "")
    # The two upload steps each write one multiline Actions output.
    for command in ("dist print-upload-files-from-manifest --manifest dist-manifest.json",
                    'jq --raw-output ".upload_files[]" dist-manifest.json'):
        block = f'''          echo "paths<<EOF" >> "$GITHUB_OUTPUT"
          {command} >> "$GITHUB_OUTPUT"
          echo "EOF" >> "$GITHUB_OUTPUT"'''
        if text.count(block) != 1:
            raise ValueError(f"Check the upload step for {command}")
        text = text.replace(block, f'''          {{
            echo "paths<<EOF"
            {command}
            echo "EOF"
          }} >> "$GITHUB_OUTPUT"''')
    text = text.replace('> $RUNNER_TEMP/notes.txt', '> "$RUNNER_TEMP/notes.txt"')
    text = text.replace(' $PRERELEASE_FLAG --title', ' ${PRERELEASE_FLAG:+"$PRERELEASE_FLAG"} --title')
    return "# Regenerate with python3 .github/dist-workflow.py --write\n" + text


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    expected = harden(generate())
    if args.write:
        WORKFLOW.write_text(expected)
    elif WORKFLOW.read_text() != expected:
        raise SystemExit("Release workflow is stale. Run python3 .github/dist-workflow.py --write")
