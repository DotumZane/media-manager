const form = document.querySelector("#settings-form");
const saveButton = document.querySelector("#save-button");
const saveState = document.querySelector("#save-state");
const activityPageSize = 15;
let activePage = "dashboard";
let dashboardTimer = null;
let activityView = "history";
let vpnContainers = [];
let vpnConfigContainers = [];
let vpnConfigCheckContainer = "";
let vpnConfigHomeSource = "";
const HOME_IP_HELPER = "__helper__";
let vpnRefreshTimer = null;
let downloadsTimer = null;
let activityOffset = 0;
let activityTotal = 0;
let activityRequestId = 0;
let activitySearchTimer = null;
const settingNames = [
  "input_path", "quarantine_path", "clamav_host", "clamav_port",
  "clamav_scan_root", "clamav_timeout", "radarr_url", "radarr_api_key", "radarr_import_root",
  "sonarr_url", "sonarr_api_key", "sonarr_import_root", "scan_interval",
  "settle_seconds", "import_retry_seconds", "min_free_gb", "vpn_check_container", "vpn_home_ip_source",
  "vpn_check_interval", "vpn_failure_threshold", "vpn_restart_after_minutes", "vpn_ha_watchdog_minutes",
  "notify_after_minutes", "qbittorrent_url", "qbittorrent_username", "qbittorrent_password",
  "plex_url", "plex_token", "prowlarr_url", "prowlarr_api_key", "pulsarr_url", "pulsarr_api_key",
  "transmission_url", "transmission_username", "transmission_password", "deluge_url", "deluge_password",
  "sabnzbd_url", "sabnzbd_api_key", "nzbget_url", "nzbget_username", "nzbget_password",
  "jellyfin_url", "jellyfin_api_key", "overseerr_url", "overseerr_api_key",
  "makemkv_container", "handbrake_container", "disc_encoder", "disc_quality", "disc_auto",
];
const DISC_TOGGLES = ["discs_enabled", "disc_encode", "disc_keep_rips", "disc_eject", "disc_use_discdb"];
let discConfigContainers = { makemkv_container: "", handbrake_container: "" };
let discsTimer = null;
let discSignature = "";
let discMatch = null;
let discChecked = new Set();
let discResults = [];
let discLookAlikes = 0;

// Saved passwords, keys and tokens: never sent back to the page, only "saved or not".
const PASSWORD_LABELS = ["Password saved", "No password saved"];
const SECRETS = [
  ["Radarr", "radarr_api_key"],
  ["Sonarr", "sonarr_api_key"],
  ["qBittorrent", "qbittorrent_password", PASSWORD_LABELS],
  ["Plex", "plex_token", ["Token saved", "No token saved"]],
  ["Prowlarr", "prowlarr_api_key"],
  ["Pulsarr", "pulsarr_api_key"],
  ["Transmission", "transmission_password", PASSWORD_LABELS],
  ["Deluge", "deluge_password", PASSWORD_LABELS],
  ["SABnzbd", "sabnzbd_api_key"],
  ["NZBGet", "nzbget_password", PASSWORD_LABELS],
  ["Jellyfin", "jellyfin_api_key"],
  ["Overseerr", "overseerr_api_key"],
];

const pages = {
  "auto-setup": {
    kicker: "SETUP / SET UP APPS",
    title: "Set up apps",
    description: "Let Media Manager set up your apps for you, or set each one up by hand.",
  },
  discs: {
    kicker: "OVERVIEW / DISCS",
    title: "Discs",
    description: "Put a disc in, check what it is, and rip it. Encoding, checking and importing happen on their own.",
  },
  "disc-setup": {
    kicker: "SETUP / DISC RIPPING",
    title: "Disc ripping",
    description: "Connect MakeMKV and HandBrake so discs can be ripped from Media Manager.",
  },
  dashboard: {
    kicker: "OVERVIEW / DASHBOARD",
    title: "Dashboard",
    description: "What's on its way, where it is, and anything that needs you.",
  },
  prowlarr: {
    kicker: "LIBRARY / PROWLARR",
    title: "Prowlarr",
    description: "Connect Prowlarr to be warned when indexers stop working.",
  },
  pulsarr: {
    kicker: "REQUESTS / PULSARR",
    title: "Pulsarr",
    description: "Connect Pulsarr to see who requested each title and what hasn't been found yet.",
  },
  transmission: {
    kicker: "DOWNLOAD CLIENTS / TRANSMISSION",
    title: "Transmission",
    description: "Connect Transmission so its downloads can be followed and paused.",
  },
  deluge: {
    kicker: "DOWNLOAD CLIENTS / DELUGE",
    title: "Deluge",
    description: "Connect Deluge's Web UI so its downloads can be followed and paused.",
  },
  sabnzbd: {
    kicker: "DOWNLOAD CLIENTS / SABNZBD",
    title: "SABnzbd",
    description: "Connect SABnzbd so Usenet downloads can be followed and paused.",
  },
  nzbget: {
    kicker: "DOWNLOAD CLIENTS / NZBGET",
    title: "NZBGet",
    description: "Connect NZBGet so Usenet downloads can be followed and paused.",
  },
  jellyfin: {
    kicker: "MEDIA SERVERS / JELLYFIN · EMBY",
    title: "Jellyfin / Emby",
    description: "Connect Jellyfin or Emby to see when downloads are ready to watch.",
  },
  overseerr: {
    kicker: "REQUESTS / OVERSEERR · JELLYSEERR",
    title: "Overseerr / Jellyseerr",
    description: "Connect Overseerr or Jellyseerr to see who requested each title.",
  },
  folders: {
    kicker: "SETUP / FOLDERS",
    title: "Folders",
    description: "Set the locations MediaValidator watches and where it stages approved files.",
  },
  scanner: {
    kicker: "SETUP / SCANNER",
    title: "Scanner",
    description: "Configure ClamAV and the schedule for checking completed downloads.",
  },
  radarr: {
    kicker: "LIBRARY / RADARR",
    title: "Radarr",
    description: "Connect movie imports and choose the folder Radarr uses for staged files.",
  },
  sonarr: {
    kicker: "LIBRARY / SONARR",
    title: "Sonarr",
    description: "Connect TV episode imports and choose the folder Sonarr uses for staged files.",
  },
  plex: {
    kicker: "MEDIA SERVERS / PLEX",
    title: "Plex",
    description: "Connect Plex to see when downloads are ready to watch.",
  },
  qbittorrent: {
    kicker: "DOWNLOAD CLIENTS / QBITTORRENT",
    title: "qBittorrent",
    description: "Connect qBittorrent so downloads can be followed live.",
  },
  downloads: {
    kicker: "OVERVIEW / DOWNLOADS",
    title: "Downloads",
    description: "Follow each download from Radarr or Sonarr through qBittorrent, Media Manager's checks and into your library.",
  },
  activity: {
    kicker: "OVERVIEW / ACTIVITY",
    title: "Activity",
    description: "Review processed media, imports, and recent Media Manager events.",
  },
  notifications: {
    kicker: "SETUP / NOTIFICATIONS",
    title: "Notifications",
    description: "Choose when Media Manager sends Unraid notifications.",
  },
  backup: {
    kicker: "SETUP / BACKUP",
    title: "Backup",
    description: "Save your settings to a file, or restore them from one.",
  },
  "vpn-guard": {
    kicker: "SETUP / VPN GUARD",
    title: "VPN Guard",
    description: "Check the VPN connection for a selected container and stop chosen apps if the check fails.",
  },
};

let savedSignature = null;

function formSettings() {
  const values = {};
  for (const name of settingNames) values[name] = form.elements[name].value.trim();
  values.vpn_enabled = form.elements.vpn_enabled.checked;
  values.vpn_auto_restart = form.elements.vpn_auto_restart.checked;
  values.notify_enabled = form.elements.notify_enabled.checked;
  values.vpn_shutdown_containers = Array.from(
    document.querySelectorAll("[data-vpn-shutdown-container]:checked"),
    (input) => input.value,
  );
  for (const [, field] of SECRETS) values["clear_" + field] = form.elements["clear_" + field].checked;
  values.notify_ready = form.elements.notify_ready.checked;
  for (const name of DISC_TOGGLES) values[name] = form.elements[name].checked;
  return values;
}

function signature() {
  return JSON.stringify(formSettings());
}

function setResult(element, message, state = "") {
  element.textContent = message;
  element.classList.remove("success", "error");
  if (state) element.classList.add(state);
}

function setSaveState(message, state = "") {
  saveState.textContent = message;
  saveState.classList.remove("pending", "error");
  if (state) saveState.classList.add(state);
}

function updateDirtyState() {
  if (savedSignature === null) return;
  const dirty = signature() !== savedSignature;
  saveButton.disabled = !dirty;
  setSaveState(dirty ? "Unsaved changes" : "All changes saved", dirty ? "pending" : "");
}

// ---- Sidebar: services you haven't set up fold away ----
let sidebarSettings = {};
let showUnusedServices = false;
try { showUnusedServices = localStorage.getItem("mm-show-unused-services") === "1"; } catch (error) { /* not saved */ }

function arrangeSidebar(settings) {
  if (settings) sidebarSettings = settings;
  let unused = 0;
  for (const item of document.querySelectorAll("[data-uses-setting]")) {
    if (item.dataset.feature && !sidebarSettings[item.dataset.feature]) {
      item.hidden = true;   // a feature this server has turned off, e.g. disc ripping
      continue;
    }
    const notSetUp = !sidebarSettings[item.dataset.usesSetting];
    item.classList.toggle("nav-unused", notSetUp);
    if (notSetUp) unused += 1;
    // Keep the page you're on visible, even while setting it up.
    item.hidden = notSetUp && !showUnusedServices && item.dataset.pageTarget !== activePage;
  }
  // Automatic setup looks after the app pages, so they fold away (the page you're on stays).
  const automatic = sidebarSettings.setup_mode === "auto";
  for (const item of document.querySelectorAll(".nav-item[data-manual-only], [data-manual-only] .nav-item")) {
    if (automatic && item.dataset.pageTarget !== activePage) item.hidden = true;
    else if (!item.dataset.usesSetting) item.hidden = false;
  }
  for (const group of document.querySelectorAll("[data-nav-group]")) {
    group.hidden = !Array.from(group.querySelectorAll(".nav-item")).some((item) => !item.hidden);
  }
  const current = document.querySelector(`[data-page-target="${activePage}"][data-feature]`);
  if (current && sidebarSettings[current.dataset.feature] === false) showPage("dashboard");
  const more = document.querySelector("#nav-more");
  more.hidden = unused === 0 || automatic;
  more.setAttribute("aria-expanded", String(showUnusedServices));
  more.textContent = showUnusedServices
    ? "Hide services you don't use"
    : `+ ${unused} more service${unused === 1 ? "" : "s"}`;
}

