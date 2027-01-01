"""Check lookups and deletion in the private records scenario."""

import json
import os
from pathlib import Path
import subprocess
import sys


def check(binary, segment):
    def run(*args):
        return subprocess.check_output([binary, "desktop-capture", *args], text=True, timeout=30)

    def records(*args):
        return json.loads(run(*args, "--style", "json"))

    def require(found, description):
        if not found:
            raise AssertionError(description)
        print("ok   ", description)

    work = Path(os.environ["W"]).resolve()
    if work not in Path(os.environ["ATUIN_HOME"]).resolve().parents:
        raise RuntimeError("Expected a private desktop harness")
    hits = records("search", "lighthouse", "--after", "1h", "--kind", "active")
    snapshot = next(hit["snapshot"] for hit in hits if hit["segment"] == segment)
    require(segment in run("log"), "the log identifies the editor segment")
    require("gedit" in run("stats").lower(), "stats list the editor")
    require(snapshot in run("snapshots", segment), "the segment lists its matched snapshot")
    require(any(row["snapshot"] == snapshot for row in records("snapshots", segment)),
            "the JSON listing agrees with the text listing")
    selected = run("show", segment, "--snapshot", snapshot)
    require("A lighthouse beside the bay." in selected, "the source text is present")
    require(run("show", snapshot) == selected, "both forms of show select the same snapshot")
    require(snapshot in run("search", "lighthouse", "--app", "gedit"), "text search returns the same hit")
    run("delete", "--app", "unrelated-editor", "--yes")
    require(selected == run("show", snapshot), "deleting another application preserves the text")
    run("delete", "--id", snapshot, "--yes")
    require(not records("search", "lighthouse"), "deletion removes the indexed text")
    require(all(row["segment"] != segment for row in records("log")), "deletion removes the segment")


if __name__ == "__main__":
    check(*sys.argv[1:])
