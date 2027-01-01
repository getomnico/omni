# Upgrade tests

This suite installs a published release, fills it with test data, upgrades it, and checks that everything still works. Run it by hand before you tag a release. It isn't part of CI, because it needs Docker and takes about 20 minutes.

```bash
cd tests/upgrade
uv run python run.py 0.2.6 0.2.7
```

The first version must be published, and 0.2.5 is the oldest one that works. If the second version isn't published yet, the suite packages `origin/master` under that version and uses the `master` images, so wait until CI has finished on master.

| Option | Use |
|---|---|
| `--only compose` | Run one kind of install: `compose`, `helm`, `restricted` or `terraform`. You can repeat it. |
| `--ref <commit>` | Package another commit as the new version. |
| `--images <tag>` | Use images with another tag as the new version. |
| `--keep` | Leave the last installs running, so you can look into a failure. |

## What it tests

- **Docker Compose:** runs `omni upgrade`, using the command built from the new version.
- **Helm:** runs `helm upgrade` on a local Kubernetes cluster.
- **Restricted Helm:** the same upgrade, with `podSecurity.restricted` on and a separate database. The containers run as a user id that has no name in the images, and the database login can't create roles or extensions. 0.2.6 doesn't install this way, so a run that starts from 0.2.6 installs the new version directly.
- **Terraform:** applies the old and then the new config to pretend AWS and Google Cloud accounts. It checks that nothing holding data is replaced, that the migrations run, and that every service moves to the new version. Nothing really starts, so this doesn't test the running services.

After the Compose and Helm upgrades, it checks these things:

- All services are healthy, run the new version and didn't crash on the way.
- All migrations ran, and every old database row is unchanged, apart from a few tables that Omni rewrites in normal use.
- Sign-in, search, chat, uploads, skills, API keys, scheduled tasks and syncs work.
- Three people can each find and open only the documents they may read, through search, chat, API keys and tasks.

The model, the website and one connector are stand-ins (`fixture.py`), so a run costs nothing and gives the same answers each time. The suite doesn't test real AI providers, real app data or the enterprise images.

## What you need

- `cargo`, `docker`, `gh` (signed in), `git`, `helm`, `kind`, `kubectl`, `openssl`, `terraform` and `uv`
- 40 GB of free disk and 8 GB of free memory
- Free ports 15000, 15580, 18443 and 18444

The installs run in a Docker daemon and a Kubernetes cluster of their own, so they don't touch a dev stack on the same machine. The suite removes both at the end. Logs stay in `~/.cache/omni-upgrade-tests/runs`, which you can delete.

## Keeping it up to date

- If an upgrade changes old rows on purpose, add the table to `EXPECTED_CHANGES` in `snapshot.py`.
- When a feature stores something new, add it to `seed.py` and check it in `checks.py`. `seed.py` has to work on the old release too.