document.querySelector("#nav-more").addEventListener("click", () => {
  showUnusedServices = !showUnusedServices;
  try { localStorage.setItem("mm-show-unused-services", showUnusedServices ? "1" : "0"); } catch (error) { /* not saved */ }
  arrangeSidebar();
});

function showPage(name) {
  const target = document.querySelector(`[data-page-target="${name}"][data-feature]`);
  if (target && sidebarSettings[target.dataset.feature] === false) name = "dashboard";
  const page = pages[name];
  if (!page) return;
  activePage = name;
  for (const panel of document.querySelectorAll("[data-settings-page]")) {
    panel.hidden = panel.dataset.settingsPage !== name;
  }
  for (const item of document.querySelectorAll("[data-page-target]")) {
    const active = item.dataset.pageTarget === name;
    item.classList.toggle("active", active);
    if (active) item.setAttribute("aria-current", "page");
    else item.setAttribute("aria-current", "false");
  }
  arrangeSidebar();
  document.querySelector("#page-kicker").textContent = page.kicker;
  document.querySelector("#page-title").textContent = page.title;
  document.querySelector("#page-description").textContent = page.description;
  if (name === "activity") loadActivity();
  if (name === "auto-setup") showSetupMode();
  window.clearInterval(downloadsTimer);
  window.clearInterval(dashboardTimer);
  if (name === "dashboard") {
    loadDashboard();
    dashboardTimer = window.setInterval(loadDashboard, 5000);
  }
  if (name === "downloads") {
    loadDownloads();
    downloadsTimer = window.setInterval(loadDownloads, 5000);
  }
  window.clearInterval(discsTimer);
  if (name === "discs") {
    loadDiscs();
    discsTimer = window.setInterval(loadDiscs, 3000);
  }
  if (name === "vpn-guard") {
    loadVpnData();
    window.clearInterval(vpnRefreshTimer);
    vpnRefreshTimer = window.setInterval(loadVpnStatus, 5000);
  } else {
    window.clearInterval(vpnRefreshTimer);
  }
}

function formattedDate(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value || "Unknown time";
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(date);
}

function createTextElement(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  element.textContent = text;
  return element;
}

function historyStatus(item) {
  if (item.result === "REJECTED") return { label: "Rejected", className: "rejected" };
  if (item.import_state === "IMPORTED" || item.result === "IMPORTED") return { label: "Imported", className: "complete" };
  if (item.import_state === "RETRY") return { label: "Import retry", className: "attention" };
  if (item.import_state === "BLOCKED") return { label: "Needs attention", className: "attention" };
  if (item.import_state === "QUEUED") return { label: "Import queued", className: "working" };
  if (item.import_state === "PENDING") return { label: "Waiting to import", className: "waiting" };
  return { label: "Approved", className: "complete" };
}

function renderHistory(items) {
  const list = document.querySelector("#activity-list");
  list.replaceChildren();
  for (const item of items) {
    const row = document.createElement("article");
    row.className = "activity-row history-row";

    const media = document.createElement("div");
    media.className = "activity-media";
    const parts = (item.job || "Unknown item").split("/");
    const category = parts.length > 1 ? parts.shift() : "Media";
    media.append(
      createTextElement("span", "activity-category", category),
      createTextElement("strong", "activity-name", parts.join("/") || item.job || "Unknown item"),
    );
    if (item.import_state === "RETRY" && item.import_error) {
      media.append(createTextElement("small", "activity-error", item.import_error));
    } else if (item.import_state === "BLOCKED" && item.import_note) {
      media.append(createTextElement("small", "activity-error", item.import_note));
    } else if (item.import_state === "IMPORTED" && item.import_note) {
      media.append(createTextElement("small", "activity-hint", item.import_note));
    } else if (item.import_state === "QUEUED" && item.import_note) {
      media.append(createTextElement("small", "activity-hint", item.import_note));
    }

    const statusColumn = document.createElement("div");
    statusColumn.className = "activity-status-column";
    const status = historyStatus(item);
    statusColumn.append(createTextElement("span", "status-pill " + status.className, status.label));
    if (item.attempts > 0) {
      statusColumn.append(createTextElement("small", "activity-detail", item.attempts + " import attempt" + (item.attempts === 1 ? "" : "s")));
    }

    const time = document.createElement("time");
    time.className = "activity-time";
    time.dateTime = item.timestamp || "";
    time.textContent = formattedDate(item.timestamp);
    row.append(media, statusColumn, time);
    list.append(row);
  }
}

function renderEvents(items) {
  const list = document.querySelector("#activity-list");
  list.replaceChildren();
  for (const item of items) {
    const row = document.createElement("article");
    row.className = "activity-row event-row";
    const marker = document.createElement("span");
    marker.className = "event-marker " + (item.level || "info");
    marker.setAttribute("aria-hidden", "true");
    const content = document.createElement("div");
    content.className = "event-content";
    const message = createTextElement("span", "event-message", item.message || "");
    const time = document.createElement("time");
    time.className = "activity-time";
    time.dateTime = item.timestamp || "";
    time.textContent = formattedDate(item.timestamp);
    content.append(message);
    row.append(marker, content, time);
    list.append(row);
  }
}

async function loadActivity(silent = false) {
  if (activePage !== "activity") return;
  const requestId = ++activityRequestId;
  const list = document.querySelector("#activity-list");
  const empty = document.querySelector("#activity-empty");
  const refresh = document.querySelector("#activity-refresh");
  const search = document.querySelector("#activity-search").value.trim();
  const params = new URLSearchParams({
    limit: String(activityPageSize),
    offset: String(activityOffset),
    q: search,
  });
  const endpoint = activityView === "history" ? "/api/history" : "/api/activity";
  refresh.disabled = true;
  if (!silent) {
    empty.hidden = true;
    list.replaceChildren(createTextElement("div", "activity-loading", "Loading activity…"));
  }
  try {
    const response = await requestJSON(endpoint + "?" + params.toString());
    if (requestId !== activityRequestId) return;
    activityTotal = response.total;
    if (activityView === "history") {
      const stats = response.stats || {};
      document.querySelector("#stat-processed").textContent = stats.processed || 0;
      document.querySelector("#stat-rejected").textContent = stats.rejected || 0;
      document.querySelector("#stat-imported").textContent = stats.imported || 0;
      document.querySelector("#stat-waiting").textContent = stats.waiting || 0;
      renderHistory(response.items || []);
    } else {
      renderEvents(response.items || []);
    }

    const hasItems = (response.items || []).length > 0;
    empty.hidden = hasItems;
    if (!hasItems) {
      document.querySelector("#activity-empty-title").textContent = search ? "No matching activity" : "No activity yet";
      document.querySelector("#activity-empty-copy").textContent = search
        ? "Try a different search."
        : (activityView === "history" ? "Processed media will appear here once a file is checked." : "Runtime events will appear here as Media Manager works.");
    }

    const start = activityTotal ? activityOffset + 1 : 0;
    const end = Math.min(activityOffset + activityPageSize, activityTotal);
    document.querySelector("#activity-page-label").textContent =
      "Showing " + start + "–" + end + " of " + activityTotal;
    document.querySelector("#activity-newer").disabled = activityOffset === 0;
    document.querySelector("#activity-older").disabled = activityOffset + activityPageSize >= activityTotal;
  } catch (error) {
    if (requestId !== activityRequestId) return;
    list.replaceChildren();
    empty.hidden = false;
    document.querySelector("#activity-empty-title").textContent = "Could not load activity";
    document.querySelector("#activity-empty-copy").textContent = error.message;
    document.querySelector("#activity-page-label").textContent = "Activity unavailable";
  } finally {
    if (requestId === activityRequestId) refresh.disabled = false;
  }
}

function vpnLabel(state) {
  return ({
    disabled: "Off",
    checking: "Checking",
    protected: "Protected",
    warning: "Check failed",
    waiting: "Waiting",
    unavailable: "Unavailable",
    tripped: "Stopped apps",
    restarting: "Restart pending",
  })[state] || "Unknown";
}

function renderVpnStatus(status = {}) {
  const state = status.tripped ? (status.restart_at ? "restarting" : "tripped") : (status.state || "disabled");
  const pill = document.querySelector("#vpn-state-pill");
  pill.textContent = vpnLabel(state);
  pill.className = "vpn-state-pill " + state;
  document.querySelector("#vpn-state-title").textContent = vpnLabel(state);
  document.querySelector("#vpn-state-message").textContent = status.last_message || "VPN Guard is turned off.";
  document.querySelector("#vpn-last-check").textContent = status.last_check ? formattedDate(status.last_check) : "Not checked";
  document.querySelector("#vpn-manager-ip").textContent = status.check_ip || "—";
  document.querySelector("#vpn-home-ip-label").textContent =
    status.home_ip_via ? "Home IP (via " + status.home_ip_via + ")" : "Home IP (Unraid)";
  document.querySelector("#vpn-container-ip").textContent = status.container_ip || "—";
  document.querySelector("#vpn-failure-count").textContent = String(status.consecutive_failures || 0);
  showVpnDot(status);
}

// The VPN Guard dot in the sidebar, from any page.
function showVpnDot(status = {}) {
  const state = status.tripped ? (status.restart_at ? "restarting" : "tripped") : (status.state || "disabled");
  const indicator = document.querySelector("#vpn-nav-status");
  indicator.classList.remove("ready", "vpn-protected", "vpn-warning", "vpn-tripped", "vpn-waiting");
  if (state === "protected") indicator.classList.add("vpn-protected");
  else if (state === "warning" || state === "unavailable") indicator.classList.add("vpn-warning");
  else if (state === "tripped") indicator.classList.add("vpn-tripped");
  else if (state === "waiting" || state === "checking" || state === "restarting") indicator.classList.add("vpn-waiting");
  indicator.setAttribute("aria-label", "VPN Guard " + vpnLabel(state).toLowerCase());
}

