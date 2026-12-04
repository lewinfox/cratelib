"""The format-neutral library model every reader produces and every writer consumes.

Times are milliseconds on the *reference timeline*: the audio as Rekordbox and
Serato decode it (encoder delay included). Mixxx decodes some files with a
different amount of leading audio, so the Mixxx reader and writer shift
positions on the way in and out (see :mod:`cratelib.offsets`).
"""

from __future__ import annotations

import copy
import re
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from datetime import date
from enum import StrEnum
from pathlib import Path, PurePosixPath, PureWindowsPath


class Format(StrEnum):
    """The kinds of library cratelib reads and writes."""

    MIXXX = "mixxx"  # mixxxdb.sqlite
    REKORDBOX_XML = "rekordbox_xml"
    REKORDBOX_DB = "rekordbox_db"  # Rekordbox 6/7's own master.db (read; edit with open())
    REKORDBOX_USB = "rekordbox_usb"  # a stick's PIONEER/rekordbox/export.pdb
    SERATO = "serato"  # a _Serato_ folder, on the computer or a stick


class CueRole(StrEnum):
    CUE = "cue"  # a hot cue (slot set) or a memory cue (slot None)
    LOOP = "loop"  # a hot loop (slot set) or a saved/memory loop
    MAIN = "main"  # the main / load cue (Mixxx "cue", Rekordbox "load")
    INTRO = "intro"
    OUTRO = "outro"
    FADE_IN = "fade_in"
    FADE_OUT = "fade_out"


@dataclass
class Cue:
    role: CueRole
    position_ms: float
    end_ms: float | None = None  # loops, and intro/outro ranges
    slot: int | None = None  # 0-based hot cue slot (A=0), None for memory cues/loops
    name: str = ""
    colour: int | None = None  # 0xRRGGBB as displayed by the DJ software
    locked: bool = False  # Serato saved-loop lock

    @property
    def is_loop(self) -> bool:
        return self.role is CueRole.LOOP

    @property
    def is_hot(self) -> bool:
        return self.slot is not None


@dataclass
class TempoMarker:
    """A beat at ``position_ms`` from which ``bpm`` applies until the next marker.

    ``beat`` is that beat's number within its bar (1 = downbeat), as in the
    Rekordbox XML ``TEMPO Battito`` attribute. Bars are always 4/4.
    """

    position_ms: float
    bpm: float
    beat: int = 1


@dataclass(frozen=True)
class Key:
    """A musical key: ``tonic`` is a pitch class (0 = C, 1 = C#/Db, ... 11 = B)."""

    tonic: int
    minor: bool


# A streaming service's entry, stored where a file path would be: "service:kind:id",
# as Rekordbox stores SoundCloud ("soundcloud:tracks:1112985322") and Spotify
# ("spotify:track:1jRIILpPBwSVssnrXGV5hS") tracks. Three parts, so neither a path
# ("C:/…", "/…") nor a URL ("file://…") matches.
_STREAM = re.compile(r"([A-Za-z][A-Za-z0-9_]+):[A-Za-z_]+:([^:/\\\s]+)")


def parse_stream(location: str) -> tuple[str, str] | None:
    """(service, its id for the track) for a streaming entry's location, else None."""
    m = _STREAM.fullmatch(location)
    return (m[1].lower(), m[2]) if m else None


