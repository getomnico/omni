use crate::UpgradeArgs;
use crate::compose::{Deployment, check_docker_available};
use crate::diagnostics;
use crate::env_file::{EnvFile, image_tag_from_release_tag};
use crate::managed_files;
use crate::output;
use crate::releases::{self, DOCKER_COMPOSE_ASSET};
use anyhow::{Context, Result, bail};
use inquire::{Confirm, Text};
use std::path::{Path, PathBuf};

/// Memory limits that older releases wrote into `.env.example`. An upgrade keeps
/// them in `.env`, which leaves extraction in omni-ai with too little memory.
const OLD_MEMORY_LIMITS: [(&str, &str); 2] = [
    ("OMNI_AI_MEMORY", "1g"),
    ("OMNI_CONNECTOR_MANAGER_MEMORY", "3g"),
];

pub async fn run(args: UpgradeArgs) -> Result<()> {
    let deployment = Deployment::discover(args.install.install_dir.clone())?;
    preflight()?;

    let current_version = deployment
        .env
        .value("OMNI_VERSION")
        .unwrap_or_else(|| "latest".into());
    let release = releases::resolve_release(args.to.as_deref()).await?;
    let image_tag = image_tag_from_release_tag(&release.tag_name);
    release.asset(DOCKER_COMPOSE_ASSET)?;

    println!(
        "Preparing Omni upgrade: {} -> {} (image tag {})",
        current_version, release.tag_name, image_tag
    );

    let temp = tempfile::tempdir().context("failed to create temporary directory")?;
    let archive_path = temp.path().join(DOCKER_COMPOSE_ASSET);
    let extract_dir = temp.path().join("release");

    if args.dry_run {
        println!("dry run: downloading release asset for diff only");
    }
    releases::download_asset_verified(&release, DOCKER_COMPOSE_ASSET, &archive_path).await?;
    releases::extract_docker_compose_archive(&archive_path, &extract_dir)?;

    let mut file_changes = managed_files::analyze(&deployment.root, &extract_dir)?;
    apply_first_upgrade_local_edit_detection(
        &deployment,
        &current_version,
        &release.tag_name,
        &extract_dir,
        temp.path(),
        &mut file_changes,
    )
    .await?;
    let target_env_example = extract_dir.join(".env.example");
    let env_plan = build_env_plan(&deployment.env_file, &target_env_example, &image_tag)?;

    println!("\nManaged file changes:");
    output::print_file_changes(&file_changes);
    print_env_plan(&env_plan);

    let local_edits: Vec<_> = file_changes
        .iter()
        .filter(|change| change.local_edit_detected)
        .collect();
    if !local_edits.is_empty() && !args.force {
        println!("\nLocal edits were detected in managed files:");
        for change in local_edits {
            println!("  - {}", change.path);
        }
        println!("Use --force to continue after reviewing the backup/override-file guidance.");
        bail!("refusing to overwrite locally edited managed files without --force");
    }

    if args.dry_run {
        println!("\nDry run complete. No files were changed and Docker Compose was not run.");
        return Ok(());
    }

    if !args.yes && !confirm("Proceed with the upgrade?", false)? {
        println!("Upgrade cancelled.");
        return Ok(());
    }

    let backup_dir = managed_files::create_backup(&deployment.root, &[".env"])?;
    println!("Created backup at {}", backup_dir.display());

    let memory_warnings = env_plan.memory_warnings.clone();
    apply_env_plan(&deployment.env_file, env_plan, args.yes)?;
    managed_files::replace_managed_files(&deployment.root, &extract_dir, false)?;

    if !args.skip_pull {
        println!("\nPulling images...");
        deployment.compose_stream(["pull"])?;
    }

    if !args.skip_up {
        println!("\nRecreating services...");
        deployment.compose_stream(["up", "-d", "--remove-orphans"])?;
    }

    println!("\nRunning post-upgrade doctor summary...");
    let refreshed = Deployment::discover(Some(deployment.root.clone()))?;
    let report = diagnostics::run_doctor(&refreshed, false, "10m").await;
    output::print_doctor_report(&report);

    println!("\nUpgrade complete.");
    print_memory_warnings(&memory_warnings);
    println!("Rollback files are in {}", backup_dir.display());
    println!(
        "To roll back manually, restore files from that directory, ensure OMNI_VERSION={} in .env, then run:\n  {}\n  {}",
        current_version,
        refreshed.compose_command_string(["pull"]),
        refreshed.compose_command_string(["up", "-d", "--remove-orphans"]),
    );

    Ok(())
}

