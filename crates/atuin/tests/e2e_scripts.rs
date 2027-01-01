//! File-backed script creation and editing through the CLI.

#![cfg(all(unix, feature = "client"))]

mod common;

use common::FreshEnv;
use rstest::rstest;

#[rstest]
fn script_edits_read_the_new_contents_of_the_same_file() {
    let env = FreshEnv::new();
    let source = env.home().join("source script.sh");
    for (operation, contents) in [("new", "echo original"), ("edit", "echo updated")] {
        std::fs::write(&source, contents).unwrap();
        env.run(&["scripts", operation, "demo", "--script", source.to_str().unwrap()]);
        assert_eq!(
            env.run(&["scripts", "get", "demo", "--script"]),
            format!("#!/usr/bin/env bash\n{contents}")
        );
    }
}
