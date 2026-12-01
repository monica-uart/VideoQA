"""Runs every check on one video and writes the log file."""

from __future__ import annotations

import csv
from concurrent.futures import ThreadPoolExecutor
import time
import traceback
from datetime import datetime
from pathlib import Path

from . import __version__
from .common import Defect, ProgressFn, fmt_ts
from .media import load_audio, probe, safe_name, decode_errors

ALL_CHECKS = {
    "missing_image": "Missing image / black / frozen",
    "blur": "Video blur",
    "fragment": "Frame fragmentation",
    "no_audio": "No audio (incl. at the end)",
    "audio_lag": "Audio lag (gaps, clicks, stutter)",
    "overlap": "Audio overlap (two voices)",
    "double_bgm": "Double BGM",
    "language": "Audio language change",
    "delay": "Audio delay (lip sync)",
    "gender": "Wrong voice gender",
}

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".wmv", ".m4v", ".webm", ".flv", ".mpg", ".mpeg", ".ts", ".mts"}


def analyze(path: str, checks: set[str], progress: ProgressFn) -> tuple[list[Defect], dict]:
    t_start = time.time()
    notes: dict = {"warnings": [], "timings": []}
    outer = progress
    stage = {"name": None, "t": t_start}

    def progress(msg: str) -> None:  # also records how long each step took
        if not msg.startswith("  "):
            now = time.time()
            if stage["name"]:
                notes["timings"].append((stage["name"], now - stage["t"]))
            stage["name"], stage["t"] = msg.rstrip("."), now
        outer(msg)

    progress("Reading the video label...")
    try:
        info = probe(path)
    except Exception:
        raise RuntimeError("Cannot open this file - it is damaged or not a video") from None
    notes["info"] = info
    defects: list[Defect] = []
    from . import audio_checks as ac

    # 1) prepare the sound first (fast), so the slow language AI can start right away
    progress("Pulling out the sound...")
    audio = load_audio(info)
    ad = _ad(audio, notes, progress) if audio is not None else None

    # 2) slow jobs that do not need the pictures run in the background, at the same time
    #    as the picture watching: the language AI and the decoder check
    pool = ThreadPoolExecutor(max_workers=2)
    lang_job = dec_job = None
    if ad is not None and "language" in checks:
        lang_job = pool.submit(_timed, lambda: ac.check_language(ad, progress))
    if info.has_video and "fragment" in checks:
        dec_job = pool.submit(_timed, lambda: decode_errors(path))

    vd = None
    if info.has_video:
        from .video_checks import find_video_defects, scan_video

        need_faces = bool(checks & {"delay", "gender"})
        busy = [n for n, j in (("language", lang_job), ("decoder", dec_job)) if j]
        progress("Watching the pictures" + (f" (+ {' and '.join(busy)} check at the same time)" if busy else "") + "...")
        vd = scan_video(info, progress, use_faces=need_faces)
        if need_faces and not vd.faces_ok:
            notes["warnings"].append("Face model missing - lip sync and gender checks skipped.")
        errs: list = []
        if dec_job is not None:
            if not dec_job.done():
                progress("Waiting for the decoder check...")
            errs = _job_result(dec_job, "fragment", "Decoder check (in background)", notes) or []
        vdef = find_video_defects(vd, errs)
        keep = {"MISSING_IMAGE": "missing_image", "FROZEN_VIDEO": "missing_image",
                "VIDEO_BLUR": "blur", "FRAME_FRAGMENT": "fragment"}
        defects += [d for d in vdef if keep.get(d.kind) in checks]
        notes["faces_found"] = len(vd.tracks)
    else:
        notes["warnings"].append("No picture track found.")

    if "no_audio" in checks:
        defects += ac.check_no_audio(info, ad, vd)
    if ad is not None:
        steps = [
            ("audio_lag", "Listening for gaps, clicks and stutter...", lambda: ac.check_audio_lag(ad)),
            ("overlap", "Listening for two voices at once...", lambda: ac.check_overlap(ad)),
            ("double_bgm", "Listening for two background songs...", lambda: ac.check_double_bgm(ad, progress)),
        ]
        for key, msg, fn in steps:
            if key in checks:
                progress(msg)
                defects += _safe(fn, key, notes)
        if vd is not None and vd.tracks:
            if "delay" in checks:
                progress("Comparing lips with voice (lip sync)...")
                defects += _safe(lambda: ac.check_lipsync(ad, vd, info), "delay", notes)
            if "gender" in checks or "no_audio" in checks:
                progress("Comparing faces with voices...")
                gd = _safe(lambda: ac.check_gender_and_silent_mouth(ad, vd), "gender", notes)
                defects += [d for d in gd if (d.kind == "GENDER_MISMATCH" and "gender" in checks)
                            or (d.kind == "NO_AUDIO" and "no_audio" in checks)]
        elif vd is not None and checks & {"delay", "gender"}:
            notes["warnings"].append("No clear face found - lip sync and voice-gender checks had nothing to compare.")
        if lang_job is not None:
            if not lang_job.done():
                progress("Waiting for the language check to finish...")
            res = _job_result(lang_job, "language", "Language check (in background)", notes)
            if res:
                d, main = res
                defects += d
                notes["main_language"] = main
        notes["speech_seconds"] = sum(e - s for s, e in ad.speech)
    pool.shutdown(wait=True)

    defects.sort(key=lambda d: (d.start, d.kind))
    progress("Done")
    notes["timings"] = [t for t in notes["timings"] if t[1] >= 0.5]
    notes["seconds"] = time.time() - t_start
    return defects, notes