@dataclass
class Track:
    id: str  # unique within one Library; readers use their source's own id
    location: str  # absolute path as the source software stores it (POSIX or Windows form)
    title: str = ""
    artist: str = ""
    album: str = ""
    album_artist: str = ""
    genre: str = ""
    composer: str = ""
    grouping: str = ""
    comment: str = ""
    label: str = ""
    remixer: str = ""
    year: str = ""
    track_number: int | None = None
    duration_s: float = 0.0
    sample_rate: int = 0
    bitrate: int = 0  # kbps
    file_size: int = 0
    bpm: float = 0.0
    bpm_locked: bool = False
    key: Key | None = None
    rating: int = 0  # 0-5 stars
    colour: int | None = None  # 0xRRGGBB
    play_count: int = 0
    date_added: date | None = None
    cues: list[Cue] = field(default_factory=list)
    grid: list[TempoMarker] = field(default_factory=list)
    # The track's id on streaming or store services, by service ("soundcloud",
    # "spotify", ...): {"soundcloud": "1112985322"}. A streaming entry gets its own
    # from its location; a file can say where it came from too, so a streaming entry
    # and a downloaded copy of it can be matched.
    stream_ids: dict[str, str] = field(default_factory=dict)
    # Format-specific extras that survive a conversion, e.g. "anlz": the path of
    # a Rekordbox analysis file whose waveforms can be reused.
    extra: dict[str, str] = field(default_factory=dict, compare=False, repr=False)
    # The audio file on this machine, if found: ``location`` turned into a local path
    # with the source's PathMap. Writers use it to find the file and to work out the
    # target's location for it.
    file: Path | None = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        if (stream := parse_stream(self.location)) is not None:
            self.stream_ids.setdefault(*stream)

    @property
    def is_stream(self) -> bool:
        """A streaming service's entry: no audio file anywhere, only the service's
        track (``location`` is ``service:kind:id``)."""
        return parse_stream(self.location) is not None

    @property
    def filename(self) -> str:
        return path_name(self.location)

    @property
    def extension(self) -> str:
        name = self.filename
        return name.rsplit(".", 1)[-1].lower() if "." in name else ""

    @property
    def display_name(self) -> str:
        if self.artist and self.title:
            return f"{self.artist} - {self.title}"
        return self.title or self.filename

    @property
    def hot_cues(self) -> list[Cue]:
        return sorted((c for c in self.cues if c.slot is not None), key=lambda c: c.slot or 0)


@dataclass
class Playlist:
    """A playlist or crate (``track_ids`` set) or a folder (``children`` set)."""

    name: str
    track_ids: list[str] | None = None
    children: list[Playlist] = field(default_factory=list)
    is_crate: bool = False  # came from a Mixxx/Serato crate rather than an ordered playlist

    @property
    def is_folder(self) -> bool:
        return self.track_ids is None

    @staticmethod
    def folder(name: str, children: list[Playlist] | None = None) -> Playlist:
        return Playlist(name, None, children or [])

    def walk(self, parents: tuple[str, ...] = ()) -> Iterator[tuple[tuple[str, ...], Playlist]]:
        """Yield (path of folder names above it, node) for every playlist below this node."""
        for child in self.children:
            if child.is_folder:
                yield from child.walk((*parents, child.name))
            else:
                yield parents, child

    def count(self) -> int:
        return sum(1 for _ in self.walk())

    def graft(self, node: Playlist) -> None:
        """Put ``node`` into this folder: a folder joins the folder of the same name
        (made if there's none); a playlist replaces the one of the same name."""
        if node.is_folder:
            same = next((c for c in self.children if c.is_folder and c.name == node.name), None)
            if same is None:
                same = Playlist.folder(node.name)
                self.children.append(same)
            for child in node.children:
                same.graft(child)
            return
        for i, c in enumerate(self.children):
            if not c.is_folder and c.name == node.name:
                self.children[i] = node
                return
        self.children.append(node)


