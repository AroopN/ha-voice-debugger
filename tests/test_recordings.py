import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
import wave

from voice_debugger import recordings


DEVICE_ID = "93bc256171ae835d110bb367132039ec"


class RecordingTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "recordings"
        self.root.mkdir()

    def write_wav(self, relative, *, age=30, frames=20, rate=16000):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(rate)
            handle.writeframes(b"\0\0" * frames)
        modified = time.time() - age
        os.utime(path, (modified, modified))
        return path

    def test_original_audio_grouped_and_sorted(self):
        command = self.write_wav(f"{DEVICE_ID}/English Local/910/01_stt-stt.whisper.wav", age=5)
        self.write_wav(f"{DEVICE_ID}/English Local/910/00_wake-wake_word.openwakeword.wav", age=7)
        self.write_wav("Default/920/01_stt-cloud.wav", age=10)

        by_device, without_device = recordings.scan(self.root)
        self.assertEqual((by_device.pipeline, by_device.device_id), ("English Local", DEVICE_ID))
        self.assertEqual((without_device.pipeline, without_device.device_id), ("Default", None))
        self.assertEqual([clip.stage for clip in by_device.clips], ["wake", "stt"])
        self.assertEqual(by_device.clips[1].label, "stt.whisper")
        self.assertNotIn(DEVICE_ID, by_device.id)
        self.assertEqual(by_device.id, recordings.scan(self.root)[0].id)
        with recordings.open_clip(self.root, by_device.clips[1]) as received:
            self.assertEqual(received.read(), command.read_bytes())

    def test_missing_truncated_empty_changed_format_or_out_of_layout(self):
        self.assertEqual(recordings.scan(self.root / "missing"), [])
        truncated = self.write_wav("Default/123/01_stt-cloud.wav")
        truncated.write_bytes(truncated.read_bytes()[:-2])
        self.write_wav("Default/456/01_stt-cloud.wav", frames=0)
        self.write_wav("Default/789/01_stt-cloud.wav", rate=48000)
        self.write_wav("Unexpected/Default/101112/01_stt-cloud.wav")
        self.write_wav("Default/not-a-run/01_stt-cloud.wav")
        self.write_wav("Default/987/random.wav")
        self.assertEqual(recordings.scan(self.root), [])

    def test_directory_and_recording_symlinks_are_ignored(self):
        outside = self.write_wav("Default/100/01_stt-cloud.wav")
        outside.rename(self.base / "outside.wav")
        outside.symlink_to(self.base / "outside.wav")
        foreign_pipeline = self.base / "different-pipeline"
        foreign_pipeline.mkdir()
        (self.root / "Symlink pipeline").symlink_to(foreign_pipeline, target_is_directory=True)
        tracked = self.write_wav("Default/200/01_stt-cloud.wav")
        run = recordings.scan(self.root)[0]
        tracked.parent.rename(foreign_pipeline / "200")
        tracked.parent.symlink_to(foreign_pipeline / "200", target_is_directory=True)

        self.assertEqual(recordings.scan(self.root), [])
        with self.assertRaises(OSError):
            recordings.open_clip(self.root, run.clips[0])
        with self.assertRaises(OSError):
            recordings.delete_recording(self.root, run)
        self.assertTrue((foreign_pipeline / "200" / tracked.name).exists())

    def test_replaced_wav_is_not_served_or_deleted_using_a_stale_handle(self):
        path = self.write_wav("Default/100/01_stt-cloud.wav")
        run = recordings.scan(self.root)[0]
        path.unlink()
        self.write_wav("Default/100/01_stt-cloud.wav", frames=40)

        with self.assertRaises(FileNotFoundError):
            recordings.open_clip(self.root, run.clips[0])
        with self.assertRaises(PermissionError):
            recordings.delete_recording(self.root, run)
        self.assertTrue(path.exists())

    def test_delete_does_not_touch_recent_or_mixed_runs(self):
        recent = self.write_wav("Default/100/01_stt-cloud.wav", age=0)
        mixed = self.write_wav("Default/200/01_stt-cloud.wav")
        unrelated = mixed.with_name("personal.txt")
        unrelated.touch()
        remove = self.write_wav("Default/300/01_stt-cloud.wav", age=60)
        self.write_wav("Default/300/00_wake-wake_word.openwakeword.wav", age=62)
        active, with_unrelated_file, clean = recordings.scan(self.root)

        with self.assertRaises(PermissionError):
            recordings.delete_recording(self.root, active)
        with self.assertRaises(PermissionError):
            recordings.delete_recording(self.root, with_unrelated_file)
        recordings.delete_recording(self.root, clean)

        self.assertTrue(recent.is_file())
        self.assertTrue(mixed.is_file())
        self.assertTrue(unrelated.is_file())
        self.assertFalse(remove.parent.exists())


if __name__ == "__main__":
    unittest.main()
