"""Tests del colector de unidades (core/drives_info.py).

Todo con particiones/uso/etiquetas inyectados: sin psutil real,
sin discos reales, sin red.
"""

from __future__ import annotations

import sys
import unittest
from collections import namedtuple
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.drives_info import (  # noqa: E402
    DriveInfo,
    collect_drives,
    display_name,
    usage_text,
)

Part = namedtuple("Part", ["device", "mountpoint", "fstype", "opts"])
Usage = namedtuple("Usage", ["total", "used", "free"])


def _parts(items):
    return [Part(d, m, f, o) for d, m, f, o in items]


class CollectTests(unittest.TestCase):
    def test_keeps_legitimate_varied_fstypes(self) -> None:
        parts = _parts([
            ("/dev/sda2", "/", "ext4", "rw"),
            ("/dev/sda1", "/home", "btrfs", "rw"),
            ("/dev/sdb1", "/media/usb", "vfat", "rw"),
            ("D:", "D:\\", "NTFS", "rw"),
        ])
        usage = Usage(100 * 1024**3, 40 * 1024**3, 60 * 1024**3)
        drives = collect_drives(
            partitions_fn=lambda all=False: parts,
            usage_fn=lambda mount: usage,
            label_fn=lambda d, m: None,
        )
        self.assertEqual(len(drives), 4)
        root = next(d for d in drives if d.mount == "/")
        self.assertTrue(root.available)
        self.assertEqual(root.total, 100 * 1024**3)
        self.assertAlmostEqual(root.percent or 0.0, 40.0)

    def test_filters_virtual_and_irrelevant(self) -> None:
        parts = _parts([
            ("/dev/sda2", "/", "ext4", "rw"),
            ("tmpfs", "/run", "tmpfs", "rw"),
            ("proc", "/proc", "proc", "rw"),
            ("sysfs", "/sys", "sysfs", "rw"),
            ("/dev/loop0", "/snap/core/1", "squashfs", "ro"),
            ("overlay", "/var/lib/docker/overlay2/x", "overlay", "rw"),
            ("cgroup2", "/sys/fs/cgroup", "cgroup2", "rw"),
            ("udev", "/dev", "devtmpfs", "rw"),
            ("none", "/real", "", "rw"),  # fstype vacío en Linux: pseudo
        ])
        usage = Usage(10 * 1024**3, 1 * 1024**3, 9 * 1024**3)
        # Fixture de particiones Linux: fijar la plataforma para que el
        # filtro no conserve el fstype vacío (válido en Windows).
        with mock.patch("core.drives_info._is_windows", return_value=False):
            drives = collect_drives(
                partitions_fn=lambda all=False: parts,
                usage_fn=lambda mount: usage,
                label_fn=lambda d, m: None,
            )
        mounts = [d.mount for d in drives]
        self.assertEqual(mounts, ["/"])

    def test_permission_error_marks_unavailable(self) -> None:
        parts = _parts([
            ("/dev/sda2", "/", "ext4", "rw"),
            ("/dev/sdb1", "/media/usb", "exfat", "rw"),
        ])

        def usage_fn(mount):
            if mount == "/media/usb":
                raise PermissionError("denegado")
            return Usage(10 * 1024**3, 2 * 1024**3, 8 * 1024**3)

        drives = collect_drives(
            partitions_fn=lambda all=False: parts,
            usage_fn=usage_fn,
            label_fn=lambda d, m: None,
        )
        self.assertEqual(len(drives), 2)
        usb = next(d for d in drives if d.mount == "/media/usb")
        self.assertFalse(usb.available)
        self.assertIsNone(usb.total)
        self.assertIsNone(usb.percent)
        self.assertTrue(usb.error)

    def test_disappearing_drive_between_calls(self) -> None:
        parts = _parts([("/dev/sdb1", "/media/usb", "exfat", "rw")])

        def usage_fn(mount):
            raise OSError("Stale file handle")

        drives = collect_drives(
            partitions_fn=lambda all=False: parts,
            usage_fn=usage_fn,
            label_fn=lambda d, m: None,
        )
        self.assertEqual(len(drives), 1)
        self.assertFalse(drives[0].available)

    def test_percent_clamped_and_zero_total_safe(self) -> None:
        parts = _parts([("/dev/sda2", "/", "ext4", "rw")])
        drives = collect_drives(
            partitions_fn=lambda all=False: parts,
            usage_fn=lambda mount: Usage(0, 0, 0),
            label_fn=lambda d, m: None,
        )
        self.assertEqual(len(drives), 1)
        self.assertFalse(drives[0].available)
        self.assertIsNone(drives[0].percent)

    def test_global_partitions_failure_returns_empty(self) -> None:
        def boom(all=False):
            raise RuntimeError("psutil caído")

        self.assertEqual(
            collect_drives(
                partitions_fn=boom,
                usage_fn=lambda m: Usage(1, 0, 1),
                label_fn=lambda d, m: None,
            ),
            [],
        )

    def test_missing_label_stays_none(self) -> None:
        parts = _parts([("/dev/sda2", "/", "ext4", "rw")])
        drives = collect_drives(
            partitions_fn=lambda all=False: parts,
            usage_fn=lambda m: Usage(10, 4, 6),
            label_fn=lambda d, m: None,
        )
        self.assertIsNone(drives[0].label)
        self.assertEqual(display_name(drives[0]), "/dev/sda2")

    def test_label_used_when_present(self) -> None:
        parts = _parts([("/dev/sdb1", "/media/usb", "vfat", "rw")])
        drives = collect_drives(
            partitions_fn=lambda all=False: parts,
            usage_fn=lambda m: Usage(10, 4, 6),
            label_fn=lambda d, m: "MIUSB",
        )
        self.assertEqual(drives[0].label, "MIUSB")
        self.assertEqual(display_name(drives[0]), "MIUSB")

    def test_label_fn_failure_does_not_break(self) -> None:
        parts = _parts([("/dev/sda2", "/", "ext4", "rw")])

        def bad_label(d, m):
            raise RuntimeError("ctypes caído")

        drives = collect_drives(
            partitions_fn=lambda all=False: parts,
            usage_fn=lambda m: Usage(10, 4, 6),
            label_fn=bad_label,
        )
        self.assertIsNone(drives[0].label)
        self.assertTrue(drives[0].available)

    def test_windows_empty_optical_skipped(self) -> None:
        from unittest import mock

        parts = _parts([
            ("C:\\", "C:\\", "NTFS", "rw"),
            ("D:\\", "D:\\", "CDFS", "cdrom"),
        ])

        def usage_fn(mount):
            if mount == "D:\\":
                raise OSError("Sin medio")
            return Usage(50 * 1024**3, 10 * 1024**3, 40 * 1024**3)

        with mock.patch("core.drives_info._is_windows", return_value=True):
            drives = collect_drives(
                partitions_fn=lambda all=False: parts,
                usage_fn=usage_fn,
                label_fn=lambda d, m: None,
            )
        mounts = [d.mount for d in drives]
        self.assertIn("C:\\", mounts)
        self.assertNotIn("D:\\", mounts)


