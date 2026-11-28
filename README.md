# Media Manager

Media Manager checks every finished download before it reaches your library. It scans files with ClamAV, confirms videos with ffprobe, blocks risky files, and hands clean media to Radarr or Sonarr. It is available in Unraid Community Apps.

## Current status

The repository includes the MediaValidator source, a guided setup page, an Unraid Community Apps template, and a GitHub Actions workflow that publishes the container image to GitHub Container Registry. Media Manager is listed in Unraid Community Apps.

The validator watches the Movies and TV folders under the completed-downloads path, scans files with ClamAV, checks video streams with ffprobe, rejects risky extras, stages approved media in quarantine, and requests imports from Radarr or Sonarr. The setup page configures folders, ClamAV, scan timing, Radarr, and Sonarr without changing the existing validation rules. VPN Guard checks that a selected container's public IP differs from your home internet IP and can stop selected containers after repeated failures. The Activity section shows processed-media history and a searchable runtime event log.

## Install on Unraid

In Unraid, open the Apps tab, search for Media Manager, and click Install.

The template maps host port 18473 to the container's WebUI on port 8080. It also creates a persistent appdata mapping at /mnt/user/appdata/media-manager to /state. Keep that mapping in place during updates so the settings, processed-media history, and latest 5,000 runtime log events remain available. When replacing an existing MediaValidator container, point /state at the same host folder the old container used.

Set the Media Data Root mapping to the host folder that contains both Downloads/Complete and Quarantine. The completed-downloads folder must contain Movies and TV directories. Keeping both folders under one container mount lets the validator hardlink approved files. ClamAV must see those same media files at its configured scan path, which defaults to /scan.

### ClamAV scan limits

By default clamd only scans the first part of large files: `MaxFileSize` is 100 MB and `MaxScanSize` is 400 MB, and files over those limits are reported as clean. To scan full-size videos, raise both limits in your ClamAV container's `clamd.conf` (for example `MaxFileSize 4000M` and `MaxScanSize 4000M`; clamd cannot fully scan files larger than its hard limit of about 4 GB, whatever these are set to). To reject anything ClamAV cannot fully scan instead, set `AlertExceedsMax yes`; Media Manager then rejects those files with a message that names the scan limits.

If ClamAV is unreachable, times out, or returns an error, the download is not rejected. Media Manager logs a `SCAN RETRY` event and checks it again on the next cycle. Increase the ClamAV scan timeout on the Scanner page (default 900 seconds) if large files time out.

Set a unique WEB_PASSWORD in the template. Open http://<Unraid-IP>:18473 and sign in through the Media Manager login page with username admin and the password you set. The app uses a private, time-limited browser session and provides a Sign out button. After 5 failed sign-ins from the same address, sign-in from that address is paused for 15 minutes and the Activity log records it. The setup page can check paths and service connections before saving.

### VPN Guard

VPN Guard is optional. Unraid uses Docker to run apps such as qBittorrent in containers. VPN Guard needs the Docker socket to list containers and stop the ones you select. The template leaves it off by default: edit the container, turn on Advanced View, and set the Docker socket path to `/var/run/docker.sock`. The UI lets you choose one container to check and which containers to stop after consecutive failures. VPN Guard compares the checked container's public IP with your home internet IP. To find the home IP it briefly runs a helper container from the Media Manager image on the Unraid host's network (named `media-manager-ipcheck-…`, removed right after) every 5 minutes, so the check stays correct even when Media Manager itself is on a VPN-routed network. It checks every 5 seconds by default and requires three failures before stopping anything. A triggered guard stays tripped until you re-arm it; re-arming does not restart stopped containers.

To have apps come back on their own, turn on **Restart apps when the VPN is stable again** and choose how long the VPN must stay up (10 minutes by default). After a stop, VPN Guard keeps checking; once every check has passed for that long, it starts the containers it stopped and resumes normal protection. Any failed check restarts the countdown. It only starts containers that VPN Guard itself stopped. Auto-restart needs the container you check to keep running so it can confirm the VPN is back, so it cannot also be in the list of containers to stop. This fits setups where a VPN container (for example gluetun) is checked and the apps that route through it are stopped.

If Media Manager runs on the same VPN-routed network as your apps (for example a custom Unraid network that your router sends through the VPN), choose **Media Manager (this app)** as the container to check. VPN Guard then checks Media Manager's own connection, which never stops, so you can stop qBittorrent and still use auto-restart. Don't use this option if your apps have their own VPN (such as gluetun or a VPN built into qBittorrent) while Media Manager is on a normal network; check that VPN container instead.

Docker socket access is powerful: anyone who can control it can gain root-level control of the Unraid host. Keep Media Manager on a trusted network, use a strong password, and only add the socket mapping if you use VPN Guard. The Docker socket is not needed for Media Manager's media scanning and import features.

## Container image

The image is published as ghcr.io/dotumzane/media-manager:latest. Releases are also published under their version tag (for example `:v1.0.0`), and every commit gets a `:sha-<commit>` tag for rollback. To stay on one release, change the template's Repository to a version tag. The release notes are in the template's Changes section, which Unraid shows on the Docker page.

## Credentials and Git

- Radarr and Sonarr API keys are entered through the setup page and stored in /state/config.json with owner-only file permissions.
- Saved API keys are never returned to the browser. Leave a key field blank to keep a saved key; use its remove checkbox to clear it.
- .gitignore and .dockerignore exclude local environment files, runtime configuration, state folders, and database files. Do not commit /state/config.json, .env, or deployment-specific secrets.
- The source reads RADARR_API_KEY and SONARR_API_KEY from environment variables for compatibility, but contains no key values.
- The setup UI uses HTTP. Keep it on a trusted local network; use HTTPS through a protected proxy for remote access.

## Existing settings

The setup page exposes the validator's current configurable values:

- Completed-downloads and quarantine paths.
- ClamAV host, port, shared scan path, and scan timeout.
- Scan interval, file-settle time, and Radarr/Sonarr import retry interval.
- Radarr and Sonarr URLs, API keys, and their import paths.
- VPN check container, containers to stop, check interval, and failure threshold.

The public source uses the generic ClamAV hostname clamav instead of publishing the prior private network address. If your setup uses another host, set it in the setup page. The state database remains at /state/validator.db.
