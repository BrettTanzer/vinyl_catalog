# Development

## Python and dependencies

The supported development/test baseline is CPython 3.15.x; the current tested
patch version is 3.15.2. Runtime dependencies, including pinned transitive
versions, are listed in `src/requirements.txt`, referenced by the root
`requirements.txt`. API test-client dependencies are separate in
`requirements-dev.txt`.

Install the API and test dependencies from the repository root:

```powershell
python -m pip install -r requirements-dev.txt
```

FastAPI 0.165.0 and Uvicorn 0.54.0 are runtime dependencies. The Starlette
test client uses HTTPX2 2.16.2. No multipart parser, ORM, or async SQLite
dependency is installed. These packages installed successfully in a fresh
CPython 3.15.2 Windows ARM64 environment. The experimental Home Assistant
Linux ARM64 container has also built and started.

## App logs

In Home Assistant, open Settings > Apps and select Vinyl Catalog or Vinyl
Listener Local, then open the Log tab. Catalog's app logs include timestamps,
Discogs search terms and result counts, Gemini identification attempts and
failures, sleeve candidate IDs, and pressing-selection/refinement outcomes.
Manual search terms can contain album, artist, barcode or catalog-number
details; review logs before sharing them. Sleeve-derived search text is not
logged. Photos, credentials,
full provider responses and full sleeve text are not deliberately logged.
Successful routine Listener selection polls are omitted from Catalog's access
log; failed polls and other requests remain visible.

Listener's MQTT-discovered Debug Diagnostics switch controls verbose output
and gap-shadow diagnostics without a restart. Debug also retains audio samples
in shared storage; turning it off does not remove previously retained samples.
Basic Listener events and Catalog provider logs remain on. Repository defaults
are off, but existing HA options or a retained MQTT switch command can keep
diagnostics enabled.

Catalog has its own MQTT-discovered Debug Diagnostics switch, independent of
Listener. Its `debug_mode` app option defaults to false. The app optionally
discovers the MQTT service through Supervisor and retries if it is unavailable;
normal Catalog operation does not require MQTT. Each installed app slug gets
its own switch, so Catalog and Catalog Preview can be controlled separately.
The broker retains switch commands across Catalog restarts; broker restart
persistence depends on its configuration. Debug adds safe stage/count details,
not transient sleeve text, photos, prompts, responses or credentials. Existing
saved options or a retained switch command can override the fresh-install
default. Deployment and enabling Preview diagnostics require separate approval.

## Turntable intent, ownership, and runout

`home_assistant/turntable_control.yaml` is the Home Assistant control package.
It replaces the stale persistent ON/OFF switch trigger with momentary
**Start Turntable** and **Stop Turntable** buttons. Start records user intent,
adopts an existing `media_album_name == "Turntable"` session when possible,
otherwise loads the Turntable radio and verifies that HomeView enters Playing.
Stop clears intent and ownership and only stops a HomeView session still owned
by the Turntable queue.

The package tracks three independent states across transitions:

- `turntable_intent`: the user still wants vinyl playback.
- `turntable_owned`: the configured HomeView player still belongs to Turntable.
- `turntable_auto_runout_waiting`: an automatic runout pause is awaiting the
  next side.

Manual Pause and runout pause therefore cannot be confused. A native
playing-to-paused/idle transition latches the existing manual-pause helper and
blocks automatic resume until Start Turntable is pressed again. Apple Music or
another queue taking over clears intent and ownership; vinyl audio cannot
interrupt it. Home Assistant startup clears all transient intent/ownership
state, and the legacy `HomeView Turntable Control` automation is disabled so a
persistent switch cannot race the button model.

The runout helpers start off. A source runout candidate waits five seconds,
then records runout ownership before pausing so the pause transition itself is
not interpreted as a manual pause. Fresh next-side music resumes only when
intent, ownership, source freshness, and the absence of manual pause all remain
valid. The package still reports failed pause/resume through notifications.

The previous `turntable_runout.yaml` package was opt-in and installed on Green
after a backup and configuration check. Its live automatic pause/resume test
succeeded, but its persistent switch and stale ownership behavior are replaced
by this control package.

Do not add keepalive playback to prevent the observed paused-to-idle
transition. Waiting ownership survives it.

Listener suppresses new recognition while the source reports runout, without
stopping source monitoring. Cancellation of an already-running capture is
covered by automated tests but was not exercised in that live test.

