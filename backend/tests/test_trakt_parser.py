"""
Tests for logsaga.trakt.parser — pure functions and ZIP/directory parsing.

All fixtures are synthetic (no real titles, no real personal history).
"""

from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime
from pathlib import Path

import pytest

from logsaga.trakt.models import BULK_CLUSTER_THRESHOLD, DEDUP_WINDOW_MINUTES
from logsaga.trakt.parser import (
    dedup_plays,
    flag_bulk_clusters,
    parse_export,
    parse_history_entries,
    parse_rating_entries,
    _parse_utc,
)


# ---------------------------------------------------------------------------
# Helpers — synthetic data builders (no real content)
# ---------------------------------------------------------------------------

def _movie_entry(
    history_id: int = 1,
    watched_at: str = "2024-01-01T12:00:00.000Z",
    action: str = "scrobble",
    tmdb_id: int = 100,
    imdb_id: str = "tt0000001",
    trakt_id: int = 200,
    slug: str = "test-movie-2024",
    title: str = "Test Movie",
    year: int = 2024,
) -> dict:
    return {
        "id": history_id,
        "watched_at": watched_at,
        "action": action,
        "type": "movie",
        "movie": {
            "title": title,
            "year": year,
            "ids": {
                "tmdb": tmdb_id,
                "imdb": imdb_id,
                "trakt": trakt_id,
                "slug": slug,
            },
        },
    }


def _episode_entry(
    history_id: int = 1,
    watched_at: str = "2024-01-01T12:00:00.000Z",
    action: str = "scrobble",
    ep_tmdb_id: int = 1001,
    ep_imdb_id: str = "tt1000001",
    ep_trakt_id: int = 2001,
    season: int = 1,
    number: int = 1,
    show_tmdb_id: int = 500,
    show_imdb_id: str = "tt0500000",
    show_tvdb_id: int = 600,
    show_trakt_id: int = 700,
    show_slug: str = "test-show",
    ep_title: str = "Episode Title",
    show_title: str = "Test Show",
    show_year: int = 2020,
) -> dict:
    return {
        "id": history_id,
        "watched_at": watched_at,
        "action": action,
        "type": "episode",
        "episode": {
            "title": ep_title,
            "season": season,
            "number": number,
            "ids": {
                "tmdb": ep_tmdb_id,
                "imdb": ep_imdb_id,
                "trakt": ep_trakt_id,
                "tvdb": ep_tmdb_id + 100,
            },
        },
        "show": {
            "title": show_title,
            "year": show_year,
            "ids": {
                "tmdb": show_tmdb_id,
                "imdb": show_imdb_id,
                "tvdb": show_tvdb_id,
                "trakt": show_trakt_id,
                "slug": show_slug,
            },
        },
    }


# ---------------------------------------------------------------------------
# A. UTC timestamp parsing
# ---------------------------------------------------------------------------

class TestParseUtc:
    def test_millisecond_z_suffix(self):
        dt = _parse_utc("2026-11-16T19:53:00.000Z")
        assert dt == datetime(2026, 11, 16, 19, 53, 0)
        assert dt.tzinfo is None  # naive UTC

    def test_midnight_boundary(self):
        dt = _parse_utc("2024-01-01T00:00:00.000Z")
        assert dt == datetime(2024, 1, 1, 0, 0, 0)

    def test_full_precision(self):
        dt = _parse_utc("2020-06-15T05:30:45.123Z")
        assert dt.hour == 5
        assert dt.minute == 30
        assert dt.second == 45


# ---------------------------------------------------------------------------
# B. parse_history_entries — movie entries
# ---------------------------------------------------------------------------