const SELF_CHECK = "__media_manager__";

function updateCheckTargetNote() {
  const self = form.elements.vpn_check_container.value === SELF_CHECK;
  document.querySelector("#vpn-check-note-container").hidden = self;
  document.querySelector("#vpn-check-note-self").hidden = !self;
}

function updateDiscAutoNote() {
  const mode = form.elements.disc_auto.value || "off";
  for (const name of ["off", "media_manager", "makemkv"]) {
    document.querySelector("#disc-auto-note-" + name).hidden = name !== mode;
  }
}

function renderDiscContainers() {
  for (const [id, name] of [["#makemkv-container", "makemkv_container"], ["#handbrake-container", "handbrake_container"]]) {
    const select = document.querySelector(id);
    const current = select.dataset.ready ? select.value : discConfigContainers[name];
    select.replaceChildren();
    const add = (value, text) => {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = text;
      select.append(option);
    };
    add("", "Automatic (finds it by name)");
    for (const item of vpnContainers) add(item.name, item.name + (item.running ? "" : " · stopped"));
    if (current && !vpnContainers.some((item) => item.name === current)) add(current, current + " (not found)");
    select.value = current;
    select.dataset.ready = "true";
  }
}

function renderHomeSource() {
  const select = document.querySelector("#vpn-home-ip-source");
  const current = select.dataset.ready ? select.value : vpnConfigHomeSource;
  select.replaceChildren();
  const add = (value, text) => {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = text;
    select.append(option);
  };
  add("", "Automatic (recommended)");
  const hosts = vpnContainers.filter((item) => item.network === "host");
  for (const item of hosts) add(item.name, item.name + (item.running ? " · host network" : " · stopped"));
  if (current && current !== HOME_IP_HELPER && !hosts.some((item) => item.name === current)) {
    add(current, current + " (not on the host network)");
  }
  add(HOME_IP_HELPER, "A temporary helper container");
  select.value = current;
  select.dataset.ready = "true";
}

function renderVpnContainers(containers) {
  const monitorSelect = document.querySelector("#vpn-check-container");
  const currentMonitor = monitorSelect.value || vpnConfigCheckContainer;
  const selected = new Set(
    document.querySelectorAll("[data-vpn-shutdown-container]:checked").length
      ? Array.from(document.querySelectorAll("[data-vpn-shutdown-container]:checked"), (input) => input.value)
      : vpnConfigContainers,
  );
  vpnContainers = Array.isArray(containers) ? containers : [];

  monitorSelect.replaceChildren();
  const placeholder = document.createElement("option");
  placeholder.value = "";
  placeholder.textContent = "Choose what to check";
  monitorSelect.append(placeholder);
  const selfOption = document.createElement("option");
  selfOption.value = SELF_CHECK;
  selfOption.textContent = "Media Manager (this app) · always running";
  monitorSelect.append(selfOption);
  if (currentMonitor && currentMonitor !== SELF_CHECK && !vpnContainers.some((item) => item.name === currentMonitor)) {
    const missing = document.createElement("option");
    missing.value = currentMonitor;
    missing.textContent = currentMonitor + " (not found)";
    monitorSelect.append(missing);
  }
  for (const item of vpnContainers) {
    const option = document.createElement("option");
    option.value = item.name;
    option.textContent = item.name + (item.running ? " · running" : " · stopped");
    monitorSelect.append(option);
  }
  monitorSelect.value = currentMonitor;
  updateCheckTargetNote();
  renderHomeSource();
  renderDiscContainers();

  const list = document.querySelector("#vpn-shutdown-list");
  list.replaceChildren();
  const eligible = vpnContainers;
  if (!eligible.length && !selected.size) {
    list.append(createTextElement("span", "vpn-list-empty", "No other containers are available to select."));
    return;
  }
  const items = [...eligible];
  for (const name of selected) {
    if (!items.some((item) => item.name === name)) {
      items.push({ name, running: false, missing: true });
    }
  }
  for (const item of items) {
    const label = document.createElement("label");
    label.className = "vpn-container-choice";
    const input = document.createElement("input");
    input.type = "checkbox";
    input.value = item.name;
    input.dataset.vpnShutdownContainer = "true";
    input.checked = selected.has(item.name);
    input.disabled = Boolean(item.missing);
    const name = createTextElement("span", "", item.name);
    const state = createTextElement("small", "", item.missing ? "not found" : (item.running ? "running" : "stopped"));
    label.append(input, name, state);
    list.append(label);
  }
}

async function loadVpnData() {
  const warning = document.querySelector("#vpn-docker-warning");
  try {
    const response = await requestJSON("/api/vpn");
    renderVpnContainers(response.containers || []);
    renderVpnStatus(response.status || {});
    setHaKeyState(Boolean(response.backup_key_set));
    showHaSeen(response.ha_last_seen);
    warning.hidden = response.docker_available;
    if (!response.docker_available) {
      document.querySelector("#vpn-docker-warning-copy").textContent = response.message || "Set the Docker socket host path to /var/run/docker.sock in Unraid to load containers.";
    }
  } catch (error) {
    warning.hidden = false;
    document.querySelector("#vpn-docker-warning-copy").textContent = error.message;
  }
}

function showHaSeen(lastSeen) {
  const keySet = document.querySelector("#vpn-ha-key-state").classList.contains("saved");
  document.querySelector("#vpn-ha-seen").textContent = lastSeen
    ? `Last check-in: ${new Date(lastSeen).toLocaleString()}.`
    : (keySet ? "No check-in since Media Manager started." : "");
}

function setHaKeyState(saved) {
  const pill = document.querySelector("#vpn-ha-key-state");
  pill.textContent = saved ? "Key set" : "No key";
  pill.classList.toggle("saved", saved);
  document.querySelector("#vpn-ha-remove").hidden = !saved;
  document.querySelector("#vpn-ha-create").textContent = saved ? "Replace key" : "Create key";
}

function haYaml(key) {
  const url = `${window.location.origin}/api/vpn/backup`;
  const command = (active) => [
    `  media_manager_backup_${active ? "on" : "off"}:`,
    `    url: "${url}"`,
    "    method: POST",
    "    headers:",
    `      Authorization: "Bearer ${key}"`,
    '    content_type: "application/json"',
    `    payload: '{"active": ${active}}'`,
  ].join("\n");
  return ["rest_command:", command(true), command(false)].join("\n");
}

document.querySelector("#vpn-ha-create").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  const result = document.querySelector("#vpn-ha-result");
  if (button.textContent === "Replace key" && !window.confirm("Replace the key? Home Assistant's current key stops working until you paste the new one.")) return;
  button.disabled = true;
  try {
    const response = await requestJSON("/api/vpn/backup-key", { action: "create" });
    document.querySelector("#vpn-ha-yaml").value = haYaml(response.key);
    document.querySelector("#vpn-ha-setup").hidden = false;
    setHaKeyState(true);
    setResult(result, "Key created.", "success");
  } catch (error) {
    setResult(result, error.message, "error");
  } finally {
    button.disabled = false;
  }
});

document.querySelector("#vpn-ha-remove").addEventListener("click", async () => {
  const result = document.querySelector("#vpn-ha-result");
  if (!window.confirm("Remove the key? Home Assistant won't be able to tell Media Manager about the backup internet.")) return;
  try {
    await requestJSON("/api/vpn/backup-key", { action: "remove" });
    document.querySelector("#vpn-ha-setup").hidden = true;
    setHaKeyState(false);
    setResult(result, "Key removed.", "success");
  } catch (error) {
    setResult(result, error.message, "error");
  }
});

document.querySelector("#vpn-ha-copy").addEventListener("click", async () => {
  const box = document.querySelector("#vpn-ha-yaml");
  const result = document.querySelector("#vpn-ha-result");
  try {
    await navigator.clipboard.writeText(box.value);
    setResult(result, "Copied.", "success");
  } catch (error) {
    box.select();
    setResult(result, "Select the text and copy it yourself.", "error");
  }
});

async function loadVpnStatus() {
  if (activePage !== "vpn-guard") return;
  try {
    const response = await requestJSON("/api/vpn/status");
    renderVpnStatus(response.status || {});
    showHaSeen(response.ha_last_seen);
  } catch (error) {
    renderVpnStatus({ state: "unavailable", last_message: error.message });
  }
}

document.querySelector("#vpn-refresh-containers").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  const result = document.querySelector("#vpn-action-result");
  button.disabled = true;
  setResult(result, "Loading containers…");
  try {
    await loadVpnData();
    setResult(result, vpnContainers.length ? "Container list updated." : "No containers found.", vpnContainers.length ? "success" : "error");
  } finally {
    button.disabled = false;
  }
});

document.querySelector("#vpn-check-now").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  const result = document.querySelector("#vpn-action-result");
  button.disabled = true;
  setResult(result, "Checking connection…");
  try {
    const response = await requestJSON("/api/vpn/check", {});
    renderVpnStatus(response.status || {});
    const safe = response.status && response.status.check_ok === true;
    setResult(result, response.status?.last_message || "Check complete.", safe ? "success" : "error");
  } catch (error) {
    setResult(result, error.message, "error");
  } finally {
    button.disabled = false;
  }
});

document.querySelector("#vpn-rearm").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  const result = document.querySelector("#vpn-action-result");
  button.disabled = true;
  try {
    const response = await requestJSON("/api/vpn/rearm", {});
    renderVpnStatus(response.status || {});
    setResult(result, "VPN Guard re-armed. Start stopped apps manually when it’s safe.", "success");
  } catch (error) {
    setResult(result, error.message, "error");
  } finally {
    button.disabled = false;
  }
});

function setKeyState(service, saved, labels = ["Key saved", "Key not set"]) {
  const key = service.toLowerCase();
  const pill = document.querySelector("#" + key + "-key-state");
  const clear = document.querySelector("#" + key + "-clear-wrap");
  pill.textContent = saved ? labels[0] : labels[1];
  pill.classList.toggle("saved", saved);
  clear.hidden = !saved;
}

async function requestJSON(url, body) {
  const response = await fetch(url, {
    method: body ? "POST" : "GET",
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
    cache: "no-store",
  });
  if (response.status === 401) {
    window.location.replace("/");
    throw new Error("Your session expired. Please sign in again.");
  }
  const result = await response.json();
  if (!response.ok) throw new Error(result.message || "The request could not be completed.");
  return result;
}

