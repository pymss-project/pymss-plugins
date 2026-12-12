"""Head/tail silence trimming for Pymss Studio.

与 ``pymss.slicer`` 的区别：切片工具把文件切成多段，``min_length`` / ``max_sil_kept``
都在控制切点；本工具只看首尾两端，把开头、结尾的静音削掉，中间停顿一律保留。

处理流程：
    ffmpeg 解码 → 16 kHz 单声道 → 每 ``hopSize`` 毫秒一帧 RMS → 与阈值比较 →
    找首个/末个持续超过 ``minRun`` 的区间 → 按采样点截取 → ffmpeg 重新编码。
"""

from __future__ import annotations

import math
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from pymss.plugins.kit import (
    available_path as _available_path,
    emit,
    ffmpeg_path as _ffmpeg_path,
    render_output as _render_output,
    require_directory as _require_directory,
    require_file as _require_file,
    run_ffmpeg as _run_ffmpeg,
)

ANALYSIS_RATE = 16000
OUTPUT_FORMATS = {"wav", "flac", "mp3"}
MAX_FILES = 200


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


def _threshold(payload: dict[str, Any]) -> float | None:
    """``None`` / 缺省 / 字面 "auto" 都表示按底噪自适应。"""
    value = payload.get("threshold")
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"", "auto", "自动"}:
            return None
        value = float(text)
    number = float(_number(value, -45.0, label="threshold"))
    if not -100.0 <= number <= 0.0:
        raise ValueError("threshold must be between -100 and 0 dB")
    return number


# --------------------------------------------------------------------------- #
# 分析
# --------------------------------------------------------------------------- #
def _decode_analysis_audio(input_path: Path, raw_path: Path) -> None:
    with raw_path.open("wb") as output:
        completed = subprocess.run(
            [_ffmpeg_path(), "-nostdin", "-hide_banner", "-loglevel", "error",
             "-i", str(input_path), "-vn", "-ac", "1", "-ar", str(ANALYSIS_RATE),
             "-f", "f32le", "-acodec", "pcm_f32le", "-"],
            stdout=output, stderr=subprocess.PIPE,
        )
    if completed.returncode:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(detail[-2000:] or f"FFmpeg exited with status {completed.returncode}")


def _frame_db(raw_path: Path, hop_ms: int):
    """返回 (每 hop 一帧的 RMS dBFS, 时长秒)。"""
    import numpy as np

    sample_count = raw_path.stat().st_size // 4
    if sample_count <= 0:
        raise ValueError("The selected file does not contain decodable audio samples")
    hop = max(1, int(ANALYSIS_RATE * hop_ms / 1000))
    frames = sample_count // hop
    if frames == 0:
        raise ValueError("The selected file is too short to analyse")
    waveform = np.memmap(raw_path, dtype="<f4", mode="r", shape=(sample_count,))
    try:
        blocks = np.asarray(waveform[: frames * hop]).reshape(frames, hop).astype(np.float64)
        rms = np.sqrt(np.mean(blocks ** 2, axis=1))
        db = 20.0 * np.log10(np.maximum(rms, 1e-10))
    finally:
        waveform._mmap.close()
    return db, sample_count / ANALYSIS_RATE


def _resolve_threshold(db, requested: float | None) -> float:
    """auto = max(底噪 + 12 dB, -60 dB)，并保证比峰值低 12 dB。"""
    import numpy as np

    if requested is not None:
        return requested
    noise = float(np.percentile(db, 10))
    peak = float(np.percentile(db, 99.5))
    value = min(noise + 12.0, peak - 12.0)
    return round(min(max(value, -60.0), -20.0), 1)


def _bounds(db, threshold: float, min_run_ms: int, hop_ms: int) -> tuple[float, float]:
    """首个/末个「持续至少 min_run_ms」的声音区间，返回秒。"""
    import numpy as np

    loud = db >= threshold
    padded = np.concatenate(([False], loud, [False]))
    diff = np.diff(padded.astype(np.int8))
    runs = list(zip(np.flatnonzero(diff == 1).tolist(), np.flatnonzero(diff == -1).tolist()))
    if not runs:
        raise ValueError(f"The whole file stays below {threshold:g} dB; nothing to keep")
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
                 "-t", f"{max(0.0, end - start):.6f}", "-vn"]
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
    with tempfile.TemporaryDirectory(prefix="pymss-trim-") as temp_value:
        temp_dir = Path(temp_value)
        for index, input_path in enumerate(inputs, start=1):
            emit("audio_tool_progress", {
                "operation": "trim", "phase": "analysing", "completed": index - 1,
                "total": len(inputs), "current": input_path.name,
            })
            analysis_path = temp_dir / f"analysis-{index}.f32"
            try:
                _decode_analysis_audio(input_path, analysis_path)
                db, duration = _frame_db(analysis_path, hop_size)
            finally:
                # 只要区间，分批处理时不必把整批 PCM 留在磁盘上。
                analysis_path.unlink(missing_ok=True)
            used = _resolve_threshold(db, threshold)
            content_start, content_end = _bounds(db, used, min_run, hop_size)
            start = max(0.0, content_start - keep_head / 1000.0)
            end = min(duration, content_end + keep_tail / 1000.0)
            if end - start < 0.02:
                raise ValueError(f"{input_path.name}: the trimmed result would be shorter than 20 ms")
            plans.append({
                "source": input_path, "submitted": str(raw_inputs[index - 1]),
                "duration": duration, "start": start, "end": end,
                "contentStart": content_start, "contentEnd": content_end,
                "threshold": used,
            })

    total = len(plans)
    output_paths: list[str] = []
    trimmed: list[dict[str, Any]] = []
    processed: list[str] = []
    for written, plan in enumerate(plans):
        input_path: Path = plan["source"]
        emit("audio_tool_progress", {
            "operation": "trim", "phase": "writing", "completed": written,
            "total": total, "current": input_path.name,
        })
        start, end = plan["start"], plan["end"]
        name = (f"{input_path.stem}_trimmed_{round(start * 1000):08d}-"
                f"{round(end * 1000):08d}.{output_format}")
        output_path = _available_path(output_dir / name)
        output_path = _render_output(
            output_path,
            lambda temporary, src=input_path, s=start, e=end: _render_segment(
                src, temporary, s, e, output_format, fade_in, fade_out),
        )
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
            "threshold": plan["threshold"],
        })
        processed.append(plan["submitted"])

    emit("audio_tool_progress", {
        "operation": "trim", "phase": "writing", "completed": total,
        "total": total, "current": "",
    })
    return {
        "operation": "trim",
        "outputDir": str(output_dir),
        "outputPaths": output_paths,
        "succeeded": len(output_paths),
        "sourceCount": len(inputs),
        "processedInputs": processed,
        "trimmed": trimmed,
        "keptDuration": sum(item["duration"] for item in trimmed),
    }
