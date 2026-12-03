# Vinyl Catalog V1 SQLite Implementation Plan

**Status:** Approved V1 schema plan; the initial SQLite implementation is
documented in [development.md](./development.md).  
**Authority:** [architecture.md](./architecture.md) and
[schema-decisions.md](./schema-decisions.md) are canonical. This plan translates
their locked decisions into a proposed schema and does not change them.

No SQL, database file, migration, model, application code, Docker configuration,
or Home Assistant packaging is created by this plan.

## Decision Record

The approved implementation choices from Brett's decision set are reflected
throughout this plan. Brett also clarified that V1 ownership is implicit for
his personal collection; no per-Copy owner field is included. This document
remains a plan only and does not create database or application artifacts.

## 1. Design approach

Apply the V1 principle: build for the current approximately 200-record
collection, keep the schema small, and add complexity only for a concrete
requirement.

The schema translation uses ordinary relational tables, UUID identities, a
small number of association tables, and file references for media. It introduces no
provider-specific tables, generalized settings framework, loan history,
contacts, location hierarchy, synchronization, or publishing infrastructure.

### Common SQLite conventions

- SQLite has no native UUID, Boolean, or datetime storage class. Use `TEXT`
  for UUIDs and timestamps, `INTEGER` for
  booleans, positions, and durations, and `REAL` for confidence values.
- Store UUIDs as canonical hyphenated text.
- Timestamps are application-supplied UTC ISO-8601 text ending in `Z`; do not
  use triggers or add timestamps beyond those required by canonical docs.
- Enable SQLite foreign-key enforcement on every connection.
- Use `RESTRICT` for important relationships where appropriate. Copy deletion
  remains possible; its VINYL-#### allocation is never reused.
- Use checks for the approved closed V1 vocabularies and simple local
  invariants. Do not close values intended to remain extendable.
- Files and audio payloads are not stored in SQLite. The database holds their
  references and catalog metadata only.

## 2. Proposed tables

For each table, `Required` means `NOT NULL`; `Nullable` means `NULL` is
permitted. Catalog entity tables use UUID primary keys unless noted otherwise.

### 2.1 `catalog`

**Purpose:** The one Vinyl Catalog's minimal identity and schema metadata.

| Column | SQLite type | Nullability | Description |
| --- | --- | --- | --- |
| `catalog_id` | `TEXT` | Required | Internal UUID; primary key. |
| `catalog_name` | `TEXT` | Required | Human-readable catalog name. |
| `schema_version` | `INTEGER` | Required | Version applications use to recognize the schema. |
| `created_at` | `TEXT` | Required | Catalog creation timestamp. |
| `updated_at` | `TEXT` | Required | Last catalog-level update timestamp. |

- **Primary key:** `catalog_id`.
- **Foreign keys:** None.
- **Uniqueness:** Primary key only.
- **Indexes:** Primary-key index only.
- **Relationships:** One metadata row per catalog database; other tables do
  not repeat `catalog_id`.
- **Proposed invariant:** The application initializes and maintains one
  `catalog` row. No general settings or VINYL-number counter is stored here.

### 2.2 `artist`

**Purpose:** Canonical Artist identity and the attributes locked in the
architecture.

| Column | SQLite type | Nullability | Description |
| --- | --- | --- | --- |
| `artist_id` | `TEXT` | Required | Internal UUID; primary key. |
| `canonical_name` | `TEXT` | Required | Canonical artist name. |
| `sort_name` | `TEXT` | Nullable | Optional sort name. |
| `artist_type` | `TEXT` | Required | Artist type; vocabulary is not fixed here. |
| `notes` | `TEXT` | Nullable | Optional notes. |
| `created_at` | `TEXT` | Required | Creation timestamp. |
| `updated_at` | `TEXT` | Required | Last artist update timestamp. |

- **Primary key:** `artist_id`.
- **Foreign keys:** None.
- **Uniqueness:** No unique constraint on names; equal names do not prove equal
  artist identities.
