#!/usr/bin/env python3
"""Summarize NFS_FRAME_TIMING CSV rows from a whole launch or monotonic time window."""
import argparse
import bisect
import csv
import json
from pathlib import Path


def percentile(ordered, fraction):
    at = (len(ordered) - 1) * fraction
    lo = int(at)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (at - lo) * (ordered[hi] - ordered[lo])


def monotonic_converter(anchors):
    # The two clocks have independent epochs. Interpolate only between nearby
    # offsets. System sleep can change the offset abruptly, so interpolating
    # across that gap would invent a slowdown inside the last active frame.
    anchors.sort()
    media = [raw for raw, mono, span in anchors]
    def convert(stamp):
        right = bisect.bisect_left(media, stamp)
        if right == 0 or right == len(media):
            a, m, _ = anchors[0 if right == 0 else -1]
            return stamp + m - a
        a, m, _ = anchors[right - 1]
        b, n, _ = anchors[right]
        if b == a or abs((n - m) - (b - a)) > 2_000_000 + (b - a) // 1000:
            return stamp + (m - a if stamp - a < b - stamp else n - b)
        return m + (stamp - a) * (n - m) // (b - a)
    return convert


def summarize(path, start_ns=None, end_ns=None, clock="monotonic"):
    if (start_ns is None) != (end_ns is None) or (start_ns is not None and end_ns <= start_ns):
        raise ValueError("provide both bounds with end_ns greater than start_ns")
    if clock not in {"monotonic", "media"}:
        raise ValueError("clock must be monotonic or media")
    anchors = []
    stages = {name: {} for name in ("flip", "presented", "gpu_done", "gpu_callback", "gpu_start")}
    skipped = set()
    overflow = 0
    with Path(path).open(newline="") as src:
        rows = csv.DictReader(src)
        if rows.fieldnames != ["serial", "source", "buffer", "event", "host_ns"]:
            raise ValueError("unrecognized timing CSV header")
        for row in rows:
            serial = int(row["serial"])
            timestamp = int(row["host_ns"])
            event = row["event"]
            if row["source"] == "clock" and event == "monotonic_anchor":
                anchors.append((serial, timestamp, int(row["buffer"])))
                continue
            if row["source"] == "overflow" and event == "lost":
                overflow += timestamp
                continue
            if row["source"] == "boot":
                continue
            if row["source"] not in {"fifo", "immediate", "rsx", "fifo_tail"}:
                raise ValueError(f"unknown frame source on line {rows.line_num}")
            if event == "skipped":
                skipped.add(serial)
            elif event in stages and timestamp > 0:
                stages[event][serial] = timestamp
            else:
                raise ValueError(f"invalid time or event on line {rows.line_num}")

    gpu_starts = stages.pop("gpu_start")
    # Use Metal's native clock to subtract timestamps. A separately submitted
    # draw buffer can precede the command buffer that contains the presentation.
    gpu_durations = {serial: (end - gpu_starts[serial]) / 1e6
                     for serial, end in stages["gpu_done"].items()
                     if serial in gpu_starts and end >= gpu_starts[serial]}
    convert = None
    if clock == "monotonic":
        if anchors:
            convert = monotonic_converter(anchors)
        elif start_ns is not None:
            raise ValueError("capture has no POSIX monotonic anchors; supply media-clock bounds with --clock media")
        else:
            clock = "media"  # Older captures remain usable without an external window.
    if convert:
        for stamps in stages.values():
            for serial, stamp in stamps.items():
                stamps[serial] = convert(stamp)

    def inside(time):
        return start_ns is None or start_ns <= time < end_ns

    result = {
        "clock": "CLOCK_MONOTONIC" if clock == "monotonic" else "CACurrentMediaTime",
        "clock_anchors": len(anchors),
        "max_anchor_bracket_ns": max((span for raw, mono, span in anchors), default=None),
        "start_ns": start_ns,
        "end_ns": end_ns,
        "overflow_in_file": overflow,
        "skipped_drawables_by_guest_flip_time": sum(
            serial in skipped and inside(t) for serial, t in stages["flip"].items()
        ),
    }
    for event, stamps in stages.items():
        times = sorted(t for t in stamps.values() if inside(t))
        coincident = 0
        if event == "presented":
            # A physical display has a single visible image per presentation instant.
            distinct = sorted(set(times))
            coincident = len(times) - len(distinct)
            times = distinct
        ms = sorted((b - a) / 1e6 for a, b in zip(times, times[1:]))
        if start_ns is not None:
            fps = len(times) * 1e9 / (end_ns - start_ns)
        elif len(times) >= 2 and times[-1] > times[0]:
            fps = (len(times) - 1) * 1e9 / (times[-1] - times[0])
        else:
            fps = None
        s = {"frames": len(times), "fps": round(fps, 3) if fps is not None and times else None}
        if event == "presented":
            s["coincident_drawables"] = coincident
        if ms:
            s["interval_ms"] = {name: round(percentile(ms, q), 3)
                                for name, q in (("p50", .5), ("p95", .95), ("p99", .99), ("max", 1))}
            s["over_33_333_ms"] = sum(dt > 1000 / 30 for dt in ms)
            s["over_50_ms"] = sum(dt > 50 for dt in ms)
        result[event] = s
    durations = sorted(ms for serial, ms in gpu_durations.items() if inside(stages["gpu_done"][serial]))
    if durations:
        result["present_command_buffer_gpu_ms"] = {
            "samples": len(durations),
            **{name: round(percentile(durations, q), 3)
               for name, q in (("p50", .5), ("p95", .95), ("p99", .99), ("max", 1))}
        }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--start-ns", type=int, help="inclusive monotonic timestamp on the app's system")
    parser.add_argument("--end-ns", type=int, help="exclusive monotonic timestamp on the app's system")
    parser.add_argument("--clock", choices=("monotonic", "media"), default="monotonic",
                        help="clock of the window bounds: POSIX CLOCK_MONOTONIC (default), or CACurrentMediaTime")
    args = parser.parse_args()
    try:
        print(json.dumps(summarize(args.csv, args.start_ns, args.end_ns, args.clock), indent=2))
    except (ValueError, OSError) as error:
        parser.error(str(error))
