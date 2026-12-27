"""Exercise the hook using isolated Git indexes and real SolidCraft documents."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import zipfile

PROJECT = Path(__file__).resolve().parents[1]
MODEL = "src/fi-collar-m3x22.sc"
BUILD = "src/fi-collar-m3x22.build.json"
SNAPSHOT = "src/fi-collar-m3x22.design.json"


@unittest.skipUnless(shutil.which("solidcraft-cli"), "SolidCraft CLI is required")
class ModelVersionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.shared = tempfile.TemporaryDirectory(prefix="fi-version-fixtures-")
        root = Path(cls.shared.name)
        cls.recipe = {
            "commands": [
                {"command": "parameters.add", "params": {"name": "length", "expression": "10 mm"}},
                {"command": "solid.box", "params": {"name": "Box", "body_name": "Box", "length": "length", "width": "8 mm", "height": "5 mm"}},
                {"command": "appearance.assign", "params": {"bodies": ["Box"], "color": "#6688aa"}},
                {"command": "body.print_face", "params": {"body": "Box", "point": [0, 4, 0]}},
                {"command": "browser.group", "params": {"folder": "bodies", "name": "Parts", "items": ["Box"]}},
            ]
        }
        recipe = root / "build.json"
        recipe.write_text(json.dumps(cls.recipe), encoding="utf-8")
        cls.models = []
        for index, length in enumerate((10, 12)):
            path = root / f"model-{index}.sc"
            subprocess.run(["solidcraft-cli", "run", str(recipe), "--save", str(path),
                            "--param", f"length={length} mm", "--quiet"], check=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            cls.models.append(path.read_bytes())

    @classmethod
    def tearDownClass(cls):
        cls.shared.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="fi-version-test-")
        self.root = Path(self.temp.name)
        home = self.root / "home"
        home.mkdir()
        self.env = os.environ.copy()
        self.env.update({"HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config"),
                         "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": str(home / "gitconfig")})
        self.env.pop("GIT_INDEX_FILE", None)
        self.run_command("git", "init", "-q", str(self.root))
        (self.root / "src").mkdir()
        (self.root / "bin").mkdir()
        shutil.copy2(PROJECT / "bin/model-version.py", self.root / "bin/model-version.py")
        (self.root / ".gitattributes").write_text("*.sc -text -merge diff=solidcraft\n", encoding="utf-8")
        (self.root / MODEL).write_bytes(self.models[0])
        (self.root / BUILD).write_text(json.dumps(self.recipe), encoding="utf-8")
        self.hooks = self.root / "original-hooks"
        self.hooks.mkdir()
        self.git("config", "--global", "core.hooksPath", str(self.hooks))
        self.run_command("python3", "bin/model-version.py", "install-hooks")

    def tearDown(self):
        self.temp.cleanup()

    def run_command(self, *args, input=None, env=None, check=True):
        result = subprocess.run(args, cwd=self.root, env=env or self.env, input=input,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if check and result.returncode:
            self.fail(f"{args} failed: {result.stderr.decode(errors='replace')}")
        return result

    def git(self, *args, input=None, env=None, check=True):
        return self.run_command("git", *args, input=input, env=env, check=check)

    def stage(self, path, data, env=None):
        blob = self.git("hash-object", "-w", "--stdin", input=data, env=env).stdout.decode().strip()
        self.git("update-index", "--add", "--cacheinfo", f"100644,{blob},{path}", env=env)

    def stage_model(self, model=None, env=None):
        self.stage(MODEL, self.models[0] if model is None else model, env)
        self.stage(BUILD, (self.root / BUILD).read_bytes(), env)

    def staged(self, path, env=None):
        return self.git("show", f":{path}", env=env, check=False)

    def run_hook(self, env=None, check=True):
        return self.git("hook", "run", "pre-commit", env=env, check=check)

    def test_snapshot_and_check_preserve_complete_model(self):
        self.run_command("python3", "bin/model-version.py", "snapshot")
        self.run_command("python3", "bin/model-version.py", "check")
        actual = json.loads((self.root / SNAPSHOT).read_text(encoding="utf-8"))
        with zipfile.ZipFile(io.BytesIO(self.models[0])) as archive:
            expected = json.loads(archive.read("document.json"))
        self.assertEqual(actual, expected)
        self.assertTrue(actual["appearances"])
        self.assertTrue(actual["browser_groups"])

    def test_hook_stages_snapshot_without_changing_other_staged_files(self):
        self.stage_model()
        self.stage("unrelated.txt", b"keep this staged\n")
        self.run_hook()
        self.assertEqual(self.staged(MODEL).stdout, self.models[0])
        self.assertEqual(self.staged("unrelated.txt").stdout, b"keep this staged\n")
        self.assertEqual(self.staged(SNAPSHOT).stdout, (self.root / SNAPSHOT).read_bytes())
        with zipfile.ZipFile(io.BytesIO(self.models[0])) as archive:
            self.assertEqual(json.loads(self.staged(SNAPSHOT).stdout), json.loads(archive.read("document.json")))

    def test_staged_model_is_used_and_unstaged_files_are_preserved(self):
        self.stage_model()
        (self.root / MODEL).write_bytes(self.models[1])
        (self.root / SNAPSHOT).write_bytes(b"user snapshot work\n")
        result = self.run_hook()
        self.assertIn(b"working tree left unchanged", result.stderr)
        self.assertEqual((self.root / MODEL).read_bytes(), self.models[1])
        self.assertEqual((self.root / SNAPSHOT).read_bytes(), b"user snapshot work\n")
        with zipfile.ZipFile(io.BytesIO(self.models[0])) as archive:
            self.assertEqual(json.loads(self.staged(SNAPSHOT).stdout), json.loads(archive.read("document.json")))

    def test_unstaged_snapshot_is_preserved(self):
        self.stage_model()
        (self.root / SNAPSHOT).write_bytes(b"user worktree snapshot\n")
        result = self.run_hook()
        self.assertIn(b"working-tree snapshot was preserved", result.stderr)
        self.assertEqual((self.root / SNAPSHOT).read_bytes(), b"user worktree snapshot\n")
        with zipfile.ZipFile(io.BytesIO(self.models[0])) as archive:
            self.assertEqual(json.loads(self.staged(SNAPSHOT).stdout), json.loads(archive.read("document.json")))

    def test_mismatched_model_blocks_without_changing_index(self):
        self.stage_model(self.models[1])
        self.stage("unrelated.txt", b"preserve\n")
        result = self.run_hook(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"does not reproduce", result.stderr)
        self.assertEqual(self.staged(MODEL).stdout, self.models[1])
        self.assertEqual(self.staged("unrelated.txt").stdout, b"preserve\n")
        self.assertNotEqual(self.staged(SNAPSHOT).returncode, 0)
        self.assertFalse((self.root / SNAPSHOT).exists())

    def test_conflicting_staged_snapshot_is_not_overwritten(self):
        self.stage_model()
        self.stage(SNAPSHOT, b"user staged snapshot\n")
        result = self.run_hook(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"contains different changes", result.stderr)
        self.assertEqual(self.staged(SNAPSHOT).stdout, b"user staged snapshot\n")

    def test_private_index_does_not_modify_regular_index_or_worktree(self):
        self.stage("unrelated.txt", b"regular index\n")
        before = (self.root / ".git/index").read_bytes()
        private_env = self.env.copy()
        private_env["GIT_INDEX_FILE"] = str(self.root / "private-index")
        self.stage_model(env=private_env)
        (self.root / SNAPSHOT).write_bytes(b"private user snapshot\n")
        self.run_hook(env=private_env)
        self.assertEqual((self.root / ".git/index").read_bytes(), before)
        self.assertEqual((self.root / SNAPSHOT).read_bytes(), b"private user snapshot\n")
        self.assertEqual(self.staged("unrelated.txt").stdout, b"regular index\n")
        self.assertNotEqual(self.staged(SNAPSHOT).returncode, 0)
        self.assertEqual(self.staged(SNAPSHOT, env=private_env).returncode, 0)

    def test_private_index_creates_a_missing_snapshot_for_a_clean_worktree(self):
        private_env = self.env.copy()
        private_env["GIT_INDEX_FILE"] = str(self.root / "private-index")
        self.stage_model(env=private_env)
        self.run_hook(env=private_env)
        self.assertEqual((self.root / SNAPSHOT).read_bytes(), self.staged(SNAPSHOT, env=private_env).stdout)
        self.assertNotEqual(self.staged(SNAPSHOT).returncode, 0)

    def test_private_index_preserves_a_separately_staged_snapshot(self):
        self.stage(SNAPSHOT, b"user staged snapshot\n")
        (self.root / SNAPSHOT).write_bytes(b"user staged snapshot\n")
        private_env = self.env.copy()
        private_env["GIT_INDEX_FILE"] = str(self.root / "private-index")
        self.stage_model(env=private_env)
        self.run_hook(env=private_env)
        self.assertEqual(self.staged(SNAPSHOT).stdout, b"user staged snapshot\n")
        self.assertEqual((self.root / SNAPSHOT).read_bytes(), b"user staged snapshot\n")
        self.assertNotEqual(self.staged(SNAPSHOT, env=private_env).stdout, b"user staged snapshot\n")

    def test_existing_pre_push_hook_receives_arguments_and_stdin(self):
        hook = self.hooks / "pre-push"
        hook.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$HOOK_RECORD"\ncat >> "$HOOK_RECORD"\nexit 7\n', encoding="utf-8")
        hook.chmod(0o755)
        refs = self.root / "refs-input"
        refs.write_text("reference data\n", encoding="utf-8")
        record = self.root / "hook-record"
        env = self.env.copy()
        env["HOOK_RECORD"] = str(record)
        result = self.git("hook", "run", f"--to-stdin={refs}", "pre-push", "--", "origin", "example", env=env, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(record.read_text(encoding="utf-8"), "origin\nexample\nreference data\n")

    def test_sc_attribute_preserves_binary_bytes(self):
        attrs = self.git("check-attr", "text", "--", MODEL).stdout.decode()
        self.assertIn("text: unset", attrs)
        filtered = self.git("hash-object", f"--path={MODEL}", "--stdin", input=self.models[0]).stdout
        raw = self.git("hash-object", "--stdin", input=self.models[0]).stdout
        self.assertEqual(filtered, raw)


if __name__ == "__main__":
    unittest.main()
