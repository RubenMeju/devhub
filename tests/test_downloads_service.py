"""Tests dedicados de core/downloads_service (Fase 3, auditoría 2026-12).

Complementan a CopyServiceTests de test_ocio_shutdown (cancelación,
colisión básica y cancelación de serie ya cubiertas allí): aquí van los
filtros de exclusión, nombres únicos/saneados, planificación de series,
errores públicos de copia y el borrado seguro de originales. Sin Qt;
solo temporales ficticios.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.downloads_service import (  # noqa: E402
    CopyCancelled,
    DownloadsError,
    copy_series_to_library,
    copy_to_library,
    delete_copied_sources,
    is_excluded_download,
    is_incomplete_download,
    plan_series_copy,
    resolve_unique_dest,
    sanitize_folder_name,
)


class IncompleteDownloadTests(unittest.TestCase):
    def test_suffixes_case_insensitive(self) -> None:
        for name in ("pelicula.mkv.part", "PELI.MKV.TMP", "a.mkv.!ut", "b.bc!"):
            self.assertTrue(is_incomplete_download(name), name)
        for name in ("pelicula.mkv", "part.mkv", "tmp", ""):
            self.assertFalse(is_incomplete_download(name), name)


class ExclusionFilterTests(unittest.TestCase):
    def test_junk_stem_by_position(self) -> None:
        # Último token junk o sample inicial con resto-release: fuera.
        self.assertTrue(is_excluded_download("Pelicula Trailer.mkv"))
        self.assertTrue(is_excluded_download("Sample 2024.mkv"))
        self.assertTrue(is_excluded_download("Sample.mkv"))
        # «Trailer Park Boys» sobrevive: el resto no parece release.
        self.assertFalse(is_excluded_download("Trailer Park Boys S01E01.mkv"))
        # Película normal y títulos con tokens centrales inocentes.
        self.assertFalse(is_excluded_download("La Pelicula 2024 1080p.mkv"))

    def test_guide_stems(self) -> None:
        self.assertTrue(is_excluded_download("GuidePunch.webm"))
        self.assertTrue(is_excluded_download("Guide Punch.mkv"))
        # «Guide.1965.BluRay» parece release (año + marca): sobrevive.
        self.assertFalse(is_excluded_download("Guide.1965.BluRay.mkv"))

    def test_game_tags_by_scene_group(self) -> None:
        self.assertTrue(is_excluded_download("Juego SKIDROW.mkv"))
        self.assertTrue(is_excluded_download("Juego [DLC].mkv"))
        # Grupo corto solo en posición de grupo, no dentro de un título.
        self.assertTrue(is_excluded_download("Pelicula GOG.mkv"))
        self.assertFalse(is_excluded_download("Gogol.2024.mkv"))

    def test_junk_and_game_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for sub in ("Sample", "DLC", "Extras"):
                folder = root / sub
                folder.mkdir()
                self.assertTrue(is_excluded_download(folder / "clip.mkv"), sub)
            ok_dir = root / "Peliculas"
            ok_dir.mkdir()
            self.assertFalse(is_excluded_download(ok_dir / "clip.mkv"))

    def test_game_sibling_artifacts_only_within_roots(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game_dir = root / "descarga"
            game_dir.mkdir()
            (game_dir / "setup.exe").write_bytes(b"x")
            video = game_dir / "video.mkv"
            video.write_bytes(b"x")
            # Con raíces: el setup.exe hermano delata el juego.
            self.assertTrue(is_excluded_download(video, roots=[root]))
            # Sin raíces no se comprueban hermanos (vídeo limpio).
            self.assertFalse(is_excluded_download(video))
            # Fuera de las raíces declaradas no se aplica el filtro.
            other = root / "otra"
            other.mkdir()
            outside = other / "video.mkv"
            outside.write_bytes(b"x")
            self.assertFalse(is_excluded_download(outside, roots=[root]))

    def test_incomplete_extension_excluded(self) -> None:
        self.assertTrue(is_excluded_download("pelicula.mkv.part"))


class NamingTests(unittest.TestCase):
    def test_resolve_unique_dest_chain(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            self.assertEqual(resolve_unique_dest(dest, "video.mkv").name, "video.mkv")
            (dest / "video.mkv").write_bytes(b"x")
            (dest / "video (1).mkv").write_bytes(b"x")
            self.assertEqual(resolve_unique_dest(dest, "video.mkv").name, "video (2).mkv")
            self.assertEqual(resolve_unique_dest(dest, "sin-extension").name, "sin-extension")

    def test_sanitize_folder_name(self) -> None:
        self.assertEqual(sanitize_folder_name('A/B:C"D'), "ABCD")
        self.assertEqual(sanitize_folder_name("  Muchos   espacios  "), "Muchos espacios")
        self.assertEqual(sanitize_folder_name("..."), "Sin título")
        self.assertEqual(sanitize_folder_name(""), "Sin título")
        self.assertEqual(sanitize_folder_name(None), "Sin título")  # type: ignore[arg-type]
        self.assertEqual(sanitize_folder_name("..."), "Sin título")
        long_name = "a" * 200
        self.assertEqual(len(sanitize_folder_name(long_name)), 120)
        self.assertEqual(sanitize_folder_name(" ", fallback="Serie"), "Serie")


class PlanSeriesCopyTests(unittest.TestCase):
    def test_plan_sorts_and_defaults_season(self) -> None:
        episodes = [
            {"path": "/d/Serie S02E01.mkv", "season": 2},
            {"path": "/d/Serie S01E02.mkv", "season": 1},
            {"path": "/d/Serie S01E01.mkv"},
            {"path": "/d/Serie S01E03.mkv", "season": "basura"},
            {"path": "/d/Serie S01E04.mkv", "season": -3},
            "no-es-dict",
            {"season": 1},
            {"path": ""},
        ]
        show, planned = plan_series_copy("Mi: Serie?", episodes)
        self.assertEqual(show, "Mi Serie")
        rels = [rel for _src, rel in planned]
        self.assertEqual(
            rels,
            [
                "Mi Serie/T1/Serie S01E01.mkv",
                "Mi Serie/T1/Serie S01E02.mkv",
                "Mi Serie/T1/Serie S01E03.mkv",
                "Mi Serie/T1/Serie S01E04.mkv",
                "Mi Serie/T2/Serie S02E01.mkv",
            ],
        )

    def test_plan_empty(self) -> None:
        show, planned = plan_series_copy("Serie", [])
        self.assertEqual(planned, [])
        self.assertEqual(show, "Serie")


class CopyToLibraryErrorTests(unittest.TestCase):
    def test_missing_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(DownloadsError) as ctx:
                copy_to_library(Path(tmp) / "nope.mkv", Path(tmp) / "dest")
            self.assertIn("ya no existe", str(ctx.exception))

    def test_incomplete_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "peli.mkv.part"
            src.write_bytes(b"x")
            with self.assertRaises(DownloadsError) as ctx:
                copy_to_library(src, Path(tmp) / "dest")
            self.assertIn("aún se está descargando", str(ctx.exception))

    def test_dest_is_a_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "peli.mkv"
            src.write_bytes(b"x")
            dest_file = root / "destino"
            dest_file.write_bytes(b"x")
            with self.assertRaises(DownloadsError):
                copy_to_library(src, dest_file)

    def test_already_in_dest_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "peli.mkv"
            src.write_bytes(b"x")
            with self.assertRaises(DownloadsError) as ctx:
                copy_to_library(src, root)
            self.assertIn("ya está en esa carpeta", str(ctx.exception))

    def test_cancelled_before_start_leaves_no_dest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "peli.mkv"
            src.write_bytes(b"x")
            dest_dir = root / "destino"
            with self.assertRaises(CopyCancelled):
                copy_to_library(src, dest_dir, is_cancelled=lambda: True)
            self.assertFalse((dest_dir / "peli.mkv").exists())

    def test_progress_callback_error_is_swallowed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "peli.mkv"
            src.write_bytes(b"contenido")

            def boom(_done: int, _total: int) -> None:
                raise RuntimeError("callback roto")

            dest = copy_to_library(src, root / "destino", on_progress=boom)
            self.assertEqual(dest.read_bytes(), b"contenido")


class CopySeriesErrorTests(unittest.TestCase):
    def test_no_episodes_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(DownloadsError):
                copy_series_to_library("Serie", [], Path(tmp) / "series")

    def test_root_is_a_file_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root_file = Path(tmp) / "series"
            root_file.write_bytes(b"x")
            src = Path(tmp) / "S01E01.mkv"
            src.write_bytes(b"x")
            with self.assertRaises(DownloadsError):
                copy_series_to_library("Serie", [{"path": str(src), "season": 1}], root_file)

    def test_missing_episode_raises_with_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(DownloadsError) as ctx:
                copy_series_to_library(
                    "Serie",
                    [{"path": str(Path(tmp) / "fantasma.mkv"), "season": 1}],
                    Path(tmp) / "series",
                )
            self.assertIn("ya no existe", str(ctx.exception))

    def test_incomplete_episode_is_reported_and_others_copy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            downloads = root / "dl"
            downloads.mkdir()
            good = downloads / "S01E01.mkv"
            bad = downloads / "S01E02.mkv.part"
            good.write_bytes(b"uno")
            bad.write_bytes(b"dos")
            payload = copy_series_to_library(
                "Serie",
                [{"path": str(good), "season": 1}, {"path": str(bad), "season": 1}],
                root / "series",
            )
            self.assertEqual(len(payload["copied"]), 1)
            self.assertTrue(any("descargando" in e for e in payload["errors"]))
            self.assertTrue(payload["dest_show_dir"].endswith("Serie"))
            self.assertFalse(payload["cancelled"])


class DeleteCopiedSourcesTests(unittest.TestCase):
    def test_deletes_only_within_roots(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inside = root / "dl" / "video.mkv"
            inside.parent.mkdir(parents=True)
            inside.write_bytes(b"x")
            outside = root / "otro" / "video.mkv"
            outside.parent.mkdir(parents=True)
            outside.write_bytes(b"x")
            report = delete_copied_sources([str(inside), str(outside)], [root / "dl"])
            self.assertFalse(inside.exists())
            self.assertTrue(outside.exists())
            self.assertEqual(len(report["deleted"]), 1)
            self.assertTrue(any("fuera" in e for e in report["errors"]))

    def test_missing_source_is_skipped_silently(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = delete_copied_sources([str(Path(tmp) / "nope.mkv")], [tmp])
            self.assertEqual(report["deleted"], [])
            self.assertEqual(report["errors"], [])

    def test_remove_empty_parents_stops_at_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dl = root / "dl"
            deep = dl / "a" / "b"
            deep.mkdir(parents=True)
            video = deep / "video.mkv"
            video.write_bytes(b"x")
            keep = dl / "sister.txt"
            keep.write_bytes(b"x")
            report = delete_copied_sources([str(video)], [dl], remove_empty_parents=True)
            self.assertFalse(video.exists())
            self.assertFalse(deep.exists())
            self.assertFalse((dl / "a").exists())
            self.assertTrue(dl.is_dir())
            self.assertTrue(keep.exists())
            self.assertEqual(len(report["removed_dirs"]), 2)


class EdgeCaseTests(unittest.TestCase):
    def test_is_incomplete_never_raises(self) -> None:
        class BadStr:
            def __str__(self) -> str:
                raise RuntimeError("boom")

        self.assertFalse(is_incomplete_download(BadStr()))  # type: ignore[arg-type]

    def test_raising_cancel_callback_does_not_cancel(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "peli.mkv"
            src.write_bytes(b"x")

            def boom() -> bool:
                raise RuntimeError("callback roto")

            dest = copy_to_library(src, root / "destino", is_cancelled=boom)
            self.assertTrue(dest.is_file())

    def test_resolve_unique_dest_exhaustion(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            (dest / "video.mkv").write_bytes(b"x")
            with mock.patch.object(Path, "exists", return_value=True):
                with self.assertRaises(DownloadsError):
                    resolve_unique_dest(dest, "video.mkv")


class MoveToLibraryTests(unittest.TestCase):
    def test_move_basic_and_collision_renames(self) -> None:
        from core.downloads_service import move_to_library

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_dir = root / "Descargas"
            src_dir.mkdir()
            dest_dir = root / "Peliculas"
            src = src_dir / "peli.mkv"
            src.write_bytes(b"datos")
            final = move_to_library(src, dest_dir)
            self.assertEqual(final, dest_dir / "peli.mkv")
            self.assertTrue(final.is_file())
            self.assertFalse(src.exists())
            # Colisión: genera nombre único sin sobrescribir.
            src2 = src_dir / "peli.mkv"
            src2.write_bytes(b"otros")
            final2 = move_to_library(src2, dest_dir)
            self.assertNotEqual(final2, final)
            self.assertTrue(final2.is_file())
            self.assertEqual(final.read_bytes(), b"datos")

    def test_move_same_folder_and_missing_raise(self) -> None:
        from core.downloads_service import DownloadsError, move_to_library

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "peli.mkv"
            src.write_bytes(b"x")
            with self.assertRaises(DownloadsError):
                move_to_library(src, root)
            with self.assertRaises(DownloadsError):
                move_to_library(root / "nope.mkv", root / "destino")
            self.assertTrue(src.is_file())

    def test_move_failure_cleans_partial_and_keeps_source(self) -> None:
        import core.downloads_service as ds

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "Descargas" / "peli.mkv"
            src.parent.mkdir()
            src.write_bytes(b"datos originales")
            dest_dir = root / "Peliculas"
            dest_dir.mkdir()

            def failing_stage(_source, dest, *, same_fs=False):  # type: ignore[no-untyped-def]
                Path(dest).write_bytes(b"parcial")
                raise OSError(28, "No space left on device")

            with mock.patch.object(ds, "_stage_for_move", side_effect=failing_stage):
                with self.assertRaises(ds.DownloadsError):
                    ds.move_to_library(src, dest_dir)
            self.assertTrue(src.is_file())
            self.assertEqual(src.read_bytes(), b"datos originales")
            self.assertEqual(list(dest_dir.iterdir()), [])

    def test_move_wraps_shutil_error(self) -> None:
        import core.downloads_service as ds

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "peli.mkv"
            src.write_bytes(b"x")
            dest_dir = root / "Peliculas"
            dest_dir.mkdir()
            with mock.patch.object(ds, "_stage_for_move", side_effect=shutil.Error("fallo raro")):
                with self.assertRaises(ds.DownloadsError):
                    ds.move_to_library(src, dest_dir)
            self.assertTrue(src.is_file())
            self.assertEqual(list(dest_dir.iterdir()), [])

    def test_move_publish_failure_keeps_original_intact(self) -> None:
        """Fallo al publicar el temporal (p. ej. cruce de FS): el origen
        no se ha borrado y no queda nada en el destino ni temporales."""
        import core.downloads_service as ds

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "Descargas" / "peli.mkv"
            src.parent.mkdir()
            src.write_bytes(b"datos originales")
            dest_dir = root / "Peliculas"
            dest_dir.mkdir()
            # Simular FS sin hardlinks (cruce de FS): copy2 al temporal y
            # publicación final fallida (link y replace fallan).
            real_copy2 = shutil.copy2

            def staged_copy(source, dest, *, same_fs=False):  # type: ignore[no-untyped-def]
                # Forzar la rama de copia aunque el tmpdir sea el mismo FS.
                real_copy2(str(source), str(dest))

            with (
                mock.patch.object(ds, "_stage_for_move", side_effect=staged_copy),
                mock.patch.object(ds.os, "link", side_effect=OSError(1, "sin enlaces")),
                mock.patch.object(ds.os, "replace", side_effect=OSError(28, "sin espacio")),
            ):
                with self.assertRaises(ds.DownloadsError):
                    ds.move_to_library(src, dest_dir)
            self.assertTrue(src.is_file())
            self.assertEqual(src.read_bytes(), b"datos originales")
            self.assertEqual(list(dest_dir.iterdir()), [])

    def test_move_preserves_mode_on_posix(self) -> None:
        from core.downloads_service import move_to_library

        if os.name != "posix":
            self.skipTest("permisos POSIX")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "peli.mkv"
            src.write_bytes(b"x")
            os.chmod(src, 0o600)
            dest_dir = root / "Peliculas"
            final = move_to_library(src, dest_dir)
            self.assertEqual(final.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
