#!/usr/bin/env python3
"""Tests of store.py, against a GitHub of their own: python3 tools/test_store.py"""

import json
import os
import pathlib
import tempfile
import unittest
import zipfile

import store

CONFIG = """[configuration]
id = "{id}"
name = "Test @all"
description = "Does ``` things"
author = "Ann"
version = "{version}"

[libraries]
windows.x64 = "plugin-test64.dll"
windows.x86 = "plugin-test.dll"
macos.arm64 = "plugin-test.dylib"
"""


def config(version="1.0", plugin_id="Test"):
    return CONFIG.format(id=plugin_id, version=version)


class FakeGitHub:
    def __init__(self):
        self.repositories = {}
        self.refs = {(store.EDITOR, "main"): "e" * 40}
        self.files = {
            (store.EDITOR, "e" * 40, "plugin-api/ColorizingDMDPlugin.h"):
                "// ColorizingDMD editor API for plugins, version 21 (version 20",
            (store.EDITOR, "e" * 40, ".github/workflows/qt-editor.yml"):
                "env:\n  VPINBALL_SHA: " + "5" * 40 + "\n"}

    def release(self, repository, tag, commit, manifest, number=1, **files):
        self.repositories[repository] = {"id": number, "full_name": repository,
                                         "private": False}
        self.refs[(repository, "refs/tags/" + tag)] = commit
        self.files[(repository, commit, "plugin.cfg")] = manifest
        self.files[(repository, commit, "CMakeLists.txt")] = "project(x)"

    def repo_api(self, path, raw=False):
        parts = path.split("/")
        repository = "/".join(parts[2:4])
        if len(parts) == 4:
            return self.repositories.get(repository)
        if parts[4].startswith("license"):
            return {"license": {"spdx_id": "GPL-3.0"}}
        raise AssertionError(path)


def issue(body, user=1, login="ann", title="Publish plugin: Test"):
    return {"number": 5, "title": title, "state": "open", "body": body,
            "user": {"id": user, "login": login}}


