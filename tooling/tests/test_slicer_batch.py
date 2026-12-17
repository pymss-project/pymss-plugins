from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pymss.operations import OperationError
from pymss.plugins.kit import ffmpeg_path

from plugins.slicer.backend import slicer


class SlicerBatchTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.emit = self.enterContext(patch.object(slicer, "emit"))

    def source(self, name, audio=None):
        path = self.root / name
        if audio:
            subprocess.run([
                ffmpeg_path(), "-loglevel", "error", "-f", "lavfi", "-i", audio, str(path),
            ], check=True, timeout=15)
        else:
            path.write_bytes(b"invalid audio")
        return path.as_posix()

    def slice(self, *inputs):
        return slicer._slice_audio({"inputs": list(inputs), "outputDir": str(self.root / "out")})

    def test_large_batch_analyzes_every_input(self):
        inputs = [f"{index}.wav" for index in range(4097)]
        with (
            patch.object(slicer, "_require_file", side_effect=lambda value, label: Path(value)),
            patch.object(slicer, "_slice_intervals", return_value=[]) as analyze,
        ):
            with self.assertRaisesRegex(ValueError, "No non-silent audio segments were detected"):
                self.slice(*inputs)
            self.assertEqual(analyze.call_count, len(inputs))

    def test_bad_and_silent_inputs_are_skipped_without_losing_submitted_paths(self):
        bad = self.source("bad.wav")
        quiet = self.source("quiet.wav", "anullsrc=d=6")
        tone = self.source("tone.wav", "sine=duration=1")
        result = self.slice(bad, quiet, tone)
        self.assertEqual(result["sourceCount"], 3)
        self.assertEqual(result["processedInputs"], [tone])
        self.assertEqual([item["path"] for item in result["skipped"]], [bad, quiet])
        self.assertTrue(result["skipped"][0]["message"].startswith("bad.wav: "))
        for item in result["skipped"][1:]:
            self.assertEqual(item["message"], f"{Path(item['path']).name}: No non-silent audio segments were detected")
        self.assertEqual(result["succeeded"], 1)
        self.assertTrue(Path(result["segments"][0]["outputPath"]).is_file())
        self.assertEqual(self.emit.call_args.args[1]["total"], 1)

    def test_write_failure_keeps_previous_segment_and_continues_with_next_source(self):
        partial = self.source("partial.wav")
        good = self.source("good.wav")
        render = slicer._render_output

        def write(path, callback):
            if path.name.startswith("partial_0002_"):
                raise RuntimeError("write failed")
            return render(path, callback)

        with (
            patch.object(slicer, "_slice_intervals", side_effect=[[(0, 1), (1, 2), (2, 3)], [(0, 1)]]),
            patch.object(slicer, "_render_output", side_effect=write) as output,
            patch.object(slicer, "_render_segment", side_effect=lambda _, path, *args: path.write_bytes(b"audio")),
        ):
            result = self.slice(partial, good)
        self.assertEqual(output.call_count, 3)
        self.assertEqual(result["processedInputs"], [good])
        self.assertEqual(result["skipped"], [{"path": partial, "message": "partial.wav: write failed"}])
        self.assertEqual([Path(s["sourcePath"]).name for s in result["segments"]], ["partial.wav", "good.wav"])
        self.assertEqual(result["outputPaths"], [s["outputPath"] for s in result["segments"]])
        self.assertTrue(all(Path(path).is_file() for path in result["outputPaths"]))
        self.emit.assert_called_with("audio_tool_progress", {
            "operation": "slicer", "phase": "writing_segments", "completed": 2, "total": 4, "current": "",
        })

    def test_cancellation_before_writing_stops_the_batch(self):
        source = self.source("input.wav")
        self.emit.side_effect = [None, OperationError("cancelled")]
        with (
            patch.object(slicer, "_slice_intervals", return_value=[(0, 1)]),
            patch.object(slicer, "_render_output") as render,
            self.assertRaisesRegex(OperationError, "cancelled"),
        ):
            self.slice(source)
        render.assert_not_called()

    def test_no_output_raises_first_error_excluding_silence(self):
        quiet, first, last = [self.source(name) for name in ("quiet.wav", "first.wav", "last.wav")]
        error = subprocess.CalledProcessError(1, "ffmpeg", stderr=("prefix" + "音" * 2000).encode())
        with patch.object(slicer, "_slice_intervals", side_effect=[[], error, ValueError("last")]):
            with self.assertRaises(RuntimeError) as raised:
                self.slice(quiet, first, last)
        self.assertEqual(str(raised.exception), "first.wav: " + "音" * 2000)