def _timed(fn):
    t = time.time()
    return fn(), time.time() - t


def _job_result(job, key, label, notes):
    """Result of a background job; a failing check is noted and does not stop the others."""
    try:
        res, secs = job.result()
        notes["timings"].append((label, secs))
        return res
    except Exception as e:
        notes["warnings"].append(f"Check '{key}' failed: {e}")
        notes.setdefault("errors", []).append(traceback.format_exc())
        return None


def _ad(audio, notes, progress):
    if "_ad" not in notes:
        from .audio_core import build_audio_data

        progress("Measuring the sound (voice, pitch, music)...")
        notes["_ad"] = build_audio_data(audio)
    return notes["_ad"]


def _safe(fn, key, notes):
    try:
        return fn()
    except Exception as e:  # one broken check must not stop the others
        notes["warnings"].append(f"Check '{key}' failed: {e}")
        notes.setdefault("errors", []).append(traceback.format_exc())
        return []


CSV_HEADER = ["video", "folder", "start", "end", "start_seconds", "end_seconds", "defect", "details",
              "confidence", "please_check"]


def _csv_rows(path: str, defects: list[Defect]) -> list[list[str]]:
    p = Path(path)
    return [[p.name, str(p.parent), fmt_ts(d.start), fmt_ts(d.end) if d.end is not None else "", f"{d.start:.3f}",
             f"{d.end:.3f}" if d.end is not None else "", d.kind, d.message, f"{d.confidence:.2f}",
             "yes" if d.review else "no"] for d in defects]


def _count_by_kind(defects: list[Defect]) -> dict[str, int]:
    by_kind: dict[str, int] = {}
    for d in defects:
        by_kind[d.kind] = by_kind.get(d.kind, 0) + 1
    return dict(sorted(by_kind.items(), key=lambda kv: (-kv[1], kv[0])))


