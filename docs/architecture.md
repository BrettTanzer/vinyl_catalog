# Vinyl Catalog Architecture

**Status:** Current architecture and implementation specification
**Scope:** Canonical product, data, and deployment architecture  
**Implementation status:** Phase 1 is merged to `main` via PR #1
(merge commit `548293a`). SQLite migrations through version 5, the
`CatalogService`, the local FastAPI API, Discogs cataloging, conservative
MusicBrainz reference-duration enrichment, and a mobile collection-management
UI with album-first add, collection browse/search, location editing, pressing
refinement, and per-track reference details are implemented. The onboarding UI
also supports SleeveScan photo lookup through Google Cloud Vision and Discogs.
Photos and OCR evidence are transient: they are not persisted with the catalog.
Listener-driven identification and persistent media upload remain absent from
the merged baseline. Integration-branch work adds migration 005, review-flagged
rapid onboarding, manual playback selection, and experimental Home Assistant
packaging tested on HA Green with a test database; Listener-driven
identification remains unimplemented. See
[development.md](./development.md). This document does not define SQLite DDL.

## 1. Purpose

Vinyl Catalog is a personal database for Brett's physical vinyl collection. Its
first deployment target is Home Assistant Green, with a design that can later
be packaged and distributed as a Home Assistant app/add-on.

This document records the currently locked concepts and constraints. It is the
canonical planning reference for the application.

## 2. Vinyl Catalog V1 design principle

> Build the database the current approximately 200-record personal collection
> needs today, while structuring it so it can be extended later. Do not add
> complexity until there is an actual requirement for it.

Apply this principle across V1 architecture and when interpreting open schema
decisions or unspecified implementation choices:

- Prefer simple designs over generalized or enterprise-style designs.
- Do not add speculative functionality for hypothetical future requirements.
- External services support Vinyl Catalog but do not define its canonical data
  model.
- Preserve inexpensive and obvious extension points where useful.
- Future publication and distribution should encourage clean architecture,
  but must not inflate the V1 implementation.
- Home Assistant Green remains the initial deployment target.
- Add complexity later only when a concrete requirement justifies it.

## 3. Scope and ownership

- **Vinyl Catalog** owns the durable collection catalog and permanent Audio
  References.
- **Vinyl Listener** owns Temporary Captures and their temporary lifecycle.
- A capture may be explicitly promoted when it is useful. Promotion creates a
  permanent Audio Reference under Vinyl Catalog ownership; capture data is
  disposable by default.
- Temporary and permanent audio storage must remain both physically and
  logically separated. The exact promotion, retention, and cleanup mechanics
  are not specified here.
- This is a personal catalog initially. Distribution is a future deployment
  goal, not a reason to couple the canonical model to an external provider.

## 4. Canonical collection model

The canonical entity relationships are:

```text
Album → Release → Copy
Release → Disc → Side → Track
Track → zero or more Audio References
Identification Event → zero or more Identification Candidates
```

These are conceptual relationships, not a prescribed table layout or
cardinality beyond what is explicitly stated.

### Album

An Album represents a conceptual musical album, independent of any particular
issue or pressing. Albums have many-to-many Artist relationships through
AlbumArtist association entities.

### Release

A Release represents a specific issue or pressing of an Album. A Release may
contain one or more physical Discs; each Disc belongs to one Release.

### Copy

A Copy represents Brett's actual physical copy of a Release. Each Copy has:

- An internal UUID.
- A permanent, human-readable identifier in the `VINYL-####` format.
- Nullable media and sleeve grades using the approved V1 vocabulary.
- Separate `media_condition_notes` and `sleeve_condition_notes`.
- A Boolean `sealed` value and a distinct text `playable_status`.
- An optional current Location.
- Current loan recipient and optional loan date/notes when On Loan.
- A pressing status (`unresolved`, `probable`, or `exact`); a Discogs release
  ID may be linked when the pressing is probable or exact.

Ownership is implicit because V1 is Brett's personal collection; ownership is
not stored redundantly on each Copy.

The human-readable identifier is permanent and distinct from the UUID. The
identifier is unique, allocated sequentially beginning with `VINYL-0001`, and
is never automatically reused, including after a Copy is deliberately deleted.
This specification does not define behavior beyond the four-digit identifier
range.

The approved initial media and sleeve grading values are `M`, `NM`, `VG+`,
`VG`, `G+`, `G`, `F`, and `P`. Grades may be null until a Copy is graded.
Condition observations remain in the separate `media_condition_notes` and
`sleeve_condition_notes` fields.

`sealed` is Boolean. `playable_status` is separate text with approved initial
values `playable`, `sealed`, `do_not_play`, `damaged`, and `unknown`. A sealed
Copy is not automatically considered playable or unplayable.

### Location

