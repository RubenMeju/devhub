"""Tests for release-filename -> clean title parsing (Ocio tab)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.media_manager import (  # noqa: E402
    clean_title,
    extract_year,
    parse_filename,
)


class ParseFilenameTests(unittest.TestCase):
    def assertParsed(self, filename: str, title: str, year) -> None:  # noqa: N802
        got_title, got_year = parse_filename(filename)
        self.assertEqual(got_title, title, f"title for {filename!r}")
        self.assertEqual(got_year, year, f"year for {filename!r}")

    def test_spanish_scene_releases(self) -> None:
        self.assertParsed(
            "BraveHeart.(1995).(Spanish.English.Subs).nHD.1080p.x264-AC3.by.TheSevenPig.(emulesonic.com).mkv",
            "Brave Heart",
            1995,
        )
        self.assertParsed(
            "Cadena Perpetua[Drama][1994][HDRip-XviD AC3 5.1 Spanish][newpct].avi",
            "Cadena Perpetua",
            1994,
        )
        self.assertParsed(
            "1996 - Memoria Letal [Geena Davis] (1996) [BluRay Rip].avi",
            "Memoria Letal",
            1996,
        )
        self.assertParsed(
            "El.peque.se.va.de.marcha.(1994).1080p.WEB-DL.x265.AC3.Castellano.English.Sub.Spanish.mkv",
            "El peque se va de marcha",
            1994,
        )
        self.assertParsed(
            "El.Hombre.Bicentenario-Robin.Williams, Sam.Neill, Embeth.Davidtz-1999.Spanish-HD.Rip.by.[ MEGATRON].avi",
            "El Hombre Bicentenario Robin Williams Sam Neill Embeth Davidtz",
            1999,
        )

    def test_glued_markers(self) -> None:
        self.assertParsed("ConAirM1080.www.newpct1.com.mkv", "Con Air", None)
        self.assertParsed("Mrs.Doubtfire 4Kwebrip2160.pctfenix.com.mkv", "Mrs Doubtfire", None)
        self.assertParsed(
            "Terminator 2 4Krip2160.pctmix1.com.mkv", "Terminator 2", None
        )
        self.assertParsed(
            "Total Recall (Desafio Total) (Ver.Extendida) [BluRayRIP][AC35.1 Español Castellano][2017].avi",
            "Total Recall",
            2017,
        )

    def test_edition_tags_removed(self) -> None:
        self.assertParsed(
            "Avatar V.ExtendidaBD1080.HDR.www.newpct1.com.mkv",
            "Avatar V",
            None,
        )
        self.assertParsed(
            "Terminator 3 La Rebelion de las Maquinas [BDremux 1080p][DTS-HD 5.1 Castellano AC3 5.1-Ingles+Subs][ES-EN]/t.mkv",
            "Terminator 3 La Rebelion de las Maquinas",
            None,
        )
        self.assertParsed(
            "Spider-Man.Brand.New.Day.2026.WEB-DL.1080p.Castellano.mkv",
            "Spider Man Brand New Day",
            2026,
        )

    def test_years_and_simple_names(self) -> None:
        self.assertParsed("Amigas para siempre (1995).mkv", "Amigas para siempre", 1995)
        self.assertParsed("Palmer.avi", "Palmer", None)
        self.assertParsed("La Red.mkv", "La Red", None)
        self.assertParsed("21 Black Jack (DVDRip) (EliteTorrent.net).avi", "21 Black Jack", None)
        self.assertParsed("3 pequeños ninjas 1 1992 360p.mp4", "3 Pequeños ninjas 1", 1992)
        self.assertParsed("Malasaña 32 [HDR][Castellano][wWw.EliteTorrent.NL].avi", "Malasaña 32", None)

    def test_cast_and_alt_titles_dropped(self) -> None:
        self.assertParsed(
            "Eternamente.Joven.(1992).(Forever.Young).(Spanish.English.Subs).MicroHD.1080p.x264-AC3.mkv",
            "Eternamente Joven",
            1992,
        )
        self.assertParsed(
            "Good Will Hunting (1997)(El indomable Will Hunting).BDrip.1080p.HEVC.10b-AC3.mkv",
            "Good Will Hunting",
            1997,
        )
        self.assertParsed(
            "Little Monsters (1989. Richard Greenberg)(Chicos monsters).BDRip.1080p.x265-AC3.mkv",
            "Little Monsters",
            1989,
        )

    def test_special_names_survive(self) -> None:
        self.assertParsed("[REC].2007.SPANISH.BDRiP.720p.mkv", "REC", 2007)
        self.assertParsed("McClane.2013.BluRay.avi", "McClane", 2013)
        self.assertParsed("MacGyver.2010.avi", "MacGyver", 2010)
        self.assertParsed("Se7en.1995.1080p.BluRay.mkv", "Se7en", 1995)
        # Sentence case is kept as-is locally; TMDB canonicalizes to
        # the official "Steve Jobs" when posters are downloaded.
        self.assertParsed("Steve jobs (HDRip) (EliteTorrent.net).avi", "Steve jobs", None)

    def test_generic_stems_use_folder(self) -> None:
        self.assertParsed(
            "Terminator 3 La Rebelion de las Maquinas [BDremux 1080p]/t.mkv",
            "Terminator 3 La Rebelion de las Maquinas",
            None,
        )
        self.assertParsed("xmen/x-men.mkv", "X Men", None)

    def test_uploader_tags_dropped(self) -> None:
        self.assertParsed(
            "superdetective en hollywood 1 [www.newpct.com][toni32].mkv",
            "Superdetective en hollywood 1",
            None,
        )
        self.assertParsed(
            "X-Men 1 [www.newpct.com][toni32].mkv",
            "X Men 1",
            None,
        )
        self.assertParsed(
            "X-Men 3 [HDRip][Ash][XviD].[www.TorrentMas.org].avi",
            "X Men 3",
            None,
        )
        self.assertParsed(
            "Los 4 fantasticos y silver surfer [www.newpct.com][toni32].mkv",
            "Los 4 fantasticos y silver surfer",
            None,
        )

    def test_glued_words_segmented(self) -> None:
        self.assertParsed("YoyomismoyireneM1080.mkv", "Yo yo mismo y Irene", None)
        self.assertParsed(
            "XMenDíasdelfuturopasadoM1080.www.newpct1.com.mkv",
            "X Men Días del futuro pasado",
            None,
        )

    def test_real_words_not_segmented(self) -> None:
        self.assertParsed(
            "Eternamente.Joven.(1992).MicroHD.1080p.x264-AC3.mkv",
            "Eternamente Joven",
            1992,
        )
        self.assertParsed("Superdetective en Hollywood 2.avi", "Superdetective en Hollywood 2", None)
        self.assertParsed("Apocalipsis.2012.1080p.BluRay.mkv", "Apocalipsis", 2012)

    def test_helpers_agree(self) -> None:
        self.assertEqual(
            clean_title("BraveHeart.(1995).nHD.1080p.x264-AC3.mkv"), "Brave Heart"
        )
        self.assertEqual(
            extract_year("BraveHeart.(1995).nHD.1080p.x264-AC3.mkv"), 1995
        )
        self.assertIsNone(extract_year("Palmer.avi"))


if __name__ == "__main__":
    unittest.main()
