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

    def test_auto_threshold_when_threshold_is_null(self):
        report = self.trim(threshold=None)
        self.assertEqual(report["succeeded"], 1)
        self.assertLess(report["trimmed"][0]["duration"], 1.6)


if __name__ == "__main__":
    unittest.main()
