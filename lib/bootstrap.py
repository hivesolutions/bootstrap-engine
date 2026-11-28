#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Hive Bootstrap Engine
# Copyright (c) 2008-2026 Hive Solutions Lda.
#
# This file is part of Hive Bootstrap Engine.
#
# Hive Bootstrap Engine is free software: you can redistribute it and/or modify
# it under the terms of the Apache License as published by the Apache
# Foundation, either version 2.0 of the License, or (at your option) any
# later version.
#
# Hive Bootstrap Engine is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# Apache License for more details.
#
# You should have received a copy of the Apache License along with
# Hive Bootstrap Engine. If not, see <http://www.apache.org/licenses/>.

__author__ = "João Magalhães <joamag@hive.pt>"
""" The author(s) of the module """

__copyright__ = "Copyright (c) 2008-2026 Hive Solutions Lda."
""" The copyright for the module """

__license__ = "Apache License, Version 2.0"
""" The license for the module """

import os
import re
import sys
import json
import stat
import shutil
import tempfile
import threading
import subprocess
import collections

import urllib #@UnusedImport

try: import urllib2
except ImportError: urllib2 = None

try: import urllib.request
except ImportError: urllib.request = None

PYTHON_3 = sys.version_info[0] >= 3
""" Global variable that defines if the current python
interpreter is at least Python 3 compliant, this is used
to take some of the conversion decision for runtime """

VERBOSE = True
""" The default verbosity level to be used during the
execution of the bootstrap commands """

ENGINE_ADDRESS = "https://github.com/hivesolutions/bootstrap-engine.git"
""" The address of the (public) repository of the engine
from where the scripts are retrieved, may be overridden
using the engine value of the configuration """

ENGINE_BRANCH = "master"
""" The branch of the repository of the engine from
where the scripts are retrieved """

JOBS = 8
""" The default number of repositories that are bootstrapped
or updated at the same time (in parallel), may be overridden
by the jobs value of the configuration or by the value of the
BOOTSTRAP_JOBS environment variable """

MAX_JOBS = 32
""" The maximum number of repositories that may be bootstrapped
or updated at the same time, bounding the number of concurrent
git processes (and connections to the hosts) """

NAME_REGEX = re.compile(r"^[\w.-]+\Z")
""" The regular expression that the names of the repositories
must match, as they are used in shell commands no shell special
characters (eg: spaces, quotes or semicolons) are allowed, the end
is matched with the absolute anchor, as the dollar one also matches
before a final newline (that the shell takes as a new command) """

URL_REGEX = re.compile(r"^[\w@:/.~+-]+\Z")
""" The regular expression that the clone URLs of the repositories
must match, as they are used in shell commands no shell special
characters (eg: spaces, quotes or semicolons) are allowed """

FALLBACK_EMAIL = "bootstrap@localhost"
""" The email used by git where no identity is configured (eg: a new
machine), set as the EMAIL variable that git only uses when no email is
configured (by the repository, a submodule or the machine), as older
versions of git require an identity to stash the uncommitted changes """

MIGRATIONS = {
    "bitbucket.org" : "ssh.bitbucket.org"
}
""" The git hosts whose SSH access moved into another name of the host
(eg: bitbucket moved it into ssh.bitbucket.org), applied to the SSH
addresses of the configuration so that both the new clones and the origins
of the existing ones move, even before the configuration is updated """

ALIASES = {
    "ssh.bitbucket.org" : "bitbucket.org",
    "altssh.bitbucket.org" : "bitbucket.org",
    "ssh.github.com" : "github.com"
}
""" The alternative names of the git hosts (eg: the SSH ones) that
refer to the same service, so that an origin that uses an old (or an
alternative) name of the host is fixed into the configured one, eg: the
move of the SSH access of bitbucket into ssh.bitbucket.org """

CONFIG_FILE = "bootstrap.json"
""" The name of the configuration file, read from the
current directory, that defines the origin of the configuration
and the services and repositories to bootstrap and update """

HOSTS = {
    "github" : dict(
        cli = "gh api -H \"Accept: application/vnd.github.raw\" \"repos/{project}/contents/{name}?ref={branch}\"",
        http = "https://raw.githubusercontent.com/{project}/{branch}/{name}",
        header = "Authorization",
        value = "token {token}",
        tokens = ("GH_TOKEN", "GITHUB_TOKEN"),
        safe = "/"
    ),
    "gitlab" : dict(
        cli = "glab api --hostname {host} \"projects/{project}/repository/files/{name}/raw?ref={branch}\"",
        http = "https://{host}/api/v4/projects/{project}/repository/files/{name}/raw?ref={branch}",
        header = "Private-Token",
        value = "{token}",
        tokens = ("GITLAB_TOKEN",),
        safe = ""
    )
}
""" The definition of the (CLI and HTTP) access for each of the
kinds of git hosts, used to retrieve the files when git is not
able to, the tokens are the environment variables (the same as
the ones used by the gh and glab CLIs) that may hold a token """

BOOTSTRAP_COMMANDS = (
    "git clone --recursive {url} {name}",
    "cd {name} && git submodule init && git submodule update && git submodule foreach git checkout master"
)
""" The list of commands to be used for the bootstrap
operation for a repository """

