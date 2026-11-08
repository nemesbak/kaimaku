"""MusicBrainz: averigua QUÉ canción es el tema de una obra antes de buscar en YouTube.

Ruta fiable: id de TMDB (de la carpeta) -> Wikidata -> banda sonora (release group de
MusicBrainz) -> pista «Main Title / Opening / Theme». Sin id, o sin banda sonora enlazada,
se busca en MusicBrainz por el título original con año exacto y solo vale una pista de
cabecera. Luego se busca esa pista exacta en YouTube, preferentemente en el canal
«Artista - Topic» (audio oficial de la discográfica).

Gratis y sin clave. MusicBrainz pide como mucho 1 consulta por segundo: hay un candado global.
Probado 2026-11-08 con 50 películas: por Wikidata no falló ninguna; la búsqueda por nombre
sin año exacto confundía obras homónimas (Rush 2013 -> Bollywood), de ahí lo estricto.
"""
from __future__ import annotations

import json
import re
import threading
import time
import unicodedata
from typing import Any
from urllib import parse, request
from urllib.error import HTTPError

UA = {"User-Agent": "Kaimaku (https://github.com/nemesbak/kaimaku)", "Accept": "application/json"}
_lock = threading.Lock()
_last = [0.0]

# Pista de cabecera. "End Titles" NO: es la música de los créditos finales.
HEAD_RE = re.compile(r"\b(main titles?|opening( titles| credits)?|title sequence|titles|theme|prologue|intro(duction)?)\b", re.I)
END_RE = re.compile(r"\b(end|closing) (titles|credits)\b|\bfinale\b|\bsuite\b", re.I)
YT_JUNK = ("cover", "piano", "live", "en vivo", "reaction", "karaoke", "remix", "slowed", "8d", "nightcore",
           "tutorial", "guitar", "violin", "orchestra plays", "1 hour", "10 hours", "extended", "bass boosted",
           "arr", "arranged", "band", "concert", "performance", "fimucite", "medley", "mashup")


def norm(value: str | None) -> str:
    value = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def _get(url: str, mb: bool = False) -> Any:
    for attempt in range(4):
        if mb:
            with _lock:
                wait = 1.1 - (time.time() - _last[0])
                if wait > 0:
                    time.sleep(wait)
                _last[0] = time.time()
        try:
            with request.urlopen(request.Request(url, headers=UA), timeout=30) as resp:
                return json.loads(resp.read())
        except HTTPError as exc:
            if exc.code not in (429, 503) or attempt == 3:
                raise
            time.sleep(3 * (attempt + 1))
    return None


def _wikidata(tmdb_id: str, kind: str) -> tuple[str | None, list[str]]:
    """(título en inglés, ids de release group de su banda sonora)."""
    prop = "P4983" if kind == "series" else "P4947"
    q = f"""SELECT ?label ?rg WHERE {{
      ?item wdt:{prop} "{tmdb_id}" .
      OPTIONAL {{ ?item rdfs:label ?label FILTER(lang(?label) = "en") }}
      OPTIONAL {{ {{ ?item wdt:P406 ?a }} UNION {{ ?a wdt:P1080|wdt:P361|wdt:P942 ?item .
                  ?a wdt:P31/wdt:P279* wd:Q4176708 }} ?a wdt:P436 ?rg }} }} LIMIT 20"""
    data = _get("https://query.wikidata.org/sparql?format=json&query=" + parse.quote(q))
    rows = (data or {}).get("results", {}).get("bindings", [])
    label = next((r["label"]["value"] for r in rows if "label" in r), None)
    rgs = list(dict.fromkeys(r["rg"]["value"] for r in rows if "rg" in r))
    return label, rgs


def _search_rg(title: str, year: int | None) -> list[str]:
    if not year:
        return []
    q = f'releasegroup:"{title}" AND secondarytype:soundtrack'
    data = _get("https://musicbrainz.org/ws/2/release-group?fmt=json&limit=10&query=" + parse.quote(q), mb=True)
    nt, out = norm(title), []
    for rg in (data or {}).get("release-groups", []):
        t = norm(rg.get("title"))
        if not (t == nt or t.startswith(nt + " ") and re.search(r"soundtrack|score|music|ost|motion picture|series", t)):
            continue
        y = (rg.get("first-release-date") or "")[:4]
        if y.isdigit() and abs(int(y) - year) <= 1:   # año exacto (±1 por estrenos de diciembre)
            out.append(rg["id"])
    return out