document.querySelector("#logout-button").addEventListener("click", async (event) => {
  event.currentTarget.disabled = true;
  try {
    await fetch("/api/logout", { method: "POST", cache: "no-store" });
  } finally {
    window.location.replace("/");
  }
});

for (const item of document.querySelectorAll("[data-page-target]")) {
  item.addEventListener("click", () => showPage(item.dataset.pageTarget));
}

for (const tab of document.querySelectorAll("[data-activity-view]")) {
  tab.addEventListener("click", () => {
    activityView = tab.dataset.activityView;
    activityOffset = 0;
    for (const activityTab of document.querySelectorAll("[data-activity-view]")) {
      const active = activityTab === tab;
      activityTab.classList.toggle("active", active);
      activityTab.setAttribute("aria-selected", String(active));
    }
    document.querySelector("#activity-stats").hidden = activityView !== "history";
    document.querySelector("#activity-search").placeholder =
      activityView === "history" ? "Search media history" : "Search event log";
    loadActivity();
  });
}

document.querySelector("#activity-search").addEventListener("input", () => {
  window.clearTimeout(activitySearchTimer);
  activitySearchTimer = window.setTimeout(() => {
    activityOffset = 0;
    loadActivity();
  }, 250);
});

document.querySelector("#activity-refresh").addEventListener("click", () => loadActivity());
document.querySelector("#activity-newer").addEventListener("click", () => {
  activityOffset = Math.max(0, activityOffset - activityPageSize);
  loadActivity();
});
document.querySelector("#activity-older").addEventListener("click", () => {
  activityOffset += activityPageSize;
  loadActivity();
});
window.setInterval(() => {
  if (activePage === "activity") loadActivity(true);
  loadHealth();
}, 15000);

function durationText(minutes) {
  if (minutes < 1) return "just now";
  if (minutes < 60) return `for ${minutes} min`;
  const hours = Math.floor(minutes / 60);
  return `for ${hours} h ${minutes % 60} min`;
}

async function loadHealth() {
  const state = document.querySelector("#service-state");
  const dot = document.querySelector("#service-dot");
  try {
    const response = await requestJSON("/api/health");
    const problems = response.problems || [];
    dot.classList.remove("online", "error", "warning");
    if (!problems.length) {
      state.textContent = "Everything is working";
      state.title = "";
      dot.classList.add("online");
      return;
    }
    const first = problems[0];
    const more = problems.length > 1 ? ` (+${problems.length - 1} more)` : "";
    state.textContent = `${first.title} ${durationText(first.minutes)}${more}`;
    state.title = problems.map((item) => `${item.title}: ${item.detail}`).join("\n");
    dot.classList.add(first.title === "VPN Guard stopped apps" ? "error" : "warning");
  } catch (error) {
    dot.classList.remove("online", "warning");
    dot.classList.add("error");
    state.textContent = "Can't reach Media Manager";
  }
}

document.querySelector("#notify-test").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  const result = document.querySelector("#result-notify");
  button.disabled = true;
  setResult(result, "Sending…");
  try {
    const response = await requestJSON("/api/notify/test", {});
    setResult(result, response.message, response.ok ? "success" : "error");
  } catch (error) {
    setResult(result, error.message, "error");
  } finally {
    button.disabled = false;
  }
});

form.addEventListener("input", () => {
  updateDirtyState();
});
form.addEventListener("change", (event) => {
  updateDirtyState();
  if (event.target === form.elements.disc_auto) updateDiscAutoNote();
  if (event.target === form.elements.vpn_check_container) {
    updateCheckTargetNote();
    renderVpnContainers(vpnContainers);
    updateDirtyState();
  }
});

function fillSettings(settings) {
  for (const name of settingNames) {
    if (SECRETS.some(([, field]) => field === name)) continue;
    if (settings[name] !== undefined) form.elements[name].value = settings[name];
  }
  form.elements.vpn_enabled.checked = Boolean(settings.vpn_enabled);
  form.elements.vpn_auto_restart.checked = Boolean(settings.vpn_auto_restart);
  form.elements.notify_enabled.checked = Boolean(settings.notify_enabled);
  form.elements.notify_ready.checked = settings.notify_ready !== false;
  vpnConfigCheckContainer = settings.vpn_check_container || "";
  vpnConfigHomeSource = settings.vpn_home_ip_source || "";
  for (const name of DISC_TOGGLES) form.elements[name].checked = Boolean(settings[name]);
  discConfigContainers = { makemkv_container: settings.makemkv_container || "", handbrake_container: settings.handbrake_container || "" };
  for (const id of ["#makemkv-container", "#handbrake-container"]) delete document.querySelector(id).dataset.ready;
  renderDiscContainers();
  updateDiscAutoNote();
  delete document.querySelector("#vpn-home-ip-source").dataset.ready;
  renderHomeSource();
  vpnConfigContainers = Array.isArray(settings.vpn_shutdown_containers) ? [...settings.vpn_shutdown_containers] : [];
  for (const [service, field, labels] of SECRETS) setKeyState(service, settings[field + "_set"], labels);
  arrangeSidebar(settings);
}

async function loadSettings() {
  try {
    const response = await requestJSON("/api/config");
    fillSettings(response.settings);
    await loadVpnData();
    savedSignature = signature();
    updateDirtyState();
    loadHealth();
  } catch (error) {
    document.querySelector("#service-state").textContent = "Could not load settings";
    document.querySelector("#service-dot").classList.add("error");
    setSaveState(error.message, "error");
  }
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  for (const input of form.querySelectorAll("input")) {
    if (!input.checkValidity()) {
      showPage(input.closest("[data-settings-page]").dataset.settingsPage);
      input.reportValidity();
      return;
    }
  }

  saveButton.disabled = true;
  setSaveState("Saving changes…");
  try {
    const response = await requestJSON("/api/config", formSettings());
    fillSettings(response.settings);
    await loadVpnData();
    for (const [, field] of SECRETS) {
      form.elements[field].value = "";
      form.elements["clear_" + field].checked = false;
    }
    savedSignature = signature();
    checkSavedSetup();
    updateDirtyState();
    setSaveState("Changes saved", "");
  } catch (error) {
    saveButton.disabled = false;
    setSaveState(error.message, "error");
  }
});

for (const button of document.querySelectorAll("[data-test]")) {
  button.addEventListener("click", async () => {
    const name = button.dataset.test;
    const resultNode = document.querySelector("#result-" + name);
    setResult(resultNode, "Checking…");
    button.disabled = true;
    try {
      const response = await requestJSON("/api/test/" + name, formSettings());
      if (response.details) {
        const message = response.details.map((item) => item.message).join(" ");
        setResult(resultNode, message, response.ok ? "success" : "error");
      } else {
        setResult(resultNode, response.message, response.ok ? "success" : "error");
      }
    } catch (error) {
      setResult(resultNode, error.message, "error");
    } finally {
      button.disabled = false;
    }
  });
}

// ---- Downloads page ----
let mediaServer = "Plex"; // or Jellyfin / Emby, from the server

function stageLabel(key, label) {
  return key === "plex" ? `In ${mediaServer}` : label;
}

const STAGES = [
  ["grabbed", "Grabbed"],
  ["downloading", "Downloading"],
  ["checked", "Checked"],
  ["imported", "Imported"],
  ["plex", "In Plex"],
];

function clockTime(seconds) {
  const date = new Date(seconds * 1000);
  const sameDay = new Date().toDateString() === date.toDateString();
  return new Intl.DateTimeFormat(undefined, sameDay ? { timeStyle: "short" } : { dateStyle: "medium", timeStyle: "short" })
    .format(date);
}

function took(from, to) {
  const minutes = Math.max(1, Math.round((to - from) / 60));
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  return minutes % 60 ? `${hours} h ${minutes % 60} min` : `${hours} h`;
}

function timelineText(timeline) {
  const parts = [];
  if (timeline.requested) parts.push(`Requested ${clockTime(timeline.requested)}`);
  if (timeline.grabbed) parts.push(`${parts.length ? "grabbed" : "Grabbed"} ${clockTime(timeline.grabbed)}`);
  if (timeline.downloaded) {
    parts.push(timeline.grabbed && timeline.downloaded > timeline.grabbed
      ? `downloaded in ${took(timeline.grabbed, timeline.downloaded)}` : `downloaded ${clockTime(timeline.downloaded)}`);
  }
  if (timeline.checked) parts.push(`checked ${clockTime(timeline.checked)}`);
  if (timeline.imported) parts.push(`imported ${clockTime(timeline.imported)}`);
  if (timeline.plex) parts.push(`in Plex ${clockTime(timeline.plex)}`);
  return parts.join(" · ");
}

function formatBytes(bytes) {
  if (!bytes) return "";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value >= 10 || unit === 0 ? Math.round(value) : value.toFixed(1)} ${units[unit]}`;
}

function seedTime(seconds) {
  if (!seconds) return "";
  const hours = Math.floor(seconds / 3600);
  if (hours >= 48) return `${Math.floor(hours / 24)} days`;
  if (hours >= 1) return `${hours} h`;
  return `${Math.max(1, Math.round(seconds / 60))} min`;
}

// "Seeding · ratio 0.42 · 405 MiB uploaded · ↑ 150 KiB/s · 3 h"
function seedingText(seeding, short) {
  if (!seeding) return "";
  const ratio = `ratio ${seeding.ratio.toFixed(2)}`;
  if (!seeding.active) return `Not seeding · ${ratio}`;
  const speed = seeding.upload_speed ? `↑ ${formatBytes(seeding.upload_speed)}/s` : "";
  if (short) return ["Seeding", ratio, speed].filter(Boolean).join(" · ");
  return ["Seeding", ratio, seeding.uploaded && `${formatBytes(seeding.uploaded)} uploaded`, speed,
    seeding.seconds && `for ${seedTime(seeding.seconds)}`].filter(Boolean).join(" · ");
}

function formatEta(seconds) {
  if (!seconds) return "";
  if (seconds < 60) return "under a minute left";
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min left`;
  const hours = Math.floor(minutes / 60);
  return `${hours} h ${minutes % 60} min left`;
}