UPDATE_COMMANDS = (
    "cd {name} && git pull && git fetch --prune && git submodule init && git submodule update && git submodule foreach git checkout master && git submodule foreach git -c rebase.autoStash=true -c merge.autoStash=true pull",
)
""" The list of commands to be used for the update
operation for a repository, the uncommitted changes of the
repository are stashed around the commands (keeping the staged
changes staged) while the submodules use the autostash of git
(so that they never block the update), the options are set as
configuration values as older versions of git ignore the unknown
ones (eg: without the autostash of merges) """

FILES = {
    "nt" : (
        "lib/bootstrap.py",
        "win32/bootstrap.bat",
        "win32/update.bat"
    ),
    "unix" : (
        ("lib/bootstrap.py", stat.S_IEXEC) ,
        ("unix/bootstrap.sh", stat.S_IEXEC),
        ("unix/update.sh", stat.S_IEXEC)
    )
}
""" The map that defines the various sequences of files
to be used for retrieval under each of the os names """

COMMANDS = ("--bootstrap", "--update", "--update-minimal", "--download", "--repair")
""" The sequence of commands that are accepted by the
script, as the first argument of the command line """

USAGE = """Usage: bootstrap.py <command> [origin]

  --bootstrap         clones the repositories that do not exist yet
  --update            updates the repositories, cloning the missing ones
  --update-minimal    updates only the minimal set of repositories
  --download [origin] downloads the latest scripts and configuration
  --repair [origin]   downloads the scripts and configuration and re-applies
                      the update with them (creates a new directory as well)"""
""" The usage message to be printed for the help (or an
unknown) command of the script """

if PYTHON_3: STRINGS = (str,)
else: STRINGS = (str, unicode) #@UndefinedVariable

def urlopen(url, *args, **kwargs):
    headers = kwargs.pop("headers", {})
    if PYTHON_3: request = urllib.request.Request(url, headers = headers)
    else: request = urllib2.Request(url, headers = headers)
    if PYTHON_3: return urllib.request.urlopen(request, *args, **kwargs)
    else: return urllib2.urlopen(request, *args, **kwargs) #@UndefinedVariable

def quote(*args, **kwargs):
    if PYTHON_3: return urllib.parse.quote(*args, **kwargs)
    else: return urllib.quote(*args, **kwargs) #@UndefinedVariable

def load(path = CONFIG_FILE):
    """
    Loads the (JSON) configuration from the file in the provided
    path, by default the configuration file of the current directory.

    :type path: String
    :param path: The path to the configuration file to be loaded.
    :rtype: Dictionary
    :return: The configuration loaded from the file.
    """

    # in case the configuration file does not exist raises an
    # error that indicates how to create it (repair operation)
    if not os.path.exists(path):
        raise RuntimeError(
            "Configuration '%s' not found, use '--repair <origin>' to create it" % path
        )

    # reads the complete contents of the file and then parses
    # them as the configuration (validating them)
    file = open(path, "rb")
    try: data = file.read()
    finally: file.close()
    return _parse(data, path)

def _parse(data, name):
    # parses the data as JSON, raising an error for both invalid
    # JSON and for JSON that is not an object (configuration), the
    # BOM (as added by some windows editors) is ignored if present
    # and the order of the file is kept (on every python version)
    # as the first of the repositories listed twice is the one kept
    try:
        config = json.loads(
            data.decode("utf-8-sig"),
            object_pairs_hook = collections.OrderedDict
        )
    except ValueError as exception:
        raise RuntimeError("Invalid configuration '%s' (%s)" % (name, exception))
    if not isinstance(config, dict):
        raise RuntimeError("Invalid configuration '%s' (not an object)" % name)
    return config

def bootstrap(config, minimal = False):
    """
    "Runs" the bootstrap operation under the current directory,
    cloning the repositories of the configuration that do not
    exist yet in the current directory.

    :type config: Dictionary
    :param config: The configuration with the services and
    repositories to be used in the operation.
    :type minimal: bool
    :param minimal: If the bootstrap operation should use
    the minimal repositories list for operation.
    :rtype: List
    :return: The names of the repositories for which the
    bootstrap operation failed.
    """

    # filters the repositories of the configuration keeping only
    # the ones that do not exist yet (or that have an empty
    # directory), as only those are cloned
    repositories = [
        (name, url) for name, url in _repositories(config, minimal = minimal)\
        if _missing(name)
    ]

    # executes the commands for the bootstrap operation on each of
    # the repositories (in parallel) returning the names of the
    # repositories that failed so that they can be reported
    return _run(_bootstrap, repositories, _jobs(config))

def _bootstrap(name, url, output = None):
    # iterates over each of the bootstrap commands
    # and creates the "final" command value using
    # the repository values and then executes it, stopping
    # at the first command that fails
    for bootstrap_command in BOOTSTRAP_COMMANDS:
        command = bootstrap_command.format(name = name, url = url)
        result = execute(command, output = output)
        if not result == 0: return False

    return True

