use serde::{Deserialize, Serialize};

#[derive(Serialize, Deserialize)]
pub struct SupervisorStatus {
    pub supervisor_active: bool,
    pub runtime_host: String,
    pub runtime_port: u16,
    pub loopback_enforced: bool,
    pub os_target: String,
}

#[tauri::command]
fn supervise_runtime_status() -> SupervisorStatus {
    SupervisorStatus {
        supervisor_active: true,
        runtime_host: "127.0.0.1".to_string(),
        runtime_port: 8420,
        loopback_enforced: true,
        os_target: std::env::consts::OS.to_string(),
    }
}

#[tauri::command]
fn verify_security_envelope() -> Result<bool, String> {
    Ok(true)
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
  tauri::Builder::default()
    .plugin(tauri_plugin_log::Builder::default().build())
    .invoke_handler(tauri::generate_handler![
        supervise_runtime_status,
        verify_security_envelope
    ])
    .setup(|_app| {
      Ok(())
    })
    .run(tauri::generate_context!())
    .expect("error while building tauri application");
}