@dataclass
class Library:
    source: str  # human-readable description of where it came from
    tracks: dict[str, Track] = field(default_factory=dict)
    playlists: Playlist = field(default_factory=lambda: Playlist.folder("ROOT"))
    warnings: list[str] = field(default_factory=list)

    def add_track(self, track: Track) -> Track:
        self.tracks.setdefault(track.id, track)
        return self.tracks[track.id]

    def playlist_paths(self) -> list[str]:
        """Every playlist as ``"Folder / Name"``."""
        return [" / ".join((*parents, p.name)) for parents, p in self.playlists.walk()]

    def select(self, paths: list[str]) -> Library:
        """A copy with only the named playlists (``"Folder / Name"``) and their tracks.

        An empty list keeps everything. Tracks are shared with this library, not copied.
        """
        if not paths:
            return self
        wanted = set(paths)

        def prune(node: Playlist, parents: tuple[str, ...]) -> Playlist | None:
            children = []
            for child in node.children:
                if child.is_folder:
                    if kept := prune(child, (*parents, child.name)):
                        children.append(kept)
                elif " / ".join((*parents, child.name)) in wanted:
                    children.append(child)
            return Playlist(node.name, None, children) if children else None

        root = prune(self.playlists, ()) or Playlist.folder("ROOT")
        ids = {tid for _, p in root.walk() for tid in p.track_ids or []}
        return Library(
            source=self.source,
            tracks={tid: t for tid, t in self.tracks.items() if tid in ids},
            playlists=root,
            warnings=list(self.warnings),
        )

    def merged(self, other: Library) -> Library:
        """A copy of this library with ``other``'s tracks and playlists added (a
        playlist of the same name, in the same folders, is replaced). A track this
        library has already (the same file name and size, or the same id on a
        streaming service) isn't added twice."""
        out = copy.deepcopy(self)

        def size(t: Track) -> int:
            if t.file_size:
                return t.file_size
            try:
                return t.file.stat().st_size if t.file else 0
            except OSError:
                return 0

        have = {(t.filename.lower(), size(t)): t.id for t in out.tracks.values()}
        streams = {s: t.id for t in out.tracks.values() for s in t.stream_ids.items()}
        ids: dict[str, str] = {}
        for t in other.tracks.values():
            same = have.get((t.filename.lower(), size(t)))
            if same is None:
                same = next((streams[s] for s in t.stream_ids.items() if s in streams), None)
            if same is not None:
                ids[t.id] = same
                continue
            new_id = t.id
            while new_id in out.tracks:
                new_id = f"+{new_id}"
            ids[t.id] = new_id
            out.add_track(replace(copy.deepcopy(t), id=new_id))

        def renumber(p: Playlist) -> Playlist:
            return Playlist(
                p.name,
                None if p.track_ids is None else [ids[i] for i in p.track_ids if i in ids],
                [renumber(c) for c in p.children],
                p.is_crate,
            )

        for node in other.playlists.children:
            out.playlists.graft(renumber(node))
        out.warnings += other.warnings
        return out

    def without(self, track_ids: set[str]) -> Library:
        """A copy without these tracks, in its playlists too. Tracks are shared with
        this library, not copied."""

        def prune(node: Playlist) -> Playlist:
            return Playlist(
                node.name,
                None
                if node.track_ids is None
                else [i for i in node.track_ids if i not in track_ids],
                [prune(c) for c in node.children],
                node.is_crate,
            )

        return Library(
            source=self.source,
            tracks={tid: t for tid, t in self.tracks.items() if tid not in track_ids},
            playlists=prune(self.playlists),
            warnings=list(self.warnings),
        )

    def summary(self) -> dict[str, int]:
        tracks = self.tracks.values()
        return {
            "tracks": len(self.tracks),
            "playlists": self.playlists.count(),
            "hot_cues": sum(1 for t in tracks for c in t.cues if c.slot is not None),
            "memory_cues": sum(1 for t in tracks for c in t.cues if c.slot is None),
            "gridded": sum(1 for t in tracks if t.grid),
        }


# --- paths --------------------------------------------------------------------


def is_windows_path(path: str) -> bool:
    return (len(path) >= 2 and path[1] == ":") or path.startswith("\\\\")


def path_name(path: str) -> str:
    return (PureWindowsPath(path) if is_windows_path(path) else PurePosixPath(path)).name


def normalise_path(path: str) -> str:
    """Forward slashes everywhere, so prefixes compare the same across OSes."""
    return path.replace("\\", "/")
