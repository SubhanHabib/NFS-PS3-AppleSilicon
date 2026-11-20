"""Locate a simulator's missing SPU instruction range in a private source ELF or asset."""
import argparse
import mmap
from pathlib import Path


def matches(file, snapshot, pc):
    if file.stat().st_size < 32:
        return
    signature = snapshot[pc:pc+32]
    if len(set(signature)) < 4:
        return
    with file.open("rb") as stream, mmap.mmap(stream.fileno(),0,access=mmap.ACCESS_READ) as data:
        cursor = -1
        while True:
            cursor = data.find(signature,cursor+1)
            if cursor < 0:
                break
            before = after = 0
            while before < min(pc,cursor) and snapshot[pc-before-1] == data[cursor-before-1]:
                before += 1
            while after < min(len(snapshot)-pc,len(data)-cursor) and snapshot[pc+after] == data[cursor+after]:
                after += 1
            yield (before+after,file,cursor,pc-before,pc+after)


if __name__ == "__main__":
    cmd = argparse.ArgumentParser(description=__doc__)
    cmd.add_argument("snapshot",type=Path)
    cmd.add_argument("files",type=Path,nargs="+")
    args=cmd.parse_args()
    pc=int(args.snapshot.stem.split("-")[2],16)
    hits=[]
    data=args.snapshot.read_bytes()
    for file in args.files:
        hits.extend(matches(file,data,pc))
    for count,file,offset,start,end in sorted(hits,reverse=True)[:4]:
        print(f"{file.name}: PC 0x{pc:x} found at file offset 0x{offset:x}; matched LS [0x{start:x},0x{end:x}), {count} bytes")