- **Indexes:** `canonical_name` for ordinary artist lookup.
- **Relationships:** Many-to-many with Albums through `album_artist` and with
  Tracks through `track_artist`; one-to-many with `artist_alias`.

### 2.3 `artist_alias`

**Purpose:** Store alternate names separately from canonical Artist identity.

| Column | SQLite type | Nullability | Description |
| --- | --- | --- | --- |
| `artist_alias_id` | `TEXT` | Required | Internal UUID; primary key. |
| `artist_id` | `TEXT` | Required | Artist that owns the alias. |
| `alias_name` | `TEXT` | Required | Alternate name. |

- **Primary key:** `artist_alias_id`.
- **Foreign keys:** `artist_id` → `artist.artist_id`, `RESTRICT`.
- **Uniqueness:** `(artist_id, alias_name)`; exact-string uniqueness only.
- **Indexes:** The unique constraint supports lookup by Artist; no additional
  index proposed.
- **Relationships:** Many aliases may belong to one Artist. Alias rows do not
  create duplicate Artist identities.

### 2.4 `album`

**Purpose:** Represent a conceptual musical Album, independent of any issue or
pressing.

| Column | SQLite type | Nullability | Description |
| --- | --- | --- | --- |
| `album_id` | `TEXT` | Required | Internal UUID; primary key. |
| `title` | `TEXT` | Required | Human-readable album title. |

- **Primary key:** `album_id`.
- **Foreign keys:** None.
- **Uniqueness:** No unique title constraint; titles are not canonical
  identities.
- **Indexes:** Primary-key index only.
- **Relationships:** One Album may have multiple Releases, Artists through
  `album_artist`, and Images.

### 2.5 `album_artist`

**Purpose:** Record an Artist's credit, role, and position on an Album.

| Column | SQLite type | Nullability | Description |
| --- | --- | --- | --- |
| `album_artist_id` | `TEXT` | Required | Internal UUID; primary key. |
| `album_id` | `TEXT` | Required | Related Album. |
| `artist_id` | `TEXT` | Required | Related Artist. |
| `role` | `TEXT` | Nullable | Artist's role on this Album. |
| `credited_name` | `TEXT` | Nullable | Display credit; when absent, use the Artist's canonical name. |
| `position` | `INTEGER` | Required | Positive, one-based credit order. |

- **Primary key:** `album_artist_id`.
- **Foreign keys:** `album_id` → `album.album_id` and `artist_id` →
  `artist.artist_id`, `RESTRICT`.
- **Uniqueness:** `(album_id, artist_id)` and `(album_id, position)`.
- **Integrity:** `position > 0`.
- **Indexes:** Add a reverse Artist lookup index on `artist_id`; the unique
  constraint has `album_id` as its leading column.
- **Relationships:** Resolves Album ↔ Artist as many-to-many and carries the
  per-Album role, display name, and ordering.

### 2.6 `release`

**Purpose:** Represent a particular issue or pressing of an Album.

| Column | SQLite type | Nullability | Description |
| --- | --- | --- | --- |
| `release_id` | `TEXT` | Required | Internal UUID; primary key. |
| `album_id` | `TEXT` | Required | Conceptual Album this Release issues. |
| `release_description` | `TEXT` | Nullable | Optional human-readable description of this issue/pressing. |

- **Primary key:** `release_id`.
- **Foreign keys:** `album_id` → `album.album_id`, `RESTRICT`.
- **Uniqueness:** No uniqueness constraint on description; provider IDs and
  catalog numbers remain ordinary Identifiers, not Release keys.
- **Indexes:** `album_id` for listing an Album's Releases.
- **Relationships:** Each Release belongs to one Album and may have multiple
  Copies and Discs.

### 2.7 `location`

**Purpose:** Store simple, extendable current Copy locations.