def write_combined_report(results: list[dict], out_dir: Path, stamp: str | None = None) -> tuple[Path, Path]:
    """ONE log file + ONE sheet (.csv, opens in Excel) for every video of a run.
    results: [{"path", "defects", "notes"}] or [{"path", "error"}] for a video that failed."""
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = stamp or datetime.now().strftime("%Y%m%d_%H%M%S")
    log, csvp = out_dir / f"VideoQA_report_{stamp}.log", out_dir / f"VideoQA_report_{stamp}.csv"
    ok = [r for r in results if "error" not in r]
    failed = [r for r in results if "error" in r]
    total = sum(len(r["defects"]) for r in ok)

    lines = [
        "=== VideoQA Report (all videos) ===",
        f"Scanned : {datetime.now():%Y-%m-%d %H:%M:%S}   (VideoQA {__version__})",
        f"Videos  : {len(results)} checked, {len(failed)} failed     Defects found: {total}",
        "",
        "SUMMARY",
    ]
    name_w = max([len(Path(r["path"]).name) for r in results] + [10])
    lines.append(f"  {'#':>3}  {'Video':<{name_w}}  {'Duration':<12}  {'Defects':>7}  Defect types")
    for i, r in enumerate(results, 1):
        name = Path(r["path"]).name
        if "error" in r:
            lines.append(f"  {i:>3}  {name:<{name_w}}  {'-':<12}  {'FAILED':>7}  {r['error']}")
            continue
        info = r["notes"].get("info")
        dur = fmt_ts(info.video_duration or info.duration) if info else "-"
        kinds = ", ".join(f"{k} {v}" for k, v in _count_by_kind(r["defects"]).items()) or "none"
        lines.append(f"  {i:>3}  {name:<{name_w}}  {dur:<12}  {len(r['defects']):>7}  {kinds}")
    if ok:
        lines += ["", "Defects by type (all videos):"]
        for k, v in _count_by_kind([d for r in ok for d in r["defects"]]).items():
            lines.append(f"  {k:<16} {v}")
    lines.append("")
    for i, r in enumerate(results, 1):
        lines.append("=" * 100)
        lines.append(f"({i}/{len(results)})")
        if "error" in r:
            lines += [f"File     : {r['path']}", f"FAILED   : {r['error']}", ""]
            continue
        lines += _video_section(r["path"], r["defects"], r["notes"]) + [""]
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")

    with csvp.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(CSV_HEADER)
        for r in results:
            p = Path(r["path"])
            if "error" in r:
                w.writerow([p.name, str(p.parent), "", "", "", "", "FAILED", r["error"], "", ""])
            elif not r["defects"]:
                w.writerow([p.name, str(p.parent), "", "", "", "", "NO_DEFECTS", "No defects found", "", ""])
            else:
                w.writerows(_csv_rows(r["path"], r["defects"]))
    return log, csvp


def write_report(path: str, defects: list[Defect], notes: dict, out_dir: Path) -> tuple[Path, Path]:
    """Separate log + sheet for a single video."""
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = out_dir / f"{safe_name(path)}_QA_{stamp}"
    log, csvp = base.with_suffix(".log"), base.with_suffix(".csv")
    log.write_text("\n".join(_video_section(path, defects, notes)) + "\n", encoding="utf-8")
    with csvp.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(CSV_HEADER)
        w.writerows(_csv_rows(path, defects))
    return log, csvp


def _video_section(path: str, defects: list[Defect], notes: dict) -> list[str]:
    info = notes.get("info")
    width = max([len(d.time_label()) for d in defects] + [30])
    lines = [
        "=== Video QA Report ===",
        f"File     : {path}",
        f"Scanned  : {datetime.now():%Y-%m-%d %H:%M:%S}   (VideoQA {__version__}, took {notes.get('seconds', 0):.0f}s)",
    ]
    if info:
        lines.append(f"Duration : {fmt_ts(info.video_duration or info.duration)}   "
                     f"{info.width}x{info.height} @ {info.fps:.2f} fps, video={info.video_codec or '-'}, audio={info.audio_codec or 'none'}")
    if "main_language" in notes:
        lines.append(f"Language : {notes['main_language']} (main spoken language)")
    if "faces_found" in notes:
        lines.append(f"Faces    : {notes['faces_found']} face track(s) found")
    for w in notes.get("warnings", []):
        lines.append(f"WARNING  : {w}")
    lines.append("")
    if not defects:
        lines.append("No defects found.")
    for d in defects:
        tag = "  (please check)" if d.review else ""
        lines.append(f"{d.time_label():<{width}}  {d.kind:<16} {d.message}   (confidence {d.confidence:.2f}){tag}")
    lines.append("")
    lines.append(f"Total defects: {len(defects)}")
    for k, v in _count_by_kind(defects).items():
        lines.append(f"  {k:<16} {v}")
    if notes.get("timings"):
        lines += ["", "Time spent per step:"] + [f"  {s:6.0f}s  {n}" for n, s in notes["timings"]]
    if notes.get("errors"):
        lines += ["", "--- technical error details ---"] + notes["errors"]
    return lines


def collect_videos(paths: list[str]) -> list[str]:
    out = []
    for p in paths:
        pp = Path(p)
        if pp.is_dir():
            out += [str(f) for f in sorted(pp.rglob("*")) if f.suffix.lower() in VIDEO_EXT]
        elif pp.is_file():
            out.append(str(pp))
    return out
