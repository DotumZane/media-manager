# Media Manager

Media Manager checks every finished download before it reaches your library. It scans each file with ClamAV, confirms videos are real with ffprobe, blocks downloads that contain risky files, and then hands clean media to Radarr or Sonarr to import. An optional **VPN Guard** stops your download apps if their VPN connection drops.

It runs as a single Docker container on Unraid and is set up from its own web page.

- [How it works](#how-it-works)
- [Before you install](#before-you-install)
- [Install](#install)
- [First-time setup](#first-time-setup)
- [VPN Guard (optional)](#vpn-guard-optional)
- [Following downloads](#following-downloads)
- [Notifications and health](#notifications-and-health)
- [Using it day to day](#using-it-day-to-day)
- [Troubleshooting](#troubleshooting)
- [Settings reference](#settings-reference)
- [Updating and versions](#updating-and-versions)
- [Moving from MediaValidator](#moving-from-mediavalidator)
- [Security and privacy](#security-and-privacy)

## How it works

```
qBittorrent ──▶ Downloads/Complete/Movies  or  /TV
                          │
                Media Manager checks it
          (ClamAV scan · risky-file check · ffprobe)
                 ┌────────┴────────┐
              rejected          approved
                 │                 │
   Quarantine/Rejected/     hardlinked into Quarantine/Pending/…
   (a .txt report)                 │
                         Radarr / Sonarr imports it into your library
```

1. Your download client saves finished downloads into `Downloads/Complete/Movies` or `Downloads/Complete/TV`.
2. Once a download has stopped changing for 2 minutes, Media Manager scans every file in it with ClamAV.
3. It rejects the download if it contains risky files: programs and scripts (`.exe`, `.bat`, `.ps1`, `.sh`, `.js`, `.lnk`, `.msi` and similar) or archives (`.zip`, `.rar`, `.7z`, `.iso`).
4. It checks each video with ffprobe and ignores samples, trailers and extras.
5. Approved videos are **hardlinked** into `Quarantine/Pending`. A hardlink takes no extra space, and the original stays in place so your client can keep seeding. For a movie, only the largest video is staged; for TV, every episode is.
6. Media Manager asks Radarr (movies) or Sonarr (TV) to import from `Quarantine/Pending`. It retries every 5 minutes until the import is done.
7. Rejected downloads stay where they are, and a report explaining why is written to `Quarantine/Rejected`.

Media Manager remembers every download it has handled, so nothing is checked twice. An approved download is imported once, even if its files change later (for example after your client re-checks them). A rejected download is checked again if its files change, so removing the offending file is enough.

## Before you install

You need:

- **Unraid 6.12 or later.**
- **A ClamAV container** that listens on TCP port 3310 (clamd). Media Manager does not include ClamAV.
- **Radarr and/or Sonarr** (v3 API or later).
- **A download client** such as qBittorrent.

### Folder layout

Put your downloads and the quarantine folder on **the same Unraid share**, so hardlinks work. For example, with a share called `data`:

```
/mnt/user/data/
├── Downloads/
│   └── Complete/
│       ├── Movies/      ← finished movie downloads
│       └── TV/          ← finished TV downloads
└── Quarantine/          ← created by Media Manager (Pending/, Rejected/)
```

The `Movies` and `TV` folder names must be spelled exactly like this, including capitals.

In your download client, have Radarr's downloads finish in `Downloads/Complete/Movies` and Sonarr's in `Downloads/Complete/TV`. In qBittorrent, set the save path of the `radarr` and `sonarr` categories.

### Turn off importing in Radarr and Sonarr

Media Manager tells Radarr and Sonarr when to import. If they also import finished downloads on their own, they grab files before Media Manager has checked them.

In **both** Radarr and Sonarr:

1. Go to **Settings → Download Clients**.
2. Under **Completed Download Handling**, turn **Enable** off.
3. Click **Save**.

Radarr and Sonarr still send downloads to your client. They just wait for Media Manager before importing.

### Make sure Radarr, Sonarr and ClamAV can see the files

Each app sees the share through its own container path:

| App | Needs to see | Typical mapping |
|---|---|---|
| Media Manager | the whole share | `/mnt/user/data` → `/data` |
| Radarr / Sonarr | `Quarantine/Pending` | `/mnt/user/data` → `/data` (then they see `/data/Quarantine/Pending/…`) |
| ClamAV | the `Complete` folder itself | `/mnt/user/data/Downloads/Complete` → `/scan` |

ClamAV has to be mapped to the **Complete** folder itself, not the whole share. Media Manager sends paths such as `/scan/Movies/<download>/<file>`.

## Install

1. In Unraid, open the **Apps** tab, search for **Media Manager**, and click **Install**.
2. Fill in the template:

   | Field | What to enter |
   |---|---|
   | **Setup UI Port** | `18473` (or any free port) |
   | **Appdata** | `/mnt/user/appdata/media-manager`. Settings and history live here, so keep it across updates. |
   | **Media Data Root** | The share from [Folder layout](#folder-layout), for example `/mnt/user/data`. It appears as `/data` inside Media Manager. |
   | **Web UI Password** | A strong password. The username is always `admin`. |
   | **Docker socket** *(Advanced View)* | Leave blank unless you use [VPN Guard](#vpn-guard-optional). |
   | **PUID / PGID** *(Advanced View)* | `99` / `100`. Leave these unless your other apps run as a different user. |

3. Click **Apply**.
4. Open `http://<your-unraid-ip>:18473` and sign in as `admin` with your password.

**User:** Media Manager runs as user `99` and group `100` (`nobody:users`), like most Unraid apps, so Radarr and Sonarr can move the files it stages. It starts as root only for a moment, to hand any root-owned files from older versions to that user and to join the Docker socket's group if one is mapped, and then switches for good. If your downloads and Radarr/Sonarr use a different user, set **PUID** and **PGID** to match.

**Network:** the template uses Unraid's default `bridge` network, which works for most people. If your other apps use a custom network that gives each container its own IP address, you can put Media Manager on it too. Then open it at `http://<its-ip>:8080`.

## First-time setup

The web page has a section for each part. Every section has a **Test** or **Check** button. Use it, then click **Save changes** at the top right.

> **Heads-up:** Media Manager starts checking as soon as the container runs, and it checks *everything* already in `Downloads/Complete/Movies` and `/TV`, including old downloads. Anything it approves is imported once Radarr and Sonarr are set up. If those folders hold downloads you've already imported, clear them out before installing (or expect Radarr and Sonarr to skip them as duplicates).

### 1. Folders

| Field | Default | Notes |
|---|---|---|
| Completed downloads folder | `/data/Downloads/Complete` | Must contain `Movies` and `TV`. |
| Quarantine folder | `/data/Quarantine` | Created if missing. Must be on the same share as downloads. |

Click **Check folders**. It confirms the downloads folder is readable and the quarantine location is writable.

### 2. Scanner (ClamAV)

| Field | Default | Notes |
|---|---|---|
| ClamAV host | `clamav` | Use ClamAV's **IP address** (see below). |
| ClamAV port | `3310` | |
| Scan path inside ClamAV | `/scan` | Where ClamAV sees the `Complete` folder. |
| ClamAV scan timeout | `900` seconds | Raise it if very large files time out. |

**Which host to use:**

- ClamAV on `bridge` with port 3310 mapped: use your **Unraid server's IP**.
- ClamAV on a custom network with its own IP: use **ClamAV's IP**. To find it, run this in the Unraid terminal:
  ```bash
  docker inspect ClamAV --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}'
  ```

A container name like `clamav` usually doesn't work on Unraid's networks. If the Activity log shows `Name or service not known`, switch to an IP.

Click **Test ClamAV**. It should say **ClamAV is responding**.

**Let ClamAV scan whole videos.** By default clamd only scans files up to 100 MB (`MaxFileSize`) and 400 MB (`MaxScanSize`), and it reports anything larger as clean without fully scanning it. Most videos are larger. In your ClamAV container's `clamd.conf`, set:

```
MaxFileSize 4000M
MaxScanSize 4000M
```

clamd cannot fully scan files over about 4 GB, whatever these are set to. To reject anything ClamAV can't fully scan instead, add `AlertExceedsMax yes`.

If ClamAV is down or times out, downloads are **not** rejected. Media Manager logs `SCAN RETRY` and tries again on the next cycle.

### 3. Radarr and Sonarr

| Field | Example | Notes |
|---|---|---|
| URL | `http://192.168.1.10:7878` (Radarr), `:8989` (Sonarr) | An address Media Manager can reach. |
| API key | | In Radarr/Sonarr: **Settings → General → Security → API Key**. |
| Import folder | `/data/Quarantine/Pending/Movies` · `/data/Quarantine/Pending/TV` | The `Pending` folder **as Radarr/Sonarr see it**. |

Click **Test Radarr** and **Test Sonarr**, then **Save changes**.

If Radarr and Sonarr map the share differently from Media Manager, the import folder must use *their* path. For example, if Radarr maps `/mnt/user/data` to `/media`, enter `/media/Quarantine/Pending/Movies`.

## VPN Guard (optional)

VPN Guard checks that your download traffic goes through your VPN. If it doesn't, VPN Guard stops the apps you choose before they can download over your home connection.

### Connect it to Docker

VPN Guard needs Unraid's Docker socket so it can see, stop and start containers:

1. In the **Docker** tab, click Media Manager → **Edit**, and switch to **Advanced View** (top right).
2. Set **Docker socket (VPN Guard, optional)** to `/var/run/docker.sock`.
   - Don't see that field? Your install predates version 1.0. Click **Add another Path, Port, Variable, Label or Device** and add a **Path** with Container Path `/var/run/docker.sock`, Host Path `/var/run/docker.sock`, and Access Mode **Read/Write**.
3. Click **Apply**, sign in again, open **VPN Guard**, and click **Refresh container list**.

> Docker access is powerful: whoever controls Media Manager could control every container on the server. Use a strong password and keep Media Manager on your home network.

### Choose what to check

VPN Guard compares two public IP addresses: the one your checked app uses, and your **home** internet IP, which it looks up from the Unraid host. If they differ, traffic is going through the VPN.

Pick the **Container to check** that matches your setup:

| Your setup | Container to check |
|---|---|
| Your apps' network is sent through the VPN (for example by your router), and Media Manager is on that same network | **Media Manager (this app)** |
| A VPN container such as gluetun, with apps routed through it | the **VPN container** (for example `gluetun`) |
| qBittorrent with a VPN built in (for example a `*vpn` image) | **qBittorrent** |

The container you check (unless it's Media Manager) needs `curl` and `sh` inside it. Most qBittorrent and VPN images have them.

### Choose what to stop

Tick the apps to stop when the VPN fails, usually qBittorrent plus Radarr, Sonarr and Prowlarr. VPN Guard checks every 5 seconds and stops them after **3 failed checks in a row**, so one blip doesn't cause a shutdown.

### Restart automatically (optional)

Turn on **Restart apps when the VPN is stable again** and set **Stable for** (10 minutes by default). After a stop, VPN Guard keeps checking. Once every check has passed for that long, it starts the apps it stopped. Any failed check restarts the countdown. Apps you stopped yourself are left alone.

Auto-restart needs the checked container to keep running, so it can't also be in the stop list. Checking **Media Manager (this app)** or a VPN container avoids this.

Without auto-restart, a stop is permanent until you start the apps yourself and click **Re-arm after a stop**. A stop is remembered if Media Manager restarts.

### Turn it on

Turn on **Enable VPN Guard**, click **Save changes**, then click **Check now**. You should see your home IP and the checked IP, which should be different, and the status **Protected**.

To find your home IP, VPN Guard runs a helper container for about a second every 5 minutes, named `media-manager-ipcheck-…`. You may spot it briefly in the Docker tab. It removes itself.

## Dashboard

Media Manager opens on the **Dashboard**: one place to see everything on its way and anything that needs you.

- **On the way:** each movie or show with its current step and progress. The steps are **Requested → Grabbed → Downloading → Checked → Imported → In Plex**. While a download is running it shows the percentage, speed and time left.
- **Needs attention:** stalled or failed downloads, imports Radarr/Sonarr refuse, and requests that still haven't been found after a couple of days (or episodes that aired over a day ago with no release).
- **Waiting for a release:** movies added to Radarr in the last two weeks without a file yet, episodes that aired in the last three days and haven't downloaded, and Pulsarr requests that haven't been grabbed. Movies that aren't out yet say so.
- **Finished today:** what was imported or became ready to watch in the last 24 hours.
- **Prowlarr line:** whether all indexers are working.

It updates every few seconds while it's open. Click **All downloads →** for the full detail on the Downloads page.

### Controls

Buttons on each item on the Dashboard and Downloads pages let you act without opening the other apps. Only the ones that make sense right now are shown:

| Button | What it does |
|---|---|
| **Pause / Resume** | Pauses or resumes the torrent in qBittorrent. |
| **Remove & find another** | Removes the download from Radarr/Sonarr and qBittorrent (including its downloaded data), blocks that release, and searches for a different one. Use it for stalled or bad downloads. |
| **Remove** | Same, but doesn't search again. |
| **Search now** | Asks Radarr/Sonarr to search for a requested movie or aired episode right away. |
| **Retry import** | Tries a waiting or refused import again on the next check, instead of waiting for the next retry. |
| **Scan Plex** | Asks Plex to scan your movie or TV libraries when something was imported but hasn't shown up. |

Removing always asks first. Every action is written to the Event log. Files are only ever removed through Radarr/Sonarr and qBittorrent, never by Media Manager itself.

### Prowlarr (optional)

Connect Prowlarr to be warned when indexers are failing, which is usually why nothing new is being found:

1. In Prowlarr, copy the API key from **Settings → General**.
2. Open **Prowlarr** in Media Manager's sidebar, enter the address (for example `http://10.99.1.206:9696`) and the key.
3. Click **Test Prowlarr**, then **Save changes**.

Media Manager checks every 5 minutes. When Prowlarr has paused indexers after errors, the dashboard and the top of the page say which, and you get a notification once it has lasted past your notification delay.

### Pulsarr (optional)

Connect Pulsarr to see who asked for each title, and to catch requests that were never found:

1. In Pulsarr, create an API key in its settings (API keys).
2. Open **Pulsarr** in Media Manager's sidebar, enter the address (for example `http://10.99.1.207:3003`) and the key.
3. Click **Test Pulsarr**, then **Save changes**.

Downloads then show **Requested by** and the time it was requested. Requests waiting for approval in Pulsarr, or sent to Radarr/Sonarr but not grabbed yet, appear under **Waiting for a release**.

### Overseerr or Jellyseerr (optional)

Works the same way as Pulsarr, and you can use both:

1. In Overseerr or Jellyseerr, copy the API key from **Settings → General**.
2. Open **Overseerr** in Media Manager's sidebar, enter the address (usually port `5055`) and the key.
3. Click **Test Overseerr / Jellyseerr**, then **Save changes**.

Declined requests are left out. Media Manager shows usernames, never email addresses.

### Light and dark mode

The button next to **Sign out** switches between **Auto** (follows your computer or phone), **Light** and **Dark**. The choice is remembered in that browser.

## Following downloads

The **Downloads** page follows each download from the moment Radarr or Sonarr grabs it until it's in your library:

**Grabbed → Downloading → Checked → Imported → In Plex**

Each download shows the movie or show, which episodes, quality, size and indexer, live progress, speed and time left. A one-line status tells you what's happening or what's wrong, for example a stalled torrent, a warning from Radarr/Sonarr, a rejection, a reason Sonarr won't import it, or that Plex hasn't picked it up. Problems are listed first.

A timeline shows when each step happened, for example "Grabbed 9:02 PM · downloaded in 12 min · checked 9:16 PM · imported 9:17 PM · in Plex 9:19 PM". Media Manager records these in the background every minute, even when the page is closed, and keeps downloads after qBittorrent, Radarr and Sonarr have forgotten them. Finished downloads stay on the page for two days; tick **Show older finished** to see the full history.

It uses the Radarr and Sonarr connections you already have. For live speed, time left, stalled-download warnings and **Pause/Resume**, connect your download client under **Download clients** in the sidebar. You can connect more than one:

| Client | Address (usually) | Sign-in |
|---|---|---|
| **qBittorrent** | `http://<ip>:8080` | Web UI username and password |
| **Transmission** | `http://<ip>:9091` | username and password, if set |
| **Deluge** | `http://<ip>:8112` (the Web UI) | Web UI password. The Web UI must be connected to its daemon (Connection Manager). |
| **SABnzbd** | `http://<ip>:8080` | API key (**Config → General**) |
| **NZBGet** | `http://<ip>:6789` | ControlUsername and ControlPassword (**Settings → Security**) |

Click **Test**, then **Save changes**. Passwords and keys are stored privately and never sent back to the browser. Without a download client, the page still works using Radarr's and Sonarr's own progress.

For Usenet clients, Media Manager also shows when SABnzbd or NZBGet is unpacking or repairing a download.

### Plex (optional)

Connect Plex to add the **In Plex** step and get told when something is ready to watch:

1. Find your Plex token: open Plex in a browser, open any movie or episode, click **⋯ → Get Info → View XML**. The new tab's address ends with `X-Plex-Token=…`; copy the part after `=`.
2. Open **Plex** in Media Manager's sidebar, enter the address (for example `http://10.68.1.99:32400`) and the token.
3. Click **Test Plex**, then **Save changes**.

After an import, Media Manager looks the movie (by title and year) or the episodes (by show, season and episode) up in Plex every 5 minutes, for up to 3 days. If it isn't there after 30 minutes, the download is flagged; usually Radarr/Sonarr aren't telling Plex to scan (**Settings → Connect** in Radarr/Sonarr).

### Jellyfin or Emby (optional)

Use these instead of Plex, or as well as it. The last step is then called **In Jellyfin** or **In Emby**:

1. Create an API key: in Jellyfin, **Dashboard → API Keys**; in Emby, **Settings → Advanced → API Keys**.
2. Open **Jellyfin / Emby** in Media Manager's sidebar, enter the address (usually port `8096`) and the key.
3. Click **Test Jellyfin / Emby**, then **Save changes**.

## Notifications and health

### Unraid notifications

Media Manager can send real Unraid notifications. They appear in the Unraid notification bell and go to any email or push alerts you've set up under **Settings → Notifications** in Unraid.

1. Connect the Docker socket, the same as for [VPN Guard](#connect-it-to-docker).
2. Open **Notifications**, turn on **Send Unraid notifications**, and click **Save changes**.
3. Click **Send test notification**. "Media Manager: Test notification" should appear in the Unraid bell.

You're notified when:

- **VPN Guard stops apps.** This is sent right away as an alert. You're also told when VPN Guard restarts them.
- **Radarr or Sonarr imports keep failing**, for example because the app is down or its IP changed.
- **ClamAV can't scan downloads.**
- **A download is stalled or has an error** in your download client.
- **Indexers are failing** in Prowlarr (with the Prowlarr connection).
- **Something is ready to watch** in Plex, Jellyfin or Emby (turn off with **Tell me when something is ready to watch**).
- **Each problem is fixed** ("Resolved: …").

Problems are only reported once they've lasted **15 minutes** (change this under **Notify when a problem lasts**). Brief hiccups that fix themselves don't send anything.

To send a notification, Media Manager briefly starts a helper container from its own image. The helper runs Unraid's `notify` command on the server and removes itself; you may spot `media-manager-notify-…` for a moment in the Docker tab.

### Health at a glance

- **Sidebar dots** (checked every minute and after saving):
  - **Folders:** green when the downloads folder is readable, the quarantine folder writable, and both `Movies` and `TV` exist; yellow if `Movies` or `TV` is missing; red if the folders can't be read or written.
  - **Scanner, Radarr, Sonarr:** green when connected; yellow when set up but not answering (or the API key is rejected); red when not set up yet.
  - **Optional services** (download clients, Plex, Jellyfin/Emby, Prowlarr, Pulsarr, Overseerr): green when connected, yellow when set up but not answering, grey when not set up. Hover a dot for the reason.
  - **VPN Guard:** green when protected, yellow while waiting or checking, red when a check failed or apps were stopped.
- **Top of the Media Manager page:** shows "Everything is working" (green), or the current problem and how long it has lasted (orange). It turns red if VPN Guard has stopped apps.
- **Docker health check:** Docker marks Media Manager **unhealthy** when a problem has lasted past the notification delay, or when VPN Guard has stopped apps. Recent Unraid versions show this on the Docker page.

## Using it day to day

- **Activity → Media history** lists every download with its result: approved, rejected, waiting to import, or imported.
- **Activity → Event log** shows everything Media Manager does, including scans, rejections, imports and VPN Guard actions. The latest 5,000 entries are kept.
- **Rejected downloads** stay in `Downloads/Complete`. A report explaining why is in `Quarantine/Rejected/`. Delete the download yourself once you've looked.
- **Approved downloads** also stay in `Downloads/Complete` (as the original of the hardlink) for seeding. Remove them through your download client as usual.

## Troubleshooting

| What you see | What to do |
|---|---|
| `SCAN RETRY … Name or service not known` | The ClamAV host is a name that doesn't resolve. Use ClamAV's IP address ([Scanner](#2-scanner-clamav)). |
| `SCAN RETRY … did not finish within 900 seconds` | Raise **ClamAV scan timeout**, or check that ClamAV isn't overloaded. |
| `ClamAV error … lstat() failed` or `No such file` | ClamAV can't see the file. Map the `Complete` folder itself to `/scan` in ClamAV. |
| Rejected: `Risky extra file(s)` | The download contains a program, script or archive. This is on purpose: Media Manager never unpacks archives. |
| Rejected: `Hardlink failure … cross-device link` | Downloads and quarantine are on different shares or disks. Put both on one share. |
| **Import retry** with a reason such as `could not connect (no route to host)` or `no answer within 20 seconds` | Media Manager can't reach Radarr/Sonarr. Check the app is running and that the URL uses its current IP (give it a fixed IP in Unraid so it can't change). Click **Test Sonarr**/**Test Radarr**. |
| **Import retry**: `the API key was rejected` | Copy the API key again from Radarr/Sonarr (**Settings → General**). |
| **Needs attention** with a reason such as `Not an upgrade for existing episode file(s)` or `Unknown Series` | Radarr/Sonarr looked at the files and won't import them. Media Manager stops asking and re-checks hourly. Fix it in Radarr/Sonarr (for example add the series), or, if you already have the episode, delete the leftover files in `Quarantine/Pending` and the download is marked imported. |
| **Import queued** for a long time | Radarr/Sonarr accepted the request but couldn't finish; retries slow down to hourly. Check their log (**System → Logs**). `Permission denied` means they can't move files out of `Quarantine/Pending`: make sure Media Manager's **PUID/PGID** match theirs (version 1.3.0 or later). `already exists` means the episode is already in your library; delete the leftover file in `Pending`. |
| Imports happen before scanning | Turn off **Completed Download Handling** in Radarr and Sonarr ([how](#turn-off-importing-in-radarr-and-sonarr)). |
| VPN Guard shows **Waiting for … to start** | The checked container is stopped. Start it, or check **Media Manager (this app)** instead. |
| VPN Guard stops apps although the VPN works | Make sure you're on 1.1.2 or later, then pick the right [container to check](#choose-what-to-check). |
| qBittorrent test says it's **blocking this address** | qBittorrent banned Media Manager after failed sign-ins. Restart qBittorrent to clear it, then click **Test qBittorrent** once. |
| Pulsarr test says **HTTP 404** or **a web page instead of data** | Check the address is Pulsarr's own (usually port 3003), without any path after it. |
| Sign-in says **Too many failed sign-ins** | Wait 15 minutes. It pauses after 5 wrong passwords from the same address. |
| Question mark instead of the app icon in Unraid | Edit the container and set **Icon URL** (Advanced View) to `https://raw.githubusercontent.com/DotumZane/media-manager/main/icon.png`. |

Still stuck? [Open an issue](https://github.com/DotumZane/media-manager/issues) with the relevant Event log lines. Remove any IP addresses or API keys first.

## Settings reference

| Setting | Default | Range |
|---|---|---|
| PUID / PGID (template) | 99 / 100 | any user/group ID |
| Check every (scan interval) | 60 s | 1–3600 |
| Wait for files to settle | 120 s | 0–86400 |
| Retry imports every | 300 s | 1–86400 |
| ClamAV port | 3310 | 1–65535 |
| ClamAV scan timeout | 900 s | 30–7200 |
| VPN check every | 5 s | 5–120 |
| VPN failures before stopping | 3 | 1–10 |
| VPN stable for (auto-restart) | 10 min | 1–1440 |
| Notify when a problem lasts | 15 min | 1–1440 |

Settings are stored in `/state/config.json` and history in `/state/validator.db`, inside your appdata folder. Most settings can also be pre-set with environment variables (`INPUT`, `QUARANTINE`, `CLAMAV_HOST`, `CLAMAV_PORT`, `CLAMAV_SCAN_ROOT`, `CLAMAV_TIMEOUT`, `RADARR_URL`, `RADARR_API_KEY`, `SONARR_URL`, `SONARR_API_KEY`, `RADARR_IMPORT_ROOT`, `SONARR_IMPORT_ROOT`, `SCAN_INTERVAL`, `SETTLE_SECONDS`, `IMPORT_RETRY_SECONDS`). Anything saved on the setup page takes precedence. `UMASK` (default `002`) controls the permissions of new files and folders.

## Updating and versions

- In Unraid's **Docker** tab, click **Check for Updates**, then **Apply update**. Your settings and history are kept.
- The image is `ghcr.io/dotumzane/media-manager`, built for amd64 (Unraid) and arm64. `:latest` follows each release. Each release also has its own tag (for example `:v1.2.0`), and every build has a `:sha-<commit>` tag.
- To stay on one version, edit the container and change **Repository** to a version tag.
- Release notes are in the template's **Changes** section, which Unraid shows on the Docker page.

## Moving from MediaValidator

If you ran the older MediaValidator container, keep its history so old downloads aren't checked again:

1. Stop MediaValidator. Don't run both, or both will process the same downloads.
2. Install Media Manager. Set **Appdata** to the folder MediaValidator used for `/state` (for example `/mnt/user/appdata/media-validator/state`), and **Media Data Root** to the same share it used.
3. Sign in and go through [First-time setup](#first-time-setup). Settings that MediaValidator kept in environment variables need to be entered once.
4. Once everything works, remove the MediaValidator container. Keep its state folder, because Media Manager now uses it.

## Security and privacy

- The setup page uses a private sign-in session (12 hours) and pauses sign-in after 5 failed attempts.
- Radarr and Sonarr API keys are stored only in `/state/config.json`, readable by its owner only, and are never sent back to the browser. Leave a key field blank to keep the saved key.
- The page uses plain HTTP. Keep it on your home network; for remote access, put it behind a VPN or an HTTPS reverse proxy with its own sign-in.
- The Docker socket is only needed for VPN Guard. Without it, Media Manager cannot touch other containers.
- Media Manager only contacts the services you set up (ClamAV, Radarr, Sonarr, qBittorrent, Plex) and, for VPN Guard, `api.ipify.org` to look up public IPs. The qBittorrent password and Plex token are stored privately like the API keys.

## Development

The tests use only Python's standard library. From the repository folder:

```bash
python3 -m unittest discover -s tests -v
```

Every push and pull request runs these tests on GitHub. The workflow then builds the image and starts it to confirm the page loads, the health check answers, and the app runs as user 99. An image is only published if all of that passes.

The dark theme (`web/dark.css`, `web/login-dark.css`) is generated from the light stylesheets. After changing a colour, run `python3 tools/make_dark_css.py`; a test fails if you forget.

## License

MIT. See [LICENSE](LICENSE).
