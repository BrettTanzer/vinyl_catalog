import json
import os
import threading
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

OPTIONS_FILE = "/data/options.json"
HA_API = "http://supervisor/core/api"
META_INTERVAL = 16384
LISTENER_TITLE_ENTITY = "sensor.vinyl_listener_vinyl_title"
LISTENER_POLL_SECONDS = 5
recognized_track = None
listener_source_state = None
last_icy_artwork = None
last_icy_title = None
icy_artwork_marker = ""
ARTWORK_FILES = {
    "/artwork/listening.png": Path("/media/listening-record-white.png"),
    "/artwork/paused.png": Path("/media/paused-record-white.png"),
    "/artwork/runout.png": Path("/media/end-of-side-record-white.png"),
}

with open(OPTIONS_FILE, "r", encoding="utf-8") as file:
    options = json.load(file)

SOURCE_URL = options["source_url"]
ARTIST_ENTITY = options.get(
    "artist_entity",
    "input_text.turntable_artist",
)
ALBUM_ENTITY = options.get(
    "album_entity",
    "input_text.turntable_album",
)
ARTWORK_ENTITY = options.get(
    "artwork_entity",
    "input_text.turntable_artwork",
)
CATALOG_BASE_URL = options.get(
    "catalog_base_url",
    "http://192.168.4.37:8099",
).rstrip("/")
STATUS_ARTWORK_BASE_URL = options.get("status_artwork_base_url", "").rstrip("/")
if STATUS_ARTWORK_BASE_URL:
    parsed_base = urlsplit(STATUS_ARTWORK_BASE_URL)
    if (parsed_base.scheme not in ("http", "https") or not parsed_base.hostname
            or parsed_base.username or parsed_base.password or parsed_base.query
            or parsed_base.fragment or parsed_base.path):
        raise ValueError("status_artwork_base_url must be an HTTP(S) origin without credentials")

TOKEN = os.environ.get("SUPERVISOR_TOKEN", "")
catalog_playback_metadata = None


def get_state(entity_id, fallback=""):
    try:
        request = urllib.request.Request(
            f"{HA_API}/states/{entity_id}",
            headers={
                "Authorization": f"Bearer {TOKEN}",
                "Content-Type": "application/json",
            },
        )

        with urllib.request.urlopen(request, timeout=5) as response:
            result = json.load(response)
            value = str(result.get("state", "")).strip()

            if not value or value in ("unknown", "unavailable"):
                return fallback

            return value

    except Exception as error:
        print(f"Could not read {entity_id}: {error}", flush=True)
        return fallback


def safe_metadata(value):
    return (
        value.replace("\\", "")
        .replace("'", "")
        .replace(";", ",")
        .strip()
    )


def current_metadata():
    artist = get_state(ARTIST_ENTITY, "Turntable")
    album = get_state(ALBUM_ENTITY, "Now Playing")
    artwork = get_state(ARTWORK_ENTITY, "")
    if catalog_playback_metadata is not None:
        artist = catalog_playback_metadata["artist"]
        album = catalog_playback_metadata["album"]
        artwork = catalog_playback_metadata["artwork"]

    metadata = {
        "title": album,
        "artist": artist,
        "album": album,
        "artwork": artwork,
    }
    if STATUS_ARTWORK_BASE_URL:
        pause = get_state("input_boolean.turntable_pause", "unavailable")
        state = "paused" if pause == "on" else listener_source_state
        if pause not in ("on", "off"):
            state = "unavailable"
        metadata["source_state"] = state
        if state in ("listening", "paused", "runout"):
            cover = {
                "listening": "listening",
                "paused": "paused",
                "runout": "runout",
            }[state]
            title = {
                "listening": "Listening",
                "paused": "Paused",
                "runout": "End of Side",
            }[state]
            metadata.update({
                "title": title,
                "artist": "Turntable",
                "artwork": f"{STATUS_ARTWORK_BASE_URL}/artwork/{cover}.png",
            })
        elif state in ("off", "unavailable"):
            metadata.update({
                "title": "Off" if state == "off" else "Source unavailable",
                "artist": "Turntable",
                "artwork": "",
            })
    return metadata


