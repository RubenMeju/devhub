"""Tests for series episode parsing and show grouping (Ocio tab)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.media_manager import (  # noqa: E402
    build_series_groups,
    parse_episode,
)


def _ep(path: str, root: str = "/shows") -> dict:
    return parse_episode(path, root)


class ParseEpisodeTests(unittest.TestCase):
    def test_sxxexx(self) -> None:
        r = _ep("/shows/friends/s01e01.mkv")
        self.assertEqual((r["show"], r["season"], r["episode"]), ("Friends", 1, 1))

    def test_nxn_with_episode_title(self) -> None:
        r = _ep("/shows/malcom/temp1/Malcolm 1x04 Vergüenza.BlurayRip.1080p.x265.mkv")
        self.assertEqual(r["show"], "Malcolm")
        self.assertEqual((r["season"], r["episode"]), (1, 4))
        self.assertEqual(r["episode_title"], "Vergüenza")

    def test_dashed_nxn(self) -> None:
        r = _ep("/shows/aida/temp1/Aida - 1x01 - Una nueva vida.mp4")
        self.assertEqual((r["show"], r["season"], r["episode"]), ("Aida", 1, 1))
        self.assertEqual(r["episode_title"], "Una nueva vida")

    def test_cap_absolute(self) -> None:
        r = _ep("/shows/house/T1/House - Temporada 1 [HDTV][Cap.113][Castellano].avi", "/shows/house")
        self.assertEqual(r["show"], "House")
        self.assertEqual((r["season"], r["episode"]), (1, 13))

    def test_cap_short_uses_folder_season(self) -> None:
        r = _ep(
            "/shows/aida/temp10/2019-05-03_Danny_Aida - Temporada 10 - Cap 23_2008210902822142.mp4",
            "/shows/aida",
        )
        self.assertEqual(r["show"], "Aida")
        self.assertEqual((r["season"], r["episode"]), (10, 23))

    def test_glued_nxn(self) -> None:
        r = _ep("/shows/aida/temp9/aida9x32.mp4", "/shows/aida")
        self.assertEqual((r["show"], r["season"], r["episode"]), ("Aida", 9, 32))

    def test_compact_code_uses_folder_show(self) -> None:
        r = _ep("/shows/Fuller House - Temporada 1/FH113 [www.newpct1.com].avi", "/shows")
        self.assertEqual(r["show"], "Fuller House")
        self.assertEqual((r["season"], r["episode"]), (1, 13))

    def test_short_code_prefix_uses_folder_show(self) -> None:
        # "SOA 7x01" season-pack shorthand inside the show folder: the
        # folder name wins, otherwise T7 splits into a phantom "SOA"
        # series apart from T1-T6 of the same show.
        r = _ep(
            "/shows/Hijos de la anarquía/T7/SOA 7x01 [Mega Descargas].mp4",
            "/shows",
        )
        self.assertEqual(r["show"], "Hijos de la anarquía")
        self.assertEqual(r["show_key"], "sonsofanarchy")
        self.assertEqual((r["season"], r["episode"]), (7, 1))

    def test_short_code_prefix_without_folder_show_keeps_filename(self) -> None:
        # No usable folder show name (season-only / 1-char folders):
        # the filename candidate is kept as before.
        r = _ep("/shows/x/T7/SOA 7x01.mkv", "/shows")
        self.assertEqual(r["show"], "SOA")
        self.assertEqual((r["season"], r["episode"]), (7, 1))

    def test_short_code_and_named_episodes_group_as_one_show(self) -> None:
        paths = [
            "/shows/Hijos de la anarquía/T1/"
            "Sons of Anarchy (Hijos de la Anarquía) 1x01 Piloto.avi",
            "/shows/Hijos de la anarquía/T7/SOA 7x01 [Mega Descargas].mp4",
            "/shows/Hijos de la anarquía/T7/SOA 7x02 [Mega Descargas].mp4",
        ]
        eps = []
        for path in paths:
            parsed = _ep(path, "/shows")
            eps.append(
                {
                    "id": path,
                    "path": path,
                    "title": parsed["show"],
                    "kind": "series",
                    "folder": "",
                    "poster": None,
                    "year": None,
                    "show": parsed["show"],
                    "show_key": parsed["show_key"],
                    "season": parsed["season"],
                    "episode": parsed["episode"],
                    "episode_title": parsed["episode_title"],
                    "episode_label": "",
                }
            )
        groups = build_series_groups(eps)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["show_key"], "sonsofanarchy")
        self.assertEqual(sorted(groups[0]["seasons"].keys()), [1, 7])
        self.assertEqual(groups[0]["episode_count"], 3)

    def test_bare_number(self) -> None:
        r = _ep("/shows/cosas de gemelas/Cosas de gemelas - 01 La nueva canguro.avi", "/shows")
        self.assertEqual(r["show"], "Cosas de gemelas")
        self.assertEqual(r["episode"], 1)
        self.assertEqual(r["episode_title"], "La nueva canguro")

    def test_quality_embedded_cap(self) -> None:
        r = _ep("/shows/friends/Temp7/Friends720p701 [www.newpct.com].mkv", "/shows/friends")
        self.assertEqual((r["show"], r["season"], r["episode"]), ("Friends", 7, 1))

    def test_uploader_tags_dropped(self) -> None:
        # "X-Men 3" is a sequel number, not an episode: it stays in the show.
        r = _ep("/shows/x/X-Men 3 [HDRip][Ash][XviD].avi", "/shows")
        self.assertEqual(r["show"], "X Men 3")
        self.assertIsNone(r["season"])
        self.assertIsNone(r["episode"])

    def test_show_with_trailing_number_stays(self) -> None:
        r = _ep("/shows/t/The Big Bang Theory 01.avi", "/shows")
        self.assertEqual(r["show"], "The Big Bang Theory")
        self.assertEqual(r["episode"], 1)

    def test_track_prefix_stripped(self) -> None:
        r = _ep("/shows/c/04 Cosas.de.casa.-.8x04.-.Convivencias.mkv", "/shows")
        self.assertEqual(r["show"], "Cosas de casa")
        self.assertEqual((r["season"], r["episode"]), (8, 4))

    def test_trailing_number_rules(self) -> None:
        # Leading zero -> episode number.
        r = _ep("/shows/t/The Big Bang Theory 01.avi", "/shows/t")
        self.assertEqual(r["show"], "The Big Bang Theory")
        self.assertEqual(r["episode"], 1)
        # No leading zero -> sequel number, stays in the show name.
        r = _ep("/shows/x/X-Men 3 [HDRip].avi", "/shows")
        self.assertEqual(r["show"], "X Men 3")
        self.assertIsNone(r["episode"])


class BuildGroupsTests(unittest.TestCase):
    @staticmethod
    def _item(show: str, season: int, episode: int, path: str) -> dict:
        from core.media_manager import show_key

        return {
            "id": path,
            "path": path,
            "title": show,
            "kind": "series",
            "folder": "",
            "poster": None,
            "year": None,
            "show": show,
            "show_key": show_key(show),
            "season": season,
            "episode": episode,
            "episode_title": "",
            "episode_label": f"S{season:02d}E{episode:02d}",
        }

    def test_article_variants_merge(self) -> None:
        eps = [
            self._item("Big Bang", 1, 1, "/x/a.avi"),
            self._item("The Big Bang Theory", 1, 2, "/x/b.avi"),
        ]
        groups = build_series_groups(eps)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["episode_count"], 2)
        self.assertEqual(sorted(groups[0]["seasons"].keys()), [1])

    def test_different_shows_stay_apart(self) -> None:
        eps = [
            self._item("House", 1, 1, "/x/a.avi"),
            self._item("Fuller House", 1, 1, "/x/b.avi"),
        ]
        groups = build_series_groups(eps)
        self.assertEqual(len(groups), 2)


class ScanKindTests(unittest.TestCase):
    """kind forzado inválido no vuelca películas a series (autodetecta)."""

    def _scan(self, kind) -> tuple[list, list]:
        import tempfile

        from core.media_manager import MediaManager

        tmp = Path(tempfile.mkdtemp(prefix="dh-kind-"))
        for name in ("Matrix (1999).mkv", "Se7en.1995.1080p.mkv"):
            (tmp / name).write_bytes(b"\x00")
        return MediaManager().scan_folder(str(tmp), kind=kind)

    def test_plural_movies_falls_back_to_autodetect(self) -> None:
        movies, series = self._scan("movies")
        self.assertEqual(len(movies), 2)
        self.assertEqual(series, [])

    def test_empty_kind_falls_back_to_autodetect(self) -> None:
        movies, series = self._scan("")
        self.assertEqual(len(movies), 2)
        self.assertEqual(series, [])

    def test_valid_kinds_unchanged(self) -> None:
        movies, series = self._scan("movie")
        self.assertEqual(len(movies), 2)
        self.assertEqual(series, [])
        movies, series = self._scan("series")
        self.assertEqual(movies, [])
        self.assertEqual(len(series), 2)


if __name__ == "__main__":
    unittest.main()