fn preflight() -> Result<()> {
    let results = check_docker_available()?;
    for result in results {
        if !result.success {
            bail!("{} failed: {}", result.command, result.stderr.trim());
        }
    }
    Ok(())
}

async fn apply_first_upgrade_local_edit_detection(
    deployment: &Deployment,
    current_version: &str,
    target_release_tag: &str,
    target_extract_dir: &Path,
    temp_root: &Path,
    file_changes: &mut [managed_files::FileChange],
) -> Result<()> {
    if managed_files::manifest_exists(&deployment.root) {
        return Ok(());
    }

    if current_version == "latest" || current_version == target_release_tag {
        println!(
            "No previous managed-file manifest found; treating changed existing managed files as local edits."
        );
        managed_files::mark_changed_existing_files_as_local_edits(file_changes);
        return Ok(());
    }

    // If the current version is not a valid semver tag (e.g. "master"),
    // skip the GitHub API lookup and conservatively treat changes as local edits.
    if !releases::is_semver_tag(&current_version) {
        println!(
            "Current OMNI_VERSION {current_version} is not a semver tag; treating changed existing managed files as local edits."
        );
        managed_files::mark_changed_existing_files_as_local_edits(file_changes);
        return Ok(());
    }

    let current_release = match releases::resolve_release(Some(current_version)).await {
        Ok(release) => release,
        Err(error) => {
            eprintln!(
                "warning: could not fetch current release {current_version} for first-upgrade local edit detection: {error}"
            );
            managed_files::mark_changed_existing_files_as_local_edits(file_changes);
            return Ok(());
        }
    };

    if current_release.tag_name == target_release_tag {
        managed_files::mark_local_edits_against_base(
            file_changes,
            &deployment.root,
            target_extract_dir,
        )?;
        return Ok(());
    }

    let current_archive_path = temp_root.join("current-omni-docker-compose.tar.gz");
    let current_extract_dir = temp_root.join("current-release");
    if let Err(error) = releases::download_asset_verified(
        &current_release,
        DOCKER_COMPOSE_ASSET,
        &current_archive_path,
    )
    .await
    .and_then(|_| {
        releases::extract_docker_compose_archive(&current_archive_path, &current_extract_dir)
    }) {
        eprintln!(
            "warning: could not inspect current release {} for first-upgrade local edit detection: {error}",
            current_release.tag_name
        );
        managed_files::mark_changed_existing_files_as_local_edits(file_changes);
        return Ok(());
    }

    managed_files::mark_local_edits_against_base(
        file_changes,
        &deployment.root,
        &current_extract_dir,
    )?;
    Ok(())
}

#[derive(Debug)]
struct EnvPlan {
    image_tag: String,
    missing: Vec<(String, String)>,
    removed: Vec<String>,
    memory_warnings: Vec<String>,
}

fn build_env_plan(env_path: &Path, target_env_example: &Path, image_tag: &str) -> Result<EnvPlan> {
    let local = EnvFile::load(env_path)?;
    let target = EnvFile::load(target_env_example).with_context(|| {
        format!(
            "release asset did not include expected {}",
            target_env_example.display()
        )
    })?;
    let diff = local.diff_against_template(&target);
    let missing = diff
        .missing
        .into_iter()
        .map(|key| {
            let default = target.raw_value(&key).unwrap_or_default();
            (key, default)
        })
        .collect();
    let memory_warnings = OLD_MEMORY_LIMITS
        .iter()
        .filter_map(|(key, old)| {
            let new = target.value(key)?;
            let unchanged = local.value(key)?.eq_ignore_ascii_case(old);
            (unchanged && !new.eq_ignore_ascii_case(old)).then(|| {
                format!("{key} in .env is still the old example value {old}; set it to {new}")
            })
        })
        .collect();
    Ok(EnvPlan {
        memory_warnings,
        image_tag: image_tag.to_string(),
        missing,
        removed: diff.removed,
    })
}