def update(config, minimal = False):
    """
    "Runs" the virtual update operation under
    the current directory for all of the repositories
    of the provided configuration.

    :type config: Dictionary
    :param config: The configuration with the services and
    repositories to be used in the operation.
    :type minimal: bool
    :param minimal: If the update operation should use
    the minimal repositories list for operation.
    :rtype: List
    :return: The names of the repositories for which the
    update operation failed.
    """

    # executes the commands for the update operation on each of
    # the repositories (in parallel) returning the names of the
    # repositories that failed so that they can be reported
    repositories = _repositories(config, minimal = minimal)
    return _run(_update, repositories, _jobs(config))

def _update(name, url, output = None):
    # in case the repository does not exist yet (or its directory
    # is empty) it's bootstrapped (cloned) instead of updated
    if _missing(name): return _bootstrap(name, url, output = output)

    # a directory that is not a git repository is refused, as running
    # git inside of it would target the repository (if any) above it
    if not os.path.exists(os.path.join(name, ".git")):
        _report(
            "Not a git repository '%s', move it away so that it's cloned again" % name,
            output = output
        )
        return False

    # a repository with an operation in progress (eg: a merge awaiting its
    # commit) is never touched, as stashing it would discard its state
    if _busy(name):
        _report(
            "Operation in progress in '%s' (eg: a merge or a rebase), not updating it" % name,
            output = output
        )
        return False

    # fixes the origin of the repository (eg: cloned using HTTPS) so
    # that the update uses the access of the configuration (SSH)
    if not _fix(name, url, output = output): return False

    # updates the repository and in case it fails because its branch
    # is gone from the remote (eg: deleted when its pull request was
    # merged) switches it to the default branch and updates it again
    if _pull(name, url, output = output): return True
    if not _gone(name, output = output): return False
    return _pull(name, url, output = output)

def _pull(name, url, output = None):
    # stashes the uncommitted changes of the repository so that they never
    # block the update (eg: a pull with rebase), instead of the autostash of
    # git that applies them back without the staged changes (index)
    stashed = _stash(name, "bootstrap: changes during the update")
    if stashed == None:
        _report(
            "Unable to stash the changes of '%s' (eg: unresolved conflicts)" % name,
            output = output
        )
        return False

    # iterates over each of the update commands
    # and creates the "final" command value using
    # the repository values and then executes it, stopping
    # at the first command that fails
    result = True
    for update_command in UPDATE_COMMANDS:
        command = update_command.format(name = name, url = url)
        result = execute(command, output = output) == 0
        if not result: break

    # applies the stashed changes back (whatever the result of the update),
    # a repository whose changes conflict with the update keeps them in
    # the stash (as git does) and is reported as a failure
    if stashed and not _unstash(name):
        _report(
            "The changes of '%s' conflict with the update, they are kept in the stash" % name,
            output = output
        )
        return False

    # the autostash of the submodules may leave conflicts in them while the
    # pull still succeeds, so the submodules are verified for unmerged files
    conflicts = result and _conflicts(name)
    if conflicts:
        _report(
            "The changes of the submodules of '%s' conflict with the update (%s)" %\
            (name, ", ".join(conflicts)),
            output = output
        )
        return False
    return result

def _busy(name):
    # verifies if the repository has an operation in progress, a merge, a
    # cherry pick or a revert (awaiting their commit) or a rebase, as their
    # state lives outside of the changes (eg: MERGE_HEAD) and is lost
    for reference in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD"):
        if _git(name, "rev-parse", "--quiet", "--verify", reference): return True
    for directory in ("rebase-merge", "rebase-apply"):
        path = _git(name, "rev-parse", "--git-path", directory)
        if path and os.path.exists(os.path.join(name, path.strip())): return True
    return False

def _conflicts(name):
    # returns the unmerged files of the submodules of the repository (with
    # the path of the submodule), for a repository without submodules there
    # is nothing to verify (and no command is run)
    if not os.path.exists(os.path.join(name, ".gitmodules")): return []
    result = _git(
        name, "submodule", "foreach", "--recursive", "git diff --name-only --diff-filter=U"
    )

    # parses the output of the submodules, each one introduced by the
    # line with its path (eg: Entering 'lib'), into the unmerged files
    conflicts, path = [], ""
    for line in (result or "").splitlines():
        if line.startswith("Entering '") and line.endswith("'"): path = line[10:-1]
        elif line.strip(): conflicts.append(path + "/" + line.strip())
    return conflicts

def _stash(name, message):
    # stashes the uncommitted changes (to tracked files) of the repository,
    # returning if a stash was really created (eg: changes that are only
    # inside of a submodule are not stashed), so that a previous stash (of
    # the user) is never the one applied back, or unset when it fails, a
    # repository without a status (eg: broken) is not stashed so that the
    # operation reports the error of git itself
    changes = _git(name, "status", "--porcelain", "--untracked-files=no")
    if changes == None or not changes.strip(): return False
    previous = _git(name, "rev-parse", "--quiet", "--verify", "refs/stash")
    if not _git(name, "stash", "push", "--quiet", "--message", message, code = True) == 0: return None
    return not _git(name, "rev-parse", "--quiet", "--verify", "refs/stash") == previous