| Column | SQLite type | Nullability | Description |
| --- | --- | --- | --- |
| `location_id` | `TEXT` | Required | Internal UUID; primary key. |
| `name` | `TEXT` | Required | Human-readable name. |
| `location_type` | `TEXT` | Required | Simple classification such as `home` or `on_loan`. |
| `description` | `TEXT` | Nullable | Optional description. |
| `created_at` | `TEXT` | Required | Creation timestamp. |

- **Primary key:** `location_id`.
- **Foreign keys:** None.
- **Uniqueness:** `name` is unique so the three approved homes remain
  distinct; names are extendable data, not a closed enumeration.
- **Indexes:** The unique name constraint supports ordinary Location lookup.
- **Relationships:** One Location may be referenced by multiple Copies.
- **Initial data:** Cannon Beach Home, NYC Home, Seattle Home, and On Loan.
  These are seed values, not a closed list. The types are `home` for
  the three homes and `on_loan` for On Loan.

### 2.8 `copy`

**Purpose:** Represent Brett's physical copy, its condition, playability,
current location, and current loan details.

| Column | SQLite type | Nullability | Description |
| --- | --- | --- | --- |
| `copy_id` | `TEXT` | Required | Internal UUID; primary key. |
| `vinyl_id` | `TEXT` | Required | Permanent human-readable `VINYL-####` identifier. |
| `release_id` | `TEXT` | Required | Release this Copy represents. |
| `media_grade` | `TEXT` | Nullable | `M`, `NM`, `VG+`, `VG`, `G+`, `G`, `F`, or `P`; null until graded. |
| `sleeve_grade` | `TEXT` | Nullable | `M`, `NM`, `VG+`, `VG`, `G+`, `G`, `F`, or `P`; null until graded. |
| `media_condition_notes` | `TEXT` | Nullable | Optional media-specific condition notes. |
| `sleeve_condition_notes` | `TEXT` | Nullable | Optional sleeve-specific condition notes. |
| `sealed` | `INTEGER` | Required | Boolean: 0 or 1. |
| `playable_status` | `TEXT` | Required | `playable`, `sealed`, `do_not_play`, `damaged`, or `unknown`. |
| `location_id` | `TEXT` | Nullable | Current Location, if known. |
| `loaned_to` | `TEXT` | Nullable | Current recipient when On Loan. |
| `loaned_at` | `TEXT` | Nullable | Optional loan date/time. |
| `loan_notes` | `TEXT` | Nullable | Optional current-loan notes. |

- **Primary key:** `copy_id`.
- **Foreign keys:** `release_id` → `release.release_id`, `RESTRICT`;
  `location_id` → `location.location_id`, `RESTRICT` when non-null.
- **Uniqueness:** `vinyl_id` is unique and must match the permanent
  `VINYL-####` format.
- **Integrity:** `sealed` is 0 or 1. Grades and `playable_status` are limited
  to the approved values. `vinyl_id` must match exactly `VINYL-` followed by
  four digits.
- **Indexes:** `release_id` and `location_id` for listing Copies by Release or
  current Location. The `vinyl_id` uniqueness constraint supplies its lookup
  index.
- **Relationships:** Each Copy belongs to one Release and may reference one
  current Location. It may be cited as the source Copy for Audio References
  and may have Images. Ownership is implicit for Brett's personal V1 catalog.
- **Proposed validation:** `loaned_to` is required when the selected Location
  is On Loan; loan date and notes remain optional. Enforce this in application
  validation.
- **Deletion:** Copy rows may be deliberately deleted. Remove or clear
  dependent Image metadata deliberately without automatically deleting files;
  clear source-Copy references on Audio References. Never reuse its
  `vinyl_id`.

### 2.9 `vinyl_id_sequence`

**Purpose:** Preserve the highest allocated Copy number when a Copy is
deliberately deleted, so that its permanent `VINYL-####` is never reused.