class TestParseHistoryMovies:
    def test_all_movie_fields(self):
        entry = _movie_entry(
            history_id=42,
            watched_at="2024-03-15T20:30:00.000Z",
            action="scrobble",
            tmdb_id=12345,
            imdb_id="tt0123456",
            trakt_id=99999,
            slug="the-test-movie-2024",
            title="The Test Movie",
            year=2024,
        )
        plays = parse_history_entries([entry])
        assert len(plays) == 1
        p = plays[0]
        assert p.history_id == 42
        assert p.watched_at == datetime(2024, 3, 15, 20, 30, 0)
        assert p.action == "scrobble"
        assert p.media_type == "movie"
        assert p.movie_tmdb_id == 12345
        assert p.movie_imdb_id == "tt0123456"
        assert p.movie_trakt_id == 99999
        assert p.movie_slug == "the-test-movie-2024"
        assert p.movie_title == "The Test Movie"
        assert p.movie_year == 2024
        # Episode fields should be None
        assert p.episode_imdb_id is None
        assert p.show_tmdb_id is None

    def test_missing_tmdb_id_is_none(self):
        entry = _movie_entry()
        entry["movie"]["ids"].pop("tmdb")
        plays = parse_history_entries([entry])
        assert plays[0].movie_tmdb_id is None

    def test_null_tmdb_id_is_none(self):
        entry = _movie_entry()
        entry["movie"]["ids"]["tmdb"] = None
        plays = parse_history_entries([entry])
        assert plays[0].movie_tmdb_id is None

    def test_watch_action(self):
        entry = _movie_entry(action="watch")
        plays = parse_history_entries([entry])
        assert plays[0].action == "watch"

    def test_checkin_action(self):
        entry = _movie_entry(action="checkin")
        plays = parse_history_entries([entry])
        assert plays[0].action == "checkin"

    def test_bulk_cluster_flag_not_set_by_parser(self):
        # is_bulk_cluster is set by flag_bulk_clusters(), not parse_history_entries()
        plays = parse_history_entries([_movie_entry()])
        assert plays[0].is_bulk_cluster is False


# ---------------------------------------------------------------------------
# C. parse_history_entries — episode entries
# ---------------------------------------------------------------------------

class TestParseHistoryEpisodes:
    def test_all_episode_fields(self):
        entry = _episode_entry(
            history_id=77,
            watched_at="2024-07-04T23:00:00.000Z",
            ep_tmdb_id=5555,
            ep_imdb_id="tt0055555",
            ep_trakt_id=8888,
            season=3,
            number=7,
            show_tmdb_id=1000,
            show_imdb_id="tt0010000",
            show_tvdb_id=2000,
            show_trakt_id=3000,
            show_slug="test-show-name",
        )
        plays = parse_history_entries([entry])
        assert len(plays) == 1
        p = plays[0]
        assert p.history_id == 77
        assert p.media_type == "episode"
        assert p.episode_tmdb_id == 5555
        assert p.episode_imdb_id == "tt0055555"
        assert p.episode_trakt_id == 8888
        assert p.episode_season == 3
        assert p.episode_number == 7
        assert p.show_tmdb_id == 1000
        assert p.show_imdb_id == "tt0010000"
        assert p.show_tvdb_id == 2000
        assert p.show_trakt_id == 3000
        assert p.show_slug == "test-show-name"
        # Movie fields should be None
        assert p.movie_tmdb_id is None

    def test_season_zero_special(self):
        entry = _episode_entry(season=0, number=1)
        plays = parse_history_entries([entry])
        assert plays[0].episode_season == 0
        assert plays[0].episode_number == 1

    def test_missing_episode_imdb_is_none(self):
        entry = _episode_entry()
        entry["episode"]["ids"].pop("imdb")
        plays = parse_history_entries([entry])
        assert plays[0].episode_imdb_id is None

    def test_missing_show_tmdb_is_none(self):
        entry = _episode_entry()
        entry["show"]["ids"].pop("tmdb")
        plays = parse_history_entries([entry])
        assert plays[0].show_tmdb_id is None

    def test_unknown_type_skipped(self):
        entry = {"id": 1, "watched_at": "2024-01-01T00:00:00.000Z",
                 "action": "scrobble", "type": "season"}
        plays = parse_history_entries([entry])
        assert plays == []

    def test_mixed_entries(self):
        entries = [_movie_entry(history_id=1), _episode_entry(history_id=2)]
        plays = parse_history_entries(entries)
        assert len(plays) == 2
        assert plays[0].media_type == "movie"
        assert plays[1].media_type == "episode"


# ---------------------------------------------------------------------------
# D. dedup_plays — Trakt's own duplicate scrobbles
# ---------------------------------------------------------------------------

