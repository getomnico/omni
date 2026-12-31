use anyhow::{Result, bail};
use omni_connector_manager::connector_auth::ConnectorSecrets;
use std::env;

#[tokio::main]
async fn main() -> Result<()> {
    let args: Vec<String> = env::args().skip(1).collect();
    match args.iter().map(String::as_str).collect::<Vec<_>>()[..] {
        [] => omni_connector_manager::run_server().await,
        ["connector-secret", connector_id] => {
            println!(
                "{}",
                ConnectorSecrets::from_env()?.secret_for(connector_id)?
            );
            Ok(())
        }
        _ => bail!("Usage: omni-connector-manager [connector-secret <connector id>]"),
    }
}