The five seconds start at the **source candidate**, not at the speaker. Playback
can pause too early or too late, and one coincident announcement does not verify
timing. Brett chose to defer speaker-output alignment as a future enhancement
and live with the current timer for now. The existing announcement is unchanged. Brett skipped the 60-second
waiting reminder and announcement chime, and confirmed the observed volume
changes during both announcements were his own. Waiting artwork and reliable
speaker-output alignment are not implemented; recognition suppression belongs
to Listener, not this package. The YAML tests validate its guard structure, not
Home Assistant execution, Music Assistant behavior, or audible timing.

## SQLite database layer

- Database connection and initialization code: `src/vinyl_catalog/database.py`
- Migration 001 schema: `src/vinyl_catalog/migrations/001_initial.sql`
- CRUD and catalog service: `src/vinyl_catalog/service.py`
- Local FastAPI application: `src/vinyl_catalog/api.py`
- Database, service, and API tests: `tests/test_database.py`,
  `tests/test_service.py`, `tests/test_api.py`

The database path is supplied by the caller. The API reads `VINYL_CATALOG_DB`;
if unset, it uses `vinyl_catalog.db` in the current working directory. The
experimental add-on sets a persistent Home Assistant path, as described below.

From the repository root in PowerShell, initialize or open a development
database with:

```powershell
$env:PYTHONPATH = "src"
python -c "from vinyl_catalog.database import open_database; open_database('vinyl_catalog.db').close()"
```

The generated database is ignored by Git. To run the complete database,
service, and API test suite:

```powershell
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
```

`PRAGMA user_version` records the applied migration version. Migration 001
creates V1 and sets that value to 1 in the same transaction as the initial
Catalog row, VINYL allocation state, and seed Locations. The Catalog row also
stores `schema_version = 1`. Opening an existing V1 database validates both
version markers and does not reseed or reset allocation state. Future schema
changes must add a new numbered migration and advance these markers without
re-running Migration 001.

The initial Catalog name is `Vinyl Catalog`; UUIDs and timestamps for the
Catalog and seed Locations are generated by the application during migration.
Connections use SQLite autocommit mode; callers that need a multi-statement
unit of work must start and finish an explicit transaction. VINYL allocation
uses an immediate transaction when called alone and participates in an active
caller transaction when called within one. This allows Copy creation and ID
allocation to commit or roll back together.

## Local HTTP API

Start the synchronous local API from the repository root in PowerShell:

```powershell
$env:PYTHONPATH = "src"
$env:VINYL_CATALOG_DB = "vinyl_catalog.db"
python -m uvicorn vinyl_catalog.api:app --host 127.0.0.1 --port 8000
```

The API initializes the configured database through the existing database
layer at startup. Each request receives its own database connection and
`CatalogService`; the connection is closed when the request finishes. The API
does not select a production Home Assistant path, and the bind/port shown are
for local development only.

The Home Assistant add-on definition in `src/config.yaml` uses ingress without
publishing a host port, and stores its SQLite database at
`/data/vinyl_catalog.db`. In add-on mode the server accepts ingress from the
Supervisor; a configured Listener key of at least 32 URL-safe characters grants only
read access to `GET /api/playback/selection` on the internal add-on network.
Use a unique secret generated from at least 32 random bytes, encoded as
URL-safe base64 without padding. The Listener connects only to the local app
hostname; the HTTP traffic is not encrypted from observers on the internal
network. The selection response includes personal copy details. Do not copy an existing
database into add-on storage without a verified backup and an explicit
migration decision. The integration-branch image built and ran on HA Green.
Ingress selection and restart persistence were tested with a synthetic
database. Live authenticated Listener reads succeeded, while unauthenticated
reads and authenticated deletes from another app were denied. Persistence
across upgrades remains untested.

The collection UI can select or clear a playback copy. The selection is
persisted in schema version 4, and the selection API returns that copy's
current record, including available side and track timings. Selection alone
does not identify the playing track or affect the Listener.

## Discogs-assisted cataloging

The read-only provider boundary is `src/vinyl_catalog/discogs.py`. The
provider-neutral mapping, pressing comparison, preview, and import workflow is
in `src/vinyl_catalog/cataloging.py`; both call through `CatalogService` for
permanent catalog writes.

Configure optional development access with environment variables:

- `DISCOGS_TOKEN` - personal access token; never place a real value in source
  control or commit it to an `.env` file.
- `DISCOGS_USER_AGENT` - optional distinctive application User-Agent.
- `DISCOGS_TIMEOUT_SECONDS` - optional bounded request timeout; defaults to
  10 seconds.
