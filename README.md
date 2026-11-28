# [Hive Bootstrap Engine](http://hive.pt)

Shared engine of the bootstrap scripts, it clones and keeps updated the set of git repositories described by a JSON configuration, under Windows, Linux and macOS.

The engine holds no configuration and no credentials, each set of repositories is described by a `bootstrap.json` file that lives in its own (configuration) repository.

## Quick start

Inside the target directory download the engine script and run the repair operation with the address of the configuration repository, which downloads the scripts and the configuration and then clones every one of the repositories:

```bash
curl -fsSLO https://raw.githubusercontent.com/hivesolutions/bootstrap-engine/master/lib/bootstrap.py
python3 bootstrap.py --repair git@github.com:owner/bootstrap.git
```

Under Windows use `curl.exe` (included since Windows 10) and the `py` launcher:

```bat
curl.exe -fsSLO https://raw.githubusercontent.com/hivesolutions/bootstrap-engine/master/lib/bootstrap.py
py -3 bootstrap.py --repair git@github.com:owner/bootstrap.git
```

From then on run `./update.sh` (or `update.bat` under Windows) to update both the scripts and the repositories.

The bootstrap operation may take a while depending on the current size of the repositories.

## Commands

| Command | Description |
| --- | --- |
| `--bootstrap` | Clones the repositories that do not exist yet |
| `--update` | Updates (pulls) the repositories, cloning the missing ones |
| `--update-minimal` | Same as `--update` but for the minimal set of repositories |
| `--download [origin]` | Downloads the latest version of the scripts and of the configuration |
| `--repair [origin]` | Downloads the scripts and the configuration and re-applies the update with them |

The `bootstrap.sh` and `update.sh` scripts (`bootstrap.bat` and `update.bat` under Windows) run `--download` followed by `--bootstrap` or `--update`. They can be run from any directory and select the Python interpreter by themselves (`python3` or `python`, preferring the `py` launcher under Windows), set the `PYTHON` variable to use a specific one.

In case any of the repositories fails to be cloned or updated the scripts list the ones that failed and exit with an error.

The repositories are cloned and updated 8 at a time (in parallel), with the output of each one of them printed at once when it finishes, and each host is probed once (`git ls-remote`) before them so that a prompt (eg: an unknown SSH host key) is answered only once. Set the `BOOTSTRAP_JOBS` variable (or the `jobs` value of the configuration) to change the number of repositories at a time, eg: `BOOTSTRAP_JOBS=1 ./update.sh` runs them one at a time, as needed for SSH keys that ask for a passphrase without an SSH agent.

## Fixes

The update fixes the common problems that would otherwise make a repository fail (or block the whole update):

* An origin that points to the repository using another address (eg: cloned using HTTPS, with a credential helper that is now broken, or using an old name of the host of the same service, as `bitbucket.org` now moved into `ssh.bitbucket.org`) is changed to the address of the configuration (SSH), an origin that points to another repository (eg: a fork) is left as it is
* The SSH addresses of a host whose SSH access moved (eg: `bitbucket.org` into `ssh.bitbucket.org`) are migrated, both for the new clones and for the origins of the existing ones, even before the configuration is updated
* A repository with an operation in progress (eg: a merge awaiting its commit, a rebase, a cherry pick or a revert) is never touched, as stashing it would lose its state, and is reported
* Uncommitted changes never block the update (eg: a pull with rebase), they are stashed during the pull and applied back afterwards with the staged changes still staged, staying in the stash in case they conflict with the pulled changes, while the conflicts that the update leaves in the submodules are reported as failures
* A branch that is gone from the remote (eg: deleted when its pull request was merged) is switched to the default branch of the remote and updated, its uncommitted changes are stashed first (`git stash list`) and applied back (staged ones staged) when the switch fails, the gone branch is kept and a repository with unresolved conflicts is never switched
* An empty directory is cloned into, while a directory that is not a git repository is reported and no command is run inside of it (git never looks above the current directory)
* git never prompts for credentials (`GIT_TERMINAL_PROMPT=0`), so a missing credential fails the repository instead of blocking the update
* A machine where git has no email configured (eg: a new one) uses `bootstrap@localhost` through the `EMAIL` variable, which git only uses when no email is configured (so it never overrides the identity of a repository or of a submodule), so that the changes can still be stashed, as older versions of git require it

## Configuration

```json
{
    "origin": "git@github.com:owner/bootstrap.git",
    "branch": "master",
    "services": {
        "github": {
            "url": "git@github.com:owner/{name}.git",
            "repositories": ["first", "second"],
            "minimal": ["first"]
        },
        "gitlab": {
            "url": "ssh://git@gitlab.example.com:2222/group/{name}.git",
            "active": false,
            "repositories": ["third"]
        }
    }
}
```

| Key | Description |
| --- | --- |
| `origin` | The address of the configuration repository, from where `--download` retrieves the `bootstrap.json` file |
| `branch` | The branch of the configuration repository, `master` by default |
| `engine` | The address of the engine repository, this repository by default |
| `jobs` | The number of repositories cloned or updated at a time, `8` by default (at most `32`), the `BOOTSTRAP_JOBS` variable takes precedence |
| `services.<name>.url` | The clone address of the repositories, with `{name}` replaced by the name of each repository |
| `services.<name>.active` | If the repositories of the service are cloned and updated, `true` by default |
| `services.<name>.repositories` | The names of the repositories of the service |
| `services.<name>.minimal` | The names of the repositories used by `--update-minimal` |

As the names and the clone addresses of the repositories are used in shell commands they may only contain letters, digits and the `.`, `_` and `-` characters (plus `@`, `:`, `/`, `~` and `+` for the addresses), a repository listed more than once (eg: under two services, with names compared case insensitively) is handled only once.

## Access

No credentials are ever stored, the repositories are cloned and updated by git using the SSH keys of the machine, and the scripts and the configuration are downloaded using the first of the following methods that works:

1. git, using the SSH keys of the machine (no credentials are needed for this public engine)
2. The `gh` or `glab` CLI, using its own stored login (`gh auth login` or `glab auth login`)
3. HTTP, using the token in the `GH_TOKEN`/`GITHUB_TOKEN` or `GITLAB_TOKEN` variables (or no token for public repositories)

When all of them fail the error lists the reason for each one of them, eg: a missing SSH key, a CLI that is not installed and no token set.

To prepare a new machine generate an SSH key and register it using the CLIs, eg: `gh ssh-key add ~/.ssh/id_ed25519.pub` and `glab ssh-key add ~/.ssh/id_ed25519.pub`.

## Repair

A directory whose scripts are broken or outdated (eg: an old version that is no longer able to download itself) or whose configuration is broken is repaired by downloading the engine script again and re-applying the configuration:

```bash
curl -fsSLO https://raw.githubusercontent.com/hivesolutions/bootstrap-engine/master/lib/bootstrap.py
python3 bootstrap.py --repair git@github.com:owner/bootstrap.git
```

The repair downloads the latest version of the scripts and of the configuration (replacing a broken `bootstrap.json`), validating them before writing any of the files, and then re-applies the update using the downloaded version of the script, updating the existing repositories and cloning the missing ones. With a valid configuration in place the origin may be omitted (`python3 bootstrap.py --repair`).

## Development

```bash
pip install pytest
pytest
```
