"""Build 16: rewrite the job lookups of already lifted work trees to the hinted form (lift_overlays.job_lookup_source).

Lifting is slow, so built trees keep their title-spu/*_job*/spu_recomp.c. This rewrites only the lookup at the
end of each file. It reads the old lookup's values, checks that the pre-Build 16 template gives the old text
word for word, and only then writes the new one (hint=True). A file already in the new form is left alone.

usage: job_lookup_hint.py check|apply|undo <backup dir> <work tree>...
  check  parse and compare only, write nothing
  apply  copy each changed file to <backup dir>/<tree name>/<job>/spu_recomp.c first, then rewrite it
  undo   copy the backups back
"""
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lift_overlays import job_lookup_source

MARK = '\n#include "spu_interp.h"\nextern unsigned char *vm_base;\n'


def parse(tail):
    name = re.search(r"spu_lifted_fn (\w+)_lookup\(spu_context \*ctx, uint32_t pc\) \{", tail).group(1)
    rc = re.search(r"^extern spu_lifted_fn (\w+)\(spu_lifted_fn\);\n", tail, re.M)
    rc_decl = rc.group(0) if rc else ""
    ends = [int(x) for x in re.search(r"bucket_ends\[\] = \{([^}]*)\}", tail).group(1).split(", ")]
    idx = [int(x) for x in re.search(r"function_indices\[\] = \{([^}]*)\}", tail).group(1).split(", ")]
    va = int(re.search(r"vm_base \+ 0x([0-9a-f]+);", tail).group(1), 16)
    base = int(re.search(r"entry->addr - 0x([0-9a-f]+);", tail).group(1), 16)
    size = int(re.search(r"load \+ 0x([0-9a-f]+) > SPU_LS_SIZE", tail).group(1), 16)
    fixed = re.search(r"if \(load != (\d+)\) continue;", tail)
    origin = int(fixed.group(1)) if fixed else None
    entry_fn = re.findall(r"g_spu_frag_delta = load - 0x[0-9a-f]+;\n        return (.+);\n    \}\n", tail)[-1]
    return dict(name=name, va=va, base=base, size=size, origin=origin, entry_fn=entry_fn, rc_decl=rc_decl,
                bucket_ends=ends, function_indices=idx)


def main():
    mode, backup, trees = sys.argv[1], Path(sys.argv[2]), [Path(p) for p in sys.argv[3:]]
    if mode not in ("check", "apply", "undo") or not trees:
        sys.exit(__doc__)
    done = same = 0
    for tree in trees:
        for path in sorted((tree / "title-spu").glob("*_job*/spu_recomp.c")):
            keep = backup / tree.name / path.parent.name / path.name
            if mode == "undo":
                if keep.exists():
                    shutil.copyfile(keep, path)
                    done += 1
                continue
            text = path.read_text()
            at = text.rfind(MARK)
            if at < 0:
                raise SystemExit(f"{path}: no lookup at the end")
            body, tail = text[:at], text[at:]
            v = parse(tail)
            if tail == job_lookup_source(**v, hint=True):
                same += 1
                continue
            if tail != job_lookup_source(**v, hint=False):
                raise SystemExit(f"{path}: the old lookup does not match the pre-Build 16 template; nothing written for it")
            if mode == "apply":
                keep.parent.mkdir(parents=True, exist_ok=True)
                if not keep.exists():
                    shutil.copyfile(path, keep)
                path.write_text(body + job_lookup_source(**v, hint=True))
            done += 1
            print(f"{mode} {tree.name} {v['name']} base 0x{v['base']:x} size 0x{v['size']:x} "
                  f"{'fixed' if v['origin'] is not None else 'relocatable'} {len(v['function_indices'])} functions")
    print(f"{mode}: {done} files, {same} already hinted")


if __name__ == "__main__":
    main()
