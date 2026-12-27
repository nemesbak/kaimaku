"""Pruebas de lo que decide qué tema se instala. Se lanzan en cada push (GitHub Actions)."""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
os.environ.setdefault("MEDIA_BASE", tempfile.mkdtemp())
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import main as m  # noqa: E402


def video(title, uploader="Canal", duration=90):
    return {"title": title, "uploader": uploader, "duration": duration}


def test_nombre_y_anio_de_la_carpeta():
    assert m.parse_folder_name("Lupin (2021) [tvdbid-1]") == ("Lupin", 2021)
    assert m.parse_folder_name("Harry Potter [tvdbid-433637]") == ("Harry Potter", None)


def test_anio_desde_los_episodios(tmp_path):
    temporada = tmp_path / "Harry Potter [tvdbid-433637]" / "Season 01"
    temporada.mkdir(parents=True)
    (temporada / "Harry Potter (2026) - S01E01 - The Boy Who Lived.mkv").write_bytes(b"")
    assert m.year_from_contents(temporada.parent) == 2026
    assert m.year_from_contents(tmp_path / "no-existe") is None


def test_lo_hecho_por_fans_puntua_menos():
    bueno = m.score_auto_candidate("Harry Potter", 2026, video("Harry Potter (2026) Opening Credits | HBO Max"), False)
    fan = m.score_auto_candidate("Harry Potter", 2026, video("Harry Potter Opening Credits Fan Concept"), False)
    assert bueno > fan


def test_obra_anterior_puntua_menos():
    serie = m.score_auto_candidate("Harry Potter", 2026, video("Harry Potter (2026) Opening Credits"), False)
    peli = m.score_auto_candidate("Harry Potter", 2026, video("Harry Potter 2001 Opening Credits"), False)
    assert serie > peli