function renderDownload(item) {
  const card = document.createElement("article");
  card.className = "download-card level-" + item.level;

  const head = document.createElement("div");
  head.className = "download-head";
  const titles = document.createElement("div");
  titles.className = "download-titles";
  const title = createTextElement("strong", "download-title", item.title || item.release || "Unknown download");
  if (item.episodes.length) {
    const episodes = item.episode_count > 3 ? `${item.episode_count} episodes` : item.episodes.join(", ");
    title.append(" ", createTextElement("span", "download-episodes", episodes));
  }
  titles.append(title);
  if (item.release && item.release !== item.title) titles.append(createTextElement("small", "download-release", item.release));
  const meta = [item.requested_by && `Requested by ${item.requested_by}`, item.app, item.quality,
    formatBytes(item.size), item.indexer && `from ${item.indexer}`]
    .filter(Boolean).join(" · ");
  if (meta) titles.append(createTextElement("small", "download-meta", meta));
  head.append(titles);
  card.append(head);

  const track = document.createElement("ol");
  const stages = STAGES.filter(([key]) => key !== "plex" || item.stages.plex);
  track.className = "download-stages stages-" + stages.length;
  for (const [key, label] of stages) {
    const state = item.stages[key] || "todo";
    const name = stageLabel(key, label);
    const step = createTextElement("li", "stage stage-" + state, name);
    step.setAttribute("aria-label", `${name}: ${state}`);
    track.append(step);
  }
  card.append(track);

  if (item.stages.downloading === "current" || (item.stages.downloading !== "done" && item.progress > 0)) {
    const bar = document.createElement("div");
    bar.className = "download-bar";
    const fill = document.createElement("span");
    fill.style.width = `${Math.round(item.progress * 1000) / 10}%`;
    bar.append(fill);
    card.append(bar);
    const numbers = [`${Math.floor(item.progress * 100)}%`,
      item.speed ? `${formatBytes(item.speed)}/s` : "", formatEta(item.eta)].filter(Boolean).join(" · ");
    card.append(createTextElement("small", "download-numbers", numbers));
  }

  card.append(createTextElement("p", "download-status", item.status));
  if (item.seeding) {
    card.append(createTextElement("small", "download-seeding" + (item.seeding.active ? " active" : ""), seedingText(item.seeding)));
  }
  const timeline = timelineText(item.timeline || {});
  if (timeline) card.append(createTextElement("small", "download-timeline", timeline));
  for (const message of item.messages) card.append(createTextElement("small", "download-message", message));
  const actions = actionBar(item);
  if (actions) card.append(actions);
  return card;
}

async function loadDownloads() {
  if (activePage !== "downloads") return;
  const list = document.querySelector("#downloads-list");
  const empty = document.querySelector("#downloads-empty");
  const sources = document.querySelector("#downloads-sources");
  const all = document.querySelector("#downloads-all").checked ? "?all=1" : "";
  try {
    const response = await requestJSON("/api/downloads" + all);
    if (response.media_server) mediaServer = response.media_server;
    const problems = Object.values(response.sources || {})
      .filter((source) => !source.ok && source.configured !== false)
      .map((source) => source.message);
    const notSetUp = Object.entries(response.sources || {})
      .filter(([, source]) => source.configured === false).map(([name]) => name);
    sources.replaceChildren();
    for (const text of problems) sources.append(createTextElement("p", "downloads-source-error", text));
    if (notSetUp.length) {
      sources.append(createTextElement("p", "downloads-source-note",
        `Not connected: ${notSetUp.join(", ")}. Set ${notSetUp.length === 1 ? "it" : "them"} up in the sidebar to see more here.`));
    }
    sources.hidden = !sources.childElementCount;
    list.replaceChildren(...(response.items || []).map(renderDownload));
    empty.hidden = Boolean(response.items && response.items.length);
  } catch (error) {
    sources.hidden = false;
    sources.replaceChildren(createTextElement("p", "downloads-source-error", error.message));
  }
}

document.querySelector("#downloads-all").addEventListener("change", loadDownloads);

// ---- Backup and restore ----
document.querySelector("#backup-download").addEventListener("click", () => {
  const secrets = document.querySelector("#backup-secrets").checked ? "1" : "0";
  window.location.assign(`/api/backup?secrets=${secrets}`);
});

const restoreFile = document.querySelector("#restore-file");
const restoreButton = document.querySelector("#restore-run");
const restoreResult = document.querySelector("#result-restore");
restoreFile.addEventListener("change", () => {
  restoreButton.disabled = !restoreFile.files.length;
  restoreResult.textContent = "";
  restoreResult.className = "test-result";
});
restoreButton.addEventListener("click", async () => {
  const file = restoreFile.files[0];
  if (!file) return;
  if (!window.confirm("Replace all current settings with the ones in this backup?\n\nPasswords and keys that aren't in the backup keep their current values.")) return;
  restoreButton.disabled = true;
  restoreResult.textContent = "Restoring…";
  restoreResult.className = "test-result";
  try {
    let backup;
    try {
      backup = JSON.parse(await file.text());
    } catch {
      throw new Error("That file isn't a Media Manager settings backup.");
    }
    await requestJSON("/api/restore", backup);
    await loadSettings();
    restoreResult.textContent = "Settings restored.";
    restoreResult.className = "test-result success";
    checkSavedSetup();
  } catch (error) {
    restoreResult.textContent = error.message;
    restoreResult.className = "test-result error";
  } finally {
    restoreButton.disabled = !restoreFile.files.length;
  }
});

// ---- Controls (pause, remove, search, …) ----
const ACTIONS = {
  pause: { label: "Pause" },
  resume: { label: "Resume" },
  search: { label: "Search now" },
  approve: { label: "Approve" },
  reject: {
    label: "Reject",
    danger: true,
    confirm: (title) => `Reject the request for “${title}” in Pulsarr?\n\nIt won't be sent to Radarr or Sonarr.`,
  },
  retry_import: { label: "Retry import" },
  plex_scan: { label: () => `Scan ${mediaServer}` },
  remove_retry: {
    label: "Remove & find another",
    confirm: (title) => `Remove “${title}” and look for a different release?\n\nIt's removed from Radarr/Sonarr and qBittorrent (with its downloaded data) and this release is blocked so it isn't grabbed again.`,
  },
  remove: {
    label: "Remove",
    danger: true,
    confirm: (title) => `Remove “${title}” without searching again?\n\nIt's removed from Radarr/Sonarr and qBittorrent (with its downloaded data) and this release is blocked. Nothing new is searched for until Radarr/Sonarr's next search.`,
  },
};
let toastTimer = null;

function showToast(message, ok) {
  const toast = document.querySelector("#toast");
  toast.textContent = message;
  toast.className = "toast " + (ok ? "success" : "error");
  toast.hidden = false;
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => { toast.hidden = true; }, ok ? 5000 : 9000);
}

function refreshLists() {
  if (activePage === "dashboard") loadDashboard();
  if (activePage === "downloads") loadDownloads();
}

function actionBar(item) {
  const names = (item.actions || []).filter((name) => ACTIONS[name]);
  if (!names.length) return null;
  const bar = document.createElement("div");
  bar.className = "item-actions";
  for (const name of names) {
    const action = ACTIONS[name];
    const text = typeof action.label === "function" ? action.label() : action.label;
    const button = createTextElement("button", "item-action" + (action.danger ? " danger" : ""), text);
    button.type = "button";
    button.addEventListener("click", async () => {
      const title = item.title || item.release || "this download";
      if (action.confirm && !window.confirm(action.confirm(title))) return;
      for (const other of bar.querySelectorAll("button")) other.disabled = true;
      button.textContent = "Working…";
      try {
        const response = await requestJSON("/api/action", { action: name, key: item.key });
        showToast(response.message, response.ok);
      } catch (error) {
        showToast(error.message, false);
      } finally {
        refreshLists();
      }
    });
    bar.append(button);
  }
  return bar;
}

// ---- Dashboard ----
const PIPELINE = [
  ["requested", "Requested", "Searching"],
  ["grabbed", "Grabbed", "Grabbed"],
  ["downloading", "Downloading", "Downloading"],
  ["checked", "Checked", "Being checked"],
  ["imported", "Imported", "Importing"],
  ["plex", "In Plex", "Adding to Plex"],
];

function pipelineStages(item, plexOn) {
  const states = item.kind === "request"
    ? { requested: item.level === "warning" ? "warning" : "current" }
    : { requested: "done", ...item.stages };
  return PIPELINE.filter(([key]) => key !== "plex" || plexOn)
    .map(([key, label, doing]) => ({
      key,
      label: stageLabel(key, label),
      doing: key === "plex" ? `Adding to ${mediaServer}` : doing,
      state: states[key] || "todo",
    }));
}

function dashRow(item, plexOn) {
  const row = document.createElement("article");
  row.className = "dash-row level-" + item.level;
  const stages = pipelineStages(item, plexOn);
  const currentIndex = stages.findIndex((stage) => !["done", "skip"].includes(stage.state));
  const current = currentIndex >= 0 ? stages[currentIndex] : stages[stages.length - 1];

  const top = document.createElement("div");
  top.className = "dash-row-top";
  const titles = document.createElement("div");
  titles.className = "dash-row-title";
  const title = createTextElement("strong", "", item.title || item.release || "Unknown");
  if (item.episodes && item.episodes.length) {
    const episodes = item.episode_count > 3 ? `${item.episode_count} episodes` : item.episodes.join(", ");
    title.append(" ", createTextElement("span", "download-episodes", episodes));
  }
  titles.append(title);
  const meta = [item.requested_by && `Requested by ${item.requested_by}`, item.app, item.quality].filter(Boolean).join(" · ");
  if (meta) titles.append(createTextElement("small", "dash-row-meta", meta));

  const now = document.createElement("div");
  now.className = "dash-row-now";
  let headline = current.doing;
  let detail = `Step ${Math.min(currentIndex >= 0 ? currentIndex + 1 : stages.length, stages.length)} of ${stages.length}`;
  if (current.key === "downloading" && item.kind !== "request") {
    headline = `Downloading ${Math.floor((item.progress || 0) * 100)}%`;
    detail = [formatEta(item.eta), item.speed ? `${formatBytes(item.speed)}/s` : ""].filter(Boolean).join(" · ") || detail;
  }
  if (item.kind === "request") {
    headline = item.headline || "Searching";
    detail = item.requested_at ? `since ${clockTime(item.requested_at)}` : detail;
  }
  if (current.state === "error") headline = `${current.label}: problem`;
  now.append(createTextElement("strong", "", headline), createTextElement("small", "", detail));
  top.append(titles, now);
  row.append(top);

  const track = document.createElement("ol");
  track.className = "dash-steps";
  track.style.gridTemplateColumns = `repeat(${stages.length}, minmax(0, 1fr))`;
  for (const stage of stages) {
    const step = document.createElement("li");
    step.className = "dash-step dash-step-" + stage.state;
    step.title = `${stage.label}: ${stage.state === "todo" ? "not yet" : stage.state}`;
    const fill = document.createElement("span");
    if (stage.state === "current") {
      const fraction = stage.key === "downloading" ? Math.max(0.04, item.progress || 0) : 0.5;
      fill.style.width = `${Math.round(fraction * 100)}%`;
    } else if (stage.key === "downloading" && item.kind !== "request" && ["warning", "error"].includes(stage.state)) {
      // A stalled or failing download: keep the colour, but fill only as far as it got.
      step.classList.add("dash-step-partial");
      fill.style.width = `${Math.round(Math.max(0.04, item.progress || 0) * 100)}%`;
    }
    step.append(fill, createTextElement("small", "", stage.label));
    track.append(step);
  }
  row.append(track);

  if (item.kind === "request" || ["warning", "error", "waiting"].includes(item.level)) {
    row.append(createTextElement("p", "dash-row-status", item.status));
  }
  for (const message of item.messages || []) row.append(createTextElement("small", "download-message", message));
  const actions = actionBar(item);
  if (actions) row.append(actions);
  return row;
}

