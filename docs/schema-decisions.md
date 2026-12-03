# Vinyl Catalog Schema Decision Log

**Status:** Planning log  
**Purpose:** Record locked schema decisions and distinguish them from
implementation details.

This log is paired with [architecture.md](./architecture.md). O-01 through
O-05 are Locked. The approved implementation decisions below translate those
requirements into the current catalog schema and application.

## Decision status

- **Locked** — specified as a current canonical requirement.
- **Open** — needs a decision; no schema structure is selected here.

## Locked decisions

| ID | Decision | Status |
| --- | --- | --- |
| L-01 | The collection model is Album → Release → Copy, with Release → Disc → Side → Track. | Locked |
| L-02 | Album is conceptual; Release is a specific issue/pressing; Copy is Brett's actual physical copy; Disc is an individual physical record; Side is playable; Track belongs to Side. | Locked |
| L-03 | Each physical Copy has an internal UUID and a unique, permanent human-readable `VINYL-####` identifier. Allocate sequentially beginning with `VINYL-0001`; never automatically reuse an assigned number, including after Copy deletion. | Locked |
| L-04 | Copy carries standard media and sleeve grades, separate media/sleeve condition notes, sealed state, playable status, and an optional Location. V1 ownership is implicit for Brett's personal collection and is not stored per Copy. | Locked |
| L-05 | Album and Track artist relationships must support multiple artists. | Locked |
| L-06 | Track has nullable printed, catalog, and independently verified durations in milliseconds, plus nullable structured transition type and notes useful to Vinyl Listener. | Locked |
| L-07 | A Track has zero or more permanent Audio References. A reference can contain a retained local sample, a fingerprint, or both, and can identify the supplying physical Copy. | Locked |
| L-08 | Identification Event records identification-attempt history and has zero or more Identification Candidates. Provider confidence is distinct from internally normalized confidence. | Locked |
| L-09 | Temporary Capture is owned by Vinyl Listener, disposable by default, and follows the lifecycle documented in the architecture specification. | Locked |
| L-10 | A useful Temporary Capture can be explicitly promoted to a permanent Audio Reference owned by Vinyl Catalog. Temporary and permanent audio storage remain physically and logically separate. | Locked |
| L-11 | Audio files are not SQLite BLOBs. SQLite stores metadata and file references. Audio References support configurable storage backends. | Locked |
| L-12 | External systems (including Discogs, MusicBrainz, and Shazam) do not define the canonical schema; their identifiers and results attach to the independent Vinyl Catalog model. | Locked |
| L-13 | SQLite is the initial catalog database; the target path is repository development/testing, Home Assistant app/add-on packaging, deployment to Home Assistant Green, and eventual publishing/distribution. | Locked |
| O-01 | Artist has an internal UUID, canonical name, optional sort name, artist type, notes, and timestamps. AlbumArtist and TrackArtist association entities provide many-to-many Album/Track relationships with role, credited/display name, and ordering/position. Artist aliases are separate so alternate names do not require duplicate Artist identities. | Locked |
| O-02 | V1 uses a simple generic Identifier with an internal UUID, entity type and ID, type, value exactly as stored, source, optional notes, and creation timestamp. It may attach to Artist, Album, Release, Side, or Track. `VINYL-####` remains a first-class Copy property, not merely a generic Identifier. Avoid speculative identifier semantics and provider-specific structures. | Locked |
| O-03 | V1 Images support personal Album/Copy photos and provider artwork using nullable local file reference/path, nullable external URL, or both, plus an `is_primary` flag. Image files remain outside SQLite and persist as user data. | Locked |
| O-04 | Location answers where a physical Copy is currently located; Copy's Location is optional. When Location is On Loan, `loaned_to` is required through application validation; `loaned_at` and `loan_notes` are optional. The four approved Locations remain extendable data. | Locked |
| O-05 | Catalog metadata is limited to permanent catalog UUID, catalog name, schema version, creation timestamp, and last catalog-level update timestamp. Schema version enables future recognition and migration without rebuilding the collection. It is not a general settings system; VINYL-#### allocation is not part of this decision. | Locked |
| L-14 | V1 serves the current approximately 200-record personal collection with simple designs and no speculative complexity, while preserving inexpensive, obvious extension points. External services support but do not define the canonical model; Home Assistant Green is the initial target; future distribution should encourage clean architecture without inflating V1. Add complexity only for concrete requirements. | Locked |
| L-15 | Application/container code is replaceable and updateable; catalog data is persistent across normal upgrades. Persistent user data includes `vinyl_catalog.db`, personal and locally retained catalog images, permanent Audio References, and permanent fingerprints/reference data stored outside the database. No storage paths or mount implementation are selected. | Locked |
| L-16 | Brett's personal record photographs are supported as persistent Vinyl Catalog user data, stored outside SQLite; SQLite stores the corresponding Image record and file/path reference. Provider artwork and personal photographs may coexist. | Locked |
| L-17 | V1 ownership is implicit because this is Brett's personal collection. Do not store `owner_name` on Copy or add an owner/person/household subsystem. | Locked |
| L-18 | Initial nullable media and sleeve grades are `M`, `NM`, `VG+`, `VG`, `G+`, `G`, `F`, and `P`. Keep `media_condition_notes` and `sleeve_condition_notes` as separate free-text fields. | Locked |
| L-19 | `sealed` is Boolean; `playable_status` is separate text with initial values `playable`, `sealed`, `do_not_play`, `damaged`, and `unknown`. Do not infer playability from sealed state. | Locked |
| L-20 | Use one-based integer ordering for Disc, Side, Track, and ordered Artist credits. Store the printed Side label separately. Track durations are nullable integer milliseconds; `transition_type` and `transition_notes` are nullable, with the approved initial transition types recorded in the architecture. | Locked |
| L-21 | SQLite implementation conventions: UUIDs are canonical hyphenated TEXT; timestamps are application-supplied UTC ISO-8601 TEXT ending in Z; table names are singular; Identifier uses `identifier_type`; Catalog `schema_version` starts at integer 1 and tracks applied migrations; enable foreign keys on every connection. | Locked |
| L-22 | Copy deletion is permitted. Use RESTRICT for important relationships where appropriate and clean up dependencies deliberately. Keep a persistent `VINYL-####` high-water mark so deleted numbers are never reused; clear an Audio Reference's optional source-Copy link and deliberately remove Copy Image metadata before deletion. Do not automatically delete image files. | Locked |
| L-23 | V1 Audio References use `storage_backend = local`; sample/fingerprint payloads remain outside SQLite, while their metadata and file references are stored in SQLite. Keep provider and normalized confidence in separate nullable fields; normalized confidence is nullable and uses 0.0–1.0 when present. Do not retain raw provider payloads or Identification Event status in V1. | Locked |
| L-24 | Temporary Capture metadata remains outside `vinyl_catalog.db` in Vinyl Listener-owned temporary storage. Only permanent identification history and promoted Audio References belong in the Catalog database. | Locked |
| L-25 | An Image targets exactly one Album or Copy, references local content, external content, or both, and supports a Boolean `is_primary`. At most one Image per Album or Copy is primary. | Locked |
| L-26 | A Copy has `pressing_status` (`unresolved`, `probable`, or `exact`), defaulting to `unresolved`. A Discogs release ID is optional and may be linked only when the status is probable or exact. | Locked |

