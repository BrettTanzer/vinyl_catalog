"""SQLite connection, migration, and validation helpers for Vinyl Catalog."""

from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from typing import Iterator, Mapping, Tuple, Union
from uuid import uuid4


INITIAL_SCHEMA_VERSION = 1
SCHEMA_VERSION = 9
CATALOG_NAME = "Vinyl Catalog"
VINYL_SEQUENCE_KEY = "copy_vinyl"
INITIAL_LOCATIONS = (
    ("Cannon Beach Home", "home"),
    ("NYC Home", "home"),
    ("Seattle Home", "home"),
    ("On Loan", "on_loan"),
)

_MIGRATIONS = {
    INITIAL_SCHEMA_VERSION: Path(__file__).parent / "migrations" / "001_initial.sql",
    2: Path(__file__).parent / "migrations" / "002_copy_pressing_status.sql",
    3: Path(__file__).parent / "migrations" / "003_track_duration_source.sql",
    4: Path(__file__).parent / "migrations" / "004_playback_selection.sql",
    5: Path(__file__).parent / "migrations" / "005_copy_needs_review.sql",
    6: Path(__file__).parent / "migrations" / "006_playback_devices.sql",
    7: Path(__file__).parent / "migrations" / "007_playback_device_metadata.sql",
    8: Path(__file__).parent / "migrations" / "008_playback_queue_state.sql",
    9: Path(__file__).parent / "migrations" / "009_gemini_duration_source.sql",
}
_IDENTIFIER_TARGETS = {
    "artist": ("artist", "artist_id"),
    "album": ("album", "album_id"),
    "release": ("release", "release_id"),
    "side": ("side", "side_id"),
    "track": ("track", "track_id"),
}
_CANDIDATE_TARGETS = dict(
    _IDENTIFIER_TARGETS,
    copy=("copy", "copy_id"),
    disc=("disc", "disc_id"),
)


def new_uuid() -> str:
    """Return an application-generated canonical UUID string."""
    return str(uuid4())


def utc_timestamp() -> str:
    """Return an application-generated UTC ISO-8601 timestamp ending in Z."""
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace(
        "+00:00", "Z"
    )