def catalog_selection():
    request = urllib.request.Request(
        f"{CATALOG_BASE_URL}/api/playback/selection",
        headers={"Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        payload = json.load(response)
    if not isinstance(payload, dict) or "record" not in payload:
        raise ValueError("Catalog playback selection response is invalid")
    record = payload["record"]
    if record is None:
        return None
    album = record.get("album") if isinstance(record, dict) else None
    if not isinstance(album, dict):
        raise ValueError("Catalog playback selection album is invalid")
    title = album.get("title")
    if not isinstance(title, str) or not title.strip():
        raise ValueError("Catalog playback selection album title is missing")
    artists = album.get("artists")
    artist = None
    if isinstance(artists, list):
        for link in artists:
            if not isinstance(link, dict):
                continue
            artist = link.get("credited_name")
            if not artist and isinstance(link.get("artist"), dict):
                artist = link["artist"].get("canonical_name")
            if isinstance(artist, str) and artist.strip():
                break
    images = album.get("images")
    artwork = ""
    if isinstance(images, list):
        for image in images:
            if (
                isinstance(image, dict)
                and image.get("is_primary")
                and isinstance(image.get("external_url"), str)
            ):
                artwork = image["external_url"]
                break
    return {
        "artist": artist.strip() if isinstance(artist, str) else "Turntable",
        "album": title.strip(),
        "artwork": artwork,
    }


def poll_catalog(stop):
    global catalog_playback_metadata
    last_error = None
    while not stop.is_set():
        try:
            catalog_playback_metadata = catalog_selection()
            if last_error is not None:
                print("Catalog playback connection recovered", flush=True)
            last_error = None
        except (OSError, ValueError, TypeError) as error:
            message = str(error)
            if message != last_error:
                print(f"Catalog playback metadata unavailable: {message}", flush=True)
            last_error = message
        stop.wait(LISTENER_POLL_SECONDS)


def listener_track():
    global listener_source_state
    request = urllib.request.Request(
        f"{HA_API}/states/{LISTENER_TITLE_ENTITY}",
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        result = json.load(response)

    if not isinstance(result, dict):
        raise ValueError("Listener state is not an object")
    attributes = result.get("attributes")
    listener_source_state = None
    if isinstance(attributes, dict) and "source_state" in attributes:
        source_state = attributes["source_state"]
        if source_state not in ("listening", "music", "quiet", "runout", "off", "unavailable"):
            raise ValueError("Listener source state is invalid")
        updated_at = attributes.get("source_updated_at")
        if not isinstance(updated_at, str):
            raise ValueError("Listener source timestamp is missing")
        updated = datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
        if updated.utcoffset() is None:
            raise ValueError("Listener source timestamp has no timezone")
        age = (datetime.now(timezone.utc) - updated).total_seconds()
        if age < -5:
            listener_source_state = "unavailable"
            raise ValueError("Listener source timestamp is in the future")
        listener_source_state = source_state
    state = result.get("state")
    if not isinstance(state, str):
        raise ValueError("Listener title state is invalid")
    if state.strip().casefold() in ("", "idle", "unknown", "unknown track", "unavailable"):
        return None

    if not isinstance(attributes, dict):
        raise ValueError("Listener recognition attributes are unavailable")
    title = attributes.get("title")
    artist = attributes.get("artist")
    recognized_at = attributes.get("recognized_at")
    if (
        not isinstance(title, str)
        or not title.strip()
        or title != state
        or not isinstance(artist, str)
        or not artist.strip()
        or not isinstance(recognized_at, str)
    ):
        raise ValueError("Listener recognition snapshot is incomplete or inconsistent")
    timestamp = datetime.fromisoformat(recognized_at.replace("Z", "+00:00"))
    if timestamp.utcoffset() is None:
        raise ValueError("Listener recognition timestamp has no timezone")
    if attributes.get("metadata_kind") == "projected":
        projected_at = attributes.get("projected_at")
        if not isinstance(projected_at, str):
            raise ValueError("Listener projection timestamp is missing")
        projected_timestamp = datetime.fromisoformat(projected_at.replace("Z", "+00:00"))
        if projected_timestamp.utcoffset() is None:
            raise ValueError("Listener projection timestamp has no timezone")
        return artist.strip(), title.strip(), "projected"
    return artist.strip(), title.strip()


def poll_listener(stop):
    global recognized_track, listener_source_state
    last_error = None
    while not stop.is_set():
        try:
            recognized_track = listener_track()
            if last_error is not None:
                print("Listener metadata connection recovered", flush=True)
            last_error = None
        except (OSError, ValueError, TypeError) as error:
            recognized_track = None
            listener_source_state = "unavailable"
            message = str(error)
            if message != last_error:
                print(f"Listener metadata unavailable: {message}", flush=True)
            last_error = message
        stop.wait(LISTENER_POLL_SECONDS)


def icy_block():
    global last_icy_artwork, last_icy_title, icy_artwork_marker
    metadata = current_metadata()
    track = recognized_track
    if track is None or metadata.get("source_state") in (
        "listening", "paused", "runout", "off", "unavailable",
    ):
        artist = safe_metadata(metadata["artist"])
        title = safe_metadata(metadata["title"])
    else:
        artist = safe_metadata(track[0])
        title = safe_metadata(track[1])
    artwork = safe_metadata(metadata["artwork"])
    visible_title = f"{artist} - {title}"
    if (
        last_icy_artwork is not None
        and artwork != last_icy_artwork
        and visible_title == last_icy_title
    ):
        icy_artwork_marker = "" if icy_artwork_marker else "\u200b"
    elif visible_title != last_icy_title:
        icy_artwork_marker = ""
    last_icy_artwork = artwork
    last_icy_title = visible_title

    text = f"StreamTitle='{visible_title}{icy_artwork_marker}';"
    if artwork:
        text += f"StreamUrl='{artwork}';"
    payload = text.encode("utf-8")

    units = min(255, (len(payload) + 15) // 16)
    padded = payload[: units * 16].ljust(units * 16, b"\0")

    return bytes([units]) + padded


PLAYER_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">

  <meta
    name="viewport"
    content="width=device-width, initial-scale=1, viewport-fit=cover"
  >

  <meta
    name="apple-mobile-web-app-capable"
    content="yes"
  >

  <meta
    name="apple-mobile-web-app-status-bar-style"
    content="black-translucent"
  >

  <meta
    name="apple-mobile-web-app-title"
    content="Turntable"
  >

  <title>Turntable</title>

  <style>
    :root {
      color-scheme: dark;
      background: #000;
    }

    * {
      box-sizing: border-box;
      -webkit-tap-highlight-color: transparent;
    }

    html,
    body {
      margin: 0;
      width: 100%;
      min-height: 100%;
      background: #000;
      overflow: hidden;
    }

    body {
      min-height: 100vh;
      min-height: 100dvh;
      display: grid;
      place-items: center;
    }

    #albumButton {
      display: block;
      width: 100%;
      height: 100vh;
      height: 100dvh;
      margin: 0;
      padding: 0;
      border: 0;
      background: #000;
      cursor: pointer;
    }

    #artwork {
      display: block;
      width: 100%;
      height: 100%;
      object-fit: contain;
      opacity: 0.85;
      transition:
        opacity 180ms ease,
        filter 180ms ease,
        transform 120ms ease;
      filter: brightness(0.88);
    }

    body.playing #artwork {
      opacity: 1;
      filter: brightness(1);
    }

    #albumButton:active #artwork {
      transform: scale(0.992);
    }

    #albumButton:focus-visible {
      outline: 3px solid rgba(255, 255, 255, 0.8);
      outline-offset: -6px;
    }

    #airPlayButton {
      position: absolute;
      right: 22px;
      bottom: 22px;
      width: 52px;
      height: 52px;
      border: 0;
      border-radius: 26px;
      background: rgba(20, 20, 20, 0.72);
      color: white;
      font-size: 23px;
      backdrop-filter: blur(14px);
      -webkit-backdrop-filter: blur(14px);
    }

    #airPlayButton[hidden] {
      display: none;
    }

    #player {
      display: none;
    }
  </style>