### O-02 Identifier V1 boundaries

The initial identifier types may include Discogs IDs, MusicBrainz IDs,
barcodes, catalog numbers, matrix/runout, and ISRC where applicable. The
Identifier concept is limited to the information listed in the O-02 locked
decision; identifiers attach at an appropriate catalog level rather than
through provider-specific structures.

V1 explicitly does not design normalized identifier values,
verification-state systems, primary/secondary semantics, conflict-resolution
systems, rejected-identifier history, elaborate identifier provenance,
complex cross-provider uniqueness rules, or speculative provider-specific
identifier tables. Add these only if an actual Vinyl Catalog requirement
emerges.

## O-01–O-05 status check

| ID | Area | Decision recorded | Status |
| --- | --- | --- | --- |
| O-01 | Artist | Artist identity, metadata, association roles/credits/order, and separate aliases are recorded above. | Locked |
| O-02 | Identifier | Simple generic Identifier V1 model is recorded above. | Locked |
| O-03 | Image | Minimal V1 Image scope and persistence requirements are recorded above. | Locked |
| O-04 | Location | Simple current Copy location and loan details are recorded above. | Locked |
| O-05 | Database/catalog metadata | Minimal catalog metadata requirements are recorded above. | Locked |

## Approved implementation decisions

Apply the V1 principle to all implementation work: keep choices simple and
avoid speculative complexity. The approved V1 translation uses canonical
hyphenated UUID text, application-supplied UTC ISO-8601 timestamps ending in
`Z`, singular table names, an integer schema version initially set to 1, and
foreign-key enforcement on every SQLite connection.

Use the approved grade and playable-status vocabularies; store durations as
nullable integer milliseconds and transitions as a nullable type plus notes.
Copy location is nullable. Loan recipient is required through application
validation when the Copy's Location is On Loan. Ownership remains implicit;
there is no per-Copy owner field or owner/person subsystem.

Copy deletion is permitted, and a `VINYL-####` value is never reused. The
implementation plan uses a small persistent sequence high-water mark to
preserve that rule after deletion. Copy deletion must handle dependent Image
metadata deliberately; source-Copy references on Audio References are cleared
without deleting the permanent Audio Reference.

Images use nullable `local_file_ref` and `external_url` fields, at least one of
which is present, and an `is_primary` flag. Audio References use the `local`
backend for V1, with sample/fingerprint payloads outside SQLite and their
metadata/file references inside it. Provider confidence remains separate from
nullable normalized confidence in the 0.0–1.0 range. Temporary Capture
metadata remains outside `vinyl_catalog.db`.

These decisions record approved scope and implementation choices. Schema and
application changes are maintained under `src/vinyl_catalog/`; Home Assistant
Green filesystem paths and mounts, media directory layouts, temporary-capture
retention/cleanup mechanics, and future publishing details remain deferred.

Catalog track durations record provider provenance in
`catalog_duration_source` (`discogs` or `musicbrainz`). Independently verified
durations represent measured timing; existing catalog durations without known
provenance remain NULL rather than being attributed retroactively.
