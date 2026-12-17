"""Functional checks for the head/tail silence trimmer."""

from __future__ import annotations

import subprocess
import tempfile
import tomllib
import unittest
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import call, patch

import numpy as np

from pymss.operations import OperationContext, OperationError, create_runtime
from pymss.plugins.kit import ffmpeg_path, operation_context

from plugins.trim.backend import trim


ROOT = Path(__file__).resolve().parents[2]
OPERATION = tomllib.loads((ROOT / "plugins/trim/pyproject.toml").read_text(encoding="utf-8"))["tool"]["pymss"]["plugin"]["operations"][0]["id"]
SAMPLE_RATE = 44100


def parse(result):
    """Accept both the runtime result and the host-enveloped report shape."""
    if "outputs" in result:
        return result["outputs"]["report"]["value"]
    return result["report"]


def write_tone(path: Path, *, head: float, tone: float, tail: float) -> None:
    samples = np.concatenate([
        np.zeros(int(head * SAMPLE_RATE), dtype=np.float32),
        (0.2 * np.sin(2 * np.pi * 440 * np.arange(int(tone * SAMPLE_RATE)) / SAMPLE_RATE)).astype(np.float32),
        np.zeros(int(tail * SAMPLE_RATE), dtype=np.float32),
    ])
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(SAMPLE_RATE)
        stream.writeframes((samples * 32767).astype("<i2").tobytes())


class TrimToolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runtime = create_runtime()
        cls.runtime.load_plugins([ROOT / "plugins"])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="pymss-trim-test-")
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def trim(self, **overrides):
        source = self.root / "source.wav"
        write_tone(source, head=2.0, tone=1.0, tail=3.0)
        request = {
            "operation": "trim",
            "inputs": [str(source)],
            "outputDir": str(self.root / "out"),
            "outputFormat": "wav",
            "threshold": -45,
            "keepHead": 0,
            "keepTail": 0,
            "hopSize": 10,
            "minRun": 30,
            "fadeIn": 0,
            "fadeOut": 0,
        }
        request.update(overrides)
        return parse(self.runtime.run(OPERATION, inputs={"request": request}, params={}))

    def test_trims_head_and_tail_around_the_tone(self):
        report = self.trim()
        self.assertEqual(report["operation"], "trim")
        self.assertEqual(report["succeeded"], 1)
        item = report["trimmed"][0]
        self.assertAlmostEqual(item["duration"], 1.0, delta=0.12)
        self.assertAlmostEqual(item["headTrimmed"], 2.0, delta=0.12)
        self.assertAlmostEqual(item["tailTrimmed"], 3.0, delta=0.12)
        self.assertTrue(Path(item["outputPath"]).is_file())
        with wave.open(item["outputPath"], "rb") as stream:
            self.assertAlmostEqual(stream.getnframes() / stream.getframerate(), item["duration"], delta=0.02)

    def test_keep_head_and_tail_extend_the_result(self):
        report = self.trim(keepHead=200, keepTail=300)
        item = report["trimmed"][0]
        self.assertAlmostEqual(item["duration"], 1.5, delta=0.12)
        self.assertAlmostEqual(item["headTrimmed"], 1.8, delta=0.12)

    def test_min_run_ignores_short_blips(self):
        source = self.root / "blip.wav"
        with wave.open(str(source), "wb") as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(SAMPLE_RATE)
            stream.writeframes(np.zeros(SAMPLE_RATE, dtype="<i2").tobytes())
            stream.writeframes((0.2 * 32767 * np.sign(np.sin(2 * np.pi * 440 * np.arange(441) / SAMPLE_RATE))).astype("<i2").tobytes())
            stream.writeframes(np.zeros(SAMPLE_RATE * 2, dtype="<i2").tobytes())
            stream.writeframes((0.2 * 32767 * np.sign(np.sin(2 * np.pi * 440 * np.arange(SAMPLE_RATE) / SAMPLE_RATE))).astype("<i2").tobytes())
            stream.writeframes(np.zeros(SAMPLE_RATE, dtype="<i2").tobytes())
        report = parse(self.runtime.run(OPERATION, inputs={"request": {
            "operation": "trim", "inputs": [str(source)], "outputDir": str(self.root / "out"),
            "outputFormat": "wav", "threshold": -45, "keepHead": 0, "keepTail": 0,
            "hopSize": 10, "minRun": 200, "fadeIn": 0, "fadeOut": 0,
        }}, params={}))
        item = report["trimmed"][0]
        self.assertGreaterEqual(item["headTrimmed"], 0.95)

    def test_rejects_negative_parameters(self):
        source = self.root / "source.wav"
        write_tone(source, head=0.5, tone=0.5, tail=0.5)
        with self.assertRaises(Exception):
            self.runtime.run(OPERATION, inputs={"request": {
                "operation": "trim", "inputs": [str(source)], "outputDir": str(self.root / "out"),
                "outputFormat": "wav", "keepHead": -1,
            }}, params={})

    def write_samples(self, name, *channels):
        path = self.root / name
        samples = np.stack(channels, axis=1)
        with wave.open(str(path), "wb") as stream:
            stream.setnchannels(samples.shape[1])
            stream.setsampwidth(2)
            stream.setframerate(SAMPLE_RATE)
            stream.writeframes((samples * 32767).astype("<i2").tobytes())
        return path

    @staticmethod
    def tone(seconds, frequency=440):
        return 0.2 * np.sin(2 * np.pi * frequency * np.arange(round(seconds * SAMPLE_RATE)) / SAMPLE_RATE)

    @staticmethod
    def silence(seconds):
        return np.zeros(round(seconds * SAMPLE_RATE))

    def test_missing_threshold_uses_the_documented_default(self):
        self.assertEqual(self.trim(threshold=None)["trimmed"][0]["threshold"], -45)

    def test_silent_file_is_skipped_without_failing_the_batch(self):
        silent = self.write_samples("silent.wav", self.silence(1))
        sound = self.write_samples("sound.wav", np.concatenate([self.silence(1), self.tone(1)]))
        report = self.trim(inputs=[str(silent), str(sound)])
        self.assertEqual(report["processedInputs"], [str(sound)])
        self.assertEqual([item["path"] for item in report["skipped"]], [str(silent)])
        self.assertEqual(len(report["outputPaths"]), 1)

    def test_all_silent_files_raise_an_error(self):
        silent = self.write_samples("silent.wav", self.silence(1))
        with self.assertRaisesRegex(Exception, "No sustained audio"):
            self.trim(inputs=[str(silent)])

    def test_unreadable_file_reports_its_name_and_the_decoder_error(self):
        broken = self.root / "broken.mp3"
        broken.write_bytes(b"not audio" * 500)
        with self.assertRaisesRegex(RuntimeError, r"^broken\.mp3: (?!Command)"):
            self.trim(inputs=[str(broken)])

    def test_unreadable_file_does_not_prevent_trimming_the_next_file(self):
        broken = self.root / "broken.mp3"
        broken.write_bytes(b"not audio" * 500)
        sound = self.write_samples("sound.wav", np.concatenate([self.silence(0.2), self.tone(0.1)]))
        report = self.trim(inputs=[str(broken), str(sound)])
        self.assertEqual(report["processedInputs"], [str(sound)])
        self.assertEqual([item["path"] for item in report["skipped"]], [str(broken)])
        self.assertTrue(report["skipped"][0]["message"].startswith("broken.mp3: "))
        self.assertAlmostEqual(report["trimmed"][0]["headTrimmed"], 0.2, delta=0.02)
        self.assertTrue(Path(report["outputPaths"][0]).is_file())

    def test_failed_render_is_excluded_from_successful_results(self):
        first = self.write_samples("first.wav", self.tone(0.1))
        second = self.write_samples("second.wav", self.tone(0.1))
        request = {"inputs": [str(first), str(second)], "outputDir": str(self.root / "out")}
        self.enterContext(operation_context(OperationContext()))
        render = trim._render_output

        def fail_first(path, write):
            if path.name.startswith("first_"):
                raise subprocess.CalledProcessError(1, "ffmpeg", stderr="encoding failed")
            return render(path, write)

        with patch.object(trim, "_render_output", fail_first):
            report = trim.trim_audio(request)
        self.assertEqual(report["skipped"], [{"path": str(first), "message": "first.wav: encoding failed"}])
        self.assertEqual(report["processedInputs"], [str(second)])
        self.assertEqual([item["sourcePath"] for item in report["trimmed"]], [str(second)])
        self.assertEqual(report["outputPaths"], [report["trimmed"][0]["outputPath"]])
        with patch.object(trim, "_render_output", side_effect=OSError("write failed")):
            with self.assertRaisesRegex(RuntimeError, r"^first\.wav: write failed$"):
                trim.trim_audio(request)

    def test_large_batch_uses_four_workers_by_default(self):
        source = self.root / "sound.wav"
        request = {"inputs": [str(source)] * 4097, "outputDir": str(self.root / "out")}
        with (
            patch.object(trim, "_require_file", lambda value, label: source),
            patch.object(trim, "_channel_count", lambda path: 1),
            patch.object(trim, "_frame_db", lambda *args: (None, 1.0)),
            patch.object(trim, "_bounds", lambda *args: (0.0, 1.0)),
            patch.object(trim, "_available_path", lambda path: path),
            patch.object(trim, "_render_output", lambda path, write: path),
            patch.object(trim, "emit", lambda *args: None),
            patch.object(trim, "ThreadPoolExecutor", wraps=ThreadPoolExecutor) as pool,
        ):
            report = trim.trim_audio(request)
        self.assertEqual(report["succeeded"], 4097)
        self.assertEqual(pool.call_args_list, [call(max_workers=4), call(max_workers=4)])

    def test_concurrency_is_validated_before_paths(self):
        for value in (0, 17, 1.5):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "concurrency must be an integer between 1 and 16"):
                trim.trim_audio({"inputs": ["missing.wav"], "concurrency": value})

    def test_parallel_results_match_serial_in_input_order(self):
        broken = self.root / "broken.wav"
        broken.write_bytes(b"not audio")
        silent = self.write_samples("silent.wav", self.silence(0.2))
        sounds = [
            self.write_samples(name, np.concatenate([self.silence(head), self.tone(0.1), self.silence(0.1)]))
            for name, head in (("z.wav", 0.3), ("a.wav", 0.1), ("b.wav", 0.2))
        ]
        inputs = [str(path) for path in (sounds[0], silent, sounds[1], broken, sounds[2])]
        reports = [
            self.trim(inputs=inputs, concurrency=n, outputDir=str(self.root / f"out-{n}"))
            for n in (1, 4)
        ]
        expected = list(map(str, sounds))
        for report in reports:
            self.assertEqual(report["processedInputs"], expected)
            self.assertEqual([item["sourcePath"] for item in report["trimmed"]], expected)
            self.assertEqual([item["path"] for item in report["skipped"]], [str(silent), str(broken)])
            self.assertEqual(report["outputPaths"], [item["outputPath"] for item in report["trimmed"]])

        def segments(report):
            return [(Path(item["outputPath"]).name, item["start"], item["end"]) for item in report["trimmed"]]

        self.assertEqual(segments(reports[0]), segments(reports[1]))

    def test_cancel_stops_dispatch_in_either_phase(self):
        source = self.write_samples("sound.wav", self.tone(0.1))
        request = {"inputs": [str(source)] * 12, "outputDir": str(self.root / "out"), "concurrency": 4}
        for phase in ("analyzing_silence", "writing_segments"):
            def cancel(event, progress):
                if progress["phase"] == phase and progress["completed"] == 2:
                    raise OperationError("cancelled")

            with (
                self.subTest(phase=phase),
                patch.object(trim, "emit", side_effect=cancel) as emit,
                patch.object(trim, "_channel_count", return_value=1) as analyze,
                patch.object(trim, "_frame_db", return_value=(np.array([0.0] * 10), 0.1)),
                patch.object(trim, "_render_output", return_value=self.root / "out.wav") as render,
            ):
                with self.assertRaisesRegex(OperationError, "cancelled"):
                    trim.trim_audio(request)
                self.assertEqual(emit.call_args.args[1], {
                    "operation": "trim", "phase": phase, "completed": 2, "total": 12, "current": source.name,
                })
                if phase == "analyzing_silence":
                    self.assertLessEqual(analyze.call_count, 5)
                    render.assert_not_called()
                else:
                    self.assertLessEqual(render.call_count, 5)

    def test_streamed_levels_match_full_decode_across_chunks_and_partial_hop(self):
        source = self.write_samples("stereo.wav", self.tone(2.0135), self.tone(2.0135, 733))
        raw = subprocess.check_output([
            ffmpeg_path(), "-nostdin", "-loglevel", "error", "-i", str(source),
            "-map", "0:a:0", "-ac", "2", "-ar", str(trim.ANALYSIS_RATE), "-f", "f32le", "-",
        ])
        samples = np.frombuffer(raw, dtype="<f4").reshape(-1, 2)
        hop = trim.ANALYSIS_RATE // 1000
        starts = np.arange(0, len(samples), hop)
        self.assertGreater(len(starts), 2 * trim.ANALYSIS_CHUNK_FRAMES)
        self.assertNotEqual(len(samples) % hop, 0)
        power = np.add.reduceat(samples.astype(np.float64) ** 2, starts, axis=0)
        lengths = np.diff(np.append(starts, len(samples)))
        expected = 10.0 * np.log10(np.maximum((power / lengths[:, None]).max(axis=1), 1e-20))
        actual, duration = trim._frame_db(source, 1, 2)
        np.testing.assert_array_equal(actual.view(np.uint64), expected.view(np.uint64))
        self.assertEqual(duration, len(samples) / trim.ANALYSIS_RATE)

    def test_sound_reaching_the_end_is_kept_in_full(self):
        for seconds, hop in ((1.0075, 10), (1.09, 100), (0.05, 100)):
            with self.subTest(seconds=seconds, hop=hop):
                source = self.write_samples("full.wav", self.tone(seconds))
                item = self.trim(inputs=[str(source)], hopSize=hop)["trimmed"][0]
                self.assertEqual(item["start"], 0)
                self.assertAlmostEqual(item["end"], seconds, delta=0.0005)

    def test_opposite_phase_channels_are_not_treated_as_silence(self):
        left = np.concatenate([self.silence(1), self.tone(1), self.silence(1)])
        source = self.write_samples("phase.wav", left, -left)
        item = self.trim(inputs=[str(source)])["trimmed"][0]
        self.assertAlmostEqual(item["start"], 1, delta=0.02)
        self.assertAlmostEqual(item["end"], 2, delta=0.02)

    def test_high_frequency_tail_is_kept(self):
        source = self.write_samples("tail.wav", np.concatenate([self.tone(1), self.tone(1, 10000), self.silence(1)]))
        self.assertAlmostEqual(self.trim(inputs=[str(source)])["trimmed"][0]["end"], 2, delta=0.02)


if __name__ == "__main__":
    unittest.main()