</head>

<body>
  <button
    id="albumButton"
    type="button"
    aria-label="Play or pause turntable"
  >
    <img
      id="artwork"
      alt="Current album artwork"
    >
  </button>

  <button
    id="airPlayButton"
    type="button"
    aria-label="Choose AirPlay speakers"
    hidden
    disabled
  >
    ◉
  </button>

  <audio
    id="player"
    src="/audio"
    preload="none"
  ></audio>

  <script>
    const audio =
      document.getElementById("player");

    const albumButton =
      document.getElementById("albumButton");

    const artworkElement =
      document.getElementById("artwork");

    const airPlayButton =
      document.getElementById("airPlayButton");


    async function updateMetadata() {
      try {
        const response = await fetch(
          "/metadata?time=" + Date.now(),
          { cache: "no-store" }
        );

        if (!response.ok) {
          return;
        }

        const metadata =
          await response.json();

        if (metadata.artwork) {
          artworkElement.src =
            metadata.artwork;
        }

        artworkElement.alt =
          metadata.album
            ? metadata.album + " album artwork"
            : "Current album artwork";

        if ("mediaSession" in navigator) {
          const artwork =
            metadata.artwork
              ? [{
                  src: metadata.artwork,
                  sizes: "512x512"
                }]
              : [];

          navigator.mediaSession.metadata =
            new MediaMetadata({
              title:
                metadata.title ||
                "Turntable",

              artist:
                metadata.artist ||
                "Turntable",

              album:
                metadata.album ||
                "",

              artwork: artwork
            });
        }
      } catch (error) {
        console.error(error);
      }
    }


    async function togglePlayback() {
      try {
        if (audio.paused) {
          await updateMetadata();
          await audio.play();
        } else {
          audio.pause();
        }
      } catch (error) {
        console.error(error);
      }
    }


    albumButton.addEventListener(
      "click",
      togglePlayback
    );


    audio.addEventListener(
      "play",
      () => {
        document.body.classList.add(
          "playing"
        );

        if ("mediaSession" in navigator) {
          navigator.mediaSession.playbackState =
            "playing";
        }
      }
    );


    audio.addEventListener(
      "pause",
      () => {
        document.body.classList.remove(
          "playing"
        );

        if ("mediaSession" in navigator) {
          navigator.mediaSession.playbackState =
            "paused";
        }
      }
    );


    if ("mediaSession" in navigator) {
      navigator.mediaSession.setActionHandler(
        "play",
        async () => {
          await updateMetadata();
          await audio.play();
        }
      );

      navigator.mediaSession.setActionHandler(
        "pause",
        () => {
          audio.pause();
        }
      );

      navigator.mediaSession.setActionHandler(
        "stop",
        () => {
          audio.pause();
          audio.load();

          document.body.classList.remove(
            "playing"
          );

          navigator.mediaSession.playbackState =
            "none";
        }
      );
    }


    if (
      window.WebKitPlaybackTargetAvailabilityEvent
    ) {
      audio.addEventListener(
        "webkitplaybacktargetavailabilitychanged",
        (event) => {
          const available =
            event.availability === "available";

          airPlayButton.hidden =
            !available;

          airPlayButton.disabled =
            !available;
        }
      );


      airPlayButton.addEventListener(
        "click",
        (event) => {
          event.stopPropagation();

          if (
            typeof audio.webkitShowPlaybackTargetPicker
            === "function"
          ) {
            audio.webkitShowPlaybackTargetPicker();
          }
        }
      );
    }


    updateMetadata();

    setInterval(
      updateMetadata,
      5000
    );
  </script>