function dashReadyRow(item) {
  const row = document.createElement("article");
  row.className = "dash-ready-row level-" + item.level;
  const title = createTextElement("strong", "", item.title || item.release || "Unknown");
  if (item.episodes && item.episodes.length) {
    const episodes = item.episode_count > 3 ? `${item.episode_count} episodes` : item.episodes.join(", ");
    title.append(" ", createTextElement("span", "download-episodes", episodes));
  }
  const timeline = item.timeline || {};
  const when = timeline.plex ? `Ready to watch · ${clockTime(timeline.plex)}`
    : timeline.imported ? `Imported · ${clockTime(timeline.imported)}`
      : item.level === "error" ? item.status : `Finished · ${clockTime(item.finished_at)}`;
  const side = createTextElement("small", "", [item.requested_by && `for ${item.requested_by}`, when].filter(Boolean).join(" · "));
  if (item.seeding) side.prepend(createTextElement("span", "dash-seed-tag" + (item.seeding.active ? " active" : ""), seedingText(item.seeding, true)));
  row.append(title, side);
  return row;
}

function dashSoonRow(item) {
  const row = document.createElement("article");
  row.className = "dash-ready-row dash-soon-row";
  row.append(createTextElement("strong", "", item.title),
    createTextElement("small", "", [item.requested_by && `for ${item.requested_by}`, item.app,
      item.since && `added ${clockTime(item.since)}`].filter(Boolean).join(" · ")));
  return row;
}

function setDashList(listId, cardId, items, render, emptyId) {
  const list = document.querySelector(listId);
  list.replaceChildren(...items.map(render));
  if (cardId) document.querySelector(cardId).hidden = !items.length;
  if (emptyId) document.querySelector(emptyId).hidden = items.length > 0;
}

async function loadDashboard() {
  if (activePage !== "dashboard") return;
  const sources = document.querySelector("#dash-sources");
  try {
    const data = await requestJSON("/api/dashboard");
    if (data.media_server) mediaServer = data.media_server;
    const plexOn = Boolean(data.plex);
    const items = data.items || [];
    const requests = (data.requests || []).map((item) => ({ ...item, kind: "request" }));
    const day = 24 * 60 * 60;
    const nowSeconds = Date.now() / 1000;

    const attention = [
      ...items.filter((item) => !item.finished && ["error", "warning"].includes(item.level)),
      ...items.filter((item) => item.finished && item.level === "error" && nowSeconds - item.finished_at < day),
      ...requests.filter((item) => item.level === "warning"),
    ];
    const progress = items.filter((item) => !item.finished && !["error", "warning"].includes(item.level));
    const waiting = requests.filter((item) => item.level !== "warning" && !item.coming_soon);
    const soon = requests.filter((item) => item.level !== "warning" && item.coming_soon);
    const ready = items.filter((item) => item.finished && item.level !== "error" && nowSeconds - item.finished_at < day)
      .sort((a, b) => b.finished_at - a.finished_at);

    setDashList("#dash-attention", "#dash-attention-card", attention, (item) => dashRow(item, plexOn));
    setDashList("#dash-progress", null, progress, (item) => dashRow(item, plexOn), "#dash-progress-empty");
    setDashList("#dash-requests", "#dash-requests-card", waiting, (item) => dashRow(item, plexOn));
    setDashList("#dash-soon", "#dash-soon-card", soon, dashSoonRow);
    setDashList("#dash-ready", "#dash-ready-card", ready, dashReadyRow);

    const indexerProblems = (data.indexers && data.indexers.failing) || [];
    document.querySelector("#dash-count-progress").textContent = progress.length;
    document.querySelector("#dash-count-requests").textContent = waiting.length;
    document.querySelector("#dash-count-attention").textContent = attention.length + indexerProblems.length;
    document.querySelector("#dash-count-ready").textContent = ready.length;
    document.querySelector(".dash-stat.attention").classList.toggle("has-problems", attention.length + indexerProblems.length > 0);

    const seedLine = document.querySelector("#dash-seeding");
    const seed = data.seeding || { count: 0 };
    seedLine.hidden = !seed.count;
    if (seed.count) {
      seedLine.textContent = [`Seeding ${seed.count} torrent${seed.count === 1 ? "" : "s"}`,
        seed.upload_speed ? `↑ ${formatBytes(seed.upload_speed)}/s` : "uploading nothing right now",
        seed.uploaded && `${formatBytes(seed.uploaded)} uploaded`].filter(Boolean).join(" · ");
    }

    document.querySelector("#dash-discs").replaceChildren(...(data.discs || []).map((job) => {
      const line = document.createElement("button");
      line.type = "button";
      line.className = "dash-indexers dash-disc" + (job.state === "failed" ? " failing" : "");
      const step = job.watched ? (job.kind === "rip" ? "MakeMKV is ripping" : "HandBrake is encoding")
        : { waiting: "Waiting to rip", ripping: "Ripping", ripped: "Waiting to encode", encoding: "Encoding",
          encoded: "Handing over", failed: "Disc rip failed" }[job.state] || job.state;
      const title = job.title + (job.year ? ` (${job.year})` : "");
      line.textContent = job.state === "failed"
        ? `${step}: ${title}. ${job.message || ""}`
        : [`Disc: ${step} ${title}`, `${Math.floor(job.progress || 0)}%`, formatEta(job.eta)].filter(Boolean).join(" · ");
      line.addEventListener("click", () => showPage("discs"));
      return line;
    }));

    const diskLine = document.querySelector("#dash-disk");
    const disks = data.disks || [];
    const minFree = Number(document.querySelector('[name="min_free_gb"]').value || 0) * 1024 ** 3;
    diskLine.hidden = !disks.length;
    diskLine.classList.toggle("failing", disks.some((disk) => minFree && disk.free < minFree));
    diskLine.textContent = "Free space: " + disks.map((disk) =>
      `${formatBytes(disk.free)} of ${formatBytes(disk.total)} (${disk.label})`).join(" · ");

    const indexers = document.querySelector("#dash-indexers");
    if (data.indexers) {
      const { total, failing } = data.indexers;
      indexers.hidden = false;
      indexers.className = "dash-indexers" + (failing.length ? " failing" : "");
      indexers.textContent = failing.length
        ? `Prowlarr: ${failing.length} of ${total} indexers failing (${failing.map((f) => f.reason ? `${f.name}: ${f.reason}` : f.name).join(", ")}). Radarr and Sonarr can't search ${failing.length >= total ? "anything" : "those"} until they recover. Media Manager tests them again every 15 minutes.`
        : `Prowlarr: all ${total} indexer${total === 1 ? "" : "s"} working.`;
    } else {
      indexers.hidden = true;
    }

    const problems = Object.values(data.sources || {})
      .filter((source) => !source.ok && source.configured !== false && source.message)
      .map((source) => source.message);
    sources.replaceChildren(...problems.map((text) => createTextElement("p", "downloads-source-error", text)));
    sources.hidden = !problems.length;
  } catch (error) {
    sources.hidden = false;
    sources.replaceChildren(createTextElement("p", "downloads-source-error", error.message));
  }
}

for (const stat of document.querySelectorAll("[data-dash-jump]")) {
  stat.addEventListener("click", () => {
    const card = document.querySelector("#" + stat.dataset.dashJump);
    if (card && !card.hidden) card.scrollIntoView({ behavior: "smooth", block: "start" });
  });
}

// Folders and Scanner dots: a live check of the saved settings.
// green = working, yellow ("warning") = set up but not connected,
// red ("problem") = not set up or a folder problem.
const setupChecks = [
  { test: "paths", dot: "#folders-nav-status", good: "Folders are readable and writable", failure: "problem" },
  { test: "clamav", dot: "#scanner-nav-status", good: "ClamAV is responding", failure: "warning" },
  { test: "radarr", dot: "#radarr-nav-status", good: "Connected to Radarr", failure: "warning" },
  { test: "sonarr", dot: "#sonarr-nav-status", good: "Connected to Sonarr", failure: "warning" },
  ...[
    ["qbittorrent", "qBittorrent"], ["transmission", "Transmission"], ["deluge", "Deluge"], ["sabnzbd", "SABnzbd"],
    ["nzbget", "NZBGet"], ["plex", "Plex"], ["jellyfin", "Jellyfin / Emby"], ["prowlarr", "Prowlarr"],
    ["pulsarr", "Pulsarr"], ["overseerr", "Overseerr / Jellyseerr"],
  ].map(([test, name]) => ({ test, dot: `#${test}-nav-status`, good: `Connected to ${name}`, failure: "warning", optional: true })),
];

// Apps VPN Guard has stopped, by container name; their sidebar dots say so straight away.
let vpnStoppedApps = [];
let vpnWatchSignature = null;

