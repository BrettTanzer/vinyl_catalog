# OwnTone POC

This is a separate Home Assistant local app for testing Bedroom 1 and HomeView. It uses the official OwnTone container, requires host networking for AirPlay discovery, and is configured for manual start only. It has no automation tied to `input_boolean.turntable_on`.

The app publishes the existing A2D2 stream as a radio playlist entry. It does not modify A2D2, Vinyl Listener, or the current Music Assistant playback path.

## Install

1. Copy this folder to Home Assistant at `/local_apps/owntone_poc` using the Terminal & SSH app, or to the `local_apps` Samba share.
2. In Home Assistant, open **Settings > Apps**, refresh the app store, and install **OwnTone POC** from **Local apps**.
3. Before starting it, set `admin_password` in the app options to a unique password of at least 20 characters using only ASCII letters, numbers, `.`, `_`, or `-`. The password is not part of this repository. The app rejects an unset or invalid password and does not log it.
4. Start the app manually. It does not start on boot.
5. Add the official OwnTone integration in Home Assistant and use the same password. Verify the reported output membership for Bedroom 1 and HomeView before starting playback.
6. Only start the A2D2 stream when ready to hear the test. Verify actual output membership and audible synchronization separately.

The configuration limits password-free OwnTone access to localhost, disables the separate MPD control interface, and restricts access to the generated configuration file. Other clients, including the Home Assistant integration, must authenticate.

To remove the POC, stop and uninstall this app, then remove its local app folder and app data. The existing playback path and Listener are independent.