</body>
</html>
"""


class TurntableHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def send_no_cache_headers(self):
        self.send_header(
            "Cache-Control",
            "no-store, no-cache, must-revalidate",
        )
        self.send_header("Pragma", "no-cache")

    def do_GET(self):
        request_path = self.path.split("?", 1)[0]

        if request_path in ARTWORK_FILES:
            try:
                body = ARTWORK_FILES[request_path].read_bytes()
            except OSError as error:
                print(f"Status artwork unavailable ({request_path}): {error}", flush=True)
                self.send_error(404, "Status artwork unavailable")
                return
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(body)))
            self.send_no_cache_headers()
            self.end_headers()
            self.wfile.write(body)
            return

        if request_path in ("/", "/player"):
            body = PLAYER_HTML.encode("utf-8")

            self.send_response(200)
            self.send_header(
                "Content-Type",
                "text/html; charset=utf-8",
            )
            self.send_header("Content-Length", str(len(body)))
            self.send_no_cache_headers()
            self.end_headers()
            self.wfile.write(body)
            return

        if request_path == "/metadata":
            body = json.dumps(current_metadata()).encode("utf-8")

            self.send_response(200)
            self.send_header(
                "Content-Type",
                "application/json; charset=utf-8",
            )
            self.send_header("Content-Length", str(len(body)))
            self.send_no_cache_headers()
            self.end_headers()
            self.wfile.write(body)
            return

        if request_path not in ("/listen", "/audio"):
            self.send_error(
                404,
                "Use /player, /metadata, or /listen",
            )
            return

        print(
            f"Client connected from {self.client_address[0]}",
            flush=True,
        )

        try:
            source_request = urllib.request.Request(
                SOURCE_URL,
                headers={
                    "User-Agent": "TurntableMetadata/1.1",
                    "Icy-MetaData": "0",
                },
            )

            with urllib.request.urlopen(
                source_request,
                timeout=15,
            ) as source:
                content_type = source.headers.get(
                    "Content-Type",
                    "audio/mpeg",
                )

                self.send_response(200)
                self.send_header(
                    "Content-Type",
                    content_type,
                )
                self.send_header(
                    "Cache-Control",
                    "no-cache",
                )
                self.send_header(
                    "Connection",
                    "close",
                )

                if request_path == "/listen":
                    self.send_header(
                        "icy-name",
                        "Turntable",
                    )
                    self.send_header(
                        "icy-description",
                        "Live turntable",
                    )
                    self.send_header(
                        "icy-metaint",
                        str(META_INTERVAL),
                    )

                self.end_headers()

                while True:
                    audio = source.read(
                        META_INTERVAL
                    )

                    if not audio:
                        break

                    self.wfile.write(audio)

                    if (
                        request_path == "/listen"
                        and len(audio) == META_INTERVAL
                    ):
                        self.wfile.write(
                            icy_block()
                        )

                    self.wfile.flush()
        except BrokenPipeError:
            print("Client disconnected", flush=True)

        except Exception as error:
            print(f"Streaming error: {error}", flush=True)

    def log_message(self, format, *args):
        return


if __name__ == "__main__":
    threading.Thread(target=poll_listener, args=(threading.Event(),), daemon=True).start()
    threading.Thread(target=poll_catalog, args=(threading.Event(),), daemon=True).start()
    server = ThreadingHTTPServer(
        ("0.0.0.0", 8080),
        TurntableHandler,
    )

    print(
        "Turntable player and metadata proxy listening on port 8080",
        flush=True,
    )
    print(f"Source: {SOURCE_URL}", flush=True)
    print(f"Artist helper: {ARTIST_ENTITY}", flush=True)
    print(f"Album helper: {ALBUM_ENTITY}", flush=True)
    print(f"Artwork helper: {ARTWORK_ENTITY}", flush=True)
    print(f"Catalog: {CATALOG_BASE_URL}", flush=True)

    server.serve_forever()