def _pick_track(rgids: list[str], title: str, allow_first: bool, min_tracks: int = 1) -> dict[str, Any] | None:
    nt = norm(title)
    for rg in rgids[:2]:
        data = _get(f"https://musicbrainz.org/ws/2/release?fmt=json&release-group={rg}"
                    "&inc=recordings+artist-credits&limit=3", mb=True)
        for rel in (data or {}).get("releases", [])[:1]:
            tracks = [t for m in rel.get("media", []) for t in m.get("tracks", [])]
            # Por búsqueda, solo discos de banda sonora completos: un sencillo homónimo
            # («Smile», «Memory») tiene 1-3 pistas y es otra cosa.
            if len(tracks) < min_tracks:
                continue
            album_artist = "".join(a.get("name", "") + a.get("joinphrase", "") for a in rel.get("artist-credit", []))
            head = [t for t in tracks if HEAD_RE.search(t["title"]) and not END_RE.search(t["title"])]
            # Mejor la cabecera que además nombra la obra ("Theme from Jaws"), luego la primera de cabecera.
            best = next((t for t in head if nt and nt in norm(t["title"])), None) or (head[0] if head else None)
            how = "tema"
            if not best and nt and any(norm(t["title"]) == nt for t in tracks):
                best, how = next(t for t in tracks if norm(t["title"]) == nt), "nombre"
            if not best and allow_first:
                best, how = tracks[0], "pista1"
            if not best:
                continue
            artist = "".join(a.get("name", "") + a.get("joinphrase", "") for a in best.get("artist-credit", [])) or album_artist
            return {"rg": rg, "album": rel.get("title"), "track": best["title"], "artist": artist.strip(),
                    "length": (best.get("length") or 0) // 1000 or None, "how": how}
    return None


def find_theme(name: str, year: int | None, tmdb_id: str | None, kind: str) -> dict[str, Any] | None:
    """La pista que debería sonar, o None si MusicBrainz no lo sabe con seguridad."""
    label, rgs, via = None, [], ""
    # Un fallo de red se propaga (excepción): quien llama no lo apunta como «no hay» y lo
    # reintenta en el siguiente escaneo. None = de verdad no se sabe cuál es el tema.
    if tmdb_id:
        label, rgs = _wikidata(tmdb_id, kind)
        via = "wikidata" if rgs else ""
    if not rgs:
        for title in dict.fromkeys(t for t in (label, name) if t):
            rgs = _search_rg(title, year)
            if rgs:
                via = "busqueda"
                break
    if not rgs:
        return None
    # Por Wikidata la banda sonora es seguro la de esta obra: si no hay pista de cabecera, vale la 1.
    track = _pick_track(rgs, label or name, allow_first=(via == "wikidata"),
                        min_tracks=1 if via == "wikidata" else 6)
    return {**track, "via": via, "work": label or name} if track else None


def _core(album: str | None) -> str:
    """«Aliens: Original Motion Picture Soundtrack (Deluxe)» -> «aliens»."""
    a = re.sub(r"\(.*?\)|\[.*?\]", " ", album or "")
    a = re.split(r":| - | – |\b(original|music from|motion picture|soundtrack|ost|score|banda sonora)\b", a, 1, flags=re.I)[0]
    return norm(a)


def youtube_match(theme: dict[str, Any], search, details=None) -> dict[str, Any] | None:
    """Busca la pista en YouTube (search = query -> vídeos de yt-dlp; details = url -> info completa).

    Una pista genérica («Main Title») de un compositor existe en muchas películas: 2026-11-08 Aliens
    recibió el «Main Title» de Fievel (mismo James Horner, misma duración). Por eso el vídeo tiene que
    nombrar la obra o el disco en el título o en la descripción («Provided to YouTube by…»)."""
    track, artist = norm(theme["track"]), norm(theme["artist"])
    first_artist = norm(re.split(r",|&| feat| ft\.| and | y ", theme["artist"], 1)[0])
    works = {w for w in (_core(theme.get("album")), norm(theme.get("work"))) if w and len(w) >= 3}
    checked = 0
    for video in search(f'{theme["artist"]} {theme["track"]}'):
        title = norm(video.get("title"))
        channel = norm(video.get("channel") or video.get("uploader"))
        if not track or track not in title or any(re.search(r"\b" + j + r"\b", title) for j in YT_JUNK):
            continue
        dur, length = video.get("duration") or 0, theme.get("length")
        if dur and (dur > 480 or length and abs(dur - length) > max(20, length * 0.25)):
            continue
        # «Main Title (From "An American Tail")»: de otra obra
        other = re.search(r"\bfrom\s+([a-z0-9 ]+?)(?:\s+soundtrack|\s+original|$)", title)
        if other and not any(w in other.group(1) or other.group(1) in w for w in works):
            continue
        topic = channel.endswith(" topic") and first_artist and first_artist in channel
        by_artist = first_artist and (first_artist in title or first_artist in channel)
        if not topic and (theme.get("how") in ("nombre", "pista1") or not by_artist):
            continue  # pista con el nombre de la obra o «pista 1»: solo el audio oficial (Topic)
        named = any(w in title for w in works)
        if not named:
            if details is None or checked >= 3:
                continue
            checked += 1
            try:
                info = details(video.get("webpage_url") or video.get("url") or f"https://www.youtube.com/watch?v={video['id']}")
            except Exception:
                continue
            if not any(w in norm(f'{info.get("title")} {info.get("description")} {info.get("album")}') for w in works):
                continue
        return {**video, "mb_how": "topic" if topic else "artista"}
    return None