class FormatTests(unittest.TestCase):
    def test_usage_text_known(self) -> None:
        drive = DriveInfo(
            device="/dev/sda2",
            mount="/",
            fstype="ext4",
            total=100 * 1024**3,
            used=45 * 1024**3,
            free=55 * 1024**3,
            percent=45.0,
        )
        text = usage_text(drive)
        self.assertIn("GB", text)
        self.assertIn("45%", text)

    def test_usage_text_unknown_shows_dash(self) -> None:
        drive = DriveInfo(device="x", mount="/media/usb", fstype="exfat",
                          available=False)
        self.assertEqual(usage_text(drive), "—")
        self.assertEqual(display_name(DriveInfo(device="", mount="/m", fstype="")),
                         "/m")

    def test_from_dict_roundtrip(self) -> None:
        original = DriveInfo(
            device="/dev/sda2", mount="/", fstype="ext4",
            label="disco", total=100, used=40, free=60,
            percent=40.0, available=True, removable=False,
        )
        clone = DriveInfo.from_dict(original.to_dict())
        self.assertEqual(clone, original)

    def test_from_dict_invalid_percent_safe(self) -> None:
        clone = DriveInfo.from_dict(
            {"device": "d", "mount": "m", "percent": "no-num",
             "total": "x", "available": True}
        )
        self.assertIsNone(clone.percent)
        self.assertIsNone(clone.total)


if __name__ == "__main__":
    unittest.main()