- `GOOGLE_VISION_API_KEY` - optional server-side Cloud Vision key for sleeve
  photo lookup. The browser never receives this value.
- `GOOGLE_VISION_TIMEOUT_SECONDS` - optional bounded Vision timeout; defaults
  to 12 seconds.
- `GEMINI_API_KEY` - optional server-side Gemini image-identification key.
- `GEMINI_TIMEOUT_SECONDS` - optional bounded Gemini timeout; defaults to 20
  seconds.

Example placeholder configuration in PowerShell:

```powershell
$env:DISCOGS_TOKEN = "your-local-token"
$env:DISCOGS_USER_AGENT = "VinylCatalog/1.0 (local personal catalog)"
$env:DISCOGS_TIMEOUT_SECONDS = "10"
$env:GOOGLE_VISION_API_KEY = "your-local-vision-key"
$env:GEMINI_API_KEY = "your-optional-gemini-key"
```

Tests inject mocked HTTP responses and do not require a token or internet
access. Authentication uses only the Discogs token header and the token is never
included in API responses or provider exceptions. The HTTP client is read-only
and uses the official `/database/search` and `/releases/{id}` endpoints. It
does not retry indefinitely and parses Discogs rate-limit headers.

Cataloging routes are under `/api/cataloging/discogs`:

- `POST /search/barcode`
- `POST /search/artist-title`
- `POST /search/catalog-number`
- `GET /releases/{release_id}`
- `POST /compare`
- `POST /preview`
- `POST /import`

SleeveScan routes are under `/api/cataloging/sleevescan`:

- `GET /status` - Boolean provider configuration only; never returns keys.
- `POST /search` - manual artist/album text fallback.
- `POST /photo` - a resized JPEG (maximum 3,000,000 bytes).

The photo route sends the transient JPEG to Gemini.
Gemini's grounded artist, album, and search clues become the first Discogs
queries. Discogs must resolve those clues to an album master; Discogs receives
search text and release/master IDs, never the photo. Gemini's observed sleeve
text supplies fallback Discogs queries. Cloud Vision is not called by this route.
The app does not persist the photo, OCR text, or match explanation. A returned
Discogs designated main release is displayed as reference metadata and is not
linked as the physical Copy's pressing.

When a `GEMINI_API_KEY` is configured, the same transient JPEG is sent to
Gemini with Google Search grounding.
Gemini returns structured artist, album, observed text, and Discogs-query clues;
Catalog persists neither the photo nor Gemini's response and still resolves
the album through Discogs. Catalog also checks the verified master's release
versions when Gemini supplies catalog number, label, country, and/or year. A
unique Discogs version becomes reference metadata only; the Copy remains
unresolved. “Why these matches?” labels Gemini-derived queries.

Rapid-fire onboarding creates the Copy with unknown/empty optional fields and
`pressing_status = unresolved`. The Review action also sets the persistent
`needs_review` flag. The collection can filter those copies, and record detail
can clear the flag after review. Schema version 5 preserves existing Copies
with `needs_review = 0`.

The workflow is search, select and compare, retrieve detail, preview, and only
then perform an explicit confirmed import. Previews and searches create no
catalog rows and do not allocate a VINYL ID. Provider duration is stored only
as catalog duration with its provider recorded; Discogs does not supply
independently verified timing.
Copy location, grades, condition notes, sealed state, playable status, loan
data, and personal photographs remain user-owned fields. `VINYL-####` values
are allocated by `CatalogService`.

## MusicBrainz duration completion

The optional provider client and conservative matching logic are in
`src/vinyl_catalog/musicbrainz.py`. No API key is required. The client sends a
descriptive User-Agent, spaces request starts by at least one second, and uses
an eight-second timeout by default. `MUSICBRAINZ_USER_AGENT` and
`MUSICBRAINZ_TIMEOUT_SECONDS` can override those defaults.

`POST /api/releases/{release_id}/durations/musicbrainz` searches MusicBrainz
and fills only missing catalog durations when exactly one release matches the
catalog album title, artist credit, and complete ordered tracklist. Existing
durations are never overwritten; ambiguous or unmatched results make no
changes. Provider errors are returned explicitly. The record detail page
shows the action only when at least one track lacks a catalog duration.
Fixture-backed tests do not require network access.