def _unstash(name):
    # applies the stash back with the staged changes staged, falling back
    # to applying it without them (keeping the contents) and keeping it in
    # the stash (as git does) when it can not be applied at all
    if _git(name, "stash", "pop", "--quiet", "--index", code = True) == 0: return True
    return _git(name, "stash", "pop", "--quiet", code = True) == 0

def _gone(name, output = None):
    # retrieves the remote and the (remote) branch of the current branch,
    # a branch without an upstream (eg: never pushed) is not a gone one,
    # the commands are run without a shell as the names of the branches
    # come from the repository (and may hold shell special characters)
    result = _git(name, "for-each-ref", "--format=%(HEAD)%(upstream:remotename) %(upstream:remoteref)", "refs/heads")
    if result == None: return False
    current = [line[1:].split(" ") for line in result.splitlines() if line.startswith("*")]
    if not current or not current[0][0] or len(current[0]) < 2: return False
    remote, reference = current[0][0], current[0][1]

    # verifies that the branch is really gone from the remote, as the
    # update may have failed for another reason (eg: no network)
    result = _git(name, "ls-remote", "--exit-code", remote, reference, code = True)
    if not result == 2: return False

    # the changes of the repository (to tracked files) are stashed, with a
    # message that names the gone branch, so that they do not follow it to
    # the default branch while staying available (eg: git stash list), a
    # repository that can not be stashed (eg: unresolved conflicts) is not
    # switched as only the user can resolve it
    branch = reference.split("/", 2)[-1]
    stashed = _stash(name, "bootstrap: changes of %s (gone from the remote)" % branch)
    if stashed == None:
        _report(
            "Branch '%s' of '%s' is gone from the remote, not switching (unable to stash the changes)" %\
            (branch, name),
            output = output
        )
        return False

    # switches the repository to the default branch of the remote, keeping
    # the gone branch and never overwriting local files (eg: ignored by the
    # gone branch but tracked by the default one), which git can not restore,
    # a switch that fails applies the stashed changes back as they were (with
    # the staged changes staged), keeping them in the stash when it fails
    default = _default(name, remote)
    original = _git(name, "symbolic-ref", "--quiet", "--short", "HEAD")
    result = _git(name, "checkout", "--quiet", "--no-overwrite-ignore", default, code = True)
    if not result == 0:
        # a checkout may fail after switching (eg: a failing post checkout
        # hook), in which case the stash is kept and the update goes on
        current = _git(name, "symbolic-ref", "--quiet", "--short", "HEAD")
        if not current == original:
            _report(
                "Branch '%s' of '%s' is gone from the remote, switched to '%s' with errors (the branch is kept%s)" %\
                (branch, name, (current or "").strip() or default, stashed and ", the changes are stashed" or ""),
                output = output
            )
            return True
        restored = not stashed or _unstash(name)
        _report(
            "Branch '%s' of '%s' is gone from the remote, not switching to '%s' (local files would be overwritten%s)" %\
            (branch, name, default, not restored and ", the changes are in the stash" or ""),
            output = output
        )
        return False
    _report(
        "Branch '%s' of '%s' is gone from the remote, switching to '%s' (the branch is kept%s)" %\
        (branch, name, default, stashed and ", the changes are stashed" or ""),
        output = output
    )
    return True

def _default(name, remote):
    # resolves the default branch from the current head of the remote, as
    # the local one (eg: origin/HEAD) is not refreshed when the default
    # branch of the remote changes (eg: from master to main)
    result = _git(name, "ls-remote", "--symref", remote, "HEAD") or ""
    for line in result.splitlines():
        if line.startswith("ref: refs/heads/"): return line[16:].split("\t")[0]

    # falls back to the (local) head of the remote and then to the
    # master branch, the historical default branch
    result = _git(name, "symbolic-ref", "--short", "refs/remotes/%s/HEAD" % remote)
    return result and result.strip().split("/", 1)[-1] or "master"

def _git(name, *args, **kwargs):
    # runs git for the repository without a shell (the arguments are never
    # interpreted), returning its output or its exit code, a failure in
    # the first case is returned as an invalid (unset) output
    code = kwargs.get("code", False)
    process = subprocess.Popen(
        ["git", "-C", name] + list(args),
        stdout = subprocess.PIPE,
        stderr = subprocess.PIPE,
        close_fds = not os.name == "nt",
        env = _env()
    )
    stdout = process.communicate()[0]
    if code: return process.returncode
    if not process.returncode == 0: return None
    return stdout.decode("utf-8", "replace")

def _missing(name):
    # a repository is missing when its directory does not exist or
    # when it's empty (eg: created by hand), as git clones into it
    if not os.path.exists(name): return True
    return os.path.isdir(name) and not os.listdir(name)

def _fix(name, url, output = None):
    # retrieves the address of the origin of the repository, in case it
    # points to the repository of the configuration using another address
    # (eg: HTTPS instead of SSH) it's changed to the configured one, so that
    # its credentials (eg: a broken helper) are no longer used, an origin
    # for another repository (eg: a fork) is left as it is
    current = _git(name, "config", "--get", "remote.origin.url")
    if current == None: return True
    current = current.strip()
    if current == url or not _same(current, url): return True
    command = "git -C %s remote set-url origin %s" % (name, url)
    return execute(command, output = output) == 0