| Column | SQLite type | Nullability | Description |
| --- | --- | --- | --- |
| `sequence_key` | `TEXT` | Required | Fixed key `copy_vinyl`; primary key. |
| `last_allocated` | `INTEGER` | Required | Highest number ever allocated. |

- **Primary key:** `sequence_key`; initialize one row for the Copy sequence
  with `last_allocated` at zero.
- **Foreign keys:** None.
- **Uniqueness:** Primary key only.
- **Indexes:** Primary-key index only.
- **Relationships:** No entity relationship; this small internal state row is
  separate from Catalog metadata and remains after Copy deletion.
- **Integrity:** `last_allocated >= 0`; initialize exactly one row with
  `sequence_key = copy_vinyl` and `last_allocated = 0`.
- **Allocation:** In one atomic write transaction, increment
  `last_allocated` and format it as `VINYL-####`. Do not define exhaustion or
  a replacement format here.

### 2.10 `disc`

**Purpose:** Represent an individual physical record belonging to a Release.

| Column | SQLite type | Nullability | Description |
| --- | --- | --- | --- |
| `disc_id` | `TEXT` | Required | Internal UUID; primary key. |
| `release_id` | `TEXT` | Required | Parent Release. |
| `disc_number` | `INTEGER` | Required | Positive, one-based order within the Release. |

- **Primary key:** `disc_id`.
- **Foreign keys:** `release_id` → `release.release_id`, `RESTRICT`.
- **Uniqueness:** `(release_id, disc_number)`.
- **Integrity:** `disc_number > 0`.
- **Indexes:** The unique constraint supports ordered Disc lookup by Release.
- **Relationships:** Each Disc belongs to one Release and has one or more
  Sides.

### 2.11 `side`

**Purpose:** Represent a playable side of a Disc.

| Column | SQLite type | Nullability | Description |
| --- | --- | --- | --- |
| `side_id` | `TEXT` | Required | Internal UUID; primary key. |
| `disc_id` | `TEXT` | Required | Parent Disc. |
| `side_label` | `TEXT` | Required | Printed or human-readable side label. |
| `position` | `INTEGER` | Required | Positive, one-based order on the Disc. |

- **Primary key:** `side_id`.
- **Foreign keys:** `disc_id` → `disc.disc_id`, `RESTRICT`.
- **Uniqueness:** `(disc_id, position)`.
- **Integrity:** `position > 0`.
- **Indexes:** The unique position constraint supports ordered Side lookup.
- **Relationships:** Each Side belongs to one Disc and contains Tracks.

### 2.12 `track`

**Purpose:** Represent a Track on a playable Side, including its distinct
duration sources and a minimal transition field.

| Column | SQLite type | Nullability | Description |
| --- | --- | --- | --- |
| `track_id` | `TEXT` | Required | Internal UUID; primary key. |
| `side_id` | `TEXT` | Required | Parent Side. |
| `position` | `INTEGER` | Required | Positive, one-based order on the Side. |
| `title` | `TEXT` | Required | Human-readable Track title. |
| `printed_duration_ms` | `INTEGER` | Nullable | Printed duration in milliseconds. |
| `catalog_duration_ms` | `INTEGER` | Nullable | Catalog duration in milliseconds. |
| `catalog_duration_source` | `TEXT` | Nullable | `discogs` or `musicbrainz` when the catalog duration's provider is known. |
| `verified_duration_ms` | `INTEGER` | Nullable | Independently verified duration in milliseconds. |
| `transition_type` | `TEXT` | Nullable | `standard_gap`, `short_gap`, `continuous`, `fade`, `spoken`, `applause`, or `unknown`. |
| `transition_notes` | `TEXT` | Nullable | Optional notes for Vinyl Listener. |

