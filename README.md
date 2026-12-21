# Media Manager

Media Manager checks every finished download before it reaches your library, then follows it all the way to your media server.

- **Keeps bad files out.** Each file is scanned with ClamAV, videos are checked with ffprobe to confirm they're real, and downloads containing programs, scripts or archives are blocked. Clean media goes on to Radarr or Sonarr; anything rejected stays put, with a report explaining why.
- **Shows where everything is.** A dashboard follows each movie and episode through **Requested → Grabbed → Downloading → Checked → Imported → In Plex** (or Jellyfin or Emby), with live progress, and flags anything stuck.
- **Lets you act on it.** Pause, resume, remove, search again, retry an import or scan your library from the same page.
- **Watches your VPN.** The optional **VPN Guard** stops your download apps if their VPN drops, and can start them again once it's stable.
- **Tells you when something's wrong** through Unraid's own notifications, and when something new is ready to watch.

It runs as a single Docker container on Unraid and is set up from its own web page, in light or dark mode.

## Contents

- [What it works with](#what-it-works-with)
- [How it works](#how-it-works)
- [Before you install](#before-you-install)
- [Install](#install)
- [Automatic setup](#automatic-setup)
- [Setup, step by step](#setup-step-by-step)
- [Using it](#using-it)
- [VPN Guard](#vpn-guard)
- [Ripping discs](#ripping-discs)
- [Notifications and health](#notifications-and-health)
- [Updating](#updating)
- [Troubleshooting](#troubleshooting)
- [Settings reference](#settings-reference)
- [Security and privacy](#security-and-privacy)
- [Development](#development)

## What it works with

| Kind | Services | Needed? |
|---|---|---|
| Virus scanner | **ClamAV** (clamd, TCP 3310) | **Required** |
| Library managers | **Radarr** (movies) and **Sonarr** (TV), v3 API or later | **Required** (at least one) |
| Download clients | **qBittorrent**, **Transmission**, **Deluge**, **SABnzbd**, **NZBGet** | Optional: adds live speed, stalled warnings and Pause/Resume |
| Media servers | **Plex**, **Jellyfin**, **Emby** | Optional: adds the last step and "Ready to watch" notifications |
| Requests | **Overseerr**, **Jellyseerr**, **Pulsarr** | Optional: shows who asked for what, and requests not found yet |
| Indexers | **Prowlarr** | Optional: warns when indexers are failing |
| Notifications | **Unraid** notifications | Optional: needs the Docker socket |
| Disc ripping | **MakeMKV** and **HandBrake** containers | Hidden for now; see [Ripping discs](#ripping-discs) |

Any download client works for the checking and importing, since Media Manager watches the download folder. Connecting it only adds the live details.

## How it works

```
Request (Overseerr / Jellyseerr / Pulsarr, or added in Radarr/Sonarr)
        │
Radarr / Sonarr grab a release ──▶ download client
        │
Download finishes in Downloads/Complete/Movies  or  /TV
        │
Media Manager checks it  (ClamAV scan · risky-file check · ffprobe)
        ├── rejected ──▶ stays in Complete, report in Quarantine/Rejected
        └── approved ──▶ hardlinked into Quarantine/Pending
                              │
                Radarr / Sonarr import it into your library
                              │
                Plex / Jellyfin / Emby add it ──▶ "Ready to watch"
```

1. Your download client saves finished downloads into `Downloads/Complete/Movies` or `Downloads/Complete/TV`.
2. Once a download has stopped changing for 2 minutes, Media Manager scans every file in it with ClamAV.
3. It rejects the download if it contains risky files: programs and scripts (`.exe`, `.bat`, `.ps1`, `.sh`, `.js`, `.lnk`, `.msi` and similar) or archives (`.zip`, `.rar`, `.7z`, `.iso`).
4. It checks each video with ffprobe and ignores samples, trailers and extras.
5. Approved videos are **hardlinked** into `Quarantine/Pending`. A hardlink takes no extra space, and the original stays where it is so your client can keep seeding. For a movie, only the largest video is staged; for TV, every episode is.
6. Media Manager asks Radarr (movies) or Sonarr (TV) to import from `Quarantine/Pending`, and keeps asking until the import is done. If Radarr or Sonarr refuse, it shows their reason.
7. With a media server connected, it then checks until the movie or episode shows up there.

Media Manager remembers every download it has handled, so nothing is checked twice. An approved download is imported once, even if its files change later. A rejected download is checked again if its files change, so removing the offending file is enough.

## Before you install

### 1. Folder layout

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

In your download client, make Radarr's downloads finish in `Downloads/Complete/Movies` and Sonarr's in `Downloads/Complete/TV`. In qBittorrent, for example, set the save path of the `radarr` and `sonarr` categories.

### 2. Turn off importing in Radarr and Sonarr

Media Manager tells Radarr and Sonarr when to import. If they also import finished downloads on their own, they grab files before Media Manager has checked them.

In **both** Radarr and Sonarr:

1. Go to **Settings → Download Clients**.
2. Under **Completed Download Handling**, turn **Enable** off.
3. Click **Save**.

Radarr and Sonarr still send downloads to your client and still show them in their queue. They just wait for Media Manager before importing.

### 3. Make sure each app can see the files

Each app sees the share through its own container path:

| App | Needs to see | Typical mapping |
|---|---|---|
| Media Manager | the whole share | `/mnt/user/data` → `/data` (set by the template) |
| Radarr / Sonarr | `Quarantine/Pending` | `/mnt/user/data` → `/data` (they then see `/data/Quarantine/Pending/…`) |
| ClamAV | the `Complete` folder itself | `/mnt/user/data/Downloads/Complete` → `/scan` |

ClamAV has to be mapped to the **Complete** folder itself, not the whole share, because Media Manager sends it paths like `/scan/Movies/<download>/<file>`.

### 4. Let ClamAV scan whole videos

By default ClamAV only scans files up to 100 MB (`MaxFileSize`) and 400 MB (`MaxScanSize`), and reports anything larger as clean without fully scanning it. Most videos are larger. In your ClamAV container's `clamd.conf`, set:

```
MaxFileSize 4000M
MaxScanSize 4000M
```

ClamAV can't fully scan files over about 4 GB, whatever these are set to. To reject anything it can't fully scan instead, add `AlertExceedsMax yes`.

### 5. Give your apps fixed IP addresses

If your apps are on a custom Docker network where each has its own IP, give Radarr, Sonarr, ClamAV and your download client **fixed IPs** in Unraid (edit the container → **Fixed IP address**). Otherwise their address can change when they're recreated, and Media Manager loses them.

## Install

1. In Unraid, open the **Apps** tab, search for **Media Manager**, and click **Install**.
2. Fill in the template:

   | Field | What to enter |
   |---|---|
   | **Setup UI Port** | `18473` (or any free port) |
   | **Appdata** | `/mnt/user/appdata/media-manager`. Settings and history live here, so keep it across updates. |
   | **Media Data Root** | The share from [Folder layout](#1-folder-layout), for example `/mnt/user/data`. It appears as `/data` inside Media Manager. |
   | **Web UI Password** | A strong password. The username is always `admin`. |
   | **Docker socket** *(Advanced View)* | `/var/run/docker.sock` if you want [Automatic setup](#automatic-setup), [VPN Guard](#vpn-guard) or [Unraid notifications](#unraid-notifications). Otherwise leave it blank. |
   | **PUID / PGID** *(Advanced View)* | `99` / `100`. Change only if your other apps run as a different user. |

3. Click **Apply**.
4. Open `http://<your-unraid-ip>:18473` and sign in as `admin` with your password.

**User:** Media Manager runs as user `99` and group `100` (`nobody:users`), like most Unraid apps, so Radarr and Sonarr can move the files it stages. It starts as root only for a moment, to hand any root-owned files from older versions to that user and to join the Docker socket's group, and then switches for good. If your downloads and Radarr/Sonarr use a different user, set **PUID** and **PGID** to match.

**Network:** the template uses Unraid's default `bridge` network, which works for most people. If your other apps use a custom network that gives each container its own IP, you can put Media Manager on it too and open it at `http://<its-ip>:8080`.

> **Heads-up:** Media Manager starts checking as soon as it runs, including *everything* already in `Downloads/Complete/Movies` and `/TV`. Anything it approves is imported once Radarr and Sonarr are set up. If those folders hold downloads you've already imported, clear them out first (or expect Radarr and Sonarr to skip them as duplicates).

## Automatic setup

New installs start in **Automatic** mode: Media Manager sets up your apps for you. Open **Set up apps** in the sidebar and click **Scan**. It needs the **Docker socket** (template, Advanced View).

Media Manager:

- **Finds your apps in Docker:** qBittorrent, Radarr, Sonarr, Prowlarr, ClamAV, Pulsarr and Plex, and the address it can reach each one at.
- **Reads their keys** from each app's own settings file (Radarr, Sonarr and Prowlarr API keys, the Plex token). You only type the **qBittorrent** username and password, and **Pulsarr's** API key if you use Pulsarr.
- **Works out the folders** each app sees from its Unraid path mappings, and creates `Downloads/Complete/Movies`, `/TV` and `Quarantine/Pending` if they're missing.
- **Sets up the apps:**
  - **qBittorrent:** a category for Radarr and one for Sonarr, saving to `Downloads/Complete/Movies` and `/TV`, and Automatic Torrent Management so downloads land in their category's folder.
  - **Radarr and Sonarr:** qBittorrent as the download client, Completed Download Handling off, and a library folder (`Movies` or `TV` on the share) if they don't have one.
  - **Prowlarr:** connected to Radarr and Sonarr, so indexers you add in Prowlarr show up in both.
  - **Media Manager:** every address, key, import folder and ClamAV scan path.

**Scanning only looks.** The list shows what's already right (✓), what Apply would change (ticked), and anything you need to do yourself (!), such as an app that isn't installed or can't see the share. Untick anything you don't want, then click **Apply**. Settings that are already right are never touched, and an existing download client or library folder is left as it is.

**What it doesn't do:** add indexers (pick those in Prowlarr), choose quality profiles, install apps, or change an app's Unraid path mappings. If an app can't see the share, it tells you exactly which mapping to add in that app's Unraid settings.

**Manual** mode is the classic setup: each app has its own page in the sidebar, as below. Existing installs stay in Manual. Switch at any time on **Set up apps**; switching doesn't change any settings.

## Setup, step by step

Each page in the sidebar has a **Test** or **Check** button. Services you haven't set up are folded away; click **+ N more services** at the bottom of the sidebar to show them. Fill in the page, click the button, and when it says it's connected click **Save changes** at the top right. The dot next to each page in the sidebar turns **green** once it works.

Steps 1–3 are required. The rest are optional; do the ones for the services you use.

### Step 1: Folders

| Field | Default | Notes |
|---|---|---|
| Completed downloads folder | `/data/Downloads/Complete` | Must contain `Movies` and `TV`. |
| Quarantine folder | `/data/Quarantine` | Created if missing. Must be on the same share as the downloads. |
| Warn when free space drops below | 50 GB | Raises a problem (and a notification, if they're on) when the disk under either folder gets this full. `0` turns it off. |

Click **Check folders**. It confirms the downloads folder is readable, the quarantine folder is writable, and that `Movies` and `TV` exist.

### Step 2: Scanner (ClamAV)

| Field | Default | Notes |
|---|---|---|
| ClamAV host | `clamav` | Use an **IP address** (see below). |
| ClamAV port | `3310` | |
| Scan path inside ClamAV | `/scan` | Where ClamAV sees the `Complete` folder. |
| ClamAV scan timeout | `900` seconds | Raise it if very large files time out. |

Which host to use:

- ClamAV on `bridge` with port 3310 mapped: your **Unraid server's IP**.
- ClamAV on a custom network with its own IP: **ClamAV's IP**. To find it, run this in the Unraid terminal:
  ```bash
  docker inspect ClamAV --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}'
  ```

A container name like `clamav` usually doesn't work on Unraid's networks.

Click **Test ClamAV**. It should say **ClamAV is responding**. If ClamAV is ever down, downloads are **not** rejected: Media Manager logs `SCAN RETRY` and tries again.

### Step 3: Radarr and Sonarr

| Field | Example | Notes |
|---|---|---|
| URL | `http://192.168.1.10:7878` (Radarr), `:8989` (Sonarr) | An address Media Manager can reach. |
| API key | | In Radarr/Sonarr: **Settings → General → Security → API Key**. |
| Import folder | `/data/Quarantine/Pending/Movies` · `/data/Quarantine/Pending/TV` | The `Pending` folder **as Radarr/Sonarr see it**. |

If Radarr or Sonarr map the share differently from Media Manager, the import folder must use *their* path. For example, if Radarr maps `/mnt/user/data` to `/media`, enter `/media/Quarantine/Pending/Movies`.

Click **Test Radarr** and **Test Sonarr**, then **Save changes**. Media Manager is now fully working: everything after this adds detail and control.

### Step 4: Your download client (optional)

Connect your download client under **Download clients** for live speed and time left, stalled-download warnings, and **Pause/Resume**. You can connect more than one.

| Client | Address (usually) | What to enter |
|---|---|---|
| **qBittorrent** | `http://<ip>:8080` | The Web UI username and password. |
| **Transmission** | `http://<ip>:9091` | Username and password, if you set them. |
| **Deluge** | `http://<ip>:8112` | The **Web UI** password. The Web UI needs its daemon listed in **Connection Manager**; Media Manager connects to it by itself. |
| **SABnzbd** | `http://<ip>:8080` | The API key from **Config → General**. |
| **NZBGet** | `http://<ip>:6789` | **ControlUsername** and **ControlPassword** from **Settings → Security**. |

Click **Test**, then **Save changes**. Without a download client, Media Manager still shows progress using Radarr's and Sonarr's queues.

### Step 5: Your media server (optional)

Connect Plex, Jellyfin or Emby to add the last step (**In Plex**, **In Jellyfin** or **In Emby**), a **Scan** button, and a "Ready to watch" notification. You can connect Plex and Jellyfin/Emby together.

**Plex**

1. Find your Plex token: open Plex in a browser, open any movie or episode, click **⋯ → Get Info → View XML**. The new tab's address ends with `X-Plex-Token=…`; copy the part after `=`.
2. Open **Plex**, enter the address (for example `http://192.168.1.10:32400`) and the token.
3. Click **Test Plex**, then **Save changes**.

**Jellyfin or Emby**

1. Create an API key: in Jellyfin, **Dashboard → API Keys**; in Emby, **Settings → Advanced → API Keys**.
2. Open **Jellyfin / Emby**, enter the address (usually port `8096`) and the key.
3. Click **Test Jellyfin / Emby**, then **Save changes**. The test says whether it found Jellyfin or Emby.

After an import, Media Manager looks the movie (by title and year) or episodes (by show, season and episode) up every 5 minutes for up to 3 days. If it isn't there after 30 minutes, the item is flagged; usually Radarr/Sonarr aren't telling the media server to scan (**Settings → Connect** in Radarr/Sonarr), or you can click **Scan**.

### Step 6: Requests (optional)

Connect Overseerr, Jellyseerr or Pulsarr to see **who requested** each title, and to list requests that are waiting for approval or haven't been found yet. You can connect more than one.

**Overseerr or Jellyseerr**

1. Copy the API key from **Settings → General**.
2. Open **Overseerr**, enter the address (usually port `5055`) and the key.
3. Click **Test Overseerr / Jellyseerr**, then **Save changes**.

**Pulsarr**

1. Create an API key in Pulsarr's settings (API keys).
2. Open **Pulsarr**, enter the address (usually port `3003`) and the key.
3. Click **Test Pulsarr**, then **Save changes**.

Declined requests are left out, and only usernames are shown, never email addresses.

**Approving Pulsarr requests:** if you use Pulsarr's approval rules (quotas, or routes that require approval), requests waiting for approval appear under **Needs attention** with **Approve** and **Reject** buttons. They're sent to Pulsarr, which then routes approved requests to Radarr or Sonarr as usual. If your Pulsarr version doesn't accept approvals made with an API key, the button says so and you can approve it in Pulsarr instead.

Even without a request app, Media Manager lists movies recently added to Radarr and episodes that recently aired in Sonarr that haven't downloaded yet.

### Step 7: Prowlarr (optional)

Connect Prowlarr to be warned when indexers are failing, which is usually why nothing new is being found:

1. In Prowlarr, copy the API key from **Settings → General**.
2. Open **Prowlarr**, enter the address (usually port `9696`) and the key.
3. Click **Test Prowlarr**, then **Save changes**.

When Prowlarr pauses an indexer after errors, Media Manager:

- **Tests it again every 15 minutes** (the same as clicking **Test** in Prowlarr). A pass un-pauses it straight away instead of waiting for Prowlarr's own retry, which can take hours.
- **Says why it's failing** in plain words, for example blocked by Cloudflare (usually your VPN server's address), limiting searches, not answering or down, and what to do about it.
- **Searches again** in Radarr and Sonarr for what you're waiting on (recently added movies and recently aired episodes) once it's back, at most once an hour.
- **Stays quiet about one indexer** while others still work, and only notifies if it's still failing after 6 hours. If **all** indexers fail, you're told straight away.

### Step 8: Notifications (optional)

See [Unraid notifications](#unraid-notifications). Needs the Docker socket.

### Step 9: VPN Guard (optional)

See [VPN Guard](#vpn-guard). Needs the Docker socket.

## Using it

### Dashboard

Media Manager opens on the **Dashboard**:

- **Counts** at the top: on the way, waiting for a release, needs attention, finished today. Click one to jump to its list.
- **Needs attention:** stalled or failed downloads, imports Radarr/Sonarr refuse (with their reason), requests that still haven't been found after a couple of days, and Pulsarr requests waiting for your approval.
- **On the way:** each movie or show with a six-step bar, the step it's on, and the percentage, speed and time left while it downloads.
- **Waiting for a release:** requested or recently aired titles that are out but haven't been grabbed yet.
- **Coming soon:** movies Radarr wants that aren't released yet. Radarr searches for them once they're out, so they aren't counted as waiting.
- **Finished today:** what was imported or became ready to watch, with whether each torrent is still seeding (ratio and upload speed).
- **Seeding line:** how many torrents are seeding, the total upload speed and how much they've uploaded. It covers every finished torrent in your client, not just today's.
- **Prowlarr line:** whether all indexers are working.
- **Free space line:** how much space is left on the downloads and quarantine disk. It turns red below the limit set on the Folders page.

It updates every few seconds while it's open.

### Downloads

The **Downloads** page has the full detail for each download: release name, quality, size, indexer, who requested it, any warnings from Radarr/Sonarr, and a timeline such as *"Requested 8:40 PM · grabbed 9:02 PM · downloaded in 12 min · checked 9:16 PM · imported 9:17 PM · in Plex 9:19 PM"*.

Media Manager records these times in the background every minute, even when the page is closed, and keeps downloads after your download client and Radarr/Sonarr have forgotten them. Finished downloads stay for two days; tick **Show older finished** to see them all.

Finished torrents that are still in qBittorrent, Transmission or Deluge show their seeding: ratio, how much they've uploaded, upload speed and how long they've been seeding, or *Not seeding* once stopped. Usenet downloads don't seed, so they don't show this.

### Controls

Buttons on each item, on the Dashboard and the Downloads page. Only the ones that make sense right now are shown:

| Button | What it does |
|---|---|
| **Pause / Resume** | Pauses or resumes the download in your download client. |
| **Remove & find another** | Removes the download from Radarr/Sonarr and your download client (including its downloaded data), blocks that release, and searches for a different one. Use it for stalled or bad downloads. |
| **Remove** | Same, but doesn't search again. |
| **Search now** | Asks Radarr/Sonarr to search for a waiting movie or episode right away. |
| **Approve / Reject** | Approves or rejects a request waiting in Pulsarr's approval queue. Rejecting asks first. |
| **Retry import** | Tries a waiting or refused import again on the next check. |
| **Scan Plex / Jellyfin / Emby** | Asks your media server to scan when something was imported but hasn't shown up. |

Removing always asks first. Every action is written to the Event log. Files are only ever removed through Radarr/Sonarr and your download client, never by Media Manager itself.

### Activity

- **Media history** lists every download Media Manager has checked, with its result: approved, rejected, waiting to import or imported.
- **Event log** shows everything it does: scans, rejections, imports, actions you took, and VPN Guard. The latest 5,000 entries are kept.

### Day to day

- **Rejected downloads** stay in `Downloads/Complete`, with a report in `Quarantine/Rejected/`. Delete the download yourself once you've looked.
- **Approved downloads** also stay in `Downloads/Complete` (as the original of the hardlink) so they can seed. Remove them through your download client as usual.
- **Light and dark mode:** the button next to **Sign out** switches between **Auto** (follows your computer or phone), **Light** and **Dark**. Each browser remembers its choice.

## VPN Guard

VPN Guard checks that your download traffic goes through your VPN. If it doesn't, it stops the apps you choose before they download over your home connection.

### Connect it to Docker

VPN Guard needs Unraid's Docker socket so it can see, stop and start containers:

1. In the **Docker** tab, click Media Manager → **Edit**, and switch to **Advanced View** (top right).
2. Set **Docker socket (VPN Guard, optional)** to `/var/run/docker.sock`.
   - Don't see that field? Your install predates version 1.0. Click **Add another Path, Port, Variable, Label or Device** and add a **Path** with Container Path `/var/run/docker.sock`, Host Path `/var/run/docker.sock`, and Access Mode **Read/Write**.
3. Click **Apply**, sign in again, open **VPN Guard**, and click **Refresh container list**.

> Docker access is powerful: whoever controls Media Manager could control every container on the server. Use a strong password and keep Media Manager on your home network.

### Choose what to check

VPN Guard compares two public IP addresses: the one your checked app uses, and your **home** internet IP, which it looks up from the Unraid host. If they differ, traffic is going through the VPN.

| Your setup | Container to check |
|---|---|
| Your apps' network is sent through the VPN (for example by your router), and Media Manager is on that same network | **Media Manager (this app)** |
| A VPN container such as gluetun, with apps routed through it | the **VPN container** (for example `gluetun`) |
| qBittorrent with a VPN built in (for example a `*vpn` image) | **qBittorrent** |

The container you check (unless it's Media Manager) needs `curl` and `sh` inside it. Most qBittorrent and VPN images have them.

### Choose what to stop

Tick the apps to stop when the VPN fails, usually your download client plus Radarr, Sonarr and Prowlarr. VPN Guard checks every 5 seconds and stops them after **3 failed checks in a row**, so one blip doesn't cause a shutdown.

### Restart automatically

Turn on **Restart apps when the VPN is stable again** and set **Stable for** (10 minutes by default). After a stop, VPN Guard keeps checking; once every check has passed for that long, it starts the apps it stopped. Any failed check restarts the countdown. Apps you stopped yourself are left alone.

Apps are started one at a time, and VPN Guard checks each one is still running afterwards. If one didn't start or quit straight away, it's tried again after 30 seconds, then with longer gaps (up to 15 minutes) until it runs. The reason shows on the VPN Guard page and in the log, and you get a notification after the third failed try. Starting the app yourself also counts.

Auto-restart needs the checked container to keep running, so it can't also be in the stop list. Checking **Media Manager (this app)** or a VPN container avoids this.

Without auto-restart, a stop lasts until you start the apps yourself and click **Re-arm after a stop**. A stop is remembered if Media Manager restarts.

### Let Home Assistant say when the backup internet is on

If Home Assistant already knows when your router switches to the backup connection (for example a UniFi WAN2 automation), it can tell VPN Guard directly. On the VPN Guard page click **Create key**, copy the `rest_command` text it shows into Home Assistant's `configuration.yaml`, and restart Home Assistant. Then add the action `rest_command.media_manager_backup_on` to the automation that runs when the backup connection takes over, and `rest_command.media_manager_backup_off` to the one that runs when the main internet is back.

- **On:** the apps under **Containers to stop** stop straight away (no waiting for failed checks), with an "On backup internet: apps stopped" notification. They stay stopped while the backup internet is on, even after Media Manager restarts.
- **Off:** they start again once the VPN check has passed for the **Stable for** time.
- The key is shown once; Media Manager keeps only a fingerprint of it. **Replace key** makes the old one stop working, and wrong keys count toward the sign-in lockout. If Home Assistant never sends "off", **Re-arm after a stop** clears the signal (and, as always, doesn't start the apps).
- **If Home Assistant goes quiet:** set **Stop the apps if Home Assistant goes quiet for** (0 is off) and have Home Assistant send the current state every minute as well as when it changes. If nothing arrives for that long (Home Assistant is down, or can't reach Media Manager), VPN Guard can't tell whether the backup internet is on, so it stops the apps. They start again once Home Assistant checks in with "off" and the VPN check passes for the **Stable for** time. Pick a time longer than a Home Assistant restart takes; 5 minutes suits most setups. An example automation:

  ```yaml
  alias: Media Manager - backup internet
  triggers:
    - trigger: state
      entity_id: binary_sensor.unifi_network_internet_wan2_active_uplink
    - trigger: time_pattern
      minutes: "/1"
  actions:
    - choose:
        - conditions:
            - condition: state
              entity_id: binary_sensor.unifi_network_internet_wan2_active_uplink
              state: "on"
          sequence:
            - action: rest_command.media_manager_backup_on
        - conditions:
            - condition: state
              entity_id: binary_sensor.unifi_network_internet_wan2_active_uplink
              state: "off"
          sequence:
            - action: rest_command.media_manager_backup_off
  mode: queued
  ```

  It sends nothing while the WAN2 sensor is unavailable, so the watchdog covers that too.
- Home Assistant calls `POST /api/vpn/backup` with `Authorization: Bearer <key>` and `{"active": true}` or `{"active": false}`. VPN Guard has to be turned on.

### Turn it on

Turn on **Enable VPN Guard**, click **Save changes**, then **Check now**. You should see your home IP and the checked IP, which should be different, and the status **Protected**.

To compare, VPN Guard needs your home IP, which it looks up every 5 minutes. **Look up the home IP through** decides how:

- **Automatic** (the default) asks a container that already runs on Unraid's **host** network, such as Plex, to look it up. Nothing new is created. The VPN Guard status shows which container it used.
- You can pick a specific host-network container instead. It needs `curl` or `wget`.
- If there's no such container, or **A temporary helper container** is chosen, VPN Guard runs a helper from its own image for about a second, named `media-manager-ipcheck-…`. It removes itself, and any left behind when Docker is slow are cleaned up automatically.

## Ripping discs

> **Hidden for now.** Disc ripping is switched off and its pages don't show. To bring it back, add the container variable `ENABLE_DISCS` set to `true` (in Unraid: Edit the container, **Add another Path, Port, Variable, Label or Device**, Config Type **Variable**, Key `ENABLE_DISCS`, Value `true`), apply, then turn it on under **Disc ripping**. Your disc settings are kept.

Put a DVD or Blu-ray in, confirm what it is, and Media Manager rips it with MakeMKV, shrinks it with HandBrake, then checks and imports it exactly like a download. Everything stays in your media share: rips go to MakeMKV's output folder (for example `Movies/Raw`), and the finished file goes into your completed-downloads folder for the usual ClamAV, ffprobe and Radarr/Sonarr import.

### What you need

- A **MakeMKV** container, for example jlesage's. Pass the drive to it as two devices, `/dev/srX` and the matching `/dev/sgX` (`lsscsi -g` in the Unraid terminal shows both). Map its `/output` to a folder inside the share Media Manager uses, such as `/mnt/user/Movies/Raw`.
- A **HandBrake** container, optional. For an NVIDIA card use an NVENC build, such as `zocker160/handbrake-nvenc`, with `--runtime=nvidia` and your card's UUID in `NVIDIA_VISIBLE_DEVICES`. It must be able to see the rips folder, for example by mapping `/mnt/user` to `/storage`. Point its own watch folder somewhere unused, so it doesn't encode rips by itself as well.
- The Docker socket mapped into Media Manager (as for VPN Guard).

Then open **Disc ripping** under Setup, turn it on and save. **Automatic** finds both containers by name. Media Manager runs the tools as each container's own user, so the files belong to `nobody:users` and MakeMKV can use the drive and its saved key.

### Ripping a disc

1. Put a disc in. The **Discs** page reads it within a few seconds (a Blu-ray takes a minute or two) and lists its titles.
2. **What is it?** Media Manager searches Radarr or Sonarr using the disc's name. Pick the right match, or search yourself. Movies that aren't in Radarr yet are added (without a search) so the rip can be imported.
3. **Which titles?** For a movie, the main feature is ticked. For a TV disc, the episode-length titles are ticked (a "play all" title is skipped); set the season and the first episode on the disc.
4. Click **Rip**. Progress shows on the page. The disc ejects when the rip is done, so you can put in the next one while the last one encodes.

Some Blu-rays hide the movie among dozens of look-alike titles of the same length. Media Manager then asks [TheDiscDB](https://thediscdb.com), a free community database, which one is real; only the movie's name is sent. If TheDiscDB doesn't know that edition, nothing is ticked and the page asks you to choose, rather than guess.

TV discs often hold episodes out of order, next to bonus features the same length as an episode. For TV discs Media Manager also asks TheDiscDB which title is which episode; only the show's name is sent. When it knows the disc, only the episodes are ticked and each one gets its own episode number, even on disc 3 of a set whose earlier discs weren't ripped here. When it doesn't, episodes are numbered in title order.

### Automatic ripping

**Automatic ripping** on the Disc ripping page has three choices:

- **Off** (default): Media Manager reads each disc and suggests what to rip; you click **Rip**.
- **Media Manager rips when it's sure:** put a disc in and walk away. It rips straight away when it's sure which title is the movie and which movie it is (the disc's name matches one movie in Radarr, including names that shorten a series, like `FB_THE_SECRETS_OF_DUMBLEDORE` for *Fantastic Beasts: The Secrets of Dumbledore*). TV discs rip by themselves too when the disc's name gives the show and season, like `THE_OFFICE_S1_D2`: if TheDiscDB knows the disc, its episode numbers are used; otherwise disc 1 starts at episode 1, and each later disc carries on after the episodes ripped from the disc before it. Otherwise it waits on the Discs page and sends a "Disc needs you" notification: TV discs whose name has no season, a later disc whose earlier disc wasn't ripped here, discs with look-alike titles TheDiscDB doesn't know, and names that match more than one movie (Dune 1984 or 2021?).
- **MakeMKV's own automatic ripper; Media Manager reports on it:** turn on Automatic Disc Ripper (and Eject) in MakeMKV's container settings instead. MakeMKV then rips **every** title on the disc into a folder named after the disc, and nothing is imported for you. Media Manager follows MakeMKV's log, and HandBrake's if its watch folder picks up the rips, and shows the progress and any errors on the Discs page, with a notification when each rip or encode finishes or fails. Discs with look-alike titles can fill a drive this way (around 12 TB for some Lionsgate Blu-rays), so set MakeMKV's minimum title length, or use one of the other choices for those.

### Encoding

Encoding keeps every audio track untouched, every subtitle and the chapters. 4K discs always use 10-bit H.265 to keep HDR. Files are named like `Klaus (2019) Bluray-1080p.mkv` or `The Office - S02E07 Bluray-1080p.mkv`, so Radarr and Sonarr recognise them.

Running rips and encodes also show on the Dashboard, with the percentage and time left. If a rip or encode fails, the job shows why, it stays on the Dashboard for a day, and you get a notification. Rips and encodes run inside their containers, so they carry on if Media Manager restarts.

## Notifications and health

### Unraid notifications

Media Manager can send real Unraid notifications. They appear in the Unraid bell and go to any email or push alerts you've set up under **Settings → Notifications** in Unraid.

1. Connect the Docker socket, the same as for [VPN Guard](#connect-it-to-docker).
2. Open **Notifications**, turn on **Send Unraid notifications**, and click **Save changes**.
3. Click **Send test notification**. "Media Manager: Test notification" should appear in the Unraid bell.

You're notified when:

- **VPN Guard stops apps** (right away), and when it restarts them.
- **Radarr or Sonarr imports keep failing**, for example because the app is down or its IP changed, or they **won't import** something.
- **ClamAV can't scan downloads.**
- **A download is stalled or has an error** in your download client.
- **Indexers are failing** in Prowlarr (all of them right away; one of several after 6 hours).
- **A disk is running low on space** (the limit is on the Folders page).
- **Something is ready to watch** in Plex, Jellyfin or Emby (turn off with **Tell me when something is ready to watch**).
- **Each problem is fixed** ("Resolved: …").

Problems are only reported once they've lasted **15 minutes** (change this under **Notify when a problem lasts**), so brief hiccups don't send anything.

To send a notification, Media Manager briefly starts a helper container from its own image that runs Unraid's `notify` command and removes itself; you may spot `media-manager-notify-…` for a moment in the Docker tab.

### Health at a glance

- **Sidebar dots** (checked every minute and after saving):
  - **Folders:** green when everything is readable and writable and both `Movies` and `TV` exist; yellow if one of those folders is missing; red if the folders can't be read or written.
  - **Scanner, Radarr, Sonarr:** green when connected; yellow when set up but not answering (or the key is rejected); red when not set up.
  - **Optional services:** green when connected; yellow when set up but not answering; grey when not set up.
  - **VPN Guard:** green when protected; yellow while waiting or checking; red when a check failed or apps were stopped.
  - Hover a dot to see why.
- **Top of the page:** "Everything is working" (green), or the current problem and how long it has lasted (orange). Red if VPN Guard has stopped apps.
- **Docker health check:** Docker marks Media Manager **unhealthy** when a problem has lasted past the notification delay, or VPN Guard has stopped apps. Unraid shows this on the Docker page.

## Updating

1. In Unraid's **Docker** tab, click **Check for Updates**.
2. When Media Manager shows **update ready**, click it and choose **Apply update**.
3. Open the page again. Your settings, saved passwords and history are kept (they live in the Appdata folder).

What changed in each version is listed in the app's **Changes** section, which Unraid shows on the Docker page.

**Staying on one version:** the image is `ghcr.io/dotumzane/media-manager`, built for amd64 (Unraid) and arm64. `:latest` follows each release, and every release has its own tag such as `:v1.11.0`. To stay on one version, edit the container and change **Repository** to that tag.

**If Unraid says there's no update** right after a release, wait a few minutes (the image is still being built), then click **Check for Updates** again.

### Backing up your settings

Open **Backup** in the sidebar and click **Download backup** to save every setting as a JSON file. Keep **Include passwords and API keys** on for a complete backup, and keep the file somewhere private, because anyone with it can use those keys. Turn it off to leave them out.

To restore, choose the file under **Restore settings** and click **Restore settings**. It replaces the current settings. Passwords and keys that aren't in the file keep their current values. Downloads, history and the event log aren't affected. This is also the quickest way to move Media Manager to a new server.

### Moving from MediaValidator

If you ran the older MediaValidator container, keep its history so old downloads aren't checked again:

1. Stop MediaValidator. Don't run both, or both will process the same downloads.
2. Install Media Manager. Set **Appdata** to the folder MediaValidator used for `/state` (for example `/mnt/user/appdata/media-validator/state`), and **Media Data Root** to the same share it used.
3. Sign in and go through [Setup](#setup-step-by-step). Settings MediaValidator kept in environment variables need to be entered once.
4. Once everything works, remove the MediaValidator container. Keep its state folder, because Media Manager now uses it.

## Troubleshooting

**Checking and importing**

| What you see | What to do |
|---|---|
| `SCAN RETRY … Name or service not known` | The ClamAV host is a name that doesn't resolve. Use ClamAV's IP address ([Step 2](#step-2-scanner-clamav)). |
| `SCAN RETRY … did not finish within 900 seconds` | Raise **ClamAV scan timeout**, or check that ClamAV isn't overloaded. |
| `ClamAV error … lstat() failed` or `No such file` | ClamAV can't see the file. Map the `Complete` folder itself to `/scan` in ClamAV. |
| Rejected: `Risky extra file(s)` | The download contains a program, script or archive. This is on purpose: Media Manager never unpacks archives. |
| Rejected: `Hardlink failure … cross-device link` | Downloads and quarantine are on different shares or disks. Put both on one share. |
| **Import retry** with `could not connect (no route to host)` or `no answer within 20 seconds` | Media Manager can't reach Radarr/Sonarr. Check the app is running and the URL uses its current IP (give it a [fixed IP](#5-give-your-apps-fixed-ip-addresses)). Click **Test Radarr**/**Test Sonarr**. |
| **Import retry**: `the API key was rejected` | Copy the API key again from Radarr/Sonarr (**Settings → General**). |
| **Needs attention** with a reason such as `Not an upgrade for existing episode file(s)` or `Unknown Series` | Radarr/Sonarr looked at the files and won't import them. Fix it there (for example add the series), or, if you already have it, delete the leftover files in `Quarantine/Pending`; the download is then marked imported. |
| **Import queued** for a long time | Radarr/Sonarr accepted the request but couldn't finish. Check their log (**System → Logs**). `Permission denied` means they can't move files out of `Quarantine/Pending`: make Media Manager's **PUID/PGID** match theirs. `already exists` means it's already in your library; delete the leftover file in `Pending`. |
| Imports happen before scanning | Turn off **Completed Download Handling** in Radarr and Sonarr ([how](#2-turn-off-importing-in-radarr-and-sonarr)). |

**Connections**

| What you see | What to do |
|---|---|
| qBittorrent: **blocking this address after too many failed sign-ins** | qBittorrent banned Media Manager. Restart qBittorrent to clear the ban, then click **Test qBittorrent** once. Media Manager stops retrying on its own after a failed sign-in, so it won't get banned again. |
| qBittorrent: **accepted the password but then refused the session** | In qBittorrent, **Settings → Web UI**: turn off **Cross-Site Request Forgery protection** and **Host header validation**. |
| Transmission: **refused this address** | Add Media Manager's IP to `rpc-whitelist` in Transmission's `settings.json` (or set `rpc-whitelist-enabled` to `false`), then restart Transmission. |
| Deluge: **no daemon to connect to** | Open Deluge's Web UI, go to **Connection Manager**, and add the daemon (usually `127.0.0.1`, port `58846`). |
| SABnzbd: **rejected the API key** | Use the **API Key** from **Config → General**, not the NZB key. |
| Jellyfin/Emby, Overseerr, Prowlarr, Pulsarr: **rejected the API key** | Create or copy the key again (see [Setup](#setup-step-by-step)). |
| Pulsarr: **HTTP 404** or **a web page instead of data** | Use Pulsarr's own address (usually port 3003), with nothing after the port. |
| Something imported never reaches **In Plex** / **In Jellyfin** | Make sure Radarr/Sonarr tell your media server to scan (**Settings → Connect**), or click **Scan**. Very differently named titles may not match; [open an issue](https://github.com/DotumZane/media-manager/issues) with the title. |

**VPN Guard and the page**

| What you see | What to do |
|---|---|
| VPN Guard shows **Waiting for … to start** | The checked container is stopped. Start it, or check **Media Manager (this app)** instead. |
| VPN Guard stops apps although the VPN works | Pick the right [container to check](#choose-what-to-check). |
| Sign-in says **Too many failed sign-ins** | Wait 15 minutes. It pauses after 5 wrong passwords from the same address. |
| Question mark instead of the app icon in Unraid | Edit the container and set **Icon URL** (Advanced View) to `https://raw.githubusercontent.com/DotumZane/media-manager/main/icon.png`. |

Still stuck? [Open an issue](https://github.com/DotumZane/media-manager/issues) with the relevant Event log lines. Remove any IP addresses, usernames or API keys first.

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
| Warn when free space drops below | 50 GB | 0 (off)–1000000 |
| Disc encode quality | 22 | 0–51 (lower is better and bigger) |

Settings are stored in `/state/config.json` and history in `/state/validator.db`, inside your Appdata folder.

Most settings can also be pre-set with environment variables. Anything saved on the setup page takes precedence.

- **Folders and scanning:** `INPUT`, `QUARANTINE`, `CLAMAV_HOST`, `CLAMAV_PORT`, `CLAMAV_SCAN_ROOT`, `CLAMAV_TIMEOUT`, `SCAN_INTERVAL`, `SETTLE_SECONDS`, `IMPORT_RETRY_SECONDS`, `MIN_FREE_GB`
- **Radarr and Sonarr:** `RADARR_URL`, `RADARR_API_KEY`, `RADARR_IMPORT_ROOT`, `SONARR_URL`, `SONARR_API_KEY`, `SONARR_IMPORT_ROOT`
- **Download clients:** `QBITTORRENT_URL`, `QBITTORRENT_USERNAME`, `QBITTORRENT_PASSWORD`, `TRANSMISSION_URL`, `TRANSMISSION_USERNAME`, `TRANSMISSION_PASSWORD`, `DELUGE_URL`, `DELUGE_PASSWORD`, `SABNZBD_URL`, `SABNZBD_API_KEY`, `NZBGET_URL`, `NZBGET_USERNAME`, `NZBGET_PASSWORD`
- **Media servers:** `PLEX_URL`, `PLEX_TOKEN`, `JELLYFIN_URL`, `JELLYFIN_API_KEY`
- **Requests and indexers:** `OVERSEERR_URL`, `OVERSEERR_API_KEY`, `PULSARR_URL`, `PULSARR_API_KEY`, `PROWLARR_URL`, `PROWLARR_API_KEY`
- **Container:** `WEB_PASSWORD`, `PUID`, `PGID`, `UMASK` (default `002`, the permissions of new files and folders)

## Security and privacy

- The setup page needs a password. Sign-in lasts 12 hours, and sign-in pauses for 15 minutes after 5 failed attempts.
- API keys, passwords and tokens are stored only in `/state/config.json`, readable by its owner only, and are never sent back to the browser. Leave a key field blank to keep the saved one.
- Control buttons only send which item and which action. Media Manager looks up the real download itself, so the page can't point an action at anything else.
- The page uses plain HTTP. Keep it on your home network; for remote access, put it behind a VPN or an HTTPS reverse proxy with its own sign-in.
- The Docker socket is only needed for VPN Guard, Unraid notifications and disc ripping. Without it, Media Manager can't touch other containers.
- Media Manager only contacts the services you set up; for VPN Guard, `api.ipify.org` to look up public IPs; and, for discs with look-alike titles and for TV discs, TheDiscDB's public data on GitHub (only the movie's or show's name is sent). Nothing is sent anywhere else.

## Development

The tests use only Python's standard library. From the repository folder:

```bash
python3 -m unittest discover -s tests -v
```

Every push and pull request runs these tests on GitHub. The workflow then builds the image and starts it to confirm the page loads, the health check answers, and the app runs as user 99. An image is only published if all of that passes.

The dark theme (`web/dark.css`, `web/login-dark.css`) is generated from the light stylesheets. After changing a colour, run `python3 tools/make_dark_css.py`; a test fails if you forget.

## License

MIT. See [LICENSE](LICENSE).