def request(repository="ann/test", tag="v1.0", api="17", **more):
    return issue(f"### Repository\r\n\r\n{repository}\r\n\r\n### Release tag\r\n\r\n{tag}\r\n\r\n"
                 f"### Oldest editor API version\r\n\r\n{api}\r\n", **more)


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        os.chdir(self.folder.name)
        pathlib.Path("plugins").mkdir()
        store.write_index({"format": 1, "plugins": []})
        self.hub = hub = FakeGitHub()
        store.github = hub.repo_api
        store.commit_of = lambda repository, ref: hub.refs.get((repository, ref))
        store.file_of = lambda repository, commit, path: hub.files.get((repository, commit, path))
        hub.release("ann/test", "v1.0", "a" * 40, config())

    def tearDown(self):
        os.chdir("/")
        self.folder.cleanup()

    def opened(self, what, permission="read"):
        return store.answer({"action": "opened", "issue": what}, permission)

    def comment(self, what, body, permission="write"):
        return store.answer({"action": "created", "issue": what,
                             "comment": {"body": body, "user": {"login": "rita"}}}, permission)

    def build(self, approved, version="1.0", plugin_id="Test"):
        builds = pathlib.Path("builds")
        for platform, library in approved["libraries"].items():
            folder = builds / platform / plugin_id
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "plugin.cfg").write_text(config(version, plugin_id))
            (folder / library).write_bytes(b"library " + version.encode())
        return builds

    def published(self, what, commit, version="1.0"):
        approved = self.comment(what, f"/approve {commit[:12]}")["request"]
        return store.publish(approved, self.build(approved, version), pathlib.Path("packages"))

    def test_a_plugin_is_reviewed_approved_built_and_published(self):
        said = self.opened(request("https://github.com/ann/test/"))["comment"]
        self.assertIn("/approve " + "a" * 12, said)
        self.assertIn("tree/" + "a" * 40, said)
        # What comes from plugin.cfg stays in its block, so that it mentions nobody.
        self.assertIn("````text\nTest @all", said)
        self.assertEqual(said.count("@all"), 1)

        answer = self.comment(request(), "/approve " + "a" * 12 + "\r\nthanks")
        approved = answer["request"]
        self.assertEqual(approved["matrix"], [
            {"platform": "windows-x64", "os": "windows-2025"},
            {"platform": "macos-arm64", "os": "macos-15"}])
        self.assertEqual((approved["editorCommit"], approved["sdkCommit"], approved["editorApi"]),
                         ("e" * 40, "5" * 40, 21))
        self.assertEqual(store.read_index()["plugins"], [])

        result = store.publish(approved, self.build(approved), pathlib.Path("packages"))
        self.assertEqual((result["release"], result["close"]), ("Test-1.0", "completed"))
        plugin, = store.read_index()["plugins"]
        self.assertEqual((plugin["id"], plugin["version"], plugin["commit"], plugin["api"],
                          plugin["approvedBy"]), ("Test", "1.0", "a" * 40, 17, "rita"))
        package = plugin["packages"]["macos-arm64"]
        self.assertEqual(package["file"], "Test-1.0-macos-arm64.zip")
        with zipfile.ZipFile("packages/" + package["file"]) as archive:
            self.assertEqual(sorted(archive.namelist()),
                             ["Test/plugin-test.dylib", "Test/plugin.cfg"])
        self.assertIn("exactly this release", self.opened(request())["comment"])

    def test_only_the_review_group_approves_and_only_what_it_saw(self):
        for permission in ("read", "none", ""):
            answer = self.comment(request(), "/approve " + "a" * 12, permission)
            self.assertNotIn("request", answer)
            self.assertIn("Only the review group", answer["comment"])
            self.assertNotIn("close", self.comment(request(), "/reject", permission))
        self.hub.release("ann/test", "v1.0", "b" * 40, config())
        moved = self.comment(request(), "/approve " + "a" * 12)
        self.assertNotIn("request", moved)
        self.assertIn("/approve " + "b" * 12, moved["comment"])
        for body in ("/approve", "/approve " + "b" * 11, "/approve " + "b" * 12 + " now"):
            self.assertNotIn("request", self.comment(request(), body))
        self.assertEqual(self.comment(request(), "looks good"), {})
        self.assertEqual(self.comment(request(), "/reject no"), {"close": "not planned"})

    def test_a_new_release_needs_a_new_approval(self):
        self.published(request(), "a" * 40)
        self.hub.release("ann/test", "v1.0b", "b" * 40, config())
        self.assertIn("Raise the `version`", self.opened(request(tag="v1.0b"))["comment"])
        self.hub.release("ann/test", "v1.1", "c" * 40, config("1.1"))
        update = request(tag="v1.1", user=2, login="bob")
        said = self.opened(update)["comment"]
        self.assertIn("compare/" + "a" * 40 + "..." + "c" * 40, said)
        self.assertIn("first published by `ann`", said)
        self.assertNotIn("request", self.comment(update, "/approve " + "a" * 12))
        self.assertEqual(store.read_index()["plugins"][0]["version"], "1.0")
        self.published(update, "c" * 40, "1.1")
        plugin, = store.read_index()["plugins"]
        self.assertEqual((plugin["version"], plugin["publisher"]), ("1.1", "ann"))

    def test_an_id_belongs_to_its_repository(self):
        self.published(request(), "a" * 40)
        self.hub.release("eve/test", "v2", "d" * 40, config("2", "TEST"), number=2)
        self.assertIn("another repository", self.opened(request("eve/test", "v2"))["comment"])
        self.hub.release("eve/test", "v3", "d" * 40, config("2", "PUP"), number=2)
        self.assertIn("editor itself", self.opened(request("eve/test", "v3"))["comment"])

    def test_requests_that_name_nothing_usable_are_refused(self):
        for bad in (request("ann/test/../../x"), request("ann"), request(tag="v 1"),
                    request(tag="../x"), request(tag="v9"), request(api="latest"),
                    request("ann/none"), issue(None)):
            answer = self.opened(bad)
            self.assertEqual(list(answer), ["comment"])
            self.assertNotIn("/approve", answer["comment"])
        self.assertIn("asks for editor API version 22",
                      self.comment(request(api="22"), "/approve " + "a" * 12)["comment"])
        for manifest in (config(plugin_id="../x"), config("1 0"),
                         config().replace("plugin-test.dylib", "../plugin.dylib"),
                         config().split("[libraries]")[0]):
            with self.assertRaises(store.Refused):
                store.checked_manifest(manifest)

    def test_a_build_that_is_not_the_approved_one_is_not_published(self):
        approved = self.comment(request(), "/approve " + "a" * 12)["request"]
        target = pathlib.Path("packages")
        builds = self.build(approved)
        self.assertIn("comment", store.publish(approved, pathlib.Path("nothing"), target))
        (builds / "macos-arm64/Test/plugin.cfg").write_text(config("6.6"))
        self.assertIn("not the approved one", store.publish(approved, builds, target)["comment"])
        self.build(approved)
        (builds / "macos-arm64/Test/extra").symlink_to("/etc/hosts")
        self.assertIn("links", store.publish(approved, builds, target)["comment"])
        (builds / "macos-arm64/Test/extra").unlink()
        (builds / "macos-arm64/Test/plugin-test.dylib").unlink()
        self.assertIn("has no", store.publish(approved, builds, target)["comment"])
        self.assertEqual(store.read_index()["plugins"], [])

    def test_withdrawing(self):
        self.published(request(), "a" * 40)
        leave = "Withdraw plugin: Test"
        self.assertIn("Only who", self.opened(issue("", user=2, title=leave))["comment"])
        self.assertEqual(len(store.read_index()["plugins"]), 1)
        result = self.opened(issue("", title=leave))
        self.assertEqual((result["unrelease"], store.read_index()["plugins"]), ("Test-1.0", []))


if __name__ == "__main__":
    unittest.main()
