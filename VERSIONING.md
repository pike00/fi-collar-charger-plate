# Fi dock model versioning

The current M3 × 22 revision uses:

- `src/fi-collar-m3x22.build.json`: reproducible SolidCraft command source.
- `src/fi-collar-m3x22.sc`: native editable SolidCraft document.
- `src/fi-collar-m3x22.design.json`: complete, readable snapshot of the saved document.

Save changes in SolidCraft before staging. The hook can only read the saved `.sc`, not an open tab's unsaved edits.

From this directory:

```sh
just model-snapshot      # validate build against the saved .sc; refresh the JSON snapshot
just model-check         # validate the build, .sc, and snapshot together
just install-model-hook  # enable the per-checkout commit hook
just test-model-version  # exercise hook safety in isolated Git repositories
```

SolidCraft's `check` command checks drawings; `just model-check` checks this design. On a commit affecting these model files, the hook validates the **staged** build and `.sc` and adds a matching design snapshot to that commit. It never stages unrelated files, saves an open tab, or overwrites a separately modified working-tree snapshot. Existing configured Git hooks, including the pre-push security scan, are delegated to their original location.

If an app edit changes the `.sc` without updating the build script, the check blocks rather than overwrite either file. Reconcile the build script with the app edit, rebuild a matching model, and retry. The hook is local to a checkout; run `just install-model-hook` in each new clone.

To rebuild the model and its exports from the command source:

```sh
mkdir -p export/m3x22
solidcraft-cli run src/fi-collar-m3x22.build.json --script-relative --save src/fi-collar-m3x22.sc
just model-snapshot
```

Do not rebuild over an open file containing unsaved SolidCraft edits. This is a replacement-outlet-cover concept, not an electrical or structural approval; have the actual outlet and mounting assessed by a qualified electrician before installation.
