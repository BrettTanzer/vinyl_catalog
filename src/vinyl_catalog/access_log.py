import logging
from urllib.parse import urlsplit


class SelectionPollFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if not isinstance(args, tuple) or len(args) != 5:
            return True
        _, method, path, _, status = args
        return not (
            method == "GET"
            and isinstance(path, str)
            and urlsplit(path).path == "/api/playback/selection"
            and status == 200
        )
