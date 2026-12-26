# Pending fixes

Fixes that are tested but not yet applied to the shared build files, because changing
`tools/title_fixes.py` makes every build dir re-run the title fix step.
Apply from the repo root with `git apply docs/pending/<name>.patch`, then delete the patch.

- `therun-gate-k.patch`: The Run (BLES01298) main-menu freeze. The start-of-frame wait
  waits for the GPU to be 1 frame behind instead of 2 (`NFS_THERUN_GATE_K`, default 1,
  2 = the game's own value). Tested on iPad and Mac (26 Dec): the menu gets through with no
  unstick rescue. Story mode still stalls on its loading screen (separate bug, see
  Handoffs/Device-tests-PS3.md).
  If `git apply` fails on tools/title_fixes.py, drop the uncommitted NFS_THERUN_HEAP debug hunk
  (therun_func_005139EC / nfs_trh_free) from the working copy first.