class TestDedupPlays:
    def test_no_duplicates_unchanged(self):
        entries = [
            _movie_entry(history_id=1, watched_at="2024-01-01T10:00:00.000Z"),
            _movie_entry(history_id=2, watched_at="2024-01-02T10:00:00.000Z"),
        ]
        plays = parse_history_entries(entries)
        result, removed = dedup_plays(plays)
        assert removed == 0
        assert len(result) == 2

    def test_duplicate_within_60_min_removed(self):
        """Same movie scrobbled twice 10 minutes apart → keep one."""
        entries = [
            _movie_entry(history_id=10, watched_at="2024-06-01T21:00:00.000Z"),
            _movie_entry(history_id=11, watched_at="2024-06-01T21:10:00.000Z"),
        ]
        plays = parse_history_entries(entries)
        result, removed = dedup_plays(plays)
        assert removed == 1
        assert len(result) == 1

    def test_scrobbles_61_min_apart_both_kept(self):
        """61 minutes apart → NOT duplicates."""
        entries = [
            _movie_entry(history_id=20, watched_at="2024-06-01T21:00:00.000Z"),
            _movie_entry(history_id=21, watched_at="2024-06-01T22:01:00.000Z"),
        ]
        plays = parse_history_entries(entries)
        result, removed = dedup_plays(plays)
        assert removed == 0
        assert len(result) == 2

    def test_exactly_60_min_apart_removed(self):
        """Exactly 60 minutes → still within window → deduplicated."""
        entries = [
            _movie_entry(history_id=30, watched_at="2024-06-01T21:00:00.000Z"),
            _movie_entry(history_id=31, watched_at="2024-06-01T22:00:00.000Z"),
        ]
        plays = parse_history_entries(entries)
        result, removed = dedup_plays(plays)
        assert removed == 1

    def test_different_items_not_deduped(self):
        """Two different movies close in time → both kept."""
        entries = [
            _movie_entry(history_id=40, tmdb_id=100, watched_at="2024-06-01T21:00:00.000Z"),
            _movie_entry(history_id=41, tmdb_id=200, watched_at="2024-06-01T21:05:00.000Z"),
        ]
        plays = parse_history_entries(entries)
        result, removed = dedup_plays(plays)
        assert removed == 0
        assert len(result) == 2

    def test_three_in_window_keeps_first(self):
        """Three scrobbles within 60 min → keep the first (earliest watched_at)."""
        entries = [
            _movie_entry(history_id=50, watched_at="2024-06-01T21:00:00.000Z"),
            _movie_entry(history_id=51, watched_at="2024-06-01T21:15:00.000Z"),
            _movie_entry(history_id=52, watched_at="2024-06-01T21:30:00.000Z"),
        ]
        plays = parse_history_entries(entries)
        result, removed = dedup_plays(plays)
        assert removed == 2
        assert len(result) == 1

    def test_episode_dedup_uses_imdb_key(self):
        """Same episode (same imdb_id) scrobbled twice within 10 min → deduplicated."""
        entries = [
            _episode_entry(history_id=60, ep_imdb_id="tt0001000",
                           watched_at="2024-06-01T20:00:00.000Z"),
            _episode_entry(history_id=61, ep_imdb_id="tt0001000",
                           watched_at="2024-06-01T20:10:00.000Z"),
        ]
        plays = parse_history_entries(entries)
        result, removed = dedup_plays(plays)
        assert removed == 1
        assert len(result) == 1

    def test_episode_different_episodes_not_deduped(self):
        entries = [
            _episode_entry(history_id=70, ep_imdb_id="tt0001001", number=1,
                           watched_at="2024-06-01T20:00:00.000Z"),
            _episode_entry(history_id=71, ep_imdb_id="tt0001002", number=2,
                           watched_at="2024-06-01T20:05:00.000Z"),
        ]
        plays = parse_history_entries(entries)
        result, removed = dedup_plays(plays)
        assert removed == 0
        assert len(result) == 2


# ---------------------------------------------------------------------------
# E. flag_bulk_clusters — bulk mark-watched detection
# ---------------------------------------------------------------------------