When structured MusicBrainz matching cannot resolve timings, the detail page
can request a Gemini proposal. Gemini uses Google Search, must preserve the
exact ordered local track titles, and returns review-only durations with source
URLs. Catalog writes nothing until the user explicitly applies the proposal.
Applied values are provenance-labeled `gemini_reviewed` and never change a
Copy's pressing status or selected release.

## Mobile cataloging frontend

The same-origin frontend is served by the existing FastAPI application:

- HTML: `src/vinyl_catalog/static/index.html`
- CSS: `src/vinyl_catalog/static/styles.css`
- JavaScript: `src/vinyl_catalog/static/app.js`

Start it from the repository root:

```powershell
$env:PYTHONPATH = "src"
$env:VINYL_CATALOG_DB = "vinyl_catalog.db"
$env:DISCOGS_TOKEN = "your-local-token"
$env:GOOGLE_VISION_API_KEY = "your-local-vision-key"
$env:GEMINI_API_KEY = "your-optional-gemini-key"
python -m uvicorn vinyl_catalog.api:app --host 127.0.0.1 --port 8000
```

Open the cataloging workflow at
[`http://127.0.0.1:8000/`](http://127.0.0.1:8000/). The API remains at
`/api`, documentation at `/docs`, and the JSON schema at `/openapi.json`.
Frontend assets and API requests resolve relative to the application base path
for ingress support; browser JavaScript never receives or sends the Discogs token.

For a manual cataloging test, take or choose a sleeve photo, confirm the likely
album, and choose OK or Review later in rapid-fire mode. The candidate card
keeps track titles and timings, reference matrix/runout, and spine-related
Discogs notes visible, with a “Why these matches?” explanation. Manual barcode,
artist/title, catalog-number, and Release ID lookups remain available. Actual
iPhone Safari and live-provider testing are still required.

Open the generated OpenAPI interface at
[`http://127.0.0.1:8000/docs`](http://127.0.0.1:8000/docs); the JSON schema is
at `http://127.0.0.1:8000/openapi.json`. Duration fields are integer
milliseconds. The API is a thin service boundary and does not expose
Audio References, Identification records, or Temporary Captures. Image
endpoints only manage metadata; they do not read or write image files.

## Catalog service

`CatalogService` wraps an open SQLite connection and provides V1 catalog
operations without introducing an ORM or another dependency:

```python
from vinyl_catalog.database import database_connection
from vinyl_catalog.service import CatalogService

with database_connection("vinyl_catalog.db") as connection:
    catalog = CatalogService(connection)
    album = catalog.create_album("Example Album")
    release = catalog.create_release(album["album_id"], "Original pressing")
    copy = catalog.create_copy(release["release_id"])
    record = catalog.get_catalog_record(copy["vinyl_id"])
```

Records are returned as dictionaries keyed by the SQLite column names.
`get_catalog_record(vinyl_id)` returns the Copy, its Location, Release, Album,
ordered Disc/Side/Track hierarchy, artist credits, identifiers, images, and
Audio References. The service also supports CRUD for catalog metadata, Artist
and alias records, Album, Release, Copy, Location, Disc, Side, Track,
Identifier, Image, Audio Reference, Identification Event, and Identification
Candidate records. Album and Track Artist associations have explicit
set/assign/remove/reorder operations. Disc, Side, and Track ordering can also
be reset with reorder operations. Simple title/name/identifier searches and
lookups by VINYL ID or Location are provided.

Every mutating service operation is transactional. When called inside a
transaction already owned by the caller, it uses a savepoint and leaves the
outer transaction under caller control. Creating a Copy allocates its
`VINYL-####` value and inserts the Copy in the same transaction. Association
replacements, ordering changes, and primary Image selection are atomic.

Deletes respect Migration 001's foreign-key restrictions. A protected delete
raises `ProtectedDeletionError`; invalid input or database constraints raise
`ValidationError`; missing records raise `RecordNotFoundError`. Deleting a
Copy explicitly removes only its Image metadata (not the referenced files);
Audio Reference rows are retained and their optional source-Copy reference is
cleared by the schema's `ON DELETE SET NULL` rule. Other restricted references
must be resolved explicitly before deletion.

The service validates the approved grading, playable-status, transition,
loan-recipient, polymorphic target, Image-primary, and local Audio Reference
rules. Temporary Captures remain outside the catalog service and database.

Use `new_uuid()` for application-generated entity UUIDs and `utc_timestamp()`
for application-generated UTC timestamps. `validate_copy_loan()` and
`validate_identifier_target()` implement the corresponding application-level
checks; candidate target references can be checked with
`validate_candidate_target()`.
