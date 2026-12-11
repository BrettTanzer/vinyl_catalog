"""PT-002: native HomeView AirPlay group control experiment.

Isolated control-plane proof of concept. It never sends audio and never
modifies the existing playback architecture. Read-only discovery is the
default; any group change requires an explicit command plus ``--yes``.
"""

__version__ = "0.1.0"