class TestFlagBulkClusters:
    def _make_plays_at(self, timestamp: str, n: int) -> list:
        return parse_history_entries([
            _movie_entry(history_id=i, tmdb_id=i, watched_at=timestamp)
            for i in range(n)
        ])

    def test_at_threshold_all_flagged(self):
        plays = self._make_plays_at("2024-01-01T12:00:00.000Z", BULK_CLUSTER_THRESHOLD)
        flagged = flag_bulk_clusters(plays)
        assert flagged == BULK_CLUSTER_THRESHOLD
        assert all(p.is_bulk_cluster for p in plays)

    def test_below_threshold_none_flagged(self):
        plays = self._make_plays_at("2024-01-01T12:00:00.000Z", BULK_CLUSTER_THRESHOLD - 1)
        flagged = flag_bulk_clusters(plays)
        assert flagged == 0
        assert not any(p.is_bulk_cluster for p in plays)

    def test_mixed_clusters(self):
        """3 plays at one second (below threshold), 5 at another (at threshold)."""
        plays_small = self._make_plays_at("2024-01-01T10:00:00.000Z",
                                          BULK_CLUSTER_THRESHOLD - 1)
        plays_large = self._make_plays_at("2024-01-01T11:00:00.000Z",
                                          BULK_CLUSTER_THRESHOLD)
        all_plays = plays_small + plays_large
        flagged = flag_bulk_clusters(all_plays)
        assert flagged == BULK_CLUSTER_THRESHOLD
        assert not any(p.is_bulk_cluster for p in plays_small)
        assert all(p.is_bulk_cluster for p in plays_large)

    def test_single_play_not_flagged(self):
        plays = parse_history_entries([_movie_entry()])
        flag_bulk_clusters(plays)
        assert not plays[0].is_bulk_cluster

    def test_very_large_cluster_all_flagged(self):
        plays = self._make_plays_at("2010-10-25T20:06:00.000Z", 259)
        flag_bulk_clusters(plays)
        assert all(p.is_bulk_cluster for p in plays)


# ---------------------------------------------------------------------------
# F. parse_rating_entries
# ---------------------------------------------------------------------------

class TestParseRatingEntries:
    def _movie_rating(self, rating=8, tmdb_id=100, slug="test-film",
                      rated_at="2024-01-01T10:00:00.000Z") -> dict:
        return {
            "rating": rating,
            "rated_at": rated_at,
            "type": "movie",
            "movie": {
                "title": "Test Film",
                "year": 2020,
                "ids": {"tmdb": tmdb_id, "trakt": 999, "slug": slug},
            },
        }

    def _show_rating(self, rating=9, tmdb_id=200, slug="test-show",
                     rated_at="2024-01-01T10:00:00.000Z") -> dict:
        return {
            "rating": rating,
            "rated_at": rated_at,
            "type": "show",
            "show": {
                "title": "Test Show",
                "year": 2015,
                "ids": {"tmdb": tmdb_id, "trakt": 888, "slug": slug},
            },
        }

    def test_movie_rating_parsed(self):
        ratings = parse_rating_entries([self._movie_rating(rating=7, tmdb_id=555)], "movie")
        assert len(ratings) == 1
        r = ratings[0]
        assert r.rating == 7
        assert r.media_type == "movie"
        assert r.movie_tmdb_id == 555
        assert r.rated_at == datetime(2024, 1, 1, 10, 0, 0)

    def test_show_rating_parsed(self):
        ratings = parse_rating_entries([self._show_rating(rating=10, tmdb_id=777)], "show")
        assert len(ratings) == 1
        r = ratings[0]
        assert r.rating == 10
        assert r.media_type == "show"
        assert r.show_tmdb_id == 777

    def test_rating_scale_1_to_10_unchanged(self):
        """Trakt 1–10 matches LogSAGA userrating; no conversion needed."""
        for val in range(1, 11):
            ratings = parse_rating_entries([self._movie_rating(rating=val)], "movie")
            assert ratings[0].rating == val

    def test_missing_rating_skipped(self):
        entry = self._movie_rating()
        entry.pop("rating")
        ratings = parse_rating_entries([entry], "movie")
        assert ratings == []

    def test_invalid_media_type_raises(self):
        with pytest.raises(ValueError, match="Unknown rating media_type"):
            parse_rating_entries([], "season")


