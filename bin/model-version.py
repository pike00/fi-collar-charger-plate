#!/usr/bin/env python3
"""Validate the Fi model and snapshot the exact staged SolidCraft document."""
from __future__ import annotations

import argparse
import difflib
import io
import json
import os
from itertools import islice
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
MODEL = "src/fi-collar-m3x22.sc"
BUILD = "src/fi-collar-m3x22.build.json"
SNAPSHOT = "src/fi-collar-m3x22.design.json"
ORIGINAL_HOOKS = "fi-collar.originalHooksPath"
HOOK_NAMES = (
    "applypatch-msg", "pre-applypatch", "post-applypatch", "pre-commit",
    "pre-merge-commit", "prepare-commit-msg", "commit-msg", "post-commit",
    "pre-rebase", "post-checkout", "post-merge", "pre-push", "pre-receive",
    "update", "proc-receive", "post-receive", "post-update",
    "reference-transaction", "push-to-checkout", "sendemail-validate",
    "fsmonitor-watchman", "p4-pre-submit", "post-index-change", "post-rewrite",
)

HOOK_DISPATCH = """#!/bin/sh
# fi-collar-model-hook v1
name=${0##*/}
original=$(git config --local --get fi-collar.originalHooksPath) || {
    echo "fi-collar hook: original hook path is missing" >&2
    exit 1
}
if [ ! -d "$original" ]; then
    echo "fi-collar hook: original hook directory is unavailable: $original" >&2
    exit 1
fi
if [ "$name" = pre-commit ]; then
    root=$(git rev-parse --show-toplevel) || exit 1
    if [ ! -f "$root/bin/model-version.py" ]; then
        echo "fi-collar hook: bin/model-version.py is missing" >&2
        exit 1
    fi
    python3 "$root/bin/model-version.py" hook || exit $?
fi
if [ -x "$original/$name" ]; then
    exec "$original/$name" "$@"
fi
"""


class ModelError(Exception):
    pass


def git(*args: str, input: bytes | None = None, check: bool = True, env=None):
    result = subprocess.run(
        ["git", *args], cwd=ROOT, input=input, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, env=env,
    )
    if check and result.returncode:
        raise ModelError(result.stderr.decode(errors="replace").strip() or "git command failed")
    return result


def indexed(path: str, env=None) -> bytes | None:
    result = git("show", f":{path}", check=False, env=env)
    return result.stdout if result.returncode == 0 else None


def document(data: bytes) -> dict:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            value = json.loads(archive.read("document.json"))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile) as exc:
        raise ModelError(f"Saved .sc is not a readable SolidCraft document: {exc}") from exc
    format_name = value.get("format") if isinstance(value, dict) else None
    if not isinstance(format_name, str) or not format_name.startswith("solidcraft/") or not format_name.removeprefix("solidcraft/").isdigit():
        raise ModelError("Saved .sc has an unsupported SolidCraft document format")
    return value


def snapshot_bytes(value: dict) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def normalized(value: dict) -> dict:
    # SolidCraft names a JSON save after its output file; that is not geometry.
    return {key: item for key, item in value.items() if key != "name"}