def _same(first, second):
    # two addresses refer to the same repository when both the host and
    # the project match, whatever their protocol and the name of the host
    # (eg: bitbucket.org and ssh.bitbucket.org), the project is compared
    # case insensitively only for the hosts that are known to be case
    # insensitive (eg: github), as a plain git server may not be
    first_kind, first_host, first_project = _host(first)
    _second_kind, second_host, second_project = _host(second)
    if not first_host or not first_project: return False
    if not _canonical(first_host) == _canonical(second_host): return False
    if first_kind: return first_project.lower() == second_project.lower()
    return first_project == second_project

def _canonical(host):
    # returns the canonical (lower case) name of the host, resolving
    # its alternative names (eg: ssh.bitbucket.org into bitbucket.org)
    host = host.lower()
    return ALIASES.get(host, host)

def _run(method, repositories, jobs = 1):
    # in case a single job is requested runs the method for each of
    # the repositories sequentially, streaming the output of the
    # commands so that they may interact with the terminal
    if jobs <= 1:
        return [name for name, url in repositories if not _call(method, name, url)]

    # probes each of the hosts once (and sequentially) before the parallel
    # execution, so that an interaction with the terminal (eg: confirming
    # an unknown SSH host key) happens once per host and not once per job
    # (local addresses are not probed, as they never prompt)
    hosts = set()
    for name, url in repositories:
        if _local(url): continue
        host = _host(url)[1]
        if host in hosts: continue
        hosts.add(host)
        _probe(url)

    # starts the structures that are shared by the worker threads
    # (under the lock) to pick the next repository and to report
    # the progress, the failures and the errors of the operation
    lock = threading.Lock()
    state = dict(index = 0, count = 0)
    failures = set()
    errors = []
    total = len(repositories)

    def worker():
        while True:
            with lock:
                if errors or state["index"] == total: return
                name, url = repositories[state["index"]]
                state["index"] += 1

            # runs the method capturing its output, that is printed at
            # once (as a block) so that the outputs of the repositories
            # running at the same time are never interleaved, the failure
            # is recorded before printing so that it's never lost and an
            # error while printing stops the operation (in the main thread)
            output = []
            result = _call(method, name, url, output = output)
            with lock:
                state["count"] += 1
                if not result: failures.add(name)
                suffix = not result and " (failed)" or ""
                try:
                    _print("[%d/%d] %s%s" % (state["count"], total, name, suffix))
                    for line in output: _print(line)
                    sys.stdout.flush()
                except Exception as exception:
                    errors.append(exception)
                    return

    threads = [threading.Thread(target = worker) for _index in range(min(jobs, total))]
    for thread in threads:
        thread.daemon = True
        thread.start()

    # waits for each of the threads using a timeout, so that the
    # main thread remains responsive to an interruption (ctrl+c)
    for thread in threads:
        while thread.is_alive(): thread.join(0.1)

    # raises the error of a worker thread (if any) so that an operation
    # that was stopped is never reported as a successful one
    if errors: raise errors[0]

    # returns the names of the repositories that failed in the
    # order of the configuration (not the one of completion)
    return [name for name, _url in repositories if name in failures]

def _probe(url):
    # lists the head reference of the repository discarding the output,
    # with the terminal still available for any prompt (eg: an unknown
    # SSH host key), a failure is ignored as the operation reports it
    devnull = open(os.devnull, "wb")
    try:
        return subprocess.call(
            "git ls-remote --quiet %s HEAD" % url,
            stdout = devnull,
            shell = True,
            env = _env()
        )
    finally:
        devnull.close()

def _call(method, name, url, output = None):
    # calls the method for the repository converting an unexpected
    # error into a failure (with its message), so that the remaining
    # repositories are still processed (eg: by the other threads)
    try: return method(name, url, output = output)
    except Exception as exception:
        _report("Error for '%s' (%s)" % (name, exception), output = output)
        return False

def _local(url):
    # an address is a local one when it's a file URL or a path (without
    # the colon of the SCP like notation, a windows drive is a path)
    if url.startswith("file://"): return True
    if "://" in url: return False
    head = url.split("/", 1)[0]
    if not ":" in head: return True
    return len(head.split(":", 1)[0]) == 1

def _report(message, output = None):
    # prints the message or keeps it in the output (list) when
    # the output is being captured (parallel execution)
    if output == None: _print(message)
    else: output.append(message)

def _print(message):
    # prints the message replacing the characters that the encoding of
    # the output (eg: an ascii or a windows console) can not represent,
    # instead of failing (eg: a commit subject with accented characters)
    try: print(message)
    except UnicodeEncodeError:
        encoding = getattr(sys.stdout, "encoding", None) or "ascii"
        print(message.encode(encoding, "replace").decode(encoding))