def _apply_initial_migration(connection: sqlite3.Connection) -> None:
    migration_path = _MIGRATIONS[INITIAL_SCHEMA_VERSION]
    migration_sql = migration_path.read_text(encoding="utf-8")

    try:
        connection.executescript(migration_sql)
        now = utc_timestamp()
        connection.execute(
            """
            INSERT INTO catalog (
                catalog_id, catalog_name, schema_version, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (new_uuid(), CATALOG_NAME, INITIAL_SCHEMA_VERSION, now, now),
        )
        connection.execute(
            """
            INSERT INTO vinyl_id_sequence (sequence_key, last_allocated)
            VALUES (?, 0)
            """,
            (VINYL_SEQUENCE_KEY,),
        )
        connection.executemany(
            """
            INSERT INTO location (
                location_id, name, location_type, description, created_at
            ) VALUES (?, ?, ?, NULL, ?)
            """,
            [
                (new_uuid(), name, location_type, utc_timestamp())
                for name, location_type in INITIAL_LOCATIONS
            ],
        )
        connection.execute(f"PRAGMA user_version = {INITIAL_SCHEMA_VERSION}")
        connection.commit()
    except Exception:
        if connection.in_transaction:
            connection.rollback()
        raise


def _apply_pending_migrations(connection: sqlite3.Connection) -> None:
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version > SCHEMA_VERSION:
        raise sqlite3.DatabaseError(
            f"Database schema version {version} is not supported"
        )
    while version < SCHEMA_VERSION:
        next_version = version + 1
        migration_path = _MIGRATIONS.get(next_version)
        if migration_path is None:
            raise sqlite3.DatabaseError(
                f"No migration is available for database schema version {next_version}"
            )
        try:
            connection.executescript(
                migration_path.read_text(encoding="utf-8")
            )
        except Exception:
            if connection.in_transaction:
                connection.rollback()
            raise
        version = connection.execute("PRAGMA user_version").fetchone()[0]


def _validate_current_database(connection: sqlite3.Connection) -> None:
    user_version = connection.execute("PRAGMA user_version").fetchone()[0]
    if user_version != SCHEMA_VERSION:
        raise sqlite3.DatabaseError(
            f"Database migration version {user_version} does not match "
            f"supported version {SCHEMA_VERSION}"
        )

    catalogs = connection.execute(
        "SELECT schema_version FROM catalog"
    ).fetchall()
    if len(catalogs) != 1 or catalogs[0]["schema_version"] != SCHEMA_VERSION:
        raise sqlite3.DatabaseError(
            f"The database must contain exactly one Catalog row at schema version {SCHEMA_VERSION}"
        )

    sequence_rows = connection.execute(
        """
        SELECT last_allocated
        FROM vinyl_id_sequence
        WHERE sequence_key = ?
        """,
        (VINYL_SEQUENCE_KEY,),
    ).fetchall()
    if len(sequence_rows) != 1:
        raise sqlite3.DatabaseError(
            "The database must contain the Copy VINYL allocation state"
        )

    violations = connection.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise sqlite3.DatabaseError(
            f"Database contains {len(violations)} foreign-key violation(s)"
        )


def open_database(
    path: Union[str, Path], *, check_same_thread: bool = True
) -> sqlite3.Connection:
    """Open, migrate, and validate a Vinyl Catalog database."""
    database_path = str(path)
    if not database_path:
        raise ValueError("A database path is required")
    if database_path != ":memory:":
        expanded_path = Path(database_path).expanduser()
        expanded_path.parent.mkdir(parents=True, exist_ok=True)
        database_path = str(expanded_path)

    connection = sqlite3.connect(
        database_path,
        timeout=30,
        isolation_level=None,
        check_same_thread=check_same_thread,
    )
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        if connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            raise sqlite3.DatabaseError("Could not enable SQLite foreign keys")

        user_version = connection.execute("PRAGMA user_version").fetchone()[0]
        if user_version == 0:
            _apply_initial_migration(connection)
        elif user_version > SCHEMA_VERSION:
            raise sqlite3.DatabaseError(
                f"Database schema version {user_version} is not supported"
            )

        _apply_pending_migrations(connection)
        _validate_current_database(connection)
        return connection
    except Exception:
        connection.close()
        raise


@contextmanager
def database_connection(
    path: Union[str, Path], *, check_same_thread: bool = True
) -> Iterator[sqlite3.Connection]:
    """Open a database for a scope and always close its connection."""
    connection = open_database(path, check_same_thread=check_same_thread)
    try:
        yield connection
    finally:
        connection.close()


def allocate_next_vinyl_id(connection: sqlite3.Connection) -> str:
    """Atomically allocate the next permanent VINYL-#### identifier.

    If the caller already has a transaction open, the allocation participates
    in it so Copy creation can commit or roll back as one unit.
    """
    owns_transaction = not connection.in_transaction
    savepoint = "vinyl_id_allocation"
    if owns_transaction:
        connection.execute("BEGIN IMMEDIATE")
    else:
        connection.execute(f"SAVEPOINT {savepoint}")

    try:
        row = connection.execute(
            """
            SELECT last_allocated
            FROM vinyl_id_sequence
            WHERE sequence_key = ?
            """,
            (VINYL_SEQUENCE_KEY,),
        ).fetchone()
        if row is None:
            raise sqlite3.DatabaseError("Copy VINYL allocation state is missing")

        next_number = row["last_allocated"] + 1
        connection.execute(
            """
            UPDATE vinyl_id_sequence
            SET last_allocated = ?
            WHERE sequence_key = ?
            """,
            (next_number, VINYL_SEQUENCE_KEY),
        )
        if owns_transaction:
            connection.commit()
        else:
            connection.execute(f"RELEASE SAVEPOINT {savepoint}")
    except Exception:
        if owns_transaction and connection.in_transaction:
            connection.rollback()
        elif connection.in_transaction:
            connection.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            connection.execute(f"RELEASE SAVEPOINT {savepoint}")
        raise

    return f"VINYL-{next_number:04d}"


def validate_copy_loan(
    connection: sqlite3.Connection,
    location_id: Union[str, None],
    loaned_to: Union[str, None],
) -> None:
    """Validate the approved application-level On Loan recipient requirement."""
    if location_id is None:
        return

    row = connection.execute(
        "SELECT location_type FROM location WHERE location_id = ?",
        (location_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"Unknown Location: {location_id}")
    if row["location_type"] == "on_loan" and not (loaned_to and loaned_to.strip()):
        raise ValueError("loaned_to is required when the Copy is On Loan")


def validate_identifier_target(
    connection: sqlite3.Connection,
    entity_type: str,
    entity_id: str,
) -> None:
    """Validate an Identifier's polymorphic target without adding a foreign key."""
    _validate_polymorphic_target(
        connection, entity_type, entity_id, _IDENTIFIER_TARGETS, "Identifier"
    )


def validate_candidate_target(
    connection: sqlite3.Connection,
    entity_type: str,
    entity_id: str,
) -> None:
    """Validate a matched Identification Candidate target at the application layer."""
    _validate_polymorphic_target(
        connection, entity_type, entity_id, _CANDIDATE_TARGETS, "Candidate"
    )


def _validate_polymorphic_target(
    connection: sqlite3.Connection,
    entity_type: str,
    entity_id: str,
    supported_targets: Mapping[str, Tuple[str, str]],
    reference_name: str,
) -> None:
    target = supported_targets.get(entity_type)
    if target is None:
        raise ValueError(f"Unsupported {reference_name} entity type: {entity_type}")

    table_name, id_column = target
    row = connection.execute(
        f"SELECT 1 FROM {table_name} WHERE {id_column} = ?",
        (entity_id,),
    ).fetchone()
    if row is None:
        raise ValueError(
            f"No {entity_type} catalog entity exists with ID {entity_id}"
        )