function stoppedByVpnGuard(check) {
  if (check.test === "paths") return false;
  const keys = check.test === "jellyfin" ? ["jellyfin", "emby"] : [check.test];
  return vpnStoppedApps.some((name) => keys.some((key) => name.toLowerCase().includes(key)));
}

function markStoppedApps() {
  for (const check of setupChecks) {
    const dot = document.querySelector(check.dot);
    if (stoppedByVpnGuard(check)) {
      dot.classList.remove("ready", "warning", "problem");
      dot.classList.add("stopped");
      dot.setAttribute("aria-label", "Stopped by VPN Guard");
      dot.title = "Stopped by VPN Guard";
    } else if (dot.classList.contains("stopped")) {
      dot.classList.remove("stopped");
      dot.setAttribute("aria-label", "Checking again");
      dot.title = "Checking again";
    }
  }
}

async function watchVpnForSidebar() {
  let status;
  try {
    status = (await requestJSON("/api/vpn/status")).status || {};
  } catch (error) {
    return;
  }
  showVpnDot(status);
  vpnStoppedApps = status.tripped ? (status.stopped_containers || []) : [];
  const signature = JSON.stringify([Boolean(status.tripped), vpnStoppedApps]);
  const changed = vpnWatchSignature !== null && signature !== vpnWatchSignature;
  vpnWatchSignature = signature;
  markStoppedApps();
  if (changed) checkSavedSetup();   // apps stopped or started: test the connections again now
}

window.setInterval(watchVpnForSidebar, 10000);

let setupCheckRunning = false;
let setupCheckAgain = false;

async function checkSavedSetup() {
  if (setupCheckRunning) {
    setupCheckAgain = true;
    return;
  }
  setupCheckRunning = true;
  try {
    do {
      setupCheckAgain = false;
      await runSetupChecks();
    } while (setupCheckAgain);
  } finally {
    setupCheckRunning = false;
  }
}

async function runSetupChecks() {
  for (const check of setupChecks) {
    const dot = document.querySelector(check.dot);
    let state = check.failure;
    let message = "";
    try {
      const response = await requestJSON("/api/test/" + check.test, {});
      if (response.ok) {
        const missingOptional = (response.details || []).some((item) => item.optional && !item.ok);
        state = missingOptional ? "warning" : "ready";
      } else if (response.configured === false) state = check.optional ? "" : "problem";
      message = response.details
        ? response.details.filter((item) => !item.ok).map((item) => item.message).join(" ")
        : response.message;
    } catch (error) {
      message = error.message;
    }
    dot.classList.remove("ready", "warning", "problem");
    if (state) dot.classList.add(state);
    const label = state === "ready" ? check.good : !state ? "Not set up (optional)" : message || "Check failed";
    dot.setAttribute("aria-label", label);
    dot.title = label;
    markStoppedApps();
  }
}

window.setInterval(checkSavedSetup, 60000);

// ---- Theme: Auto (follows the computer) → Light → Dark ----
const THEMES = { auto: "◐ Auto", light: "☀ Light", dark: "☾ Dark" };
const themeButton = document.querySelector("#theme-button");

function showTheme() {
  const pref = window.mediaManagerTheme ? window.mediaManagerTheme.get() : "auto";
  themeButton.textContent = THEMES[pref] || THEMES.auto;
  themeButton.setAttribute("aria-label", `Theme: ${pref}. Click to change.`);
}

themeButton.addEventListener("click", () => {
  if (!window.mediaManagerTheme) return;
  const order = ["auto", "light", "dark"];
  const next = order[(order.indexOf(window.mediaManagerTheme.get()) + 1) % order.length];
  window.mediaManagerTheme.set(next);
  showTheme();
});
showTheme();

for (const button of document.querySelectorAll("[data-go-page]")) {
  button.addEventListener("click", () => showPage(button.dataset.goPage));
}

showPage("dashboard");
loadSettings().then(checkSavedSetup);
watchVpnForSidebar();

// --- Discs ---------------------------------------------------------------

function clockText(seconds) {
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

function ripInProgress(data) {
  return data.jobs.find((job) => !job.watched && job.label === data.disc.label
    && ["waiting", "ripping"].includes(job.state));
}

function discStatusText(data) {
  const disc = data.disc;
  const ripping = ["ready", "ripping"].includes(disc.state) && ripInProgress(data);
  if (ripping) return `Ripping ${ripping.title}. Follow it below; the disc ejects when it's done.`;
  if (!data.enabled) return "Disc ripping is off. Turn it on under Disc ripping.";
  if (disc.state === "empty") return "No disc in the drive. Put one in and it's read automatically.";
  if (disc.state === "reading") return "Reading the disc. Blu-rays take a minute or two.";
  if (disc.state === "ready") return `${disc.titles.length} titles on the disc.` + (disc.message ? " " + disc.message : "");
  if (disc.state === "off") return "Starting…";
  if (disc.state === "watching") {
    return "MakeMKV's own automatic ripper is in charge. Put a disc in; its progress and any errors show below.";
  }
  return disc.message || "Checking the drive…";
}

function renderDiscMatches(results) {
  const box = document.querySelector("#disc-matches");
  box.replaceChildren();
  if (!results.length) {
    box.append(createTextElement("p", "disc-empty", "No matches yet. Search for the title below."));
    return;
  }
  for (const item of results) {
    const label = document.createElement("label");
    label.className = "vpn-container-choice disc-match";
    const input = document.createElement("input");
    input.type = "radio";
    input.name = "disc-match";
    input.value = item.key;
    input.checked = Boolean(discMatch && discMatch.key === item.key);
    input.addEventListener("change", () => chooseDiscMatch(item));
    const name = createTextElement("span", "", item.title + (item.year ? ` (${item.year})` : ""));
    const kind = createTextElement("small", "", (item.kind === "tv" ? "TV · Sonarr" : "Movie · Radarr")
      + (item.in_library ? " · in your library" : " · will be added"));
    label.append(input, name, kind);
    box.append(label);
  }
}

async function chooseDiscMatch(item) {
  discMatch = item;
  document.querySelector("#disc-tv").hidden = item.kind !== "tv";
  if ((item.kind === "movie" && discLookAlikes) || item.kind === "tv") {
    try {
      const data = await requestJSON("/api/discs/discdb", { match: item.key });
      discChecked = new Set(data.disc.pick || []);
      if (item.kind === "tv") {
        document.querySelector("#disc-season").value = data.disc.season ?? 1;
        document.querySelector("#disc-episode").value = data.disc.first_episode ?? 1;
      }
      renderDiscTitles(data.disc);
    } catch (error) { /* keep the current choice */ }
  }
}

function renderDiscTitles(disc) {
  discLookAlikes = disc.look_alikes || 0;
  const note = document.querySelector("#disc-note");
  const lines = [];
  if (disc.look_alikes) {
    lines.push(`This disc hides the movie among ${disc.look_alikes} look-alike titles. Only one plays the film in the right order.`);
  }
  if (disc.discdb) lines.push(disc.discdb);
  note.textContent = lines.join(" ");
  note.hidden = !lines.length;
  note.classList.toggle("disc-note-warning", Boolean(disc.look_alikes) && !discChecked.size);

  const body = document.querySelector("#disc-titles");
  body.replaceChildren();
  const longest = Math.max(0, ...disc.titles.map((t) => t.seconds));
  for (const title of disc.titles) {
    const row = document.createElement("tr");
    if (discChecked.has(title.index)) row.className = "disc-picked";
    const box = document.createElement("input");
    box.type = "checkbox";
    box.checked = discChecked.has(title.index);
    box.setAttribute("aria-label", `Rip title ${title.index}`);
    box.addEventListener("change", () => {
      if (box.checked) {
        if (!discMatch || discMatch.kind === "movie") discChecked.clear();
        discChecked.add(title.index);
      } else discChecked.delete(title.index);
      renderDiscTitles(disc);
    });
    const cell = document.createElement("td");
    cell.append(box);
    row.append(cell);
    for (const text of [String(title.index), clockText(title.seconds) + (title.seconds === longest ? " · longest" : ""),
      title.size_text, String(title.chapters), title.playlist, title.resolution]) {
      row.append(createTextElement("td", "", text || "—"));
    }
    body.append(row);
  }
}

function renderDiscJob(job) {
  const active = ["waiting", "ripping", "ripped", "encoding", "encoded"].includes(job.state);
  const level = { failed: "error", cancelled: "waiting", skipped: "waiting", done: "done" }[job.state] || "working";
  const card = document.createElement("article");
  card.className = "download-card level-" + level;
  const head = document.createElement("div");
  head.className = "download-head";
  const titles = document.createElement("div");
  titles.className = "download-titles";
  titles.append(createTextElement("strong", "download-title", job.title + (job.year ? ` (${job.year})` : "")));
  const kind = job.watched ? (job.kind === "rip" ? "MakeMKV auto rip" : "HandBrake auto encode")
    : job.kind === "tv" ? `${job.count} episodes` : "Movie";
  const what = [kind, job.label, formattedDate(new Date(job.created * 1000))].filter(Boolean).join(" · ");
  titles.append(createTextElement("small", "download-meta", what));
  if (job.message) titles.append(createTextElement("small", "download-meta disc-job-message", job.message));
  head.append(titles);
  const button = document.createElement("button");
  button.type = "button";
  button.className = "button button-quiet";
  button.textContent = active ? "Cancel" : "Remove";
  button.addEventListener("click", async () => {
    if (active && !window.confirm(`Cancel ${job.title}? Anything already ripped stays in the rips folder.`)) return;
    try {
      showToast((await requestJSON("/api/discs/cancel", { job: job.id })).message, true);
      loadDiscs();
    } catch (error) { showToast(error.message, false); }
  });
  if (!job.watched) head.append(button);
  card.append(head);
  if (active) {
    const bar = document.createElement("div");
    bar.className = "download-bar";
    const fill = document.createElement("span");
    fill.style.width = `${job.progress || 0}%`;
    bar.append(fill);
    card.append(bar);
    card.append(createTextElement("small", "download-numbers",
      [`${Math.floor(job.progress || 0)}%`, formatEta(job.eta)].filter(Boolean).join(" · ")));
  }
  return card;
}

async function loadDiscs() {
  if (activePage !== "discs") return;
  try {
    const data = await requestJSON("/api/discs");
    const disc = data.disc;
    document.querySelector("#disc-heading").textContent = ["ready", "reading", "ripping"].includes(disc.state)
      ? (disc.label || "Disc") : (disc.drive_name || "Disc drive");
    document.querySelector("#disc-status").textContent = discStatusText(data);
    const dot = document.querySelector("#discs-nav-status");
    dot.className = "nav-status" + (disc.state === "ready" ? " vpn-waiting"
      : ["error", "unavailable", "no-drive"].includes(disc.state) ? " vpn-warning" : "");

    const busy = Boolean(ripInProgress(data));
    document.querySelector("#disc-panel").hidden = disc.state !== "ready" || busy;
    document.querySelector("#disc-reread").hidden = disc.state === "watching" || busy;
    document.querySelector("#disc-eject").hidden = busy;
    const note = document.querySelector("#disc-note");
    const sig = [disc.state, disc.label, disc.titles.length].join("|");
    if (disc.state === "ready" && sig !== discSignature) {
      discSignature = sig;
      discResults = disc.suggestions || [];
      discMatch = discResults[0] || null;
      discChecked = new Set(disc.pick || []);
      document.querySelector("#disc-kind").value = disc.kind || "movie";
      document.querySelector("#disc-term").value = disc.search || "";
      document.querySelector("#disc-season").value = disc.season ?? 1;
      document.querySelector("#disc-episode").value = disc.first_episode ?? 1;
      document.querySelector("#disc-tv").hidden = !(discMatch ? discMatch.kind === "tv" : disc.kind === "tv");
      document.querySelector("#disc-rip-result").textContent = "";
      renderDiscMatches(discResults);
      renderDiscTitles(disc);
    } else if (disc.state === "ready" && (disc.discdb || "") !== (note.dataset.discdb || "")) {
      if (!discChecked.size) discChecked = new Set(disc.pick || []);
      renderDiscTitles(disc);
    }
    note.dataset.discdb = disc.discdb || "";
    if (disc.state !== "ready") discSignature = "";

    document.querySelector("#disc-jobs").replaceChildren(...data.jobs.map(renderDiscJob));
    document.querySelector("#disc-jobs-heading").hidden = !data.jobs.length;
  } catch (error) {
    document.querySelector("#disc-status").textContent = error.message;
  }
}

document.querySelector("#disc-search").addEventListener("click", async () => {
  const button = document.querySelector("#disc-search");
  button.disabled = true;
  try {
    const data = await requestJSON("/api/discs/search", {
      term: document.querySelector("#disc-term").value, kind: document.querySelector("#disc-kind").value,
    });
    discResults = data.results;
    discMatch = null;
    renderDiscMatches(discResults);
    if (!discResults.length) showToast("Nothing found. Try fewer words.", false);
  } catch (error) {
    showToast(error.message, false);
  } finally {
    button.disabled = false;
  }
});

document.querySelector("#disc-term").addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    document.querySelector("#disc-search").click();
  }
});

