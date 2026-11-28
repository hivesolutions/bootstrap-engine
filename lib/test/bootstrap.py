#!/usr/bin/python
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

from __future__ import absolute_import

__author__ = "João Magalhães <joamag@hive.pt>"
""" The author(s) of the module """

__copyright__ = "Copyright (c) 2008-2026 Hive Solutions Lda."
""" The copyright for the module """

__license__ = "Apache License, Version 2.0"
""" The license for the module """

import os
import sys
import json
import stat
import time
import tempfile
import unittest
import threading
import subprocess

try: import unittest.mock as mock
except ImportError: mock = None

try: import http.server as server
except ImportError: import BaseHTTPServer as server

import bootstrap

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
""" The root directory of the engine repository, from where
the current version of the scripts is read """

PYTHON = "\"%s\"" % sys.executable
""" The (quoted) path to the current python interpreter, used
to build commands that run under any shell (sh and cmd) """

SCRIPTS = (
    ".gitattributes",
    "lib/bootstrap.py",
    "unix/bootstrap.sh",
    "unix/update.sh",
    "win32/bootstrap.bat",
    "win32/update.bat"
)
""" The files of the engine that are part of the local engine
repositories created for the download operation tests """

class BootstrapTest(unittest.TestCase):

    def setUp(self):
        # creates a temporary directory for the (local) remote repositories
        # and a workspace inside it that is used as the current directory
        self.cwd = os.getcwd()
        self.path = tempfile.mkdtemp()
        self.workspace = os.path.join(self.path, "workspace")
        os.mkdir(self.workspace)
        os.chdir(self.workspace)

    def tearDown(self):
        os.chdir(self.cwd)
        bootstrap._remove(self.path)

    def test_load(self):
        _write("bootstrap.json", b"{\"origin\" : \"git@github.com:owner/bootstrap.git\"}")
        config = bootstrap.load()
        self.assertEqual(config, dict(origin = "git@github.com:owner/bootstrap.git"))

        _write("other.json", b"{}")
        config = bootstrap.load("other.json")
        self.assertEqual(config, dict())

    def test_load_bom(self):
        # a configuration saved with the UTF-8 BOM (as some windows
        # editors do) is still a valid configuration
        _write("bootstrap.json", b"\xef\xbb\xbf{\"origin\" : \"origin\"}")
        self.assertEqual(bootstrap.load(), dict(origin = "origin"))

    def test_load_order(self):
        # the order of the file is kept on every python version (older ones
        # have unordered dictionaries), as the first of the repositories
        # listed twice (eg: under two services) is the one that is kept
        _write("bootstrap.json", b"{\"services\" : {\"zeta\" : {}, \"alpha\" : {}, \"mu\" : {}, \"beta\" : {}}}")
        self.assertEqual(list(bootstrap.load()["services"].keys()), ["zeta", "alpha", "mu", "beta"])

    def test_load_missing(self):
        # the error of a missing configuration explains how to
        # create it, as that's what a new directory needs
        with self.assertRaises(RuntimeError) as context:
            bootstrap.load()
        self.assertIn("'bootstrap.json' not found", str(context.exception))
        self.assertIn("--repair <origin>", str(context.exception))

    def test_load_invalid(self):
        # both invalid JSON (eg: a trailing comma) and JSON that
        # is not an object are reported as invalid configurations
        _write("bootstrap.json", b"{\"services\" : {},}")
        with self.assertRaises(RuntimeError) as context:
            bootstrap.load()
        self.assertIn("Invalid configuration 'bootstrap.json'", str(context.exception))

        _write("bootstrap.json", b"[\"github\"]")
        with self.assertRaises(RuntimeError) as context:
            bootstrap.load()
        self.assertIn("(not an object)", str(context.exception))

        # a configuration that is not valid UTF-8 is also an invalid
        # one, instead of an unexpected decoding error
        _write("bootstrap.json", b"{\"origin\" : \"\xff\"}")
        self.assertRaises(RuntimeError, bootstrap.load)

    def test_bootstrap(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # creates the directory of a repository that already exists,
        # which must be left alone by the bootstrap operation
        os.makedirs(os.path.join("existing", ".git"))

        config = dict(
            jobs = 1,
            services = dict(
                github = dict(
                    url = "git@github.com:owner/{name}.git",
                    repositories = ["existing", "missing"]
                ),
                inactive = dict(
                    url = "git@github.com:inactive/{name}.git",
                    active = False,
                    repositories = ["ignored"]
                )
            )
        )

        with mock.patch.object(bootstrap, "execute", return_value = 0) as execute:
            failures = bootstrap.bootstrap(config)

        commands = [call[0][0] for call in execute.call_args_list]
        self.assertEqual(failures, [])
        self.assertEqual(commands, [
            "git clone --recursive git@github.com:owner/missing.git missing",
            "cd missing && git submodule init && git submodule update && git submodule foreach git checkout master"
        ])

    def test_bootstrap_failure(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # the failure of the clone of a repository stops its sequence
        # of commands but not the bootstrap of the other repositories
        config = dict(
            jobs = 1,
            services = dict(
                github = dict(
                    url = "git@github.com:owner/{name}.git",
                    repositories = ["broken", "working"]
                )
            )
        )

        execute = lambda command, **kwargs: "broken" in command and 128 or 0
        with mock.patch.object(bootstrap, "execute", side_effect = execute) as _execute:
            failures = bootstrap.bootstrap(config)

        commands = [call[0][0] for call in _execute.call_args_list]
        self.assertEqual(failures, ["broken"])
        self.assertEqual(len(commands), 3)
        self.assertEqual(commands[0], "git clone --recursive git@github.com:owner/broken.git broken")
        self.assertEqual(commands[1], "git clone --recursive git@github.com:owner/working.git working")

    def test_bootstrap_minimal(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        config = dict(
            jobs = 1,
            services = dict(
                github = dict(
                    url = "git@github.com:owner/{name}.git",
                    repositories = ["complete", "minimal"],
                    minimal = ["minimal"]
                )
            )
        )

        with mock.patch.object(bootstrap, "execute", return_value = 0) as execute:
            failures = bootstrap.bootstrap(config, minimal = True)

        commands = [call[0][0] for call in execute.call_args_list]
        self.assertEqual(failures, [])
        self.assertEqual(len(commands), 2)
        self.assertEqual(commands[0], "git clone --recursive git@github.com:owner/minimal.git minimal")

    def test_bootstrap_clone(self):
        # runs the real bootstrap operation against a local repository,
        # making sure that the clone commands work under the shell
        address = _repository(os.path.join(self.path, "remotes", "hello"), {
            "README.md" : b"hello"
        })
        config = dict(
            services = dict(
                local = dict(
                    url = address.rsplit("/", 1)[0] + "/{name}",
                    repositories = ["hello"]
                )
            )
        )

        failures = bootstrap.bootstrap(config)
        self.assertEqual(failures, [])
        self.assertEqual(_read(os.path.join("hello", "README.md")), b"hello")

    def test_bootstrap_parallel(self):
        # clones several local repositories at the same time (in parallel),
        # which must leave them as the sequential execution does
        names = ["first", "second", "third", "fourth"]
        url = self._remotes(names)
        config = dict(jobs = 4, services = dict(local = dict(url = url, repositories = names)))

        failures = bootstrap.bootstrap(config)
        self.assertEqual(failures, [])
        for name in names:
            self.assertEqual(_read(os.path.join(name, "README.md")), name.encode("utf-8"))

    def test_bootstrap_crafted(self):
        # a crafted repository name (eg: from a compromised configuration)
        # is refused before any of the commands is executed, so the shell
        # command embedded in it is never run
        config = dict(services = dict(github = dict(
            url = "git@github.com:owner/{name}.git",
            repositories = ["hello", "x; touch pwned"]
        )))
        self.assertRaises(RuntimeError, bootstrap.bootstrap, config)
        self.assertEqual(os.listdir("."), [])

    def test_bootstrap_crafted_newline(self):
        if os.name == "nt": self.skipTest("Skipping test: shell script probe is posix only")
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # a name with a trailing newline (allowed by a regular expression that
        # ends with $) would make the shell run the name as a command of its
        # own, which is verified with a probe command that creates a marker
        tools = os.path.join(self.path, "tools")
        _write(os.path.join(tools, "bootstrapprobe"), b"#!/bin/sh\ntouch bootstrap-pwned\n")
        os.chmod(os.path.join(tools, "bootstrapprobe"), 0o755)
        config = dict(jobs = 1, services = dict(local = dict(
            url = _address(os.path.join(self.path, "missing")) + "/{name}",
            repositories = ["bootstrapprobe\n"]
        )))

        path = tools + os.pathsep + os.environ.get("PATH", "")
        with mock.patch.dict(os.environ, dict(PATH = path)):
            self.assertRaises(RuntimeError, bootstrap.bootstrap, config)
        self.assertEqual(os.path.exists("bootstrap-pwned"), False)

    def test_update(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # an existing repository is updated (pulled) while a missing
        # one is bootstrapped (cloned) without being pulled afterwards
        os.makedirs(os.path.join("existing", ".git"))

        config = dict(
            jobs = 1,
            services = dict(
                github = dict(
                    url = "git@github.com:owner/{name}.git",
                    repositories = ["existing", "missing"]
                )
            )
        )

        with mock.patch.object(bootstrap, "execute", return_value = 0) as execute:
            failures = bootstrap.update(config)

        commands = [call[0][0] for call in execute.call_args_list]
        self.assertEqual(failures, [])
        self.assertEqual(commands, [
            bootstrap.UPDATE_COMMANDS[0].format(name = "existing"),
            "git clone --recursive git@github.com:owner/missing.git missing",
            "cd missing && git submodule init && git submodule update && git submodule foreach git checkout master"
        ])

    def test_update_failure(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # both a failed pull of an existing repository and a failed
        # clone of a missing one are reported as failures
        os.makedirs(os.path.join("existing", ".git"))

        config = dict(
            jobs = 1,
            services = dict(
                github = dict(
                    url = "git@github.com:owner/{name}.git",
                    repositories = ["existing", "missing", "working"]
                )
            )
        )

        execute = lambda command, **kwargs: (command.startswith("cd existing") or\
            "missing" in command) and 1 or 0
        with mock.patch.object(bootstrap, "execute", side_effect = execute):
            failures = bootstrap.update(config)

        self.assertEqual(failures, ["existing", "missing"])

    def test_update_pull(self):
        # runs the real update operation against a local repository
        # that gets a new commit, which must be pulled by the update
        remote = os.path.join(self.path, "remotes", "hello")
        address = _repository(remote, { "README.md" : b"hello" })
        config = dict(
            services = dict(
                local = dict(
                    url = address.rsplit("/", 1)[0] + "/{name}",
                    repositories = ["hello"]
                )
            )
        )

        failures = bootstrap.update(config)
        self.assertEqual(failures, [])
        self.assertEqual(os.path.exists(os.path.join("hello", "CHANGES.md")), False)

        _commit(remote, { "CHANGES.md" : b"changes" })
        failures = bootstrap.update(config)
        self.assertEqual(failures, [])
        self.assertEqual(_read(os.path.join("hello", "CHANGES.md")), b"changes")

    def test_update_parallel(self):
        # updates several local repositories at the same time, each of them
        # with a new commit that must be pulled by the parallel update
        names = ["first", "second", "third", "fourth"]
        url = self._remotes(names)
        config = dict(jobs = 4, services = dict(local = dict(url = url, repositories = names)))

        failures = bootstrap.update(config)
        self.assertEqual(failures, [])

        for name in names:
            _commit(os.path.join(self.path, "remotes", name), { "CHANGES.md" : name.encode("utf-8") })
        failures = bootstrap.update(config)
        self.assertEqual(failures, [])
        for name in names:
            self.assertEqual(_read(os.path.join(name, "CHANGES.md")), name.encode("utf-8"))

    def test_update_parallel_failure(self):
        # a repository that fails while running in parallel is reported and
        # the other ones (running at the same time) are still updated
        names = ["first", "second", "third"]
        url = self._remotes(names)
        config = dict(jobs = 4, services = dict(local = dict(
            url = url, repositories = ["first", "missing", "second", "third"]
        )))

        failures = bootstrap.update(config)
        self.assertEqual(failures, ["missing"])
        for name in names:
            self.assertEqual(os.path.exists(os.path.join(name, "README.md")), True)

    def test_update_parallel_duplicate(self):
        # a repository listed twice (eg: under two services) must not be
        # cloned twice at the same time into the same directory, which
        # fails one of the clones, it's processed only once (as the first)
        names = ["first", "second", "third"]
        url = self._remotes(names)
        config = dict(jobs = 4, services = dict(
            local = dict(url = url, repositories = ["first", "second", "third"]),
            mirror = dict(url = url, repositories = ["second", "third"])
        ))

        for _index in range(3):
            failures = bootstrap.update(config)
            self.assertEqual(failures, [])
        self.assertEqual(len(bootstrap._repositories(config)), 3)

    def test_update_not_repository(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # a directory that is not a repository is reported and no command
        # is run inside of it (git would target the repository above it)
        _write(os.path.join("plain", "notes.txt"), b"notes")
        config = dict(jobs = 1, services = dict(github = dict(
            url = "git@github.com:owner/{name}.git", repositories = ["plain"]
        )))

        with mock.patch.object(bootstrap, "execute") as execute,\
            mock.patch("builtins.print") as _print:
            failures = bootstrap.update(config)
        self.assertEqual(failures, ["plain"])
        execute.assert_not_called()
        self.assertIn("Not a git repository 'plain'", _print.call_args[0][0])
        self.assertEqual(os.listdir("plain"), ["notes.txt"])

    def test_update_empty(self):
        # an empty directory (eg: created by hand) is cloned into, as
        # if the repository did not exist at all
        url = self._remotes(["hello"])
        os.mkdir("hello")
        config = dict(services = dict(local = dict(url = url, repositories = ["hello"])))

        failures = bootstrap.update(config)
        self.assertEqual(failures, [])
        self.assertEqual(_read(os.path.join("hello", "README.md")), b"hello")

    def test_update_broken(self):
        # a broken repository (eg: an empty .git) inside of a workspace that
        # is itself a repository fails, instead of git updating the workspace
        _git(self.workspace, "init", "--quiet")
        os.makedirs(os.path.join("broken", ".git"))
        _write(os.path.join("broken", "notes.txt"), b"notes")

        output = []
        result = bootstrap._update("broken", "git@github.com:owner/broken.git", output = output)
        self.assertEqual(result, False)
        self.assertIn("not a git repository", "\n".join(output).lower())

    def test_update_gone(self):
        # a repository on a branch that is gone from the remote (eg: deleted
        # when its pull request was merged) is switched to the default branch
        # and updated, keeping the gone branch (and its commits) locally
        url = self._remotes(["hello"])
        remote = os.path.join(self.path, "remotes", "hello")
        config = dict(services = dict(local = dict(url = url, repositories = ["hello"])))
        bootstrap.update(config)
        self._branch("hello", "feat/merged")
        _git(remote, "branch", "-D", "feat/merged")
        _commit(remote, { "CHANGES.md" : b"changes" })

        output = []
        result = bootstrap._update("hello", url.replace("{name}", "hello"), output = output)
        self.assertEqual(result, True, "\n".join(output))
        self.assertIn(
            "Branch 'feat/merged' of 'hello' is gone from the remote, switching to 'master' (the branch is kept)",
            output
        )
        self.assertEqual(self._current("hello"), "master")
        self.assertEqual(_read(os.path.join("hello", "CHANGES.md")), b"changes")
        self.assertEqual(_git_output("hello", "branch", "--list", "feat/merged").strip(), "feat/merged")

    def test_update_gone_changes(self):
        # a repository on a gone branch with uncommitted changes has them
        # stashed (naming the gone branch) and is then switched and updated,
        # so the changes never follow it to the default branch nor are lost
        url = self._remotes(["hello"])
        remote = os.path.join(self.path, "remotes", "hello")
        bootstrap.update(dict(services = dict(local = dict(url = url, repositories = ["hello"]))))
        self._branch("hello", "bug/filter-request-data")
        _git(remote, "branch", "-D", "bug/filter-request-data")
        _commit(remote, { "CHANGES.md" : b"changes" })
        _write(os.path.join("hello", "README.md"), b"work in progress")

        output = []
        result = bootstrap._update("hello", url.replace("{name}", "hello"), output = output)
        self.assertEqual(result, True, "\n".join(output))
        self.assertIn(
            "Branch 'bug/filter-request-data' of 'hello' is gone from the remote, switching to 'master' " +\
            "(the branch is kept, the changes are stashed)",
            output
        )
        self.assertEqual(self._current("hello"), "master")
        self.assertEqual(_read(os.path.join("hello", "README.md")), b"hello")
        self.assertEqual(_read(os.path.join("hello", "CHANGES.md")), b"changes")
        self.assertIn(
            "bootstrap: changes of bug/filter-request-data (gone from the remote)",
            _git_output("hello", "stash", "list")
        )
        self.assertIn("+work in progress", _git_output("hello", "stash", "show", "-p", "stash@{0}"))

    def test_update_gone_conflict(self):
        # a repository with unresolved conflicts (a merge in progress) is never
        # switched nor stashed, as only the user is able to resolve them
        url = self._remotes(["hello"])
        remote = os.path.join(self.path, "remotes", "hello")
        bootstrap.update(dict(services = dict(local = dict(url = url, repositories = ["hello"]))))
        self._branch("hello", "feat/merged")
        _git("hello", "checkout", "--quiet", "-b", "feat/other", "master")
        _commit("hello", { "FEATURE.md" : b"other" })
        _git("hello", "checkout", "--quiet", "feat/merged")
        self.assertNotEqual(_git_code("hello", "merge", "--quiet", "feat/other"), 0)
        _git(remote, "branch", "-D", "feat/merged")

        output = []
        result = bootstrap._update("hello", url.replace("{name}", "hello"), output = output)
        self.assertEqual(result, False)
        self.assertIn("Operation in progress in 'hello' (eg: a merge or a rebase), not updating it", output)
        self.assertEqual(_git_output("hello", "stash", "list").strip(), "")
        self.assertEqual(self._current("hello"), "feat/merged")
        self.assertIn("<<<<<<<", _read(os.path.join("hello", "FEATURE.md")).decode("utf-8"))

    def test_update_gone_restore(self):
        # a switch that fails after stashing (eg: an ignored file that would be
        # overwritten) applies the stashed changes back, leaving the repository
        # exactly as it was before the update
        url = self._remotes(["hello"])
        remote = os.path.join(self.path, "remotes", "hello")
        _commit(remote, { "settings.ini" : b"default" })
        bootstrap.update(dict(services = dict(local = dict(url = url, repositories = ["hello"]))))
        _git("hello", "checkout", "--quiet", "-b", "feat/merged")
        _git("hello", "rm", "--quiet", "settings.ini")
        _commit("hello", { ".gitignore" : b"settings.ini\n" })
        _git("hello", "push", "--quiet", "--set-upstream", "origin", "feat/merged")
        _write(os.path.join("hello", "settings.ini"), b"local secrets")
        _write(os.path.join("hello", "README.md"), b"work in progress")
        _git(remote, "branch", "-D", "feat/merged")

        result = bootstrap._update("hello", url.replace("{name}", "hello"), output = [])
        self.assertEqual(result, False)
        self.assertEqual(self._current("hello"), "feat/merged")
        self.assertEqual(_read(os.path.join("hello", "README.md")), b"work in progress")
        self.assertEqual(_read(os.path.join("hello", "settings.ini")), b"local secrets")
        self.assertEqual(_git_output("hello", "stash", "list").strip(), "")

    def test_update_gone_default(self):
        # the default branch is resolved from the remote itself, as the local
        # head of the remote is not refreshed when the default branch of the
        # remote changes (eg: from master to main)
        url = self._remotes(["hello"])
        remote = os.path.join(self.path, "remotes", "hello")
        bootstrap.update(dict(services = dict(local = dict(url = url, repositories = ["hello"]))))
        self._branch("hello", "feat/merged")
        _git(remote, "branch", "-D", "feat/merged")
        _git(remote, "branch", "-m", "master", "main")
        _commit(remote, { "CHANGES.md" : b"changes" })

        output = []
        result = bootstrap._update("hello", url.replace("{name}", "hello"), output = output)
        self.assertEqual(result, True, "\n".join(output))
        self.assertEqual(self._current("hello"), "main")
        self.assertEqual(_read(os.path.join("hello", "CHANGES.md")), b"changes")

    def test_update_gone_ignored(self):
        # a local file that the gone branch ignores but the default branch
        # tracks is never overwritten by the switch (git can not restore it),
        # the repository stays on the gone branch and the update fails
        url = self._remotes(["hello"])
        remote = os.path.join(self.path, "remotes", "hello")
        _commit(remote, { "settings.ini" : b"default" })
        bootstrap.update(dict(services = dict(local = dict(url = url, repositories = ["hello"]))))
        _git("hello", "checkout", "--quiet", "-b", "feat/merged")
        _git("hello", "rm", "--quiet", "settings.ini")
        _commit("hello", { ".gitignore" : b"settings.ini\n" })
        _git("hello", "push", "--quiet", "--set-upstream", "origin", "feat/merged")
        _write(os.path.join("hello", "settings.ini"), b"local secrets")
        _git(remote, "branch", "-D", "feat/merged")

        output = []
        result = bootstrap._update("hello", url.replace("{name}", "hello"), output = output)
        self.assertEqual(result, False)
        self.assertIn(
            "Branch 'feat/merged' of 'hello' is gone from the remote, not switching to 'master' (local files would be overwritten)",
            output
        )
        self.assertEqual(self._current("hello"), "feat/merged")
        self.assertEqual(_read(os.path.join("hello", "settings.ini")), b"local secrets")

    def test_update_gone_stash_existing(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # changes that are only inside of a submodule are not stashed (the stash
        # succeeds without creating one), so a failed switch must never apply
        # back (and drop) the previous stash of the user instead
        url = self._remotes(["hello", "lib"])
        remote = os.path.join(self.path, "remotes", "hello")
        _commit(remote, { "settings.ini" : b"default" })
        environ = dict(GIT_ALLOW_PROTOCOL = "file")
        _git(remote, "-c", "protocol.file.allow=always", "submodule", "--quiet", "add", url.replace("{name}", "lib"), "lib")
        _commit(remote, { "SUBMODULE.md" : b"lib" })
        with mock.patch.dict(os.environ, environ):
            bootstrap.update(dict(services = dict(local = dict(url = url, repositories = ["hello"]))))
            self.assertEqual(_read(os.path.join("hello", "lib", "README.md")), b"lib")
            _write(os.path.join("hello", "README.md"), b"unrelated work")
            _git("hello", "stash", "push", "--quiet", "--message", "unrelated")
            _git("hello", "checkout", "--quiet", "-b", "feat/merged")
            _git("hello", "rm", "--quiet", "settings.ini")
            _commit("hello", { ".gitignore" : b"settings.ini\n" })
            _git("hello", "push", "--quiet", "--set-upstream", "origin", "feat/merged")
            _write(os.path.join("hello", "settings.ini"), b"local secrets")
            _write(os.path.join("hello", "lib", "README.md"), b"submodule work")
            _git(remote, "branch", "-D", "feat/merged")

            result = bootstrap._update("hello", url.replace("{name}", "hello"), output = [])

        self.assertEqual(result, False)
        self.assertEqual(self._current("hello"), "feat/merged")
        self.assertIn("unrelated", _git_output("hello", "stash", "list"))
        self.assertEqual(_read(os.path.join("hello", "README.md")), b"hello")
        self.assertEqual(_read(os.path.join("hello", "lib", "README.md")), b"submodule work")

    def test_update_gone_index(self):
        # a failed switch applies the stashed changes back with the staged
        # changes still staged, keeping both versions of a file (index and
        # working tree) as they were before the update
        url = self._remotes(["hello"])
        remote = os.path.join(self.path, "remotes", "hello")
        _commit(remote, { "settings.ini" : b"default" })
        bootstrap.update(dict(services = dict(local = dict(url = url, repositories = ["hello"]))))
        _git("hello", "checkout", "--quiet", "-b", "feat/merged")
        _git("hello", "rm", "--quiet", "settings.ini")
        _commit("hello", { ".gitignore" : b"settings.ini\n" })
        _git("hello", "push", "--quiet", "--set-upstream", "origin", "feat/merged")
        _write(os.path.join("hello", "settings.ini"), b"local secrets")
        _write(os.path.join("hello", "README.md"), b"staged version")
        _git("hello", "add", "README.md")
        _write(os.path.join("hello", "README.md"), b"working version")
        _git(remote, "branch", "-D", "feat/merged")

        result = bootstrap._update("hello", url.replace("{name}", "hello"), output = [])
        self.assertEqual(result, False)
        self.assertEqual(_git_output("hello", "status", "--porcelain", "--untracked-files=no"), "MM README.md\n")
        self.assertEqual(_git_output("hello", "show", ":README.md"), "staged version")
        self.assertEqual(_read(os.path.join("hello", "README.md")), b"working version")
        self.assertEqual(_git_output("hello", "stash", "list").strip(), "")

    def test_update_gone_hook(self):
        if os.name == "nt": self.skipTest("Skipping test: shell script hook is posix only")

        # a switch that fails after happening (eg: a failing post checkout hook)
        # is not undone, the changes stay in the stash (never applied to the
        # default branch) and the update goes on in the default branch
        url = self._remotes(["hello"])
        remote = os.path.join(self.path, "remotes", "hello")
        bootstrap.update(dict(services = dict(local = dict(url = url, repositories = ["hello"]))))
        self._branch("hello", "feat/merged")
        _git(remote, "branch", "-D", "feat/merged")
        _commit(remote, { "CHANGES.md" : b"changes" })
        hooks = os.path.join(self.path, "hooks")
        _write(os.path.join(hooks, "post-checkout"), b"#!/bin/sh\nexit 1\n")
        os.chmod(os.path.join(hooks, "post-checkout"), 0o755)
        subprocess.check_call(["git", "-C", "hello", "config", "core.hooksPath", hooks])
        _write(os.path.join("hello", "README.md"), b"work in progress")

        output = []
        result = bootstrap._update("hello", url.replace("{name}", "hello"), output = output)
        self.assertEqual(result, True, "\n".join(output))
        self.assertIn(
            "Branch 'feat/merged' of 'hello' is gone from the remote, switched to 'master' with errors " +\
            "(the branch is kept, the changes are stashed)",
            output
        )
        self.assertEqual(self._current("hello"), "master")
        self.assertEqual(_read(os.path.join("hello", "README.md")), b"hello")
        self.assertEqual(_read(os.path.join("hello", "CHANGES.md")), b"changes")
        self.assertIn("bootstrap: changes of feat/merged", _git_output("hello", "stash", "list"))

    def test_update_merge(self):
        # a merge awaiting its commit (conflicts resolved and staged) is left
        # untouched, as stashing it would drop its state (MERGE_HEAD) and the
        # next commit would no longer complete the merge
        url = self._remotes(["hello"])
        bootstrap.update(dict(services = dict(local = dict(url = url, repositories = ["hello"]))))
        _git("hello", "checkout", "--quiet", "-b", "other")
        _commit("hello", { "README.md" : b"other" })
        _git("hello", "checkout", "--quiet", "master")
        _commit("hello", { "README.md" : b"master" })
        self.assertNotEqual(_git_code("hello", "merge", "--quiet", "other"), 0)
        _write(os.path.join("hello", "README.md"), b"resolved")
        _git("hello", "add", "README.md")

        output = []
        result = bootstrap._update("hello", url.replace("{name}", "hello"), output = output)
        self.assertEqual(result, False)
        self.assertIn("Operation in progress in 'hello' (eg: a merge or a rebase), not updating it", output)
        self.assertEqual(_git_code("hello", "rev-parse", "--quiet", "--verify", "MERGE_HEAD"), 0)
        self.assertEqual(_git_output("hello", "show", ":README.md"), "resolved")
        self.assertEqual(_git_output("hello", "stash", "list").strip(), "")

    def test_update_unmerged(self):
        # unmerged files without an operation in progress (eg: left by a stash
        # that failed to apply) can not be stashed, so the repository is not
        # updated nor switched (even on a gone branch) and its state is kept
        url = self._remotes(["hello"])
        remote = os.path.join(self.path, "remotes", "hello")
        bootstrap.update(dict(services = dict(local = dict(url = url, repositories = ["hello"]))))
        self._branch("hello", "feat/merged")
        _git(remote, "branch", "-D", "feat/merged")
        _write(os.path.join("hello", "README.md"), b"stashed work")
        _git("hello", "stash", "push", "--quiet")
        _commit("hello", { "README.md" : b"committed work" })
        self.assertNotEqual(_git_code("hello", "stash", "pop", "--quiet"), 0)
        self.assertEqual(bootstrap._busy("hello"), False)

        output = []
        result = bootstrap._update("hello", url.replace("{name}", "hello"), output = output)
        self.assertEqual(result, False)
        self.assertIn("Unable to stash the changes of 'hello' (eg: unresolved conflicts)", output)
        self.assertIn(
            "Branch 'feat/merged' of 'hello' is gone from the remote, not switching (unable to stash the changes)",
            output
        )
        self.assertEqual(self._current("hello"), "feat/merged")
        self.assertIn("<<<<<<<", _read(os.path.join("hello", "README.md")).decode("utf-8"))
        self.assertEqual(len(_git_output("hello", "stash", "list").strip().splitlines()), 1)

    def test_update_submodule_conflict(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # changes of a submodule that conflict with its update fail the update
        # of the repository, either as conflicts left by the autostash of git
        # (git 2.27 or newer) or as a refused pull, as older versions of git
        # have no autostash of merges, leaving the changes as they were
        url = self._remotes(["hello", "lib"])
        remote = os.path.join(self.path, "remotes", "hello")
        library = os.path.join(self.path, "remotes", "lib")
        _git(remote, "-c", "protocol.file.allow=always", "submodule", "--quiet", "add", url.replace("{name}", "lib"), "lib")
        _commit(remote, { "SUBMODULE.md" : b"lib" })
        with mock.patch.dict(os.environ, dict(GIT_ALLOW_PROTOCOL = "file")):
            bootstrap.update(dict(services = dict(local = dict(url = url, repositories = ["hello"]))))
            _git(os.path.join("hello", "lib"), "config", "pull.rebase", "false")
            _write(os.path.join("hello", "lib", "README.md"), b"local work")
            _commit(library, { "README.md" : b"remote work" })

            output = []
            result = bootstrap._update("hello", url.replace("{name}", "hello"), output = output)

        self.assertEqual(result, False, "\n".join(output))
        if _git_version() >= (2, 27):
            self.assertIn("The changes of the submodules of 'hello' conflict with the update (lib/README.md)", output)
        else:
            self.assertEqual(_read(os.path.join("hello", "lib", "README.md")), b"local work")

    def test_update_autostash(self):
        # uncommitted changes never block the update (eg: a pull with rebase),
        # they are stashed during the pull and applied back afterwards
        url = self._remotes(["hello"])
        remote = os.path.join(self.path, "remotes", "hello")
        bootstrap.update(dict(services = dict(local = dict(url = url, repositories = ["hello"]))))
        _git("hello", "config", "pull.rebase", "true")
        _write(os.path.join("hello", "README.md"), b"work in progress")
        _commit(remote, { "CHANGES.md" : b"changes" })

        output = []
        result = bootstrap._update("hello", url.replace("{name}", "hello"), output = output)
        self.assertEqual(result, True, "\n".join(output))
        self.assertEqual(_read(os.path.join("hello", "README.md")), b"work in progress")
        self.assertEqual(_read(os.path.join("hello", "CHANGES.md")), b"changes")

    def test_update_stash_index(self):
        # a file with different staged and working tree versions keeps both
        # of them after an update that pulls other changes (with a merge and
        # with a rebase), as the stash is applied back with the index
        for rebase in ("false", "true"):
            url = self._remotes(["hello"]) if rebase == "false" else url
            remote = os.path.join(self.path, "remotes", "hello")
            bootstrap.update(dict(services = dict(local = dict(url = url, repositories = ["hello"]))))
            _git("hello", "config", "pull.rebase", rebase)
            _write(os.path.join("hello", "README.md"), b"staged version")
            _git("hello", "add", "README.md")
            _write(os.path.join("hello", "README.md"), b"working version")
            _commit(remote, { "CHANGES-%s.md" % rebase : b"changes" })

            output = []
            result = bootstrap._update("hello", url.replace("{name}", "hello"), output = output)
            self.assertEqual(result, True, "\n".join(output))
            self.assertEqual(_read(os.path.join("hello", "CHANGES-%s.md" % rebase)), b"changes")
            self.assertEqual(_git_output("hello", "status", "--porcelain", "--untracked-files=no"), "MM README.md\n")
            self.assertEqual(_git_output("hello", "show", ":README.md"), "staged version")
            self.assertEqual(_read(os.path.join("hello", "README.md")), b"working version")
            self.assertEqual(_git_output("hello", "stash", "list").strip(), "")
            _git("hello", "reset", "--quiet", "--hard")

    def test_busy(self):
        # a clean repository is not busy, while a merge awaiting its commit
        # and a rebase stopped by a conflict both are
        url = self._remotes(["hello"])
        bootstrap.update(dict(services = dict(local = dict(url = url, repositories = ["hello"]))))
        self.assertEqual(bootstrap._busy("hello"), False)

        _git("hello", "checkout", "--quiet", "-b", "other")
        _commit("hello", { "README.md" : b"other" })
        _git("hello", "checkout", "--quiet", "master")
        _commit("hello", { "README.md" : b"master" })
        self.assertNotEqual(_git_code("hello", "merge", "--quiet", "other"), 0)
        self.assertEqual(bootstrap._busy("hello"), True)

        _git("hello", "merge", "--abort")
        self.assertEqual(bootstrap._busy("hello"), False)
        self.assertNotEqual(_git_code("hello", "rebase", "--quiet", "other"), 0)
        self.assertEqual(bootstrap._busy("hello"), True)

    def test_conflicts(self):
        # a repository without submodules has no conflicts (and no command
        # is run), the ones of the submodules are reported with their path
        url = self._remotes(["hello"])
        bootstrap.update(dict(services = dict(local = dict(url = url, repositories = ["hello"]))))
        self.assertEqual(bootstrap._conflicts("hello"), [])

    def test_stash(self):
        # a stash is only reported as created when it really is, a clean (or
        # broken) repository has nothing to stash and a previous stash is
        # never taken as the one just created
        url = self._remotes(["hello"])
        bootstrap.update(dict(services = dict(local = dict(url = url, repositories = ["hello"]))))
        self.assertEqual(bootstrap._stash("hello", "nothing"), False)
        os.makedirs(os.path.join("broken", ".git"))
        self.assertEqual(bootstrap._stash("broken", "broken"), False)

        _write(os.path.join("hello", "README.md"), b"work in progress")
        self.assertEqual(bootstrap._stash("hello", "first"), True)
        self.assertEqual(_read(os.path.join("hello", "README.md")), b"hello")
        self.assertEqual(bootstrap._stash("hello", "second"), False)
        self.assertEqual(bootstrap._unstash("hello"), True)
        self.assertEqual(_read(os.path.join("hello", "README.md")), b"work in progress")
        self.assertEqual(_git_output("hello", "stash", "list").strip(), "")

    def test_update_autostash_conflict(self):
        # uncommitted changes that conflict with the pulled ones are never
        # lost, they stay either in the working tree or in the stash
        url = self._remotes(["hello"])
        remote = os.path.join(self.path, "remotes", "hello")
        bootstrap.update(dict(services = dict(local = dict(url = url, repositories = ["hello"]))))
        _git("hello", "config", "pull.rebase", "true")
        _write(os.path.join("hello", "README.md"), b"local version")
        _commit(remote, { "README.md" : b"remote version" })

        bootstrap._update("hello", url.replace("{name}", "hello"), output = [])
        working = _read(os.path.join("hello", "README.md")).decode("utf-8")
        stash = _git_output("hello", "stash", "show", "-p") if _git_output("hello", "stash", "list").strip() else ""
        self.assertTrue("local version" in working or "+local version" in stash, (working, stash))

    def test_update_identity(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # on a machine without an identity a repository with an identity of
        # its own keeps it (eg: as the committer of its rebased commits), the
        # fallback identity is only used where no identity exists at all
        url = self._remotes(["hello"])
        remote = os.path.join(self.path, "remotes", "hello")
        bootstrap.update(dict(services = dict(local = dict(url = url, repositories = ["hello"]))))
        _git("hello", "config", "pull.rebase", "true")
        _git("hello", "config", "user.name", "Actual Developer")
        _git("hello", "config", "user.email", "developer@example.com")
        _write(os.path.join("hello", "LOCAL.md"), b"local")
        subprocess.check_call(["git", "-C", "hello", "add", "LOCAL.md"])
        subprocess.check_call(["git", "-C", "hello", "-c", "commit.gpgsign=false", "commit", "--quiet", "-m", "local"])
        _commit(remote, { "CHANGES.md" : b"changes" })

        home = os.path.join(self.path, "home")
        _write(os.path.join(home, ".gitconfig"), b"[user]\n\tuseConfigOnly = true\n")
        environ = dict(HOME = home, GIT_CONFIG_NOSYSTEM = "1", XDG_CONFIG_HOME = home)
        with mock.patch.dict(os.environ, environ):
            for name in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL", "EMAIL", "GIT_CONFIG_GLOBAL"):
                os.environ.pop(name, None)
            output = []
            result = bootstrap._update("hello", url.replace("{name}", "hello"), output = output)

        self.assertEqual(result, True, "\n".join(output))
        self.assertEqual(_read(os.path.join("hello", "CHANGES.md")), b"changes")
        self.assertEqual(
            _git_output("hello", "log", "-1", "--format=%s|%cn|%ce").strip(),
            "local|Actual Developer|developer@example.com"
        )

    def test_update_local_branch(self):
        # a branch that was never pushed (no upstream) is not a gone one,
        # its update fails and the repository stays on that branch
        url = self._remotes(["hello"])
        bootstrap.update(dict(services = dict(local = dict(url = url, repositories = ["hello"]))))
        _git("hello", "checkout", "--quiet", "-b", "local/work")

        output = []
        result = bootstrap._update("hello", url.replace("{name}", "hello"), output = output)
        self.assertEqual(result, False)
        self.assertEqual(self._current("hello"), "local/work")
        self.assertEqual([line for line in output if line.startswith("Branch")], [])

    def test_gone_crafted(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # a crafted branch name (with shell special characters) is passed
        # to git as an argument and never run by a shell
        url = self._remotes(["hello"])
        remote = os.path.join(self.path, "remotes", "hello")
        bootstrap.update(dict(services = dict(local = dict(url = url, repositories = ["hello"]))))
        self._branch("hello", "x;touch${IFS}pwned")
        _git(remote, "branch", "-D", "x;touch${IFS}pwned")

        result = bootstrap._gone("hello", output = [])
        self.assertEqual(result, True)
        self.assertEqual(os.path.exists("pwned"), False)
        self.assertEqual(os.path.exists(os.path.join("hello", "pwned")), False)

    def test_default(self):
        # the default branch comes from the remote, when it can not be reached
        # from the local head of the remote and then from the master branch
        url = self._remotes(["hello"])
        remote = os.path.join(self.path, "remotes", "hello")
        bootstrap.update(dict(services = dict(local = dict(url = url, repositories = ["hello"]))))
        _git(remote, "branch", "-m", "master", "main")
        self.assertEqual(bootstrap._default("hello", "origin"), "main")

        _git("hello", "remote", "set-url", "origin", _address(os.path.join(self.path, "missing")))
        self.assertEqual(bootstrap._default("hello", "origin"), "master")

        _git("hello", "symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
        self.assertEqual(bootstrap._default("hello", "origin"), "master")
        _git("hello", "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")
        self.assertEqual(bootstrap._default("hello", "origin"), "develop")

    def test_missing(self):
        self.assertEqual(bootstrap._missing("nothing"), True)
        os.mkdir("empty")
        self.assertEqual(bootstrap._missing("empty"), True)
        _write(os.path.join("full", "README.md"), b"full")
        self.assertEqual(bootstrap._missing("full"), False)
        _write("file", b"file")
        self.assertEqual(bootstrap._missing("file"), False)

    def test_fix(self):
        # a repository cloned using HTTPS (eg: whose credential helper is now
        # broken) has its origin changed to the (SSH) address of the configuration
        url = self._remotes(["hello"])
        bootstrap.bootstrap(dict(services = dict(local = dict(url = url, repositories = ["hello"]))))
        _git("hello", "remote", "set-url", "origin", "https://github.com/Owner/Hello.git")

        output = []
        result = bootstrap._fix("hello", "git@github.com:owner/hello.git", output = output)
        self.assertEqual(result, True)
        self.assertEqual(output, ["git -C hello remote set-url origin git@github.com:owner/hello.git"])
        self.assertEqual(self._origin("hello"), "git@github.com:owner/hello.git")

    def test_fix_others(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        url = self._remotes(["hello"])
        bootstrap.bootstrap(dict(services = dict(local = dict(url = url, repositories = ["hello"]))))

        # an origin for another repository (eg: a fork) is left as it is
        _git("hello", "remote", "set-url", "origin", "https://github.com/fork/hello.git")
        self.assertEqual(bootstrap._fix("hello", "git@github.com:owner/hello.git", output = []), True)
        self.assertEqual(self._origin("hello"), "https://github.com/fork/hello.git")

        # the same address requires no change (and no command at all)
        _git("hello", "remote", "set-url", "origin", "git@github.com:owner/hello.git")
        with mock.patch.object(bootstrap, "execute") as execute:
            self.assertEqual(bootstrap._fix("hello", "git@github.com:owner/hello.git"), True)
        execute.assert_not_called()

        # an HTTPS address with credentials (eg: a token) and the one of a
        # self hosted gitlab (with another port) are both fixed, removing
        # the credentials from the configuration of the repository
        _git("hello", "remote", "set-url", "origin", "https://user:secret@github.com/owner/hello")
        self.assertEqual(bootstrap._fix("hello", "git@github.com:owner/hello.git", output = []), True)
        self.assertEqual(self._origin("hello"), "git@github.com:owner/hello.git")

        _git("hello", "remote", "set-url", "origin", "https://gitlab.example.com/group/hello.git")
        address = "ssh://git@gitlab.example.com:2222/group/hello.git"
        self.assertEqual(bootstrap._fix("hello", address, output = []), True)
        self.assertEqual(self._origin("hello"), address)

        # a repository without an origin is left as it is
        _git("hello", "remote", "remove", "origin")
        self.assertEqual(bootstrap._fix("hello", "git@github.com:owner/hello.git", output = []), True)

    def test_fix_alias(self):
        # an origin on an old name of the host of the same service (eg: the
        # move of the SSH access of bitbucket into ssh.bitbucket.org) is fixed
        # into the configured address, keeping the same repository
        url = self._remotes(["hello"])
        bootstrap.bootstrap(dict(services = dict(local = dict(url = url, repositories = ["hello"]))))
        _git("hello", "remote", "set-url", "origin", "git@bitbucket.org:hivesolutions/hello.git")

        output = []
        address = "git@ssh.bitbucket.org:hivesolutions/hello.git"
        self.assertEqual(bootstrap._fix("hello", address, output = output), True)
        self.assertEqual(output, ["git -C hello remote set-url origin " + address])
        self.assertEqual(self._origin("hello"), address)

        # another repository of the same service is not the same repository
        _git("hello", "remote", "set-url", "origin", "git@bitbucket.org:hivesolutions/other.git")
        self.assertEqual(bootstrap._fix("hello", address, output = []), True)
        self.assertEqual(self._origin("hello"), "git@bitbucket.org:hivesolutions/other.git")

    def test_same(self):
        self.assertEqual(bootstrap._same(
            "https://github.com/owner/hello.git", "git@github.com:owner/hello.git"
        ), True)
        self.assertEqual(bootstrap._same(
            "https://GitHub.com/Owner/Hello", "git@github.com:owner/hello.git"
        ), True)
        self.assertEqual(bootstrap._same(
            "https://gitlab.example.com/group/hello.git", "ssh://git@gitlab.example.com:2222/group/hello.git"
        ), True)
        self.assertEqual(bootstrap._same(
            "https://github.com/fork/hello.git", "git@github.com:owner/hello.git"
        ), False)
        self.assertEqual(bootstrap._same(
            "https://gitlab.example.com/owner/hello.git", "git@github.com:owner/hello.git"
        ), False)
        self.assertEqual(bootstrap._same("", "git@github.com:owner/hello.git"), False)

        # the alternative names of the hosts of a service (eg: the SSH ones)
        # refer to the same repositories, while other hosts never do
        self.assertEqual(bootstrap._same(
            "git@bitbucket.org:hivesolutions/hive-neo.git", "git@ssh.bitbucket.org:hivesolutions/hive-neo.git"
        ), True)
        self.assertEqual(bootstrap._same(
            "ssh://git@altssh.bitbucket.org:443/hivesolutions/hive-neo.git", "git@ssh.bitbucket.org:hivesolutions/hive-neo.git"
        ), True)
        self.assertEqual(bootstrap._same(
            "ssh://git@ssh.github.com:443/Owner/Hello.git", "git@github.com:owner/hello.git"
        ), True)
        self.assertEqual(bootstrap._same(
            "git@bitbucket.org:owner/hello.git", "git@ssh.github.com:owner/hello.git"
        ), False)

        # the projects of a plain git server (that may be case sensitive)
        # are compared with their case, the host is never case sensitive
        self.assertEqual(bootstrap._same(
            "ssh://git@git.example.com/srv/Repo.git", "git@git.example.com:/srv/repo.git"
        ), False)
        self.assertEqual(bootstrap._same(
            "ssh://git@Git.Example.com/srv/repo.git", "git@git.example.com:/srv/repo.git"
        ), True)

    def test_update_parallel_case(self):
        # a repository listed with names that only differ in case is handled
        # once (on every system), as windows and macos would clone both into
        # the same directory at the same time
        url = self._remotes(["first", "second"])
        config = bootstrap._parse(json.dumps(url).join((
            "{\"jobs\" : 4, \"services\" : {\"local\" : {\"url\" : ",
            ", \"repositories\" : [\"first\", \"second\"]}, \"mirror\" : {\"url\" : ",
            ", \"repositories\" : [\"First\", \"SECOND\"]}}}"
        )).encode("utf-8"), "bootstrap.json")

        failures = bootstrap.update(config)
        self.assertEqual(failures, [])
        self.assertEqual([name for name, _url in bootstrap._repositories(config)], ["first", "second"])

    def test_canonical(self):
        self.assertEqual(bootstrap._canonical("ssh.bitbucket.org"), "bitbucket.org")
        self.assertEqual(bootstrap._canonical("AltSSH.Bitbucket.org"), "bitbucket.org")
        self.assertEqual(bootstrap._canonical("ssh.github.com"), "github.com")
        self.assertEqual(bootstrap._canonical("GitHub.com"), "github.com")
        self.assertEqual(bootstrap._canonical("gitlab.example.com"), "gitlab.example.com")

    def test_run(self):
        # with a single job the repositories run in order and without any
        # capture of the output, the failures keep the configuration order
        calls = []
        def method(name, url, output = None):
            calls.append((name, output))
            return not name == "broken"

        failures = bootstrap._run(method, [
            ("first", "git@github.com:owner/first.git"),
            ("broken", "git@github.com:owner/broken.git"),
            ("last", "git@github.com:owner/last.git")
        ], jobs = 1)
        self.assertEqual(failures, ["broken"])
        self.assertEqual(calls, [("first", None), ("broken", None), ("last", None)])

    def test_run_parallel(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # the output of each of the repositories is printed at once (after
        # its header) even with the repositories running at the same time,
        # and the slower failure is still reported first (configuration order)
        def method(name, url, output = None):
            if name == "broken0": time.sleep(0.2)
            for index in range(3):
                output.append("%s %d" % (name, index))
                time.sleep(0.01)
            return not name.startswith("broken")

        repositories = [("warmup", "git@github.com:owner/warmup.git")]
        for name in ("broken0", "repo0", "repo1", "repo2", "broken1", "repo3"):
            repositories.append((name, "git@github.com:owner/%s.git" % name))

        with mock.patch.object(bootstrap, "_probe"),\
            mock.patch("builtins.print") as _print:
            failures = bootstrap._run(method, repositories, jobs = 4)

        lines = [call[0][0] for call in _print.call_args_list]
        headers = [index for index, line in enumerate(lines) if line.startswith("[")]
        self.assertEqual(failures, ["broken0", "broken1"])
        self.assertEqual(len(headers), 7)
        self.assertEqual([lines[index].split("]")[0] for index in headers], [
            "[%d/7" % count for count in range(1, 8)
        ])
        for index in headers:
            name = lines[index].split(" ")[1]
            self.assertEqual(lines[index + 1:index + 4], ["%s %d" % (name, count) for count in range(3)])
            self.assertEqual(lines[index].endswith(" (failed)"), name.startswith("broken"))

    def test_run_hosts(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # each of the hosts is probed once (with its first repository) before
        # any of the repositories runs, so that an interaction with the terminal
        # (eg: confirm an unknown host key) happens once, all of the repositories
        # then run in parallel with their output captured
        events = []
        lock = threading.Lock()
        def method(name, url, output = None):
            with lock: events.append(("run", name, output == None))
            return True
        def probe(url):
            events.append(("probe", url))
            return 0

        with mock.patch.object(bootstrap, "_probe", side_effect = probe),\
            mock.patch("builtins.print"):
            failures = bootstrap._run(method, [
                ("a", "git@github.com:owner/a.git"),
                ("b", "git@github.com:owner/b.git"),
                ("c", "ssh://git@gitlab.example.com:2222/group/c.git"),
                ("d", "ssh://git@gitlab.example.com:2222/group/d.git"),
                ("e", "git@github.com:owner/e.git")
            ], jobs = 2)

        self.assertEqual(failures, [])
        self.assertEqual(events[:2], [
            ("probe", "git@github.com:owner/a.git"),
            ("probe", "ssh://git@gitlab.example.com:2222/group/c.git")
        ])
        self.assertEqual(sorted(events[2:]), [
            ("run", name, False) for name in ("a", "b", "c", "d", "e")
        ])

    def test_run_local(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # local addresses (paths and file URLs) are never probed, as they
        # never prompt and each path would otherwise count as a host
        with mock.patch.object(bootstrap, "_probe") as probe,\
            mock.patch("builtins.print"):
            failures = bootstrap._run(lambda name, url, output = None: True, [
                ("a", "/srv/remotes/a"),
                ("b", "/srv/remotes/b"),
                ("c", "file:///srv/remotes/c"),
                ("d", "C:\\remotes\\d"),
                ("e", "git@github.com:owner/e.git")
            ], jobs = 4)
        self.assertEqual(failures, [])
        probe.assert_called_once_with("git@github.com:owner/e.git")

    def test_run_encoding(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # an output that the encoding of the standard output can not represent
        # (eg: an accented commit subject in an ascii or windows console) is
        # printed with replacements, without losing the results of the workers
        import io as _io
        stdout = _io.TextIOWrapper(_io.BytesIO(), encoding = "ascii")
        def method(name, url, output = None):
            output.append(u"commit: a\u00e7\u00e3o \u2713")
            return not name == "broken"

        repositories = [(name, "git@github.com:owner/%s.git" % name) for name in ("a", "broken", "b", "c")]
        with mock.patch.object(bootstrap, "_probe"),\
            mock.patch.object(sys, "stdout", stdout):
            failures = bootstrap._run(method, repositories, jobs = 2)
            stdout.flush()
            printed = stdout.buffer.getvalue().decode("ascii")

        self.assertEqual(failures, ["broken"])
        self.assertEqual(printed.count("commit: a??o ?"), 4)
        self.assertIn("broken (failed)", printed)

    def test_run_print_error(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # an error while printing (eg: a closed standard output) stops the
        # operation with that error, instead of a worker thread silently
        # dying and the operation being reported as a successful one
        calls = []
        def method(name, url, output = None):
            calls.append(name)
            return True
        def _print(message): raise IOError("closed")

        repositories = [(name, "git@github.com:owner/%s.git" % name) for name in ("a", "b", "c", "d", "e", "f")]
        with mock.patch.object(bootstrap, "_probe"),\
            mock.patch.object(bootstrap, "_print", side_effect = _print):
            self.assertRaises(IOError, bootstrap._run, method, repositories, jobs = 2)
        self.assertTrue(len(calls) < len(repositories))

    def test_run_concurrency(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # no more than the number of jobs run at the same time and that
        # number is actually reached (the execution is parallel)
        state = dict(running = 0, maximum = 0)
        lock = threading.Lock()
        def method(name, url, output = None):
            with lock:
                state["running"] += 1
                state["maximum"] = max(state["maximum"], state["running"])
            time.sleep(0.05)
            with lock: state["running"] -= 1
            return True

        repositories = [("repo%d" % index, "git@github.com:owner/repo%d.git" % index) for index in range(12)]
        with mock.patch.object(bootstrap, "_probe"),\
            mock.patch("builtins.print"):
            failures = bootstrap._run(method, repositories, jobs = 3)

        self.assertEqual(failures, [])
        self.assertEqual(state["maximum"], 3)

    def test_probe(self):
        # probing an existing repository succeeds and probing a missing
        # one fails without raising, as the operation reports its failure
        address = _repository(os.path.join(self.path, "remotes", "hello"), { "README.md" : b"hello" })
        self.assertEqual(bootstrap._probe(address), 0)
        self.assertNotEqual(bootstrap._probe(_address(os.path.join(self.path, "missing"))), 0)

    def test_local(self):
        for url in ("/srv/remotes/a", "remotes/a", "file:///srv/remotes/a", "C:\\remotes\\a", "C:/remotes/a"):
            self.assertEqual(bootstrap._local(url), True, url)
        for url in (
            "git@github.com:owner/a.git",
            "github.com:owner/a.git",
            "ssh://git@gitlab.example.com:2222/group/a.git",
            "https://github.com/owner/a.git"
        ):
            self.assertEqual(bootstrap._local(url), False, url)

    def test_call(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # an unexpected error is converted into a failure with its message,
        # kept in the output (parallel) or printed (sequential)
        def method(name, url, output = None): raise ValueError("boom")
        output = []
        self.assertEqual(bootstrap._call(method, "repo", "url", output = output), False)
        self.assertEqual(output, ["Error for 'repo' (boom)"])

        with mock.patch("builtins.print") as _print:
            self.assertEqual(bootstrap._call(method, "repo", "url"), False)
        _print.assert_called_once_with("Error for 'repo' (boom)")

        # an interruption (ctrl+c) is not an error, so it still stops
        def interrupt(name, url, output = None): raise KeyboardInterrupt()
        self.assertRaises(KeyboardInterrupt, bootstrap._call, interrupt, "repo", "url")

    def test_call_parallel(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # an error inside one of the worker threads fails only its own
        # repository, the remaining ones are still processed
        def method(name, url, output = None):
            if name == "broken": raise ValueError("boom")
            return True

        repositories = [(name, "git@github.com:owner/%s.git" % name) for name in ("a", "broken", "b", "c")]
        with mock.patch.object(bootstrap, "_probe"),\
            mock.patch("builtins.print") as _print:
            failures = bootstrap._run(method, repositories, jobs = 2)
        lines = [call[0][0] for call in _print.call_args_list]
        self.assertEqual(failures, ["broken"])
        self.assertIn("Error for 'broken' (boom)", lines)
        self.assertEqual(len([line for line in lines if line.startswith("[")]), 4)

    def test_print(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # a message that the encoding of the output can not represent is
        # printed with replacements instead of raising an encoding error
        import io as _io
        stdout = _io.TextIOWrapper(_io.BytesIO(), encoding = "ascii")
        with mock.patch.object(sys, "stdout", stdout):
            bootstrap._print(u"a\u00e7\u00e3o")
            bootstrap._print("plain")
            stdout.flush()
        self.assertEqual(stdout.buffer.getvalue().decode("ascii").splitlines(), ["a??o", "plain"])

    def test_jobs(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # the environment takes precedence over the configuration that takes
        # precedence over the default value, all bounded to the valid range
        with mock.patch.dict(os.environ, dict(BOOTSTRAP_JOBS = "")):
            self.assertEqual(bootstrap._jobs(dict()), bootstrap.JOBS)
            self.assertEqual(bootstrap._jobs(dict(jobs = 2)), 2)
            self.assertEqual(bootstrap._jobs(dict(jobs = 0)), 1)
            self.assertEqual(bootstrap._jobs(dict(jobs = -4)), 1)
            self.assertEqual(bootstrap._jobs(dict(jobs = 10000)), bootstrap.MAX_JOBS)

        with mock.patch.dict(os.environ, dict(BOOTSTRAP_JOBS = "3")):
            self.assertEqual(bootstrap._jobs(dict(jobs = 2)), 3)
        with mock.patch.dict(os.environ, dict(BOOTSTRAP_JOBS = "1")):
            self.assertEqual(bootstrap._jobs(dict()), 1)

    def test_jobs_invalid(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # an invalid number of jobs is an error (instead of an unexpected
        # exception or of a silent fallback to another value)
        for value in ("many", "1.5", "4; touch pwned"):
            with mock.patch.dict(os.environ, dict(BOOTSTRAP_JOBS = value)):
                self.assertRaises(RuntimeError, bootstrap._jobs, dict())
        with mock.patch.dict(os.environ, dict(BOOTSTRAP_JOBS = "")):
            for value in ("many", None, []):
                self.assertRaises(RuntimeError, bootstrap._jobs, dict(jobs = value))

    def test_repositories(self):
        config = dict(
            services = dict(
                github = dict(
                    url = "git@github.com:owner/{name}.git",
                    repositories = ["first", "second"],
                    minimal = ["first"]
                ),
                gitlab = dict(
                    url = "ssh://git@gitlab.example.com:2222/group/{name}.git",
                    active = True,
                    repositories = ["third"]
                ),
                inactive = dict(
                    url = "git@github.com:inactive/{name}.git",
                    active = False,
                    repositories = ["ignored"]
                )
            )
        )

        repositories = bootstrap._repositories(config)
        self.assertEqual(sorted(repositories), [
            ("first", "git@github.com:owner/first.git"),
            ("second", "git@github.com:owner/second.git"),
            ("third", "ssh://git@gitlab.example.com:2222/group/third.git")
        ])

        # the minimal set only includes the services that define it
        repositories = bootstrap._repositories(config, minimal = True)
        self.assertEqual(repositories, [("first", "git@github.com:owner/first.git")])

        # a configuration without services has no repositories
        self.assertEqual(bootstrap._repositories(dict()), [])

    def test_repositories_invalid(self):
        # a service without the clone URL is a configuration error
        # that is reported instead of being silently skipped
        config = dict(services = dict(github = dict(repositories = ["first"])))
        with self.assertRaises(RuntimeError) as context:
            bootstrap._repositories(config)
        self.assertIn("'github'", str(context.exception))

    def test_repositories_type(self):
        # a list of repositories that is a string (eg: a typo) must not
        # be iterated char by char, cloning one repository per letter
        config = dict(services = dict(github = dict(
            url = "git@github.com:owner/{name}.git",
            repositories = "admin"
        )))
        with self.assertRaises(RuntimeError) as context:
            bootstrap._repositories(config)
        self.assertIn("'github'", str(context.exception))

        config = dict(services = ["github"])
        self.assertRaises(RuntimeError, bootstrap._repositories, config)

    def test_url(self):
        # the names of the repositories may use letters, digits, dots,
        # underscores and dashes (eg: the special .github repository)
        for name in (".github", "3d", "omni_api", "a.b-c"):
            self.assertEqual(
                bootstrap._url("github", "git@github.com:owner/{name}.git", name),
                "git@github.com:owner/%s.git" % name
            )
        self.assertEqual(
            bootstrap._url("gitlab", "ssh://git@gitlab.example.com:2222/~group/{name}.git", "a"),
            "ssh://git@gitlab.example.com:2222/~group/a.git"
        )

    def test_url_migrate(self):
        # the SSH addresses of a host whose SSH access moved (eg: bitbucket)
        # are migrated into its new name, even with the old configuration
        self.assertEqual(
            bootstrap._url("bitbucket", "git@bitbucket.org:hivesolutions/{name}.git", "websites"),
            "git@ssh.bitbucket.org:hivesolutions/websites.git"
        )
        self.assertEqual(
            bootstrap._url("bitbucket", "git@ssh.bitbucket.org:hivesolutions/{name}.git", "websites"),
            "git@ssh.bitbucket.org:hivesolutions/websites.git"
        )

    def test_url_invalid(self):
        # as the names and the URLs are used in shell commands the ones with
        # shell special characters (eg: command substitution), that git takes
        # as options or that point to other directories are refused
        url = "git@github.com:owner/{name}.git"
        for name in (
            "x; touch pwned", "$(touch pwned)", "`touch pwned`", "a b", "a|b",
            "a&b", "a>b", "-x", "--upload-pack=x", ".", "..", "", 5, None,
            "id\n", "hello\n", "hello\r", "a\nid"
        ):
            self.assertRaises(RuntimeError, bootstrap._url, "github", url, name)

        for url in (
            "git@github.com:owner/{name}.git; touch pwned",
            "git@github.com:owner/{name} .git",
            "git@github.com:$(id)/{name}.git",
            "-upload/{name}",
            "git@github.com:{other}/{name}.git",
            "git@github.com:{0}/{name}.git",
            "git@github.com:owner/{name",
            "git@github.com:owner/{name}.git\n",
            "file:///nonexistent/{name}\n"
        ):
            self.assertRaises(RuntimeError, bootstrap._url, "github", url, "hello")

    def test_migrate(self):
        # only the SSH addresses (both notations) of the moved hosts change,
        # whatever the case of the host, while every other address is kept
        for url, expected in (
            ("git@bitbucket.org:group/a.git", "git@ssh.bitbucket.org:group/a.git"),
            ("git@BitBucket.org:group/a.git", "git@ssh.bitbucket.org:group/a.git"),
            ("ssh://git@bitbucket.org/group/a.git", "ssh://git@ssh.bitbucket.org/group/a.git"),
            ("ssh://git@bitbucket.org:22/group/a.git", "ssh://git@ssh.bitbucket.org:22/group/a.git"),
            ("https://bitbucket.org/group/a.git", "https://bitbucket.org/group/a.git"),
            ("git@ssh.bitbucket.org:group/a.git", "git@ssh.bitbucket.org:group/a.git"),
            ("git@github.com:owner/bitbucket.org.git", "git@github.com:owner/bitbucket.org.git"),
            ("file:///srv/bitbucket.org/a", "file:///srv/bitbucket.org/a")
        ):
            self.assertEqual(bootstrap._migrate(url), expected, url)

    def test_migrate_origin(self):
        # an existing clone of a moved host has its origin migrated by the
        # update, as the migrated address is the one of the configuration
        url = self._remotes(["websites"])
        bootstrap.bootstrap(dict(services = dict(local = dict(url = url, repositories = ["websites"]))))
        _git("websites", "remote", "set-url", "origin", "git@bitbucket.org:hivesolutions/websites.git")
        config = dict(services = dict(bitbucket = dict(
            url = "git@bitbucket.org:hivesolutions/{name}.git", repositories = ["websites"]
        )))

        name, address = bootstrap._repositories(config)[0]
        output = []
        self.assertEqual(bootstrap._fix(name, address, output = output), True)
        self.assertEqual(output, ["git -C websites remote set-url origin git@ssh.bitbucket.org:hivesolutions/websites.git"])
        self.assertEqual(self._origin("websites"), "git@ssh.bitbucket.org:hivesolutions/websites.git")

    def test_execute(self):
        # the exit code of the command is returned so that the
        # callers are able to detect the failed commands
        self.assertEqual(bootstrap.execute("exit 0", verbose = False), 0)
        self.assertEqual(bootstrap.execute("exit 3", verbose = False), 3)

    def test_execute_verbose(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        with mock.patch("builtins.print") as _print:
            bootstrap.execute("exit 0", verbose = True)
        _print.assert_called_once_with("exit 0")

    def test_execute_output(self):
        # with an output list the command and its (merged) output are kept
        # in the list instead of printed, as used in the parallel execution
        output = []
        command = "%s -c \"import sys; print('out'); sys.stderr.write('err\\n'); sys.exit(2)\"" % PYTHON
        result = bootstrap.execute(command, output = output)
        self.assertEqual(result, 2)
        self.assertEqual(output[0], command)
        self.assertEqual(sorted(output[1].split()), ["err", "out"])

        # without verbose the command is not kept and a command
        # without any output adds nothing to the list
        output = []
        self.assertEqual(bootstrap.execute("exit 0", verbose = False, output = output), 0)
        self.assertEqual(output, [])

        # an output that is not valid UTF-8 is still kept (replacing
        # the invalid characters) instead of failing the repository
        output = []
        bootstrap.execute(
            "%s -c \"import sys; getattr(sys.stdout, 'buffer', sys.stdout).write(b'\\xff')\"" % PYTHON,
            verbose = False,
            output = output
        )
        self.assertEqual(output, [u"\ufffd"])

    def test_execute_prompt(self):
        # a command that would prompt for credentials (eg: an HTTPS origin
        # without a working credential helper) fails at once with git saying
        # that the prompts are disabled, instead of blocking the operation
        address, _requests = self._serve(status = 401, headers = { "WWW-Authenticate" : "Basic realm=\"git\"" })
        output = []
        result = bootstrap.execute(
            "git -c credential.helper= ls-remote %s/owner/hello.git" % address,
            output = output
        )
        self.assertNotEqual(result, 0)
        self.assertIn("terminal prompts disabled", "\n".join(output))

    def test_env(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # by default git never prompts and never looks for a repository
        # above the current directory, unless explicitly set otherwise
        with mock.patch.dict(os.environ):
            os.environ.pop("GIT_TERMINAL_PROMPT", None)
            os.environ.pop("GIT_CEILING_DIRECTORIES", None)
            env = bootstrap._env()
            self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
            self.assertEqual(env["GIT_CEILING_DIRECTORIES"], os.getcwd())

        with mock.patch.dict(os.environ, dict(GIT_TERMINAL_PROMPT = "1", GIT_CEILING_DIRECTORIES = "/other")):
            env = bootstrap._env()
            self.assertEqual(env["GIT_TERMINAL_PROMPT"], "1")
            self.assertEqual(env["GIT_CEILING_DIRECTORIES"], "/other")

    def test_env_email(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # the fallback email is set as the EMAIL variable (unless it is set)
        # and never as the variables of the identity, that would override
        # the identity of the repositories (and of their submodules)
        with mock.patch.dict(os.environ):
            for name in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL", "EMAIL", "GIT_CONFIG_GLOBAL"): os.environ.pop(name, None)
            env = bootstrap._env()
            self.assertEqual(env["EMAIL"], "bootstrap@localhost")
            self.assertEqual([name for name in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL") if name in env], [])

        with mock.patch.dict(os.environ, dict(EMAIL = "someone@example.com")):
            self.assertEqual(bootstrap._env()["EMAIL"], "someone@example.com")

    def test_env_identity(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # on a machine without any identity git uses the fallback email, while
        # a repository (or a nested one, as a submodule) with an identity of its
        # own keeps it, even inside of a repository without one
        home = os.path.join(self.path, "home")
        os.makedirs(home)
        _git_code(self.workspace, "init", "--quiet", "plain")
        _git_code(os.path.join(self.workspace, "plain"), "init", "--quiet", "nested")
        for name in ("own", os.path.join("plain", "nested")):
            if name == "own": _git_code(self.workspace, "init", "--quiet", "own")
            subprocess.check_call(["git", "-C", name, "config", "user.name", "Actual Developer"])
            subprocess.check_call(["git", "-C", name, "config", "user.email", "developer@example.com"])

        environ = dict(HOME = home, GIT_CONFIG_NOSYSTEM = "1", XDG_CONFIG_HOME = home)
        with mock.patch.dict(os.environ, environ):
            for name in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL", "EMAIL", "GIT_CONFIG_GLOBAL"): os.environ.pop(name, None)
            env = bootstrap._env()
            idents = dict(
                (name, subprocess.check_output(
                    ["git", "-C", name, "var", "GIT_COMMITTER_IDENT"], env = env
                ).decode("utf-8")) for name in ("plain", "own", os.path.join("plain", "nested"))
            )
        self.assertIn("<bootstrap@localhost>", idents["plain"])
        self.assertIn("Actual Developer <developer@example.com>", idents["own"])
        self.assertIn("Actual Developer <developer@example.com>", idents[os.path.join("plain", "nested")])

    def test_download(self):
        engine = _engine(os.path.join(self.path, "engine"))
        origin = _repository(os.path.join(self.path, "config"), {
            "bootstrap.json" : b"{\"origin\" : \"remote\"}"
        })
        _write("bootstrap.json", json.dumps(dict(origin = origin, engine = engine)).encode("utf-8"))

        bootstrap.download(verbose = False)

        # the scripts of the current os are written with a flat structure
        # and the configuration is replaced by the one from its origin
        os_name = os.name == "nt" and "nt" or "unix"
        for name in bootstrap.FILES[os_name]:
            name = type(name) in bootstrap.STRINGS and name or name[0]
            base = os.path.basename(name)
            self.assertEqual(_read(base), _read(os.path.join(ROOT, name)))
            if os.name == "nt": continue
            self.assertTrue(os.stat(base).st_mode & stat.S_IEXEC)
        self.assertEqual(_read("bootstrap.json"), b"{\"origin\" : \"remote\"}")

    def test_download_origin(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # without a configuration in the current directory the origin
        # must be provided, which is what creates a new directory
        engine = _engine(os.path.join(self.path, "engine"))
        origin = _repository(os.path.join(self.path, "config"), {
            "bootstrap.json" : b"{\"services\" : {}}"
        })

        with mock.patch.object(bootstrap, "ENGINE_ADDRESS", engine):
            bootstrap.download(origin = origin, verbose = False)

        self.assertEqual(_read("bootstrap.json"), b"{\"services\" : {}}")
        self.assertEqual(os.path.exists("bootstrap.py"), True)

    def test_download_broken(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # a broken configuration in the current directory must not block
        # the download from an explicit origin, as that's what repairs it
        engine = _engine(os.path.join(self.path, "engine"))
        origin = _repository(os.path.join(self.path, "config"), {
            "bootstrap.json" : b"{\"services\" : {}}"
        })
        _write("bootstrap.json", b"{\"origin\" : ")

        with mock.patch.object(bootstrap, "ENGINE_ADDRESS", engine):
            bootstrap.download(origin = origin, verbose = False)
        self.assertEqual(_read("bootstrap.json"), b"{\"services\" : {}}")

        # without an explicit origin the broken configuration is
        # still an error, as there's nowhere to download it from
        _write("bootstrap.json", b"{\"origin\" : ")
        self.assertRaises(RuntimeError, bootstrap.download, verbose = False)

    def test_download_no_origin(self):
        with self.assertRaises(RuntimeError) as context:
            bootstrap.download(verbose = False)
        self.assertIn("No origin defined", str(context.exception))

    def test_download_invalid(self):
        # an invalid configuration in the origin must not be written,
        # and neither must the scripts (nothing is changed at all)
        engine = _engine(os.path.join(self.path, "engine"))
        origin = _repository(os.path.join(self.path, "config"), {
            "bootstrap.json" : b"{\"services\" : {},}"
        })
        config = json.dumps(dict(origin = origin, engine = engine)).encode("utf-8")
        _write("bootstrap.json", config)

        with self.assertRaises(RuntimeError) as context:
            bootstrap.download(verbose = False)
        self.assertIn("Invalid configuration", str(context.exception))
        self.assertEqual(os.listdir("."), ["bootstrap.json"])
        self.assertEqual(_read("bootstrap.json"), config)

    def test_download_failure(self):
        # an unreachable engine fails the download without writing
        # any of the files (the engine is retrieved first)
        origin = _repository(os.path.join(self.path, "config"), {
            "bootstrap.json" : b"{}"
        })
        engine = _address(os.path.join(self.path, "missing"))
        config = json.dumps(dict(origin = origin, engine = engine)).encode("utf-8")
        _write("bootstrap.json", config)

        with self.assertRaises(RuntimeError) as context:
            bootstrap.download(verbose = False)
        self.assertIn("Unable to retrieve files from '%s'" % engine, str(context.exception))
        self.assertEqual(os.listdir("."), ["bootstrap.json"])
        self.assertEqual(_read("bootstrap.json"), config)

    def test_download_nt(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # under windows the batch files are the ones written and as
        # their names are plain strings no mode is changed
        engine = _engine(os.path.join(self.path, "engine"))
        origin = _repository(os.path.join(self.path, "config"), {
            "bootstrap.json" : b"{}"
        })
        _write("bootstrap.json", json.dumps(dict(origin = origin, engine = engine)).encode("utf-8"))

        with mock.patch.object(bootstrap.os, "name", "nt"),\
            mock.patch.object(bootstrap, "_write", wraps = bootstrap._write) as write:
            bootstrap.download(verbose = False)

        self.assertEqual(sorted(os.listdir(".")), [
            "bootstrap.bat", "bootstrap.json", "bootstrap.py", "update.bat"
        ])
        self.assertEqual(_read("update.bat"), _read(os.path.join(ROOT, "win32", "update.bat")))
        self.assertEqual([call[1].get("mode", None) for call in write.call_args_list], [None] * 4)

    def test_retrieve(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # the first method that succeeds is the one used, the
        # methods after it are not even tried
        with mock.patch.object(bootstrap, "_retrieve_git", side_effect = RuntimeError("denied")) as git,\
            mock.patch.object(bootstrap, "_retrieve_cli", return_value = { "a" : b"cli" }) as cli,\
            mock.patch.object(bootstrap, "_retrieve_http") as http:
            result = bootstrap._retrieve("address", "master", ["a"], verbose = False)

        self.assertEqual(result, { "a" : b"cli" })
        git.assert_called_once_with("address", "master", ["a"], verbose = False)
        cli.assert_called_once_with("address", "master", ["a"], verbose = False)
        http.assert_not_called()

    def test_retrieve_failure(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # in case every method fails the error lists the reason for
        # each of them, including errors that are not runtime ones
        with mock.patch.object(bootstrap, "_retrieve_git", side_effect = IOError("missing file")),\
            mock.patch.object(bootstrap, "_retrieve_cli", side_effect = RuntimeError("gh: not found")),\
            mock.patch.object(bootstrap, "_retrieve_http", side_effect = RuntimeError("no token")):
            with self.assertRaises(RuntimeError) as context:
                bootstrap._retrieve("address", "master", ["a"], verbose = False)

        self.assertEqual(
            str(context.exception),
            "Unable to retrieve files from 'address'\n" +\
            "  git: missing file\n  cli: gh: not found\n  http: no token"
        )

    def test_retrieve_git(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # creates a repository with a second branch so that the branch
        # selection is verified as well as the contents of the files
        remote = os.path.join(self.path, "remote")
        address = _repository(remote, {
            "lib/bootstrap.py" : b"master",
            "unix/update.sh" : b"update"
        })
        _git(remote, "checkout", "--quiet", "-b", "develop")
        _commit(remote, { "lib/bootstrap.py" : b"develop" })

        # keeps track of the temporary directories so that their
        # removal (after the retrieval) can be verified
        paths = []
        mkdtemp = tempfile.mkdtemp
        def _mkdtemp():
            path = mkdtemp()
            paths.append(path)
            return path

        with mock.patch.object(bootstrap.tempfile, "mkdtemp", side_effect = _mkdtemp):
            result = bootstrap._retrieve_git(
                address, "master", ["lib/bootstrap.py", "unix/update.sh"], verbose = False
            )
            develop = bootstrap._retrieve_git(
                address, "develop", ["lib/bootstrap.py"], verbose = False
            )

        self.assertEqual(result, { "lib/bootstrap.py" : b"master", "unix/update.sh" : b"update" })
        self.assertEqual(develop, { "lib/bootstrap.py" : b"develop" })
        self.assertEqual(len(paths), 2)
        self.assertEqual([os.path.exists(path) for path in paths], [False, False])

    def test_retrieve_git_missing(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # a file that does not exist in the repository fails the
        # retrieval (so that another method is tried) and the
        # temporary directory is still removed
        address = _repository(os.path.join(self.path, "remote"), {
            "lib/bootstrap.py" : b"master"
        })

        paths = []
        mkdtemp = tempfile.mkdtemp
        def _mkdtemp():
            path = mkdtemp()
            paths.append(path)
            return path

        with mock.patch.object(bootstrap.tempfile, "mkdtemp", side_effect = _mkdtemp):
            self.assertRaises(
                IOError,
                bootstrap._retrieve_git,
                address, "master", ["lib/bootstrap.py", "unix/update.sh"], verbose = False
            )

        self.assertEqual(os.path.exists(paths[0]), False)

    def test_retrieve_git_failure(self):
        # a repository that does not exist fails with the error
        # message from git (eg: no access or wrong address)
        address = _address(os.path.join(self.path, "missing"))
        with self.assertRaises(RuntimeError) as context:
            bootstrap._retrieve_git(address, "master", ["lib/bootstrap.py"], verbose = False)
        self.assertIn("fatal", str(context.exception))

    def test_retrieve_cli(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # the github command keeps the slashes of the path while the
        # gitlab one encodes both the project and the file path
        with mock.patch.object(bootstrap, "_capture", return_value = b"contents") as _capture:
            result = bootstrap._retrieve_cli(
                "git@github.com:owner/bootstrap.git", "master", ["lib/bootstrap.py"], verbose = False
            )
        self.assertEqual(result, { "lib/bootstrap.py" : b"contents" })
        _capture.assert_called_once_with(
            "gh api -H \"Accept: application/vnd.github.raw\" " +\
            "\"repos/owner/bootstrap/contents/lib/bootstrap.py?ref=master\""
        )

        with mock.patch.object(bootstrap, "_capture", return_value = b"contents") as _capture:
            result = bootstrap._retrieve_cli(
                "ssh://git@gitlab.example.com:2222/group/bootstrap.git", "master",
                ["lib/bootstrap.py"], verbose = False
            )
        self.assertEqual(result, { "lib/bootstrap.py" : b"contents" })
        _capture.assert_called_once_with(
            "glab api --hostname gitlab.example.com " +\
            "\"projects/group%2Fbootstrap/repository/files/lib%2Fbootstrap.py/raw?ref=master\""
        )

    def test_retrieve_cli_unknown(self):
        with self.assertRaises(RuntimeError) as context:
            bootstrap._retrieve_cli(
                "git@bitbucket.org:owner/bootstrap.git", "master", ["a"], verbose = False
            )
        self.assertIn("No CLI known", str(context.exception))

    def test_retrieve_cli_failure(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # a CLI that is not installed fails with the error from the
        # shell, so that the next retrieval method is tried
        with mock.patch.dict(bootstrap.HOSTS["github"], cli = "bootstrap-missing-cli {name}"):
            with self.assertRaises(RuntimeError) as context:
                bootstrap._retrieve_cli(
                    "git@github.com:owner/bootstrap.git", "master", ["a"], verbose = False
                )
        self.assertIn("bootstrap-missing-cli", str(context.exception))

    def test_retrieve_http(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # serves the files from a local server that keeps the requests,
        # so that both the token header and the paths are verified
        address, requests = self._serve()
        http = address + "/{project}/{branch}/{name}"
        environ = dict(GH_TOKEN = "secret")
        with mock.patch.dict(bootstrap.HOSTS["github"], http = http),\
            mock.patch.dict(os.environ, environ):
            result = bootstrap._retrieve_http(
                "git@github.com:owner/bootstrap.git", "master", ["lib/bootstrap.py"], verbose = False
            )
        self.assertEqual(result, { "lib/bootstrap.py" : b"/owner/bootstrap/master/lib/bootstrap.py" })
        self.assertEqual(requests, [("/owner/bootstrap/master/lib/bootstrap.py", "token secret", None)])

        # the gitlab access uses its own header and encodes the
        # project and the file path (as required by its API)
        del requests[:]
        http = address + "/projects/{project}/repository/files/{name}/raw?ref={branch}"
        environ = dict(GITLAB_TOKEN = "secret")
        with mock.patch.dict(bootstrap.HOSTS["gitlab"], http = http),\
            mock.patch.dict(os.environ, environ):
            bootstrap._retrieve_http(
                "ssh://git@gitlab.example.com:2222/group/bootstrap.git", "master",
                ["lib/bootstrap.py"], verbose = False
            )
        self.assertEqual(requests, [(
            "/projects/group%2Fbootstrap/repository/files/lib%2Fbootstrap.py/raw?ref=master",
            None,
            "secret"
        )])

    def test_retrieve_http_anonymous(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # without a token the access is anonymous (eg: a public
        # repository) and no authentication header is sent
        address, requests = self._serve()
        http = address + "/{project}/{branch}/{name}"
        with mock.patch.dict(bootstrap.HOSTS["github"], http = http),\
            mock.patch.dict(os.environ, dict(GH_TOKEN = "", GITHUB_TOKEN = "")):
            result = bootstrap._retrieve_http(
                "https://github.com/owner/bootstrap.git", "master", ["a"], verbose = False
            )
        self.assertEqual(result, { "a" : b"/owner/bootstrap/master/a" })
        self.assertEqual(requests, [("/owner/bootstrap/master/a", None, None)])

    def test_retrieve_http_failure(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # a failure without a token indicates the variables that
        # may be used to set one, with a token the error is kept
        address, _requests = self._serve(status = 404)
        http = address + "/{project}/{branch}/{name}"
        with mock.patch.dict(bootstrap.HOSTS["github"], http = http):
            with mock.patch.dict(os.environ, dict(GH_TOKEN = "", GITHUB_TOKEN = "")):
                with self.assertRaises(RuntimeError) as context:
                    bootstrap._retrieve_http(
                        "git@github.com:owner/bootstrap.git", "master", ["a"], verbose = False
                    )
                self.assertIn("404", str(context.exception))
                self.assertIn("(no token set in GH_TOKEN or GITHUB_TOKEN)", str(context.exception))

            with mock.patch.dict(os.environ, dict(GH_TOKEN = "secret")):
                with self.assertRaises(Exception) as context:
                    bootstrap._retrieve_http(
                        "git@github.com:owner/bootstrap.git", "master", ["a"], verbose = False
                    )
                self.assertIn("404", str(context.exception))
                self.assertNotIn("no token set", str(context.exception))

    def test_retrieve_http_unknown(self):
        with self.assertRaises(RuntimeError) as context:
            bootstrap._retrieve_http(
                _address(self.path), "master", ["a"], verbose = False
            )
        self.assertIn("No HTTP access known", str(context.exception))

    def test_host(self):
        self.assertEqual(
            bootstrap._host("git@github.com:owner/bootstrap.git"),
            ("github", "github.com", "owner/bootstrap")
        )
        self.assertEqual(
            bootstrap._host("https://github.com/owner/bootstrap.git"),
            ("github", "github.com", "owner/bootstrap")
        )
        self.assertEqual(
            bootstrap._host("ssh://git@gitlab.example.com:2222/group/bootstrap.git"),
            ("gitlab", "gitlab.example.com", "group/bootstrap")
        )
        self.assertEqual(
            bootstrap._host("https://user@gitlab.example.com/group/sub/bootstrap/"),
            ("gitlab", "gitlab.example.com", "group/sub/bootstrap")
        )
        self.assertEqual(
            bootstrap._host("https://GitHub.com/Owner/Bootstrap.git"),
            ("github", "GitHub.com", "Owner/Bootstrap")
        )
        self.assertEqual(
            bootstrap._host("git@GitLab.example.com:group/bootstrap.git"),
            ("gitlab", "GitLab.example.com", "group/bootstrap")
        )
        self.assertEqual(
            bootstrap._host("ssh://git@ssh.github.com:443/owner/bootstrap.git"),
            ("github", "ssh.github.com", "owner/bootstrap")
        )
        self.assertEqual(
            bootstrap._host("git@ssh.bitbucket.org:owner/bootstrap.git"),
            (None, "ssh.bitbucket.org", "owner/bootstrap")
        )
        self.assertEqual(
            bootstrap._host("git@bitbucket.org:owner/bootstrap.git"),
            (None, "bitbucket.org", "owner/bootstrap")
        )
        self.assertEqual(
            bootstrap._host("file:///path/to/bootstrap.git"),
            (None, "", "path/to/bootstrap")
        )

    def test_values(self):
        values = bootstrap._values(
            bootstrap.HOSTS["github"], "github.com", "owner/bootstrap", "feature/x", "lib/bootstrap.py"
        )
        self.assertEqual(values, dict(
            host = "github.com",
            project = "owner/bootstrap",
            branch = "feature%2Fx",
            name = "lib/bootstrap.py"
        ))

        values = bootstrap._values(
            bootstrap.HOSTS["gitlab"], "gitlab.example.com", "group/bootstrap", "master", "lib/boot strap.py"
        )
        self.assertEqual(values, dict(
            host = "gitlab.example.com",
            project = "group%2Fbootstrap",
            branch = "master",
            name = "lib%2Fboot%20strap.py"
        ))

    def test_token(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # the first (non empty) variable is the one used, the same
        # precedence as the one of the gh CLI
        definition = bootstrap.HOSTS["github"]
        with mock.patch.dict(os.environ, dict(GH_TOKEN = "gh", GITHUB_TOKEN = "github")):
            self.assertEqual(bootstrap._token(definition), "gh")
        with mock.patch.dict(os.environ, dict(GH_TOKEN = "", GITHUB_TOKEN = "github")):
            self.assertEqual(bootstrap._token(definition), "github")
        with mock.patch.dict(os.environ, dict(GH_TOKEN = "", GITHUB_TOKEN = "")):
            self.assertEqual(bootstrap._token(definition), None)

    def test_capture(self):
        result = bootstrap._capture("%s -c \"print('hello')\"" % PYTHON)
        self.assertEqual(result.strip(), b"hello")

        # the first line of the error output is the message of the
        # error, ignoring the empty lines that may come before it
        with self.assertRaises(RuntimeError) as context:
            bootstrap._capture(
                "%s -c \"import sys; sys.stderr.write('\\n\\nfirst\\nsecond\\n'); sys.exit(3)\"" % PYTHON
            )
        self.assertEqual(str(context.exception), "first")

        # without any error output the exit code is the message
        with self.assertRaises(RuntimeError) as context:
            bootstrap._capture("%s -c \"import sys; sys.exit(4)\"" % PYTHON)
        self.assertEqual(str(context.exception), "Command exited with 4")

        # an error output that is not valid UTF-8 is still reported
        # (replacing the invalid characters) instead of failing
        with self.assertRaises(RuntimeError) as context:
            bootstrap._capture(
                "%s -c \"import sys; getattr(sys.stderr, 'buffer', sys.stderr).write(b'\\xff'); sys.exit(1)\"" % PYTHON
            )
        self.assertEqual(context.exception.args[0], u"\ufffd")

    def test_remove(self):
        # a tree with read only files (as the git objects) is removed,
        # which under windows requires the clearing of the flag
        path = os.path.join(self.path, "tree")
        _write(os.path.join(path, "objects", "pack"), b"pack")
        os.chmod(os.path.join(path, "objects", "pack"), stat.S_IREAD)
        bootstrap._remove(path)
        self.assertEqual(os.path.exists(path), False)

        # removing a path that does not exist is not an error, as
        # the removal is only a cleanup operation
        bootstrap._remove(path)

    def test_remove_error(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # simulates the failure of the removal of a read only file
        # (as under windows) for which the handler clears the flag
        # and then retries the removal
        path = os.path.join(self.path, "pack")
        _write(path, b"pack")
        os.chmod(path, stat.S_IREAD)

        def rmtree(_path, **kwargs):
            handler = kwargs.get("onexc", None) or kwargs.get("onerror", None)
            handler(os.remove, path, None)

        with mock.patch.object(bootstrap.shutil, "rmtree", side_effect = rmtree):
            bootstrap._remove(self.path)
        self.assertEqual(os.path.exists(path), False)

        # an error that persists after the retry is ignored
        def rmtree(_path, **kwargs): raise OSError("busy")
        with mock.patch.object(bootstrap.shutil, "rmtree", side_effect = rmtree):
            bootstrap._remove(self.path)

    def test_write(self):
        bootstrap._write("file.txt", b"first")
        self.assertEqual(_read("file.txt"), b"first")

        # a file with the same contents is not written again, which
        # keeps its (old) modification time unchanged
        os.utime("file.txt", (0, 0))
        bootstrap._write("file.txt", b"first")
        self.assertEqual(os.stat("file.txt").st_mtime, 0)

        # a file with different contents is replaced and no temporary
        # file is left behind in the directory
        bootstrap._write("file.txt", b"second")
        self.assertEqual(_read("file.txt"), b"second")
        self.assertEqual(os.listdir("."), ["file.txt"])

    def test_write_mode(self):
        if os.name == "nt": self.skipTest("Skipping test: no execution mode under windows")

        bootstrap._write("script.sh", b"script", mode = stat.S_IEXEC)
        self.assertTrue(os.stat("script.sh").st_mode & stat.S_IEXEC)

        # the mode is applied even when the contents are the same
        os.chmod("script.sh", stat.S_IREAD | stat.S_IWRITE)
        bootstrap._write("script.sh", b"script", mode = stat.S_IEXEC)
        self.assertTrue(os.stat("script.sh").st_mode & stat.S_IEXEC)

    def test_write_running(self):
        if os.name == "nt": self.skipTest("Skipping test: no atomic replacement of open files under windows")

        # a reader of the previous version (eg: a running shell script)
        # keeps reading it, as the file is replaced and not rewritten
        bootstrap._write("update.sh", b"previous version")
        file = open("update.sh", "rb")
        try:
            bootstrap._write("update.sh", b"new")
            self.assertEqual(file.read(), b"previous version")
        finally:
            file.close()
        self.assertEqual(_read("update.sh"), b"new")

    def test_repair(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # the update is re-applied in a new process using the newly
        # downloaded script, returning its exit code
        with mock.patch.object(bootstrap, "download") as download,\
            mock.patch.object(bootstrap.subprocess, "call", return_value = 1) as call:
            result = bootstrap.repair(origin = "origin", verbose = False)

        self.assertEqual(result, 1)
        download.assert_called_once_with(origin = "origin", verbose = False)
        call.assert_called_once_with([sys.executable, "bootstrap.py", "--update"])

    def test_repair_failure(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # a failed download stops the repair, the (broken) scripts
        # of the current directory are not re-applied
        with mock.patch.object(bootstrap, "download", side_effect = RuntimeError("failed")),\
            mock.patch.object(bootstrap.subprocess, "call") as call:
            self.assertRaises(RuntimeError, bootstrap.repair, verbose = False)
        call.assert_not_called()

    def test_repair_directory(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # repairs an empty directory (as for a new machine), which must
        # download the scripts and then clone the repositories with them
        engine = _engine(os.path.join(self.path, "engine"))
        address = _repository(os.path.join(self.path, "remotes", "hello"), {
            "README.md" : b"hello"
        })
        config = dict(
            services = dict(
                local = dict(
                    url = address.rsplit("/", 1)[0] + "/{name}",
                    repositories = ["hello"]
                )
            )
        )
        origin = _repository(os.path.join(self.path, "config"), {
            "bootstrap.json" : json.dumps(config).encode("utf-8")
        })

        with mock.patch.object(bootstrap, "ENGINE_ADDRESS", engine):
            result = bootstrap.repair(origin = origin, verbose = False)

        self.assertEqual(result, 0)
        self.assertEqual(_read(os.path.join("hello", "README.md")), b"hello")
        self.assertEqual(_read("bootstrap.py"), _read(os.path.join(ROOT, "lib", "bootstrap.py")))

    def test_main(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        config = dict(services = dict())
        with mock.patch.object(bootstrap, "load", return_value = config),\
            mock.patch.object(bootstrap, "bootstrap", return_value = []) as _bootstrap,\
            mock.patch.object(bootstrap, "update", return_value = []) as update,\
            mock.patch.object(bootstrap, "download") as download,\
            mock.patch.object(bootstrap, "repair", return_value = 3) as repair:
            with mock.patch.object(sys, "argv", ["bootstrap.py", "--bootstrap"]):
                self.assertEqual(bootstrap.main(), 0)
            _bootstrap.assert_called_once_with(config)

            with mock.patch.object(sys, "argv", ["bootstrap.py", "--update"]):
                self.assertEqual(bootstrap.main(), 0)
            update.assert_called_once_with(config)

            update.reset_mock()
            with mock.patch.object(sys, "argv", ["bootstrap.py", "--update-minimal"]):
                self.assertEqual(bootstrap.main(), 0)
            update.assert_called_once_with(config, minimal = True)

            with mock.patch.object(sys, "argv", ["bootstrap.py", "--download"]):
                self.assertEqual(bootstrap.main(), 0)
            download.assert_called_once_with(origin = None)

            download.reset_mock()
            with mock.patch.object(sys, "argv", ["bootstrap.py", "--download", "origin"]):
                self.assertEqual(bootstrap.main(), 0)
            download.assert_called_once_with(origin = "origin")

            # the exit code of the repair is the one of the update
            # that it re-applies, which is returned as it is
            with mock.patch.object(sys, "argv", ["bootstrap.py", "--repair", "origin"]):
                self.assertEqual(bootstrap.main(), 3)
            repair.assert_called_once_with(origin = "origin")

    def test_main_usage(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # the usage is printed for no command, for the help and
        # for an unknown command, which is the only failure
        for argv, expected in (
            (["bootstrap.py"], 0),
            (["bootstrap.py", "--help"], 0),
            (["bootstrap.py", "--unknown"], 1)
        ):
            with mock.patch.object(sys, "argv", argv),\
                mock.patch("builtins.print") as _print:
                self.assertEqual(bootstrap.main(), expected)
            _print.assert_called_once_with(bootstrap.USAGE)

    def test_main_failures(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        with mock.patch.object(bootstrap, "load", return_value = dict()),\
            mock.patch.object(bootstrap, "update", return_value = ["first", "second"]),\
            mock.patch.object(sys, "argv", ["bootstrap.py", "--update"]),\
            mock.patch("builtins.print") as _print:
            self.assertEqual(bootstrap.main(), 1)
        _print.assert_called_once_with("Failed for 2 repositories (first, second)")

    def test_main_error(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # the errors (eg: a missing configuration) are printed and
        # make the script fail, without a traceback
        with mock.patch.object(sys, "argv", ["bootstrap.py", "--update"]),\
            mock.patch("builtins.print") as _print:
            self.assertEqual(bootstrap.main(), 1)
        self.assertIn("'bootstrap.json' not found", _print.call_args[0][0])

    def test_main_interrupt(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # an interruption (ctrl+c) stops the script with the conventional
        # exit code and without a traceback
        with mock.patch.object(bootstrap, "load", return_value = dict()),\
            mock.patch.object(bootstrap, "update", side_effect = KeyboardInterrupt()),\
            mock.patch.object(sys, "argv", ["bootstrap.py", "--update"]),\
            mock.patch("builtins.print") as _print:
            self.assertEqual(bootstrap.main(), 130)
        _print.assert_called_once_with("Interrupted")

    def _origin(self, name):
        return _git_output(name, "config", "--get", "remote.origin.url").strip()

    def _branch(self, name, branch):
        # creates (and pushes) a branch with a commit in the repository
        # so that it tracks the same branch of its remote (upstream)
        _git(name, "checkout", "--quiet", "-b", branch)
        _commit(name, { "FEATURE.md" : branch.encode("utf-8") })
        _git(name, "push", "--quiet", "--set-upstream", "origin", branch)

    def _current(self, name):
        return _git_output(name, "rev-parse", "--abbrev-ref", "HEAD").strip()

    def _remotes(self, names):
        # creates a local repository for each of the names, returning
        # the (clone) URL template that is shared by all of them
        for name in names:
            address = _repository(os.path.join(self.path, "remotes", name), {
                "README.md" : name.encode("utf-8")
            })
        return address.rsplit("/", 1)[0] + "/{name}"

    def _serve(self, status = 200, headers = {}):
        # starts a local HTTP server, that is stopped at the end of the
        # test, that responds with the path of the request and keeps the
        # path and the authentication headers of each of the requests
        requests = []

        class Handler(server.BaseHTTPRequestHandler):

            def do_GET(self):
                requests.append((
                    self.path,
                    self.headers.get("Authorization", None),
                    self.headers.get("Private-Token", None)
                ))
                self.send_response(status)
                for name, value in headers.items(): self.send_header(name, value)
                self.end_headers()
                self.wfile.write(self.path.encode("utf-8"))

            def log_message(self, *args):
                pass

        httpd = server.HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target = httpd.serve_forever)
        thread.daemon = True
        thread.start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        return "http://127.0.0.1:%d" % httpd.server_port, requests

class ScriptsTest(unittest.TestCase):

    def setUp(self):
        self.path = tempfile.mkdtemp()

    def tearDown(self):
        bootstrap._remove(self.path)

    def test_update(self):
        # runs the update script of the current os, from another directory,
        # which must download the scripts and the configuration and then
        # clone the repositories with them
        workspace = self._workspace(["hello"])
        result, output = self._run(workspace, "update")
        self.assertEqual(result, 0, output)
        self.assertEqual(_read(os.path.join(workspace, "hello", "README.md")), b"hello")

        # running it a second time updates the (existing) repository
        result, output = self._run(workspace, "update")
        self.assertEqual(result, 0, output)

    def test_update_failure(self):
        # a repository that fails makes the script fail with the
        # exit code of the update, after updating the other ones
        workspace = self._workspace(["missing", "hello"])
        result, output = self._run(workspace, "update")
        self.assertEqual(result, 1, output)
        self.assertIn("Failed for 1 repositories (missing)", output)
        self.assertEqual(os.path.exists(os.path.join(workspace, "hello")), True)

    def test_bootstrap(self):
        workspace = self._workspace(["hello"])
        result, output = self._run(workspace, "bootstrap")
        self.assertEqual(result, 0, output)
        self.assertEqual(_read(os.path.join(workspace, "hello", "README.md")), b"hello")

    def test_python(self):
        # without any python interpreter available the script fails
        # with a message, instead of a cryptic shell error
        workspace = self._workspace(["hello"])
        result, output = self._run(workspace, "update", path = "")
        self.assertEqual(result, 1, output)
        self.assertIn("Python interpreter not found", output)

    def test_line_endings(self):
        # the shell scripts must use unix line endings and the batch
        # files windows ones, as each of the shells requires
        for name in ("bootstrap", "update"):
            self.assertNotIn(b"\r\n", _read(os.path.join(ROOT, "unix", name + ".sh")))
            contents = _read(os.path.join(ROOT, "win32", name + ".bat"))
            self.assertEqual(contents.count(b"\n"), contents.count(b"\r\n"))

    def _workspace(self, repositories):
        # creates a workspace with the scripts and a configuration
        # that points to local repositories (of the engine, of the
        # configuration and of a hello repository)
        engine = _engine(os.path.join(self.path, "engine"))
        address = _repository(os.path.join(self.path, "remotes", "hello"), {
            "README.md" : b"hello"
        })
        config = dict(
            origin = _address(os.path.join(self.path, "config")),
            engine = engine,
            services = dict(
                local = dict(
                    url = address.rsplit("/", 1)[0] + "/{name}",
                    repositories = repositories
                )
            )
        )
        _repository(os.path.join(self.path, "config"), {
            "bootstrap.json" : json.dumps(config).encode("utf-8")
        })

        workspace = os.path.join(self.path, "workspace")
        os_name = os.name == "nt" and "win32" or "unix"
        extension = os.name == "nt" and ".bat" or ".sh"
        _write(os.path.join(workspace, "bootstrap.json"), json.dumps(config).encode("utf-8"))
        _write(os.path.join(workspace, "bootstrap.py"), _read(os.path.join(ROOT, "lib", "bootstrap.py")))
        for name in ("bootstrap", "update"):
            source = os.path.join(ROOT, os_name, name + extension)
            _write(os.path.join(workspace, name + extension), _read(source))
        return workspace

    def _run(self, workspace, name, path = None):
        # runs the script under the shell of the current os, from the
        # temporary directory (not the workspace) and with the python
        # interpreter detected by the script itself
        env = dict(os.environ)
        env.pop("PYTHON", None)
        env.pop("PYTHON_PATH", None)
        if not path == None: env["PATH"] = path
        if os.name == "nt":
            command = [os.environ.get("COMSPEC", "cmd.exe"), "/c", os.path.join(workspace, name + ".bat")]
        else:
            command = ["/bin/sh", os.path.join(workspace, name + ".sh")]
        process = subprocess.Popen(
            command,
            stdout = subprocess.PIPE,
            stderr = subprocess.STDOUT,
            cwd = self.path,
            env = env
        )
        output = process.communicate()[0]
        return process.returncode, output.decode("utf-8", "replace")

def _read(path):
    file = open(path, "rb")
    try: return file.read()
    finally: file.close()

def _write(path, contents):
    directory = os.path.dirname(path)
    if directory and not os.path.exists(directory): os.makedirs(directory)
    file = open(path, "wb")
    try: file.write(contents)
    finally: file.close()

def _address(path):
    # converts the path into a (file) URL that is accepted
    # by git under any os (eg: file:///C:/path under windows)
    path = os.path.abspath(path).replace("\\", "/")
    if not path.startswith("/"): path = "/" + path
    return "file://" + path

def _git(path, *args):
    # runs git under the repository with an identity of its own and
    # without signatures and hooks, isolating it from the global
    # configuration of the current machine
    command = [
        "git",
        "-C", path,
        "-c", "user.name=Bootstrap",
        "-c", "user.email=bootstrap@localhost",
        "-c", "commit.gpgsign=false",
        "-c", "core.hooksPath=" + os.path.join(path, ".hooks")
    ]
    devnull = open(os.devnull, "wb")
    try: subprocess.check_call(command + list(args), stdout = devnull)
    finally: devnull.close()

def _git_output(path, *args):
    process = subprocess.Popen(["git", "-C", path] + list(args), stdout = subprocess.PIPE)
    return process.communicate()[0].decode("utf-8")

def _git_version():
    # returns the version of git as a tuple of numbers (eg: (2, 20, 1)),
    # for the tests that depend on features of newer versions of git
    output = subprocess.check_output(["git", "--version"]).decode("utf-8")
    numbers = output.split()[2].split(".")
    return tuple(int(number) for number in numbers if number.isdigit())

def _git_code(path, *args):
    command = [
        "git", "-C", path,
        "-c", "user.name=Bootstrap",
        "-c", "user.email=bootstrap@localhost",
        "-c", "commit.gpgsign=false"
    ] + list(args)
    devnull = open(os.devnull, "wb")
    try: return subprocess.call(command, stdout = devnull, stderr = devnull)
    finally: devnull.close()

def _commit(path, files):
    for name, contents in files.items():
        _write(os.path.join(path, name), contents)
    _git(path, "add", "--all")
    _git(path, "commit", "--quiet", "--message", "Changes")

def _repository(path, files):
    # creates a local repository with a master branch and a
    # commit with the files, returning its (file) address
    if not os.path.exists(path): os.makedirs(path)
    _git(path, "init", "--quiet")
    _git(path, "symbolic-ref", "HEAD", "refs/heads/master")
    _commit(path, files)
    return _address(path)

def _engine(path):
    # creates a local repository of the engine with the current
    # version of the scripts, so that they are the ones downloaded
    files = dict()
    for name in SCRIPTS:
        files[name] = _read(os.path.join(ROOT, *name.split("/")))
    return _repository(path, files)