def _jobs(config):
    # retrieves the number of jobs from the environment, the configuration
    # or the default value (by this order), bounding it to the valid range
    jobs = os.environ.get("BOOTSTRAP_JOBS", None) or config.get("jobs", JOBS)
    try: jobs = int(jobs)
    except (TypeError, ValueError):
        raise RuntimeError("Invalid number of jobs '%s'" % jobs)
    return min(max(jobs, 1), MAX_JOBS)

def _repositories(config, minimal = False):
    # retrieves the proper repositories list key according
    # to the value of the minimal flag
    key = minimal and "minimal" or "repositories"

    # iterates over each of the (active) services of the
    # configuration to build the sequence of names and
    # clone URLs of their repositories, a repository that
    # is already listed (eg: by another service) is skipped
    # as it shares the same directory, keeping the first one
    # and avoiding concurrent clones into that directory, the
    # names are compared case insensitively (on every system)
    # as windows and macos would use the same directory
    repositories = []
    visited = set()
    services = config.get("services", {})
    if not isinstance(services, dict): raise RuntimeError("Invalid services (not an object)")
    for service_name, service in services.items():
        if not service.get("active", True): continue
        url = service.get("url", None)
        if not url: raise RuntimeError("No url defined for service '%s'" % service_name)
        names = service.get(key, ())
        if not type(names) in (list, tuple):
            raise RuntimeError("Invalid %s for service '%s' (not a list)" % (key, service_name))
        for name in names:
            address = _url(service_name, url, name)
            if name.lower() in visited: continue
            visited.add(name.lower())
            repositories.append((name, address))

    return repositories

def _url(service_name, url, name):
    # validates both the name and the (resulting) clone URL of the
    # repository, as they are used in shell commands a crafted name
    # (eg: with a semicolon) would otherwise run its own commands
    if not type(name) in STRINGS or not NAME_REGEX.match(name) or\
        name in (".", "..") or name.startswith("-"):
        raise RuntimeError(
            "Invalid repository name '%s' for service '%s'" % (name, service_name)
        )
    try: url = url.format(name = name)
    except (KeyError, IndexError, ValueError):
        raise RuntimeError("Invalid url '%s' for service '%s'" % (url, service_name))
    url = _migrate(url)
    if not URL_REGEX.match(url) or url.startswith("-"):
        raise RuntimeError("Invalid url '%s' for service '%s'" % (url, service_name))
    return url

def _migrate(url):
    # moves an SSH address (both the URL and the SCP like notations) of a
    # host whose SSH access moved into its new name (eg: bitbucket.org into
    # ssh.bitbucket.org), the other addresses (eg: HTTPS) are kept as they are
    host = _host(url)[1]
    target = MIGRATIONS.get(host.lower(), None)
    if not target: return url
    if "://" in url and not url.startswith("ssh://"): return url
    return url.replace(host, target, 1)

def execute(command, verbose = VERBOSE, output = None):
    # in case no output list is provided prints the command string
    # (if verbose) then creates a new subprocess with the shell
    # returning the exit code of the command to the caller,
    # the output is flushed so that it stays in order
    if output == None:
        if verbose: print(command)
        sys.stdout.flush()
        return subprocess.call(command, shell = True, env = _env())

    # otherwise runs the command capturing its (merged) output into
    # the list, so that it is printed at once (parallel execution),
    # the file descriptors are closed so that the other commands
    # running at the same time do not inherit them (pipes)
    if verbose: output.append(command)
    process = subprocess.Popen(
        command,
        stdout = subprocess.PIPE,
        stderr = subprocess.STDOUT,
        close_fds = not os.name == "nt",
        shell = True,
        env = _env()
    )
    data = process.communicate()[0]
    data = data.decode("utf-8", "replace").rstrip()
    if data: output.append(data)
    return process.returncode

def _env():
    # builds the environment of the commands, in which git never prompts
    # for credentials (eg: a broken credential helper of an HTTPS origin)
    # as such a prompt blocks the operation, unless explicitly enabled, and
    # never looks for a repository above the current directory, so that a
    # broken repository never makes git target the one above it
    env = dict(os.environ)
    env.setdefault("GIT_TERMINAL_PROMPT", "0")
    env.setdefault("GIT_CEILING_DIRECTORIES", os.getcwd())

    # sets the fallback email as the EMAIL variable, that git only uses
    # where no email is configured (eg: a new machine) and that never
    # overrides the identity of a repository or of one of its submodules
    env.setdefault("EMAIL", FALLBACK_EMAIL)
    return env