- **Primary key:** `track_id`.
- **Foreign keys:** `side_id` → `side.side_id`, `RESTRICT`.
- **Uniqueness:** `(side_id, position)`.
- **Integrity:** `position > 0`; each duration, when present, is nonnegative;
  `catalog_duration_source`, when present, is `discogs` or `musicbrainz`;
  `transition_type`, when present, uses the approved vocabulary.
- **Indexes:** The unique position constraint supports ordered Track lookup.
- **Relationships:** Each Track belongs to one Side and may have multiple
  Artists, Audio References, and Identifiers.

### 2.13 `track_artist`

**Purpose:** Record an Artist's credit, role, and position on a Track.

| Column | SQLite type | Nullability | Description |
| --- | --- | --- | --- |
| `track_artist_id` | `TEXT` | Required | Internal UUID; primary key. |
| `track_id` | `TEXT` | Required | Related Track. |
| `artist_id` | `TEXT` | Required | Related Artist. |
| `role` | `TEXT` | Nullable | Artist's role on this Track. |
| `credited_name` | `TEXT` | Nullable | Display credit; when absent, use the Artist's canonical name. |
| `position` | `INTEGER` | Required | Positive, one-based credit order. |

- **Primary key:** `track_artist_id`.
- **Foreign keys:** `track_id` → `track.track_id` and `artist_id` →
  `artist.artist_id`, `RESTRICT`.
- **Uniqueness:** `(track_id, artist_id)` and `(track_id, position)`.
- **Integrity:** `position > 0`.
- **Indexes:** Add a reverse Artist lookup index on `artist_id`.
- **Relationships:** Resolves Track ↔ Artist as many-to-many and stores the
  per-Track role, display name, and ordering.

### 2.14 `identifier`

**Purpose:** Store simple external or catalog identifiers without making
provider schemas canonical.

| Column | SQLite type | Nullability | Description |
| --- | --- | --- | --- |
| `identifier_id` | `TEXT` | Required | Internal UUID; primary key. |
| `entity_type` | `TEXT` | Required | Canonical target type, such as artist, album, release, side, or track. |
| `entity_id` | `TEXT` | Required | UUID of the target entity. |
| `identifier_type` | `TEXT` | Required | Identifier's conceptual `type`. |
| `value` | `TEXT` | Required | Exact identifier value as stored. |
| `source` | `TEXT` | Required | Where the identifier came from. |
| `notes` | `TEXT` | Nullable | Optional human-readable notes. |
| `created_at` | `TEXT` | Required | Creation timestamp. |

- **Primary key:** `identifier_id`.
- **Foreign keys:** No polymorphic foreign key is possible for `entity_type` +
  `entity_id`; application validation checks that the target exists.
- **Uniqueness:** No value uniqueness rule. Do not add provider-wide,
  cross-provider, primary/secondary, or normalization semantics.
- **Indexes:** `(entity_type, entity_id)` for entity lookup and
  `(identifier_type, value)` for common identifier searches.
- **Relationships:** Can attach to Artist, Album, Release, Side, or Track.
  Copy's `VINYL-####` remains its own first-class field, not an Identifier.

### 2.15 `image`

**Purpose:** Link personal Album/physical-Copy photographs and provider artwork
to catalog records without storing image files in SQLite.

| Column | SQLite type | Nullability | Description |
| --- | --- | --- | --- |
| `image_id` | `TEXT` | Required | Internal UUID; primary key. |
| `album_id` | `TEXT` | Nullable | Album target, when this is an Album image. |
| `copy_id` | `TEXT` | Nullable | Copy target, when this is a physical-Copy image. |
| `local_file_ref` | `TEXT` | Nullable | Reference to local image content outside SQLite. |
| `external_url` | `TEXT` | Nullable | URL for external image content. |
| `is_primary` | `INTEGER` | Required | Boolean: 0 or 1; defaults to 0. |

- **Primary key:** `image_id`.
- **Foreign keys:** `album_id` → `album.album_id` and `copy_id` →
  `copy.copy_id`, `RESTRICT`.