Location answers: "Where is this physical Copy currently located?" A simple
Location has:

- `location_id`: internal UUID.
- `name`: human-readable location name.
- `location_type`: simple classification, such as `home` or `on_loan`.
- `description`: optional description.
- `created_at`: creation timestamp.

A physical Copy may optionally reference one Location. The initial locations are
Cannon Beach Home, NYC Home, Seattle Home, and On Loan. The three home
locations are distinct and must not be collapsed into a generic Home. These
are initial data values, not a closed enumeration; additional locations can
be added without changing the design.

When a Copy is On Loan, Vinyl Catalog can record `loaned_to` (who has the
record), optional `loaned_at`, and optional `loan_notes`. This is a simple
record of the current location and recipient, not a loan-management subsystem.
When the Location is On Loan, `loaned_to` is required through application
validation; the date and notes are optional.
V1 does not add People or Contacts, loan transaction/history tables,
reminders, return workflows, or room/cabinet/shelf hierarchies.

### Catalog metadata

Vinyl Catalog V1 requires only minimal catalog-level metadata:

- `catalog_id`: permanent internal UUID identifying this Vinyl Catalog.
- `catalog_name`: human-readable catalog name.
- `schema_version`: database schema version, so future application versions
  can recognize the schema and support migrations without rebuilding the
  collection.
- `created_at`: catalog creation timestamp.
- `updated_at`: last catalog-level update timestamp.

Catalog metadata is not a general settings system. It does not contain
application settings, Home Assistant configuration, Discogs/MusicBrainz/Shazam
configuration or credentials, other API credentials, audio or image storage
configuration, user profiles, synchronization state, publishing status,
backup history, or detailed provenance. VINYL-#### allocation is not decided
by this metadata decision and remains an implementation choice.

### Disc, Side, and Track

- A Disc is an individual physical record belonging to a Release.
- A Side is a playable side of a Disc.
- A Track belongs to a Side.
- Tracks have many-to-many Artist relationships through TrackArtist
  association entities.
- Track supports nullable integer-millisecond `printed_duration_ms`,
  `catalog_duration_ms`, and `verified_duration_ms` values. A Track may have
  no known duration. `catalog_duration_source` records whether a catalog
  duration came from Discogs or MusicBrainz; a verified duration is measured.
- Track supports nullable `transition_type` and `transition_notes`. Initial
  transition types are `standard_gap`, `short_gap`, `continuous`, `fade`,
  `spoken`, `applause`, and `unknown`.

### Reference timing enrichment

Discogs imports may populate a Release's tracklist, per-track credits, and
catalog durations. MusicBrainz is an optional read-only source for filling
missing catalog durations; it never replaces an existing duration. A candidate
must match the normalized Album title, artist credit, and complete ordered
tracklist, and there must be exactly one matching MusicBrainz Release. If there
is no match or more than one match, the catalog remains unchanged. Requests
respect a minimum one-request-per-second interval and use a descriptive
User-Agent.

The record detail UI presents stored printed, catalog, and verified durations,
their available source/transition metadata, and per-track artist credits. It
omits fields that are not known. This enrichment does not require a separate
schema change; the existing nullable duration-source field records provenance.

### Artist

An Artist has an internal UUID, canonical name, optional sort name, artist
type, notes, and timestamps. Artist aliases are supported separately so
alternate names do not require duplicate Artist identities.

AlbumArtist and TrackArtist association entities connect Artists to Albums and
Tracks. Each relationship supports a role, the credited/display name used on
that Album or Track, and an ordering/position.

### Identifier

Vinyl Catalog V1 uses a simple generic Identifier concept. Each Identifier has
only the following conceptual information:

- `identifier_id`: internal UUID.
- `entity_type`: the kind of catalog entity it identifies.
- `entity_id`: the specific entity it identifies.
- `type`: identifier type.
- `value`: identifier value exactly as stored.
- `source`: where the identifier came from.
- `notes`: optional human-readable notes.
- `created_at`: creation timestamp.

Identifiers may attach at the appropriate catalog level, such as Artist,
Album, Release, Side, or Track. Initial identifier types may include Discogs
IDs, MusicBrainz IDs, barcodes, catalog numbers, matrix/runout, and ISRC where
applicable. Do not add elaborate identifier semantics to support hypothetical
future sources.

The permanent `VINYL-####` identifier remains a first-class property of Copy;
it is not merely a generic Identifier.

V1 does not design normalized identifier values, verification-state systems,
primary/secondary semantics, conflict-resolution systems,
rejected-identifier history, elaborate identifier provenance, complex
cross-provider uniqueness rules, or speculative provider-specific identifier
structures. These may be added later if an actual requirement emerges.

### Audio Reference

