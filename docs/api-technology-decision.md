# Vinyl Catalog API Technology Decision

**Status:** FastAPI approved and implemented in
[`src/vinyl_catalog/api.py`](../src/vinyl_catalog/api.py).

## Requirements

The next milestone is a small local JSON HTTP API for an initially
approximately 200-album SQLite catalog. It will call the existing synchronous
`CatalogService`; handlers must not access SQLite directly. The API should
support a future browser/iPhone UI and leave room for photo upload and
cataloging integrations without building those features now.

V1 should stay simple, locally operated, maintainable, testable, and suitable
for a future ARM64 Home Assistant Green container. The API does not require
high concurrency, asynchronous processing, remote publishing, or an extensive
framework of services.

## Standard Library Option

Using `http.server` avoids runtime dependencies and fits the current synchronous
service and small collection. It would, however, require Vinyl Catalog to own
the request router, path and query parsing, JSON decoding/encoding, request
validation, status/error mapping, and consistent response behavior. These are
not difficult individually, but they become application code to maintain and
test for every endpoint.

Photo upload would later require custom multipart parsing or an additional
parser. API tests would need to start a server and exercise it with lower-level
HTTP clients. The standard server is lightweight, but provides little
structure for a growing JSON API and is not intended as a production-grade
server by itself.

## FastAPI Option

FastAPI provides route declarations, JSON request/response handling,
validation models, standard HTTP error responses, and generated OpenAPI
documentation. These directly reduce custom API code for the planned catalog
entry and search endpoints. It supports synchronous handlers, so the existing
SQLite service can remain synchronous; async code is not needed for this
workload.

Photo uploads can later use the framework's upload support, adding a
multipart-parser dependency only when that feature is approved. Endpoint tests
can use its test client and standard request assertions. The tradeoff is a
larger runtime dependency set and the need to verify the selected Python,
FastAPI, and Pydantic packages in the eventual ARM64 container.

## Recommendation

**Choose FastAPI.**

For Vinyl Catalog, the simpler overall application is the one that does not
grow a custom HTTP framework alongside `CatalogService`. FastAPI's routing,
validation, JSON/error handling, OpenAPI, and test support address real
requirements of the next milestone and the planned browser client. The
approximately 200-record collection does not need async or performance
infrastructure; use ordinary synchronous endpoints and keep the API surface
small.

This is not a recommendation to expose every service operation or to add
future integrations now. The API remains a thin HTTP boundary that delegates
catalog rules and database work to `CatalogService`.

## Consequences

The API will add FastAPI and an ASGI server such as Uvicorn as runtime
dependencies. FastAPI brings Starlette and Pydantic as framework dependencies.
An HTTP test client may be added as a development dependency. No multipart
upload dependency is needed until photo upload is implemented.

These dependencies increase image size and update surface compared with the
standard library. Pin and test them in the eventual application environment,
including an ARM64 build; do not add them as part of this decision document.

## Proposed Minimal API Scope

Expose only the operations needed for local catalog entry and retrieval:

- `GET /api/health` — process/API readiness and catalog schema version.
- `GET /api/locations` — list available Locations.
- `GET /api/search?q=...` — search Albums and Artists, with supported
  Identifier lookup where useful. Keep search results concise.
- `GET /api/records/{vinyl_id}` — return the complete aggregate for one
  `VINYL-####` Copy.
- Albums and Artists — create/update the conceptual Album and Artist records;
  assign and order Album/Track artist credits as needed for catalog entry.
- Releases and Copies — create/update a Release under an Album and a Copy
  under a Release, preserving service-generated VINYL IDs and loan validation.
- Discs, Sides, and Tracks — create/update the nested physical/playback
  hierarchy and its ordering, durations, and transition details.
- Identifiers — list and add/edit catalog-level Identifier metadata for
  supported entity types.
- Images — list and manage Album/Copy Image metadata, including local file
  references, external URLs, and primary selection. This is metadata only;
  photo upload is not part of this milestone.

Use explicit resource routes and request models, not generic table/CRUD
endpoints. Do not expose Audio References, Identification Events/Candidates,
or Temporary Capture operations in this milestone; there is no current UI
requirement for them. Every handler calls `CatalogService`; HTTP code contains
no SQL or direct database manipulation.

## Home Assistant Green Considerations

- Keep the API and service usable as a normal local Python application; do not
  couple `CatalogService` to Home Assistant libraries or APIs.
- At packaging time, account for the container's ARM64 architecture and verify
  dependency wheels and startup on the chosen Home Assistant base image.
- Configure the eventual server for the Home Assistant app's local access or
  ingress model and its supplied/listened port. Do not choose that port,
  ingress configuration, data paths, or mounts in this decision.
- Preserve the existing persistence boundary: container code is replaceable;
  the SQLite database and locally stored images/media must survive upgrades.
  Keep the database and media paths configurable rather than assuming the
  container's working directory.
- Keep the API local. Decide access controls before making it reachable beyond
  the intended local Home Assistant access path; no authentication or remote
  access model is selected here.

## Implementation Readiness

The technology choice left no blocking technical question for the minimal
local API, which is now implemented. Network exposure and access controls must
be settled before deployment beyond the intended local Home Assistant path;
Home Assistant packaging remains a separate milestone.