- **Uniqueness:** Require exactly one of `album_id` or `copy_id` and at least
  one of `local_file_ref` or `external_url`. Enforce at most one primary Image
  per Album or Copy.
- **Indexes:** `album_id` and `copy_id` for retrieving Images; partial unique
  indexes enforce one primary Image per target.
- **Relationships:** An Album or physical Copy may have multiple Images.
  Personal photographs and provider/external artwork can coexist; no source,
  attribution, ordering, or variant subsystem is proposed.

### 2.16 `audio_reference`

**Purpose:** Store permanent Track audio-reference metadata and backend
references, never audio-file contents.

| Column | SQLite type | Nullability | Description |
| --- | --- | --- | --- |
| `audio_reference_id` | `TEXT` | Required | Internal UUID; primary key. |
| `track_id` | `TEXT` | Required | Associated Track. |
| `copy_id` | `TEXT` | Nullable | Physical Copy that supplied the reference, when known. |
| `storage_backend` | `TEXT` | Required | Initial V1 value is `local`; keep it as a backend key. |
| `sample_ref` | `TEXT` | Nullable | Backend reference for a retained local audio sample. |
| `fingerprint_ref` | `TEXT` | Nullable | Backend reference for fingerprint/reference data. |

- **Primary key:** `audio_reference_id`.
- **Foreign keys:** `track_id` → `track.track_id` and `copy_id` →
  `copy.copy_id`, `RESTRICT` for Track and `SET NULL` for source Copy deletion.
- **Uniqueness:** Require at least one of `sample_ref` or `fingerprint_ref`;
  both may be present.
- **Indexes:** `track_id` for Track reference lookup; `copy_id` for provenance
  lookup when supplied.
- **Relationships:** Each Audio Reference belongs to one Track and optionally
  records its source Copy. This is the permanent Vinyl Catalog record created
  by explicit promotion; Temporary Capture storage remains separate.

### 2.17 `identification_event`

**Purpose:** Preserve the history of an identification attempt independently
of canonical Track data.

| Column | SQLite type | Nullability | Description |
| --- | --- | --- | --- |
| `identification_event_id` | `TEXT` | Required | Internal UUID; primary key. |
| `provider` | `TEXT` | Required | External service or identification source. |
| `attempted_at` | `TEXT` | Required | Time of the attempt. |
| `notes` | `TEXT` | Nullable | Optional attempt-level notes. |

- **Primary key:** `identification_event_id`.
- **Foreign keys:** None. No Vinyl Listener Temporary Capture foreign key is
  proposed because that data has separate ownership and storage.
- **Uniqueness:** Primary key only.
- **Indexes:** `attempted_at` for reviewing attempt history.
- **Relationships:** One event may have zero or more
  `identification_candidate` rows. Provider-specific tables and raw-payload
  infrastructure are not proposed.

### 2.18 `identification_candidate`

**Purpose:** Store zero or more candidate results for an Identification Event,
keeping provider confidence distinct from internally normalized confidence.

| Column | SQLite type | Nullability | Description |
| --- | --- | --- | --- |
| `identification_candidate_id` | `TEXT` | Required | Internal UUID; primary key. |
| `identification_event_id` | `TEXT` | Required | Parent Identification Event. |
| `candidate_summary` | `TEXT` | Required | Simple human-readable summary of the result. |
| `entity_type` | `TEXT` | Nullable | Canonical entity type if this candidate matches a catalog entity. |
| `entity_id` | `TEXT` | Nullable | Matching canonical entity UUID, if known. |
| `provider_confidence` | `REAL` | Nullable | Provider-reported confidence, kept separate. |
| `normalized_confidence` | `REAL` | Nullable | Internally normalized confidence, kept separate. |

- **Primary key:** `identification_candidate_id`.
- **Foreign keys:** `identification_event_id` →
  `identification_event.identification_event_id`, `RESTRICT`.
  `entity_type` + `entity_id` is polymorphic and has no database foreign key.
