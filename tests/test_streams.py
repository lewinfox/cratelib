"""Streaming services' tracks: entries with no file, only a service's track id."""

from __future__ import annotations

from pathlib import Path

import pytest

import cratelib
from cratelib.paths import discover, infer_access_rules


@pytest.mark.parametrize(
    ("location", "expected"),
    [
        ("soundcloud:tracks:1112985322", ("soundcloud", "1112985322")),
        ("spotify:track:1jRIILpPBwSVssnrXGV5hS", ("spotify", "1jRIILpPBwSVssnrXGV5hS")),
        ("SoundCloud:tracks:7", ("soundcloud", "7")),
        ("/Users/me/Music/a.mp3", None),
        ("C:/Users/dj/Music/a.mp3", None),
        ("C:\\Users\\dj\\a.mp3", None),
        ("\\\\server\\share\\a.mp3", None),
        ("file://localhost/Users/me/a.mp3", None),
        ("https://soundcloud.com/someone/a-track", None),
        ("/Music/odd:name:here.mp3", None),
        ("a:b:c.mp3/x", None),
    ],
)
def test_parse_stream(location: str, expected: tuple[str, str] | None) -> None:
    assert cratelib.parse_stream(location) == expected


def test_a_streaming_entry_carries_its_id_and_a_file_can_too() -> None:
    stream = cratelib.Track("1", "soundcloud:tracks:42", title="A")
    assert stream.is_stream and stream.stream_ids == {"soundcloud": "42"}
    file = cratelib.Track("2", "/m/a.mp3", title="A", stream_ids={"soundcloud": "42"})
    assert not file.is_stream and file.stream_ids == {"soundcloud": "42"}
    assert cratelib.Track("3", "/m/b.mp3").stream_ids == {}


def test_write_leaves_streams_out(tmp_path: Path) -> None:
    library = cratelib.Library("test")
    library.add_track(cratelib.Track("1", "/m/a.mp3", title="A"))
    library.add_track(cratelib.Track("2", "soundcloud:tracks:42", title="Streamed"))
    library.playlists.children.append(cratelib.Playlist("P", ["1", "2"]))
    xml = tmp_path / "out.xml"
    result = cratelib.write(library, cratelib.RekordboxXml(xml))
    back = cratelib.read(cratelib.RekordboxXml(xml))
    assert [t.title for t in back.tracks.values()] == ["A"]
    assert [len(p.track_ids or []) for _, p in back.playlists.walk()] == [1]
    assert "1 streaming track(s) left out: there's no file to write." in result.warnings
    assert len(library.tracks) == 2, "the input is left alone"


def test_merged_knows_a_stream_and_its_download_are_one_track() -> None:
    base = cratelib.Library("files")
    base.add_track(cratelib.Track("f", "/m/a.mp3", title="A", stream_ids={"soundcloud": "42"}))
    other = cratelib.Library("rekordbox")
    other.add_track(cratelib.Track("s", "soundcloud:tracks:42", title="A"))
    other.add_track(cratelib.Track("t", "soundcloud:tracks:43", title="B"))
    other.playlists.children.append(cratelib.Playlist("P", ["s", "t"]))
    out = base.merged(other)
    assert sorted(t.title for t in out.tracks.values()) == ["A", "B"]
    [(_, p)] = out.playlists.walk()
    assert p.track_ids == ["f", "t"]


def test_finding_files_skips_streams(tmp_path: Path) -> None:
    (tmp_path / "house").mkdir()
    (tmp_path / "house" / "a.mp3").write_bytes(b"x")
    streams = [f"soundcloud:tracks:{n}" for n in range(1000)]
    # Sampling every 100th location of 1001 would never reach the one file.
    locations = [streams[0], "C:/dj/Music/house/a.mp3", *streams[1:]]
    rules = infer_access_rules(locations, [tmp_path], sample=10)
    assert rules == [("C:/dj/Music", str(tmp_path))]
    found = discover([(s, 0) for s in streams], [tmp_path], [tmp_path])
    assert found == cratelib.PathMap()