def download(origin = None, verbose = VERBOSE):
    """
    Downloads the latest version of the scripts, from the repository
    of the engine, and of the configuration, from its origin repository,
    into the current directory.

    All of the files are retrieved (and validated) before any of them
    is written, so that a failure never leaves a broken set of files.

    :type origin: String
    :param origin: The address of the repository of the configuration,
    if not provided the origin of the current configuration is used.
    :type verbose: bool
    :param verbose: If the verbose mode should be used.
    """

    # loads the current configuration (if any) as it defines both the
    # origin of the configuration and (optionally) the engine address,
    # a broken configuration is ignored when an origin is provided as
    # downloading it again is what repairs the current directory
    config = dict()
    if os.path.exists(CONFIG_FILE):
        try: config = load()
        except RuntimeError:
            if not origin: raise
    if origin: branch = "master"
    else: origin, branch = config.get("origin", None), config.get("branch", "master")
    if not origin:
        raise RuntimeError(
            "No origin defined for the configuration, use '--download <origin>'"
        )
    engine = config.get("engine", ENGINE_ADDRESS)

    # retrieves the normalized version of the
    # operative system name (normalized to unix)
    # then uses it to retrieve the list of files, defaulting
    # the files to tuples with the (file) name and the mode
    os_name = os.name == "nt" and "nt" or "unix"
    files = FILES.get(os_name, [])
    files = [type(_file) in STRINGS and (_file, None) or _file for _file in files]

    # retrieves the contents of the scripts from the engine and of the
    # configuration from its origin, validating the configuration so
    # that nothing is written in case any of them fails
    contents_m = _retrieve(
        engine, ENGINE_BRANCH, [name for name, _mode in files], verbose = verbose
    )
    config_m = _retrieve(origin, branch, [CONFIG_FILE], verbose = verbose)
    _parse(config_m[CONFIG_FILE], origin)

    # writes each of the files into the current directory,
    # using only the base name of the files (flat structure)
    for name, mode in files:
        if verbose: print("Writing '%s'..." % name)
        _write(os.path.basename(name), contents_m[name], mode = mode)
    if verbose: print("Writing '%s'..." % CONFIG_FILE)
    _write(CONFIG_FILE, config_m[CONFIG_FILE])

def _retrieve(address, branch, names, verbose = VERBOSE):
    # tries each of the retrieval methods in order, git (eg: over SSH),
    # the CLI of the host and the HTTP access (optional token), returning
    # the contents from the first of them to succeed
    errors = []
    methods = (
        ("git", _retrieve_git),
        ("cli", _retrieve_cli),
        ("http", _retrieve_http)
    )
    for label, method in methods:
        try: return method(address, branch, names, verbose = verbose)
        except Exception as exception: errors.append("  %s: %s" % (label, exception))

    # raises an error with the reason for the failure of
    # each of the retrieval methods, so that the end user
    # knows what to fix in the current machine
    raise RuntimeError(
        "Unable to retrieve files from '%s'\n%s" % (address, "\n".join(errors))
    )

def _retrieve_git(address, branch, names, verbose = VERBOSE):
    # clones (shallow) the repository into a temporary directory and
    # reads the contents of each of the files, the temporary directory
    # is always removed at the end of the retrieval
    if verbose: print("Retrieving files from '%s' using git..." % address)
    path = tempfile.mkdtemp()
    try:
        _capture(
            "git clone --quiet --depth 1 --branch \"%s\" \"%s\" \"%s\"" %\
            (branch, address, path)
        )
        contents_m = dict()
        for name in names:
            file = open(os.path.join(path, name), "rb")
            try: contents_m[name] = file.read()
            finally: file.close()
        return contents_m
    finally:
        _remove(path)

def _retrieve_cli(address, branch, names, verbose = VERBOSE):
    # uses the CLI of the host (eg: gh, glab) with its own stored
    # login to retrieve the contents of each of the files
    kind, host, project = _host(address)
    if not kind: raise RuntimeError("No CLI known for '%s'" % address)
    definition = HOSTS[kind]
    if verbose: print("Retrieving files from '%s' using %s..." % (address, kind))
    contents_m = dict()
    for name in names:
        values = _values(definition, host, project, branch, name)
        contents_m[name] = _capture(definition["cli"].format(**values))
    return contents_m

def _retrieve_http(address, branch, names, verbose = VERBOSE):
    # uses the HTTP access of the host, authenticated with the token
    # from the environment (if any) as no token is stored in here
    kind, host, project = _host(address)
    if not kind: raise RuntimeError("No HTTP access known for '%s'" % address)
    definition = HOSTS[kind]
    token = _token(definition)
    if token: headers = { definition["header"] : definition["value"].format(token = token) }
    else: headers = {}

    # opens the remote location retrieving the data for each
    # of the files, a failure without a token is reported with
    # the variables that may be used to set one
    if verbose: print("Retrieving files from '%s' using HTTP..." % address)
    contents_m = dict()
    for name in names:
        values = _values(definition, host, project, branch, name)
        url = definition["http"].format(**values)
        try: remote = urlopen(url, headers = headers, timeout = 30)
        except Exception as exception:
            if token: raise
            raise RuntimeError(
                "%s (no token set in %s)" % (exception, " or ".join(definition["tokens"]))
            )
        try: contents_m[name] = remote.read()
        finally: remote.close()
    return contents_m

def _host(address):
    # splits the address into the host and the project, supporting
    # both the URL (eg: ssh://git@host:port/path.git) and the SCP
    # like (eg: git@host:path.git) notations of git addresses
    if "://" in address:
        rest = address.split("://", 1)[1]
        authority, _separator, path = rest.partition("/")
        host = authority.rpartition("@")[2].partition(":")[0]
    else:
        authority, _separator, path = address.partition(":")
        host = authority.rpartition("@")[2]

    # normalizes the project removing both the extra slashes
    # and the git extension (as used by the APIs)
    project = path.strip("/")
    if project.endswith(".git"): project = project[:-4]

    # determines the kind of the host from its name, an unknown
    # kind means that only the git retrieval is possible
    if _canonical(host) == "github.com": kind = "github"
    elif "gitlab" in host.lower(): kind = "gitlab"
    else: kind = None

    return kind, host, project

