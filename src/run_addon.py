import json
import os

import uvicorn


with open("/data/options.json", encoding="utf-8") as options_file:
    options = json.load(options_file)

os.environ["VINYL_CATALOG_DB"] = "/data/vinyl_catalog.db"
os.environ["VINYL_CATALOG_INGRESS_ONLY"] = "1"
os.environ["VINYL_LISTENER_API_KEY"] = options.get("listener_api_key") or ""
if options.get("discogs_token"):
    os.environ["DISCOGS_TOKEN"] = options["discogs_token"]
if options.get("google_vision_api_key"):
    os.environ["GOOGLE_VISION_API_KEY"] = options["google_vision_api_key"]
if options.get("gemini_api_key"):
    os.environ["GEMINI_API_KEY"] = options["gemini_api_key"]

uvicorn.run("vinyl_catalog.api:app", host="0.0.0.0", port=8099)
