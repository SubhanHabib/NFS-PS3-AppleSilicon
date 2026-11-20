"""Generate the launcher registry for the set of private title builds."""
from pathlib import Path
import sys
from titles import TITLES


def generate(output, slugs):
    lines = ['#include "Catalog.h"', '#include "ppu_recomp.h"',
             'const func_entry *nfs_selected_table = nullptr;', 'uint64_t nfs_selected_count = 0;']
    for slug in slugs:
        lines += ['extern "C" {', f'extern const func_entry {slug}_function_table[];',
                  f'extern const uint64_t {slug}_function_table_count;',
                  f'void {slug}_spu_register();']
        for function in ("di_probe","di_import","di_installed"):
            lines.append(f'decltype({function}) {slug}_{function};')
        lines += ['}', f'static void select_{slug}() {{',
                  f'    nfs_selected_table = {slug}_function_table;',
                  f'    nfs_selected_count = {slug}_function_table_count;',
                  f'    {slug}_spu_register();', '}']
    lines.append('const Game games[] = {')
    for slug in slugs:
        name, tid, _, _ = TITLES[slug]
        lines.append(f'    {{"{name}", "{tid}", {slug}_di_probe, {slug}_di_import, {slug}_di_installed, select_{slug}}},')
    lines.extend(['};', 'const unsigned gameCount = sizeof(games) / sizeof(games[0]);'])
    output.write_text('\n'.join(lines)+'\n')


if __name__ == "__main__":
    generate(Path(sys.argv[1]),sys.argv[2:])