def _values(definition, host, project, branch, name):
    # builds the (quoted) values to be used in the commands and
    # addresses of the host, the safe characters of the host
    # define if the slashes are kept (eg: github paths)
    safe = definition["safe"]
    return dict(
        host = host,
        project = quote(project, safe),
        branch = quote(branch, ""),
        name = quote(name, safe)
    )

def _token(definition):
    # returns the first of the token environment variables
    # of the host that is set (and not empty), if any
    for name in definition["tokens"]:
        token = os.environ.get(name, None)
        if token: return token
    return None

def _capture(command):
    # runs the command under a shell capturing its output, in case
    # it fails the first line of the error output is used as the
    # message of the raised error
    process = subprocess.Popen(
        command,
        stdout = subprocess.PIPE,
        stderr = subprocess.PIPE,
        shell = True,
        env = _env()
    )
    stdout, stderr = process.communicate()
    if process.returncode == 0: return stdout
    lines = stderr.decode("utf-8", "replace").strip().splitlines()
    raise RuntimeError(lines and lines[0] or "Command exited with %d" % process.returncode)

def _remove(path):
    # removes the directory tree clearing the read only flag of the
    # files that fail the removal (eg: git objects under windows), any
    # error is ignored as the removal is just a cleanup operation
    def on_error(function, _path, *args):
        os.chmod(_path, stat.S_IWRITE)
        function(_path)

    try:
        if sys.version_info >= (3, 12): shutil.rmtree(path, onexc = on_error)
        else: shutil.rmtree(path, onerror = on_error)
    except Exception:
        pass

def _write(path, contents, mode = None):
    # reads the current contents of the file (if any) so that a file
    # with the same contents is not written again, as rewriting a
    # running script (eg: update.bat) may break its execution
    current = None
    if os.path.exists(path):
        file = open(path, "rb")
        try: current = file.read()
        finally: file.close()

    # writes the contents into a temporary file that then replaces the
    # target one, so that a running shell script keeps reading the
    # previous version of the file (atomic replacement)
    if not current == contents:
        temp = path + ".tmp"
        file = open(temp, "wb")
        try: file.write(contents)
        finally: file.close()
        if hasattr(os, "replace"): os.replace(temp, path)
        else:
            if os.name == "nt" and os.path.exists(path): os.remove(path)
            os.rename(temp, path)

    # in case the mode value is not set nothing more
    # to be done, returns immediately
    if not mode: return

    # retrieves the current state from the file and
    # uses it to retrieve its current mode and or it
    # with the requested mode value and set it
    _stat = os.stat(path)
    _mode = _stat.st_mode
    os.chmod(path, _mode | mode)

def repair(origin = None, verbose = VERBOSE):
    """
    Repairs the current directory by downloading a fresh copy of
    the scripts and of the configuration and re-applying the update
    operation with them, useful when the current scripts are broken
    or outdated and to create a new directory from scratch.

    The update is re-applied in a new process so that the newly
    downloaded version of the script is the one being used.

    :type origin: String
    :param origin: The address of the repository of the configuration,
    if not provided the origin of the current configuration is used.
    :type verbose: bool
    :param verbose: If the verbose mode should be used.
    :rtype: int
    :return: The exit code of the re-applied update operation.
    """

    # downloads the latest version of the scripts and of the
    # configuration, raising an error in case it fails
    download(origin = origin, verbose = verbose)

    # re-applies the update operation using the downloaded
    # version of the script under the current interpreter
    command = [sys.executable or "python", "bootstrap.py", "--update"]
    if verbose: print(" ".join(command))
    sys.stdout.flush()
    return subprocess.call(command)

def main():
    # in case no command is provided prints the usage message
    # and returns immediately (nothing to be done)
    if len(sys.argv) < 2:
        print(USAGE)
        return 0

    # retrieves the command and the (optional) origin argument
    # and verifies that the command is a known one
    command = sys.argv[1]
    origin = len(sys.argv) > 2 and sys.argv[2] or None
    if not command in COMMANDS:
        print(USAGE)
        if command in ("-h", "--help"): return 0
        return 1

    failures = []
    try:
        if command == "--bootstrap": failures = bootstrap(load())
        if command == "--update": failures = update(load())
        if command == "--update-minimal": failures = update(load(), minimal = True)
        if command == "--download": download(origin = origin)
        if command == "--repair": return repair(origin = origin)
    except RuntimeError as exception:
        print(str(exception))
        return 1
    except KeyboardInterrupt:
        print("Interrupted")
        return 130

    # in case there are no failures returns immediately
    # with success, otherwise prints the names of the
    # repositories that failed and returns with an error
    if not failures: return 0
    print("Failed for %d repositories (%s)" % (len(failures), ", ".join(failures)))
    return 1

if __name__ == "__main__":
    result = main()
    sys.exit(result)
else:
    __path__ = []