An Audio Reference is a permanent catalog reference associated with a Track.
There may be zero or more Audio References for a Track. An Audio Reference may
contain a retained local audio sample, a fingerprint, or both. It may also
identify which physical Copy supplied the audio.

Audio storage backends must be configurable so the storage location or backend
can change later without redesigning the catalog schema. Audio files are not
stored as SQLite BLOBs: SQLite stores metadata and file references only.
V1 uses `storage_backend = local`. Specific file formats, reference metadata,
and storage migration behavior remain unspecified.

### Personal images

Brett can store personal photographs of Albums and physical Copies as part of
Vinyl Catalog. Image files are stored outside SQLite; SQLite stores the
corresponding Image record and file/path reference. Personal photographs and
other locally retained catalog images are persistent user data and survive
application upgrades. Provider/external artwork and personal photographs may
coexist.

For V1, an Image may have a nullable `local_file_ref`, a nullable
`external_url`, or both. It has an `is_primary` Boolean so a UI can select the
preferred/default Image when several exist. Every Image must reference local
content, external content, or both. Additional Image metadata, attribution,
ordering, variants, and generalized image-management behavior are not
required.

### Identification Event and Candidate

An Identification Event records the history of an identification attempt.
Each event may have zero or more Identification Candidates. External provider
confidence and internally normalized confidence are separate concepts and
must not be conflated.

Provider identifiers and results attach to Vinyl Catalog's independent model;
Discogs, MusicBrainz, Shazam, or another external system does not define the
canonical entities or their identifiers.

## 5. Temporary capture lifecycle

A Temporary Capture is explicitly temporary, is owned by Vinyl Listener, and
is disposable by default. Its lifecycle is:

```text
capturing → ready → identifying
                         ├─ resolved/discard
                         ├─ resolved/promote
                         └─ unresolved/hold

capturing, ready, identifying, or unresolved/hold → expired
capture failure → capture_failed
```

`resolved/discard` and `resolved/promote` are distinct outcomes. Promotion is
an explicit action that makes a useful capture into a permanent Audio
Reference owned by Vinyl Catalog. `unresolved/hold` retains a capture for
later handling; it does not make it permanent. Expiration and capture failure
are lifecycle outcomes, not permanent catalog records.

The lifecycle states and ownership are fixed; transition rules, retention
periods, retry behavior, and the precise effect of promotion on temporary
files remain open implementation details.

## 6. Data and integration boundaries

- The canonical model is independent of provider-specific schemas.
- Provider identifiers, candidate results, and provider confidence may be
  recorded as supporting information, without making provider IDs canonical
  entity keys.
- Album and Track Artist relationships accommodate multiple artists using the
  Artist and association concepts defined above.
- SQLite is the initial catalog database. It holds catalog metadata and audio
  file references, never audio-file BLOBs.
- Audio storage is abstracted behind configurable backends; V1 uses the
  `local` backend. The storage layout is not yet selected.
- No API, network protocol, authentication model, or Vinyl Listener integration
  mechanism is prescribed by this planning specification.

## 7. Deployment path

The intended path is:

1. Develop and test Vinyl Catalog in this repository.
2. Use SQLite as the initial catalog database.
3. Package Vinyl Catalog as a Home Assistant app/add-on.
4. Deploy it to Home Assistant Green.
5. Preserve a future path to publishing and distribution.

The initial Home Assistant Green deployment is local. Packaging and
distribution must be considered in the architecture, but the eventual
publishing channel, release process, support policy, and distribution model
have not been chosen.

### Application and persistent user data

The architectural requirement is: **Application code is replaceable. Catalog
data is persistent.**

Vinyl Catalog application/container code can be replaced and updated.
Application upgrades must not require rebuilding Brett's personal catalog.
The application/container must not treat the following as disposable
application assets:

- `vinyl_catalog.db`.
- Personal album/record photographs and other locally retained catalog images.
- Permanent Audio References.
- Permanent fingerprints/reference data stored outside the database.

This user data must survive normal application/container upgrades. Temporary
Vinyl Listener captures remain logically and physically separate from
permanent Vinyl Catalog Audio References and disposable under the locked
Temporary Capture lifecycle. Explicit promotion changes a Temporary Capture
from disposable working data into persistent Vinyl Catalog user data.

This planning decision does not select Home Assistant filesystem paths,
persistent-volume/mount implementation, image-directory layout, or
Audio-Reference directory layout.

## 8. Explicit non-goals for this planning phase

- Do not generate or apply SQLite schema, migrations, or application code.
- Do not create database files, Docker/container configuration, or Home
  Assistant packaging.
- Do not implement the Image schema or select Home Assistant storage paths,
  volume/mount details, or image/audio directory layouts.
- Do not make an external identification provider the source of canonical
  entities or identity.
- Do not store audio files in SQLite.