- **Uniqueness:** Primary key only; multiple candidate results may be similar.
- **Integrity:** Require `entity_type` and `entity_id` to be either both
  present or both absent. When present, normalized confidence must be between
  0.0 and 1.0; provider confidence remains unnormalized.
- **Indexes:** `identification_event_id` for listing an event's candidates.
- **Relationships:** Each candidate belongs to one event and may refer to a
  canonical entity. Provider confidence is not overwritten by normalized
  confidence.

## 3. Temporary Capture boundary

**No Temporary Capture table is proposed in `vinyl_catalog.db`.** Temporary
Captures are owned by Vinyl Listener, disposable by default, and their audio
storage must remain physically and logically separate from permanent Audio
References. Vinyl Listener should retain its own temporary lifecycle metadata
and data. The locked lifecycle remains:

```text
capturing → ready → identifying
                         ├─ resolved/discard
                         ├─ resolved/promote
                         └─ unresolved/hold

capturing, ready, identifying, or unresolved/hold → expired
capture failure → capture_failed
```

The event/candidate tables above record identification history without
requiring a foreign key to temporary data. Promotion creates a permanent
`audio_reference`; it does not make the Temporary Capture table part of the
catalog schema.

## 4. Index policy

The proposed secondary indexes are limited to common V1 relationship
traversals and identifier/history lookups described in the table definitions.
Primary-key and uniqueness constraints provide their own indexes. No
full-text, provider-specific, speculative, or benchmark-driven indexes are
proposed. Revisit only when actual queries or measured workload justify more.

## 5. Persistent data boundary

The SQLite database is named `vinyl_catalog.db` and is persistent user data.
Personal/local image files, permanent Audio Reference sample files, and
permanent fingerprint/reference data stored outside SQLite are also persistent
user data. The database stores Image file references and Audio Reference
backend references, not image or audio file contents.

Application/container code is replaceable; upgrades must preserve the catalog
database and persistent media. Temporary Vinyl Listener captures remain
separate and disposable until explicit promotion. This plan selects no Home
Assistant Green filesystem paths, mounts, or image/audio directory layouts.

## Resolved V1 Implementation Decisions

- **Core conventions:** Use canonical hyphenated UUID text for catalog entity
  IDs, application-supplied UTC ISO-8601 timestamps ending in `Z`, singular
  table names, an integer `schema_version` initially set to 1, and foreign-key
  enforcement on every connection. Keep one Catalog metadata row; update its
  `updated_at` when catalog data changes. Do not add triggers or timestamps
  beyond those required by the canonical model.
- **Required fields:** Require Album title, Track title, Location name,
  association parent/Artist IDs, and the natural parent/order fields. Release
  description and Copy Location are nullable. Do not add speculative album,
  release, or copy metadata.
- **Copy identity:** `vinyl_id` is unique and must match exactly
  `VINYL-` followed by four digits. Allocate sequentially from `VINYL-0001`
  using the persistent `vinyl_id_sequence` high-water mark in the same
  transaction. Do not reuse a number after Copy deletion. Number exhaustion
  policy is intentionally outside V1.
- **Copy details:** Ownership is implicit, not a per-Copy field. Location is
  nullable. Keep loan recipient/date/notes on Copy; require the recipient when
  Location is On Loan through application validation. Use the approved nullable
  media/sleeve grade values and separate condition notes. Store `sealed` as a
  required Boolean and `playable_status` as a separate required text value.
- **Ordering and playback:** Use one-based integer Disc, Side, Track, and
  Artist-credit positions. Keep the printed Side label separate. Store each
  nullable Track duration as integer milliseconds. Use nullable transition
  type and notes with the approved transition vocabulary.
- **Deletion:** Use `RESTRICT` for important catalog-parent relationships.
  Copy deletion is permitted: remove dependent Copy Image metadata deliberately
  without automatically deleting image files, clear an Audio Reference's
  optional source `copy_id` with `SET NULL`, then delete the Copy in one
  application transaction. The high-water mark remains.
