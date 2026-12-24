"""Find the compilations."""

import sqlite3


def recompute_compilations(conn: sqlite3.Connection) -> int:
    """Bring the compilation flags of all tracks up to date. Returns how many changed.

    A compilation is an album in one directory with more than one effective album
    artist, or with the tag set. Tracks without an album are never one. A track
    without any artist says nothing about its album. Missing tracks do not count, and
    keep their flags until they return. Only rows that change are written.
    """
    before = conn.total_changes
    conn.execute(
        """
        WITH mixed AS MATERIALIZED (
            SELECT directory, album FROM tracks
            WHERE missing_since IS NULL AND album != ''
            GROUP BY directory, album
            HAVING count(DISTINCT nullif(effective_album_artist, '')) > 1
        ), flags AS MATERIALIZED (
            SELECT id, mixed.album IS NOT NULL AS detected,
                tracks.album != '' AND (compilation_tag OR mixed.album IS NOT NULL) AS effective
            FROM tracks LEFT JOIN mixed USING (directory, album)
            WHERE missing_since IS NULL
        )
        UPDATE tracks SET compilation_detected = detected, compilation_effective = effective
        FROM flags
        WHERE tracks.id = flags.id
            AND (compilation_detected != detected OR compilation_effective != effective)
        """
    )
    return conn.total_changes - before
