"""Head/tail silence trimming for Pymss Studio.

与 ``pymss.slicer`` 的区别：切片工具把文件切成多段，``min_length`` / ``max_sil_kept``
都在控制切点；本工具只看首尾两端，把开头、结尾的静音削掉，中间停顿一律保留。

处理流程：
    ffmpeg 解码 → 48 kHz、保留声道 → 每 ``hopSize`` 毫秒取最响声道的 RMS → 与阈值比较 →
    找首个/末个持续超过 ``minRun`` 的区间 → 按采样点截取 → ffmpeg 重新编码。
"""

from __future__ import annotations

import json
import math
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from pymss.plugins.kit import (
    available_path as _available_path,
    emit,
    ffmpeg_path as _ffmpeg_path,
    ffprobe_path as _ffprobe_path,
    render_output as _render_output,
    require_directory as _require_directory,
    require_file as _require_file,
    run_ffmpeg as _run_ffmpeg,
    run_process as _run_process,
    subprocess_detail as _subprocess_detail,
)

ANALYSIS_RATE = 48000
ANALYSIS_CHUNK_FRAMES = 1000
MIN_OUTPUT_SECONDS = 0.02
DEFAULT_THRESHOLD = -45.0
OUTPUT_FORMATS = {"wav", "flac", "mp3"}
MAX_FILES = 4096
FILE_ERRORS = (subprocess.CalledProcessError, RuntimeError, ValueError, OSError)


# --------------------------------------------------------------------------- #
# 参数
# --------------------------------------------------------------------------- #
def _number(value: Any, default: float, *, integer: bool = False, label: str = "value") -> float:
    if value is None:
        value = default
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number")
    if not math.isfinite(value):
        raise ValueError(f"{label} must be a finite number")
    if integer:
        if value != int(value):
            raise ValueError(f"{label} must be an integer number of milliseconds")
        return int(value)
    return float(value)


def _threshold(payload: dict[str, Any]) -> float:
    number = _number(payload.get("threshold"), DEFAULT_THRESHOLD, label="threshold")
    if not -100.0 <= number <= 0.0:
        raise ValueError("threshold must be between -100 and 0 dB")
    return number


# --------------------------------------------------------------------------- #
# 分析
# --------------------------------------------------------------------------- #
def _channel_count(input_path: Path) -> int:
    completed = _run_process([
        _ffprobe_path(), "-v", "error", "-select_streams", "a:0",
        "-show_entries", "stream=channels", "-of", "json", str(input_path),
    ])
    streams = json.loads(completed.stdout).get("streams") or []
    if not streams:
        raise ValueError("the selected file does not contain an audio stream")
    return int(streams[0]["channels"])


def _frame_db(input_path: Path, hop_ms: int, channels: int):
    """返回 (每 hop 一帧、取最响声道的 RMS dBFS, 时长秒)；末尾不足一个 hop 的部分单独成帧。"""
    import numpy as np

    hop = ANALYSIS_RATE * hop_ms // 1000
    chunk_bytes = hop * ANALYSIS_CHUNK_FRAMES * channels * 4
    sample_count = 0
    levels = []
    command = [
        _ffmpeg_path(), "-nostdin", "-hide_banner", "-loglevel", "error",
        "-i", str(input_path), "-map", "0:a:0", "-ac", str(channels), "-ar", str(ANALYSIS_RATE),
        "-f", "f32le", "-acodec", "pcm_f32le", "-",
    ]
    # 单独接收诊断信息，避免 stderr 写满后阻塞 stdout。
    with tempfile.TemporaryFile() as errors, subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=errors,
    ) as process:
        try:
            while True:
                block = bytearray()
                while len(block) < chunk_bytes:
                    data = process.stdout.read(chunk_bytes - len(block))
                    if not data:
                        break
                    block.extend(data)
                if not block:
                    break
                samples = np.frombuffer(block, dtype="<f4").reshape(-1, channels)
                sample_count += len(samples)
                starts = np.arange(0, len(samples), hop)
                power = np.add.reduceat(samples.astype(np.float64) ** 2, starts, axis=0)
                lengths = np.diff(np.append(starts, len(samples)))
                levels.append((power / lengths[:, None]).max(axis=1))
            if process.wait():
                errors.seek(max(0, errors.tell() - 8192))
                detail = errors.read().decode("utf-8", errors="replace").strip()
                raise RuntimeError(detail[-2000:] or f"FFmpeg exited with status {process.returncode}")
        finally:
            if process.poll() is None:
                process.kill()
    if not sample_count:
        raise ValueError("The selected file does not contain decodable audio samples")
    db = 10.0 * np.log10(np.maximum(np.concatenate(levels), 1e-20))
    return db, sample_count / ANALYSIS_RATE