def cli(*args: str) -> None:
    if not shutil.which("solidcraft-cli"):
        raise ModelError("solidcraft-cli is required to validate this model")
    result = subprocess.run(["solidcraft-cli", *args], cwd=ROOT, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise ModelError(f"SolidCraft validation failed: {detail}")


def validate_pair(model: bytes, build: bytes) -> dict:
    value = document(model)
    try:
        recipe = json.loads(build)
        commands = recipe["commands"]
        if not isinstance(commands, list):
            raise ValueError("commands must be a list")
        # A commit check must not regenerate exports or modify the user's files.
        for command in commands:
            name = command.get("command", "")
            if name.startswith("file.") and name != "file.export":
                raise ValueError(f"unsupported file operation in build: {name}")
        recipe["commands"] = [c for c in commands if c.get("command") != "file.export"]
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise ModelError(f"Invalid build JSON: {exc}") from exc

    with tempfile.TemporaryDirectory(prefix="fi-model-check-") as temp:
        directory = Path(temp)
        staged_model = directory / "model.sc"
        staged_build = directory / "build.json"
        rebuilt = directory / "rebuilt.design.json"
        staged_model.write_bytes(model)
        staged_build.write_text(json.dumps(recipe, ensure_ascii=False), encoding="utf-8")
        cli("eval", str(staged_model), "--quiet", "--fail-on-missing-fonts")
        cli("run", str(staged_build), "--save", str(rebuilt), "--quiet",
            "--param-check", "strict", "--fail-on-missing-fonts")
        try:
            rebuilt_doc = json.loads(rebuilt.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ModelError(f"Could not read the rebuilt design: {exc}") from exc
    if normalized(value) != normalized(rebuilt_doc):
        left = json.dumps(normalized(value), ensure_ascii=False, sort_keys=True, indent=2).splitlines()
        right = json.dumps(normalized(rebuilt_doc), ensure_ascii=False, sort_keys=True, indent=2).splitlines()
        excerpt = "\n".join(islice(difflib.unified_diff(left, right, fromfile="saved .sc", tofile="rebuilt JSON", n=2), 35))
        raise ModelError("build JSON does not reproduce the saved SolidCraft file; "
                         "reconcile the app edits and rebuild before committing.\n" + excerpt)
    return value


def worktree_inputs() -> tuple[bytes, bytes]:
    try:
        return (ROOT / MODEL).read_bytes(), (ROOT / BUILD).read_bytes()
    except OSError as exc:
        raise ModelError(f"Cannot read the current model and build script: {exc}") from exc


def snapshot_worktree(data: bytes, previous_index: bytes | None) -> bool:
    """Refresh only an absent, clean, or already matching generated snapshot."""
    path = ROOT / SNAPSHOT
    if path.is_symlink():
        print(f"model-version: leaving symlink {SNAPSHOT} untouched", file=sys.stderr)
        return False
    try:
        existing = path.read_bytes() if path.exists() else None
    except OSError as exc:
        raise ModelError(f"Cannot read {SNAPSHOT}: {exc}") from exc
    if existing == data:
        return True
    if existing is not None and existing != previous_index:
        print(f"model-version: leaving modified {SNAPSHOT} untouched", file=sys.stderr)
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".model-snapshot-", delete=False) as tmp:
        temporary = Path(tmp.name)
        try:
            tmp.write(data)
            tmp.flush()
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.chmod(temporary, 0o644)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return True


def private_index() -> bool:
    override = os.environ.get("GIT_INDEX_FILE")
    if not override:
        return False
    env = os.environ.copy()
    env.pop("GIT_INDEX_FILE", None)
    real = git("rev-parse", "--path-format=absolute", "--git-path", "index", env=env).stdout.decode().strip()
    return Path(override).resolve() != Path(real).resolve()


def clean_real_snapshot() -> tuple[bool, bytes | None]:
    """Check the user's real index before updating a private-index snapshot."""
    env = os.environ.copy()
    env.pop("GIT_INDEX_FILE", None)
    real = indexed(SNAPSHOT, env=env)
    head_result = git("show", f"HEAD:{SNAPSHOT}", check=False, env=env)
    head = head_result.stdout if head_result.returncode == 0 else None
    if real != head or (real is not None and not (ROOT / SNAPSHOT).exists()):
        return False, real
    return True, real


def run_check() -> None:
    model, build = worktree_inputs()
    expected = snapshot_bytes(validate_pair(model, build))
    try:
        actual = (ROOT / SNAPSHOT).read_bytes()
    except FileNotFoundError as exc:
        raise ModelError(f"{SNAPSHOT} is missing; run 'just model-snapshot'") from exc
    if actual != expected:
        raise ModelError(f"{SNAPSHOT} is out of date; run 'just model-snapshot'")
    print("Model, build JSON, and design snapshot match; SolidCraft validation passed.")


def run_snapshot() -> None:
    model, build = worktree_inputs()
    expected = snapshot_bytes(validate_pair(model, build))
    previous = indexed(SNAPSHOT)
    snapshot_staged = bool(git("diff", "--cached", "--quiet", "--", SNAPSHOT, check=False).returncode)
    if snapshot_staged and previous != expected:
        raise ModelError(f"The staged {SNAPSHOT} contains different changes; reconcile it before updating")
    if not snapshot_worktree(expected, previous):
        raise ModelError(f"Preserve or reconcile the existing {SNAPSHOT} before updating it")
    print(f"Updated {SNAPSHOT} from the validated .sc file.")


def run_pre_commit() -> None:
    result = git("diff", "--cached", "--name-only", "-z", "--", MODEL, BUILD, SNAPSHOT)
    changed = set(result.stdout.decode().split("\0")) - {""}
    if not changed:
        return
    model, build, old_snapshot = indexed(MODEL), indexed(BUILD), indexed(SNAPSHOT)
    if model is None and build is None and old_snapshot is None:
        return  # All three files are being removed together.
    if model is None or build is None:
        raise ModelError("Stage both the .sc and its build JSON (or remove all three version files together)")
    expected = snapshot_bytes(validate_pair(model, build))
    snapshot_staged = bool(git("diff", "--cached", "--quiet", "--", SNAPSHOT, check=False).returncode)
    if snapshot_staged and old_snapshot != expected:
        raise ModelError(f"The staged {SNAPSHOT} contains different changes; reconcile it before committing")

    # A private commit index must not overwrite the user's staged snapshot.
    use_private_index = private_index()
    safe_worktree, worktree_base = clean_real_snapshot() if use_private_index else (True, old_snapshot)
    blob = git("hash-object", "-w", "--stdin", input=expected).stdout.decode().strip()
    git("update-index", "--add", "--cacheinfo", f"100644,{blob},{SNAPSHOT}")
    try:
        worktree_model = (ROOT / MODEL).read_bytes()
    except OSError:
        worktree_model = None
    if not safe_worktree or worktree_model != model:
        print("model-version: snapshot staged from the selected .sc; working tree left unchanged", file=sys.stderr)
    else:
        try:
            if not snapshot_worktree(expected, worktree_base):
                print("model-version: committed snapshot is staged; your working-tree snapshot was preserved", file=sys.stderr)
        except (ModelError, OSError) as exc:
            print(f"model-version: committed snapshot is staged; could not refresh the working tree: {exc}", file=sys.stderr)
    print(f"model-version: validated build and staged {SNAPSHOT}", file=sys.stderr)


def absolute_hooks_path() -> Path:
    result = git("rev-parse", "--path-format=absolute", "--git-path", "fi-collar-hooks")
    return Path(result.stdout.decode().strip())


def install_hooks() -> None:
    hooks = absolute_hooks_path()
    existing = git("config", "--local", "--path", "--get", "core.hooksPath", check=False)
    if existing.returncode == 0:
        configured = Path(existing.stdout.decode().strip()).expanduser()
        if not configured.is_absolute():
            configured = ROOT / configured
        if configured.resolve() != hooks.resolve():
            raise ModelError(f"A repository-specific hooks path already exists: {configured}; leaving it unchanged")
        if git("config", "--local", "--get", ORIGINAL_HOOKS, check=False).returncode:
            raise ModelError("The existing hook installation has no recorded original hooks path")
    else:
        configured = git("config", "--path", "--get", "core.hooksPath", check=False)
        if configured.returncode == 0:
            original = Path(configured.stdout.decode().strip()).expanduser()
            if not original.is_absolute():
                original = ROOT / original
            original = original.resolve()
        else:
            original = Path(git("rev-parse", "--path-format=absolute", "--git-path", "hooks").stdout.decode().strip())
        if original.resolve() == hooks.resolve():
            raise ModelError("Original hooks path resolves to the new hook directory")
        if not original.is_dir():
            raise ModelError(f"The existing hooks directory is unavailable: {original}")
    hooks.mkdir(parents=True, exist_ok=True)
    dispatcher = hooks / "dispatch"
    if dispatcher.is_symlink() or (dispatcher.exists() and dispatcher.read_text(encoding="utf-8") != HOOK_DISPATCH):
        raise ModelError(f"Refusing to replace an existing hook dispatcher: {dispatcher}")
    if not dispatcher.exists():
        dispatcher.write_text(HOOK_DISPATCH, encoding="utf-8")
    dispatcher.chmod(0o755)
    for name in HOOK_NAMES:
        link = hooks / name
        if link.is_symlink() and os.readlink(link) == "dispatch":
            continue
        if link.exists() or link.is_symlink():
            raise ModelError(f"Refusing to replace an existing hook: {link}")
        link.symlink_to("dispatch")
    if existing.returncode != 0:
        git("config", "--local", ORIGINAL_HOOKS, str(original))
        git("config", "--local", "core.hooksPath", os.path.relpath(hooks, ROOT))
    textconv = git("config", "--local", "--get", "diff.solidcraft.textconv", check=False)
    if textconv.returncode:
        git("config", "--local", "diff.solidcraft.textconv", "solidcraft-cli textconv")
    print(f"Installed project hooks; existing hooks remain delegated to {git('config', '--local', '--get', ORIGINAL_HOOKS).stdout.decode().strip()}.")

def main() -> int:
    try:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("action", choices=("check", "snapshot", "install-hooks", "hook"))
        action = parser.parse_args().action
        {"check": run_check, "snapshot": run_snapshot, "install-hooks": install_hooks,
         "hook": run_pre_commit}[action]()
    except (ModelError, OSError, subprocess.SubprocessError) as exc:
        print(f"model-version: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