# ---------------------------------------------------------------------------
# G. parse_export — ZIP input (synthetic in-memory ZIP)
# ---------------------------------------------------------------------------

class TestParseExportZip:
    def _make_zip(self, plays: list[dict], username: str = "testuser") -> Path:
        """Create an in-memory Trakt export ZIP and return a tmp Path to it."""
        buf = io.BytesIO()
        folder = f"trakt-export-{username}/"
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            # Chunk history into 250-entry pages
            for page_num, start in enumerate(range(0, len(plays), 250), 1):
                chunk = plays[start: start + 250]
                zf.writestr(
                    f"{folder}watched-history-{page_num}.json",
                    json.dumps(chunk),
                )
            # Profile
            profile = {"username": username}
            zf.writestr(f"{folder}user-profile.json", json.dumps(profile))
        import os
        import tempfile
        fd, name = tempfile.mkstemp(suffix=".zip")
        os.close(fd)  # close the fd so Windows doesn't hold a lock on the file
        tmp = Path(name)
        tmp.write_bytes(buf.getvalue())
        return tmp

    def test_zip_parsed_correctly(self):
        plays_data = [
            _movie_entry(history_id=1, watched_at="2024-06-01T18:00:00.000Z"),
            _episode_entry(history_id=2, watched_at="2024-06-02T20:00:00.000Z"),
        ]
        zip_path = self._make_zip(plays_data, username="testuser")
        try:
            export = parse_export(zip_path)
            assert export.username == "testuser"
            assert export.plays_raw_count == 2
            assert len(export.plays) == 2
        finally:
            zip_path.unlink(missing_ok=True)

    def test_zip_username_extracted(self):
        zip_path = self._make_zip([], username="myname")
        try:
            export = parse_export(zip_path)
            assert export.username == "myname"
        finally:
            zip_path.unlink(missing_ok=True)

    def test_zip_plays_sorted_newest_first(self):
        plays_data = [
            _movie_entry(history_id=1, tmdb_id=1, watched_at="2024-01-01T10:00:00.000Z"),
            _movie_entry(history_id=2, tmdb_id=2, watched_at="2024-06-01T10:00:00.000Z"),
        ]
        zip_path = self._make_zip(plays_data)
        try:
            export = parse_export(zip_path)
            assert export.plays[0].watched_at > export.plays[1].watched_at
        finally:
            zip_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# H. Integration: dedup + bulk flag through parse_export
# ---------------------------------------------------------------------------

class TestParseExportDirectory:
    def test_full_pipeline_dedup_and_bulk(self, tmp_path):
        """parse_export on a directory correctly deduplicates and flags bulk clusters."""
        folder = tmp_path / "trakt-export-testuser"
        folder.mkdir()
        (folder / "user-profile.json").write_text(json.dumps({"username": "testuser"}))

        same_ts = "2020-01-01T20:00:00.000Z"
        # 5 different movies at the same second → bulk cluster
        bulk_plays = [
            _movie_entry(history_id=i, tmdb_id=i, watched_at=same_ts)
            for i in range(BULK_CLUSTER_THRESHOLD)
        ]
        # 1 movie scrobbled twice within 10 min → dedup
        dup_plays = [
            _movie_entry(history_id=10, tmdb_id=999, watched_at="2024-06-01T21:00:00.000Z"),
            _movie_entry(history_id=11, tmdb_id=999, watched_at="2024-06-01T21:10:00.000Z"),
        ]
        all_entries = bulk_plays + dup_plays
        (folder / "watched-history-1.json").write_text(json.dumps(all_entries))

        export = parse_export(folder)

        assert export.username == "testuser"
        assert export.plays_raw_count == 7           # 5 bulk + 2 dup
        assert export.plays_deduplicated_count == 1  # 1 dup removed
        assert export.plays_bulk_flagged_count == BULK_CLUSTER_THRESHOLD
        assert len(export.plays) == 6                # 7 - 1 dup