document.querySelector("#disc-rip").addEventListener("click", async () => {
  const result = document.querySelector("#disc-rip-result");
  if (!discMatch) {
    setResult(result, "Choose what this disc is first.", "error");
    return;
  }
  const button = document.querySelector("#disc-rip");
  button.disabled = true;
  setResult(result, "Starting…");
  try {
    const data = await requestJSON("/api/discs/rip", {
      match: discMatch.key, titles: Array.from(discChecked).sort((a, b) => a - b),
      season: Number(document.querySelector("#disc-season").value),
      episode: Number(document.querySelector("#disc-episode").value),
    });
    setResult(result, data.message, "success");
    loadDiscs();
  } catch (error) {
    setResult(result, error.message, "error");
  } finally {
    button.disabled = false;
  }
});

for (const [id, url] of [["#disc-reread", "/api/discs/reread"], ["#disc-eject", "/api/discs/eject"]]) {
  document.querySelector(id).addEventListener("click", async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      showToast((await requestJSON(url, {})).message, true);
      discSignature = "";
      loadDiscs();
    } catch (error) {
      showToast(error.message, false);
    } finally {
      button.disabled = false;
    }
  });
}

// ---- Set up apps: automatic or manual ----
let autoSetupPlan = null;
let autoSetupBusy = false;

function showSetupMode() {
  const mode = sidebarSettings.setup_mode || "manual";
  for (const input of form.querySelectorAll('[name="setup_mode_choice"]')) input.checked = input.value === mode;
  document.querySelector("#auto-setup-card").hidden = mode !== "auto";
  document.querySelector("#manual-setup-card").hidden = mode !== "manual";
  if (mode === "auto" && !autoSetupPlan && !autoSetupBusy) scanSetup();
}

for (const input of form.querySelectorAll('[name="setup_mode_choice"]')) {
  input.addEventListener("change", async () => {
    const result = document.querySelector("#setup-mode-result");
    setResult(result, "Saving…");
    try {
      const response = await requestJSON("/api/config", { setup_mode: input.value });
      sidebarSettings = Object.assign({}, sidebarSettings, { setup_mode: response.settings.setup_mode });
      setResult(result, input.value === "auto" ? "Automatic setup is on." : "Manual setup is on. The app pages are back in the sidebar.", "success");
      arrangeSidebar();
      showSetupMode();
    } catch (error) {
      setResult(result, error.message, "error");
      showSetupMode();
    }
  });
}

function autoSetupExtras() {
  const value = (name) => form.elements[name].value.trim();
  return {
    qbittorrent_username: value("auto_qbit_username"),
    qbittorrent_password: value("auto_qbit_password"),
    pulsarr_api_key: value("auto_pulsarr_key"),
  };
}

const SETUP_STATES = {
  ok: ["✓", "Done"], change: ["→", "Will change"], manual: ["!", "Needs you"], error: ["✕", "Problem"], skip: ["–", "Skipped"],
};

function renderSetupPlan(plan, results = []) {
  autoSetupPlan = plan;
  const list = document.querySelector("#auto-setup-list");
  list.replaceChildren();
  const pill = document.querySelector("#auto-setup-pill");
  const status = document.querySelector("#auto-setup-nav-status");
  if (!plan.ok) {
    pill.textContent = "Can't scan";
    pill.classList.remove("saved");
    status.className = "nav-status problem";
    const note = document.createElement("p");
    note.className = "auto-setup-empty";
    note.textContent = plan.message;
    list.append(note);
    document.querySelector("#auto-setup-apply").disabled = true;
    return;
  }
  const failed = new Map(results.filter((r) => !r.ok).map((r) => [r.id, r.message]));
  let group = "";
  for (const item of plan.items) {
    if (item.group !== group) {
      group = item.group;
      const heading = document.createElement("h3");
      heading.className = "auto-setup-group";
      heading.textContent = group;
      list.append(heading);
    }
    const row = document.createElement("label");
    row.className = `auto-setup-item ${item.state}`;
    const mark = document.createElement("span");
    mark.className = "auto-setup-mark";
    if (item.state === "change") {
      const box = document.createElement("input");
      box.type = "checkbox";
      box.checked = true;
      box.dataset.setupItem = item.id;
      box.addEventListener("change", updateApplyButton);
      mark.append(box);
    } else {
      mark.textContent = SETUP_STATES[item.state][0];
      mark.setAttribute("aria-label", SETUP_STATES[item.state][1]);
    }
    const text = document.createElement("span");
    const title = document.createElement("strong");
    title.textContent = item.title;
    const detail = document.createElement("small");
    detail.textContent = failed.has(item.id) ? `${item.detail} Last try: ${failed.get(item.id)}` : item.detail;
    text.append(title, detail);
    row.append(mark, text);
    list.append(row);
  }
  const needs = (id) => plan.items.some((item) => item.id === id && item.state === "manual");
  document.querySelector("#auto-setup-qbit").hidden = !needs("connect:qbittorrent") && !form.elements.auto_qbit_password.value;
  document.querySelector("#auto-setup-pulsarr").hidden = !needs("connect:pulsarr") && !form.elements.auto_pulsarr_key.value;
  const { change = 0, manual = 0, error = 0 } = plan.counts || {};
  pill.textContent = change ? `${change} to change` : (manual + error ? `${manual + error} need you` : "All set");
  pill.classList.toggle("saved", !change && !manual && !error);
  status.className = "nav-status " + (error ? "problem" : (change || manual ? "warning" : "ready"));
  status.setAttribute("aria-label", pill.textContent);
  updateApplyButton();
}

function updateApplyButton() {
  const ticked = document.querySelectorAll("[data-setup-item]:checked").length;
  const button = document.querySelector("#auto-setup-apply");
  button.disabled = autoSetupBusy || ticked === 0;
  button.textContent = ticked ? `Apply ${ticked} change${ticked === 1 ? "" : "s"}` : "Apply";
}

async function scanSetup() {
  const result = document.querySelector("#auto-setup-result");
  autoSetupBusy = true;
  updateApplyButton();
  setResult(result, "Looking at your apps…");
  try {
    renderSetupPlan(await requestJSON("/api/autosetup", autoSetupExtras()));
    setResult(result, "");
  } catch (error) {
    setResult(result, error.message, "error");
  } finally {
    autoSetupBusy = false;
    updateApplyButton();
  }
}

document.querySelector("#auto-setup-scan").addEventListener("click", scanSetup);

document.querySelector("#auto-setup-apply").addEventListener("click", async () => {
  const chosen = Array.from(document.querySelectorAll("[data-setup-item]:checked")).map((box) => box.dataset.setupItem);
  const result = document.querySelector("#auto-setup-result");
  autoSetupBusy = true;
  updateApplyButton();
  setResult(result, "Setting things up…");
  try {
    const response = await requestJSON("/api/autosetup", Object.assign(autoSetupExtras(), { apply: chosen }));
    const results = response.results || [];
    renderSetupPlan(response, results);
    const failed = results.filter((r) => !r.ok).length;
    setResult(result, failed ? `${results.length - failed} done, ${failed} didn't work (see below).` : `Done: ${results.length} change${results.length === 1 ? "" : "s"} made.`,
      failed ? "error" : "success");
    form.elements.auto_qbit_password.value = "";
    form.elements.auto_pulsarr_key.value = "";
    await loadSettings();
  } catch (error) {
    setResult(result, error.message, "error");
  } finally {
    autoSetupBusy = false;
    updateApplyButton();
  }
});