def _bounds(db, threshold: float, min_run_ms: int, hop_ms: int) -> tuple[float, float] | None:
    """首个/末个「持续至少 min_run_ms」的声音区间，返回秒；没有声音时返回 ``None``。"""
    import numpy as np

    loud = db >= threshold
    padded = np.concatenate(([False], loud, [False]))
    diff = np.diff(padded.astype(np.int8))
    runs = list(zip(np.flatnonzero(diff == 1).tolist(), np.flatnonzero(diff == -1).tolist()))
    if not runs:
        return None
    need = max(1, min_run_ms // hop_ms)
    solid = [item for item in runs if item[1] - item[0] >= need] or runs
    step = hop_ms / 1000.0
    return solid[0][0] * step, solid[-1][1] * step


# --------------------------------------------------------------------------- #
# 写出
# --------------------------------------------------------------------------- #
def _render_segment(input_path: Path, output_path: Path, start: float, end: float,
                    output_format: str, fade_in_ms: int, fade_out_ms: int) -> None:
    codec = {
        "wav": ["-c:a", "pcm_s24le"],
        "flac": ["-c:a", "flac"],
        "mp3": ["-c:a", "libmp3lame", "-b:a", "320k"],
    }[output_format]
    filters = []
    if fade_in_ms > 0:
        filters.append(f"afade=t=in:st=0:d={fade_in_ms / 1000.0:.4f}")
    if fade_out_ms > 0:
        begin = max(0.0, (end - start) - fade_out_ms / 1000.0)
        filters.append(f"afade=t=out:st={begin:.4f}:d={fade_out_ms / 1000.0:.4f}")
    arguments = ["-ss", f"{start:.6f}", "-i", str(input_path),
                 "-t", f"{max(0.0, end - start):.6f}", "-map", "0:a:0"]
    if filters:
        arguments += ["-af", ",".join(filters)]
    arguments += [*codec, "-y", str(output_path)]
    _run_ffmpeg(arguments)


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def trim_audio(payload: dict[str, Any]) -> dict[str, Any]:
    """Studio 工具入口：payload 见 README，返回 report（写进 outputs.report.value）。"""
    raw_inputs = payload.get("inputs")
    if not isinstance(raw_inputs, list) or not raw_inputs:
        raise ValueError("At least one input audio file is required")
    if len(raw_inputs) > MAX_FILES:
        raise ValueError(f"A maximum of {MAX_FILES} files can be trimmed at once")

    output_format = str(payload.get("outputFormat") or "wav").lower()
    if output_format not in OUTPUT_FORMATS:
        raise ValueError("Unsupported output format")
    threshold = _threshold(payload)
    keep_head = _number(payload.get("keepHead"), 0, integer=True, label="keepHead")
    keep_tail = _number(payload.get("keepTail"), 0, integer=True, label="keepTail")
    hop_size = _number(payload.get("hopSize"), 10, integer=True, label="hopSize")
    min_run = _number(payload.get("minRun"), 30, integer=True, label="minRun")
    fade_in = _number(payload.get("fadeIn"), 0, integer=True, label="fadeIn")
    fade_out = _number(payload.get("fadeOut"), 0, integer=True, label="fadeOut")
    if hop_size <= 0:
        raise ValueError("hopSize must be greater than zero")
    for name, value in (("keepHead", keep_head), ("keepTail", keep_tail),
                        ("minRun", min_run), ("fadeIn", fade_in), ("fadeOut", fade_out)):
        if value < 0:
            raise ValueError(f"{name} must not be negative")

    inputs = [_require_file(value, "Input audio") for value in raw_inputs]
    output_dir = _require_directory(payload.get("outputDir"), "Output directory", create=True)

    plans: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    first_error = None

    def record_error(submitted: str, source: Path, error: Exception) -> None:
        nonlocal first_error
        detail = _subprocess_detail(error) if isinstance(error, subprocess.CalledProcessError) else str(error)
        message = f"{source.name}: {detail}"
        skipped.append({"path": submitted, "message": message})
        first_error = first_error or message

    for index, input_path in enumerate(inputs, start=1):
        emit("audio_tool_progress", {
            "operation": "trim", "phase": "analyzing_silence", "completed": index - 1,
            "total": len(inputs), "current": input_path.name,
        })
        submitted = str(raw_inputs[index - 1])
        try:
            channels = _channel_count(input_path)
            db, duration = _frame_db(input_path, hop_size, channels)
        except FILE_ERRORS as error:
            record_error(submitted, input_path, error)
            continue
        bounds = _bounds(db, threshold, min_run, hop_size)
        content_start, content_end = bounds or (0.0, 0.0)
        start = max(0.0, content_start - keep_head / 1000.0)
        end = min(duration, content_end + keep_tail / 1000.0)
        if bounds is None or end - start < MIN_OUTPUT_SECONDS:
            skipped.append({
                "path": submitted,
                "message": f"No sustained audio was detected above {threshold:g} dB",
            })
            continue
        plans.append({
            "source": input_path, "submitted": submitted,
            "duration": duration, "start": start, "end": end,
        })

    total = len(plans)
    output_paths: list[str] = []
    trimmed: list[dict[str, Any]] = []
    processed: list[str] = []
    for written, plan in enumerate(plans):
        input_path: Path = plan["source"]
        emit("audio_tool_progress", {
            "operation": "trim", "phase": "writing_segments", "completed": written,
            "total": total, "current": input_path.name,
        })
        start, end = plan["start"], plan["end"]
        name = (f"{input_path.stem}_trimmed_{round(start * 1000):08d}-"
                f"{round(end * 1000):08d}.{output_format}")
        try:
            output_path = _available_path(output_dir / name)
            output_path = _render_output(
                output_path,
                lambda temporary, src=input_path, s=start, e=end: _render_segment(
                    src, temporary, s, e, output_format, fade_in, fade_out),
            )
        except FILE_ERRORS as error:
            record_error(plan["submitted"], input_path, error)
            continue
        output_paths.append(str(output_path))
        trimmed.append({
            "sourcePath": str(input_path),
            "outputPath": str(output_path),
            "start": start,
            "end": end,
            "duration": end - start,
            "sourceDuration": plan["duration"],
            "headTrimmed": start,
            "tailTrimmed": max(0.0, plan["duration"] - end),
            "threshold": threshold,
        })
        processed.append(plan["submitted"])

    if not output_paths:
        if first_error:
            raise RuntimeError(first_error)
        raise ValueError(f"No sustained audio was detected above {threshold:g} dB in the selected files")

    emit("audio_tool_progress", {
        "operation": "trim", "phase": "writing_segments", "completed": total,
        "total": total, "current": "",
    })
    return {
        "operation": "trim",
        "outputDir": str(output_dir),
        "outputPaths": output_paths,
        "succeeded": len(output_paths),
        "sourceCount": len(inputs),
        "processedInputs": processed,
        "skipped": skipped,
        "trimmed": trimmed,
        "keptDuration": sum(item["duration"] for item in trimmed),
    }