fn print_env_plan(plan: &EnvPlan) {
    println!("\n.env changes:");
    println!("  - set OMNI_VERSION={}", plan.image_tag);
    if plan.missing.is_empty() {
        println!("  - no missing variables from target .env.example");
    } else {
        println!("  - missing variables to review/add:");
        for (key, default) in &plan.missing {
            if default.is_empty() {
                println!("    {key}");
            } else {
                println!("    {key}={default}");
            }
        }
    }
    if !plan.removed.is_empty() {
        println!("  - variables no longer present in target template (left untouched):");
        for key in &plan.removed {
            println!("    {key}");
        }
    }
    print_memory_warnings(&plan.memory_warnings);
}

fn print_memory_warnings(warnings: &[String]) {
    for warning in warnings {
        println!("\nWarning: {warning}");
    }
}

fn apply_env_plan(env_path: &Path, plan: EnvPlan, yes: bool) -> Result<()> {
    let mut env = EnvFile::load(env_path)?;
    env.set("OMNI_VERSION", plan.image_tag);

    let mut additions = Vec::new();
    if !plan.missing.is_empty() {
        println!("\nNew/missing env vars found. They are warnings, not hard errors.");
        let should_add = yes || confirm("Append missing variables to .env now?", true)?;
        if should_add {
            for (key, default) in plan.missing {
                let value = if yes {
                    default
                } else {
                    Text::new(&format!("Value for {key}"))
                        .with_default(&default)
                        .prompt()
                        .unwrap_or(default)
                };
                additions.push((key, value));
            }
        }
    }
    env.append_section("Added by omni upgrade", &additions);
    env.save(env_path)?;
    Ok(())
}

fn confirm(message: &str, default: bool) -> Result<bool> {
    Ok(Confirm::new(message).with_default(default).prompt()?)
}

#[allow(dead_code)]
fn _assert_paths(_: PathBuf) {}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    const TEMPLATE: &str =
        "OMNI_AI_MEMORY=3g\nOMNI_CONNECTOR_MANAGER_MEMORY=1g\nSECRET=\nADDED=yes\n";

    fn plan_for(env: &str) -> (tempfile::TempDir, PathBuf, EnvPlan) {
        let tmp = tempfile::tempdir().unwrap();
        let env_path = tmp.path().join(".env");
        let template_path = tmp.path().join(".env.example");
        fs::write(&env_path, env).unwrap();
        fs::write(&template_path, TEMPLATE).unwrap();
        let plan = build_env_plan(&env_path, &template_path, "9.9.9").unwrap();
        (tmp, env_path, plan)
    }

    #[test]
    fn keeps_user_values_and_appends_missing_variables() {
        let (_tmp, env_path, plan) = plan_for(
            "# mine\nSECRET=hunter2 # note\nOMNI_AI_MEMORY=8g\nOMNI_CONNECTOR_MANAGER_MEMORY=2g\n",
        );
        assert!(plan.memory_warnings.is_empty());
        assert!(!format!("{plan:?}").contains("hunter2"));

        apply_env_plan(&env_path, plan, true).unwrap();
        let written = fs::read_to_string(&env_path).unwrap();
        assert!(written.starts_with("# mine\nSECRET=hunter2 # note\nOMNI_AI_MEMORY=8g\n"));
        assert!(written.contains("ADDED=yes"));
        assert!(written.contains("OMNI_VERSION=9.9.9"));
    }

    #[test]
    fn warns_about_old_example_memory_limits() {
        let (_tmp, _, plan) = plan_for("OMNI_AI_MEMORY=\"1G\"\nOMNI_CONNECTOR_MANAGER_MEMORY=3g\n");
        assert_eq!(plan.memory_warnings.len(), 2);
        assert!(plan.memory_warnings[0].contains("OMNI_AI_MEMORY"));
        assert!(plan.memory_warnings[0].ends_with("set it to 3g"));
    }
}
