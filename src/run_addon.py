import json
import os
from copy import deepcopy

import uvicorn
from vinyl_catalog.access_log import SelectionPollFilter
from vinyl_catalog.debug_switch import CatalogDebugSwitch


with open("/data/options.json", encoding="utf-8") as options_file:
    options = json.load(options_file)

os.environ["VINYL_CATALOG_DB"] = "/data/vinyl_catalog.db"
os.environ["VINYL_CATALOG_INGRESS_ONLY"] = "1"
os.environ["VINYL_CATALOG_ALLOW_LAN"] = "1"
os.environ["VINYL_LISTENER_API_KEY"] = options.get("listener_api_key") or ""
if options.get("discogs_token"):
    os.environ["DISCOGS_TOKEN"] = options["discogs_token"]
if options.get("google_vision_api_key"):
    os.environ["GOOGLE_VISION_API_KEY"] = options["google_vision_api_key"]
if options.get("gemini_api_key"):
    os.environ["GEMINI_API_KEY"] = options["gemini_api_key"]

log_config = deepcopy(uvicorn.config.LOGGING_CONFIG)
for formatter in log_config["formatters"].values():
    formatter["fmt"] = "%(asctime)s " + formatter["fmt"]
log_config["filters"] = {"selection_poll": {"()": SelectionPollFilter}}
log_config["handlers"]["access"]["filters"] = ["selection_poll"]
debug_switch = CatalogDebugSwitch(
    os.environ.get("SUPERVISOR_TOKEN", ""), enabled=options.get("debug_mode", False)
)
debug_switch.start()
try:
    uvicorn.run("vinyl_catalog.api:app", host="0.0.0.0", port=8099, log_config=log_config)
finally:
    debug_switch.stop()
