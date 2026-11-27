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
        os.mkdir("existing")

        config = dict(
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
            services = dict(
                github = dict(
                    url = "git@github.com:owner/{name}.git",
                    repositories = ["broken", "working"]
                )
            )
        )

        execute = lambda command: "broken" in command and 128 or 0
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

    def test_update(self):
        if mock == None: self.skipTest("Skipping test: mock unavailable")

        # an existing repository is updated (pulled) while a missing
        # one is bootstrapped (cloned) without being pulled afterwards
        os.mkdir("existing")

        config = dict(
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
        os.mkdir("existing")

        config = dict(
            services = dict(
                github = dict(
                    url = "git@github.com:owner/{name}.git",
                    repositories = ["existing", "missing", "working"]
                )
            )
        )

        execute = lambda command: (command.startswith("cd existing") or\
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

    def _serve(self, status = 200):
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