- **Identifiers and Images:** Keep Identifier's polymorphic target as
  `entity_type`/`entity_id` text and validate target existence in application
  logic; do not add provider-specific tables or uniqueness semantics. Image
  has exactly one Album/Copy target, at least one of `local_file_ref` and
  `external_url`, and an `is_primary` Boolean. Allow at most one primary Image
  per target. Keep image content outside SQLite.
- **Audio and identification:** Use `storage_backend = local` in V1 and keep
  samples/fingerprints outside SQLite. Require a sample or fingerprint
  reference, or both. Provider confidence remains separate and unnormalized;
  nullable normalized confidence uses 0.0–1.0. Keep Identification Event
  status and raw provider payloads out of V1.
- **Temporary Capture:** Do not create a Temporary Capture table in
  `vinyl_catalog.db`; Vinyl Listener owns its separate temporary metadata and
  storage. Promotion creates a permanent Audio Reference.
- **Integrity and indexes:** Use checks for approved finite grade,
  playable-status, transition, Boolean, and VINYL-ID values, plus simple local
  invariants. Leave extendable Location types, Artist types, roles, and
  Identifier types open. Add only the primary-key, uniqueness, relationship,
  Identifier lookup, Image-primary, and event-history indexes listed in the
  table specifications.

## V1 Table Inventory

1. `catalog`
2. `artist`
3. `artist_alias`
4. `album`
5. `album_artist`
6. `release`
7. `location`
8. `copy`
9. `vinyl_id_sequence`
10. `disc`
11. `side`
12. `track`
13. `track_artist`
14. `identifier`
15. `image`
16. `audio_reference`
17. `identification_event`
18. `identification_candidate`

**Total: 18 tables**, including one small internal VINYL-#### high-water-mark
table to preserve the approved non-reuse rule after Copy deletion. There is no
Temporary Capture table in `vinyl_catalog.db`; Temporary Capture metadata
remains Vinyl Listener-owned.

## Deferred Beyond V1

- People/Contacts, loan transaction history, reminders, return workflows, and
  location hierarchies.
- Provider-specific catalog tables, elaborate identifier provenance,
  verification/conflict/primary-identifier systems, and provider-wide
  uniqueness rules.
- Image source/attribution management, ordering, variants, and image-management
  infrastructure beyond the approved Image record and file reference.
- VINYL-#### exhaustion behavior beyond the four-digit format.
- Cloud synchronization, publishing infrastructure, and general settings.
- Full-text search, speculative indexes, and performance optimization without
  measured need.
- Home Assistant filesystem paths, volume/mount setup, and persistent-media
  directory layouts.
- Temporary-capture storage implementation, retention periods, retries, and
  cleanup mechanics.

## Architecture Conflicts

No unresolved conflicts remain. An earlier conflict between per-Copy ownership
and Brett's personal-collection model was explicitly resolved: ownership is
implicit, with no owner field or subsystem. The generic Identifier and
optional matched-entity fields use polymorphic references that SQLite cannot
enforce with ordinary foreign keys; application validation preserves the
simple approved model without provider-specific tables. Temporary Capture
metadata is intentionally excluded from `vinyl_catalog.db` to preserve Vinyl
Listener ownership and the temporary/permanent storage boundary.

## Implementation Readiness

The plan is ready for Migration 001 and the initial database layer. The
necessary schema choices for that migration are resolved and documented here;
no blocking schema decision remains. Home Assistant Green paths/mounts,
image/audio directory layouts, Vinyl Listener temporary-capture retention
mechanics, and VINYL-#### exhaustion handling are intentionally deferred and
do not block the initial catalog schema.

This is readiness of the documentation plan only. No SQL, database, migration,
application code, or Home Assistant packaging has been created.
