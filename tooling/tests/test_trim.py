"""Functional checks for the head/tail silence trimmer."""

from __future__ import annotations

import tempfile
import tomllib
import unittest
import wave
from pathlib import Path

import numpy as np

from pymss.operations import create_runtime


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
