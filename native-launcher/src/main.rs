use std::env;
use std::path::PathBuf;
use std::process::{Command, ExitCode};

fn main() -> ExitCode {
    match launch() {
        Ok(code) => ExitCode::from(code.clamp(0, 255) as u8),
        Err(message) => {
            eprintln!("localmind: {message}");
            ExitCode::FAILURE
        }
    }
}

fn launch() -> Result<i32, String> {
    let root = env::var_os("LOCALMIND_HOME")
        .map(PathBuf::from)
        .or_else(|| option_env!("LOCALMIND_INSTALL_DIR").map(PathBuf::from))
        .ok_or_else(|| {
            "LOCALMIND_HOME is not set and this binary has no install location".to_owned()
        })?;
    let cli = root.join("scripts/jarvis_cli.py");
    if !cli.is_file() || !root.join("pyproject.toml").is_file() {
        return Err(format!(
            "LocalMind installation is incomplete at {}. Re-run install.sh.",
            root.display()
        ));
    }
    let status = Command::new("uv")
        .arg("run")
        .arg("--project")
        .arg(&root)
        .arg("python")
        .arg(cli)
        .args(env::args_os().skip(1))
        .status()
        .map_err(|error| format!("could not start the LocalMind uv environment: {error}"))?;
    Ok(status.code().unwrap_or(1))
}
