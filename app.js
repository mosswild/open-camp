(() => {
  "use strict";

  const STORAGE_KEYS = {
    playlists: "opencamp_playlists_v1",
    hidden: "opencamp_hidden_v1",
    serverUrl: "opencamp_server_url_v1",
    lastSyncedAt: "opencamp_last_synced_v1",
    theme: "opencamp_theme_v1",
  };

  const PRESETS = {
    vlog: ["CC0", "CC BY", "CC BY-NC", "Royalty-Free"],
    monetize: ["CC0", "CC BY", "Royalty-Free"],
    all: ["CC0", "CC BY", "CC BY-NC", "CC BY-SA", "CC BY-ND", "CC BY-NC-SA", "CC BY-NC-ND", "Royalty-Free"],
  };

  const LICENSE_RANK = {
    "CC0": 1,
    "CC BY": 2,
    "CC BY-SA": 3,
    "CC BY-ND": 4,
    "CC BY-NC": 5,
    "CC BY-NC-SA": 6,
    "CC BY-NC-ND": 7,
    "Royalty-Free": 8,
  };

  const LICENSE_TOOLTIPS = {
    "CC0": "Public Domain (CC0): Free for monetized & non-monetized YouTube videos. No credit required (though always appreciated).",
    "CC BY": "Attribution (CC BY): Safe for monetized & non-monetized YouTube videos. Credit the artist in your description (use Copy Credit).",
    "CC BY-SA": "Attribution-ShareAlike (CC BY-SA): Safe for monetized YouTube videos with credit, but your video must also be shared under CC BY-SA.",
    "CC BY-ND": "Attribution-NoDerivatives (CC BY-ND): Caution for YouTube — syncing music to video is generally considered a derivative work unless the artist permits it.",
    "CC BY-NC": "Attribution-NonCommercial (CC BY-NC): Safe for non-monetized YouTube videos with credit. Do not monetize (no AdSense or sponsorships).",
    "CC BY-NC-SA": "Attribution-NonCommercial-ShareAlike (CC BY-NC-SA): Non-monetized YouTube videos only, with credit, and your video must also be shared under CC BY-NC-SA.",
    "CC BY-NC-ND": "Attribution-NonCommercial-NoDerivatives (CC BY-NC-ND): Non-monetized only, and syncing to video is generally restricted as a derivative work.",
    "Royalty-Free": "Royalty-Free / DMCA-Safe: Artist declares this safe for YouTube & streams. Check the Bandcamp page for any specific credit or monetization notes.",
  };

  function getLicenseTooltip(licenseType) {
    return LICENSE_TOOLTIPS[licenseType] || `${licenseType}: Check the Bandcamp page for license terms.`;
  }

  function formatIsoDate(isoStr) {
    if (!isoStr) return "";
    const d = new Date(isoStr);
    if (Number.isNaN(d.getTime())) return String(isoStr).slice(0, 10);
    return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
  }

  function buildAlbumInfoHtml(album) {
    const sourceMap = {
      "cc-bc": "cc-bc Dataset",
      ccbc: "cc-bc Dataset",
      musicbrainz: "MusicBrainz CC",
      bandcamp: "Bandcamp",
    };
    const rawSource = (album.source || "bandcamp").toLowerCase();
    const sourceLabel = sourceMap[rawSource] || album.source || "Bandcamp";
    const enrichNote = album.enriched === false ? " · unenriched" : "";
    const ingested = formatIsoDate(album.scraped_at) || "Unknown";
    const released = album.release_date ? formatIsoDate(album.release_date) : "";
    const trackCount = Array.isArray(album.tracks) ? album.tracks.length : 0;

    const rows = [
      `<div><span class="info-k">Ingested:</span> ${escapeHtml(ingested)}</div>`,
      `<div><span class="info-k">Source:</span> ${escapeHtml(sourceLabel)}${escapeHtml(enrichNote)}</div>`,
    ];
    if (released) {
      rows.push(`<div><span class="info-k">Released:</span> ${escapeHtml(released)}</div>`);
    }
    if (album.title) {
      rows.push(`<div><span class="info-k">Album:</span> ${escapeHtml(album.title)}${trackCount > 1 ? ` (${trackCount} tracks)` : ""}</div>`);
    }
    if (album.custom_credit_note) {
      rows.push(`<div><span class="info-k">Note:</span> ${escapeHtml(album.custom_credit_note)}</div>`);
    }

    return `<span class="card-info-wrap"><button type="button" class="card-info-btn" aria-label="Track &amp; album info">i</button><span class="card-info-popover" role="tooltip">${rows.join("")}</span></span>`;
  }

  const BATCH_SIZE = 48;

  const state = {
    catalog: [],
    filtered: [],
    renderedCount: 0,
    studioMode: false,
    filters: {
      q: "",
      preset: "vlog",
      licenses: new Set(PRESETS.vlog),
      duration: "any",
      includeTags: new Set(),
      excludeTags: new Set(),
      tagMode: "AND",
      nypOnly: false,
      stashedOnly: false,
      showHidden: false,
      hiddenOnly: false,
      sort: "recent",
    },
    shuffleOrder: new Map(),
    playlists: [],
    hiddenUrls: new Set(),
    activePlaylistFilter: "active",
    selectedPlaylistId: "default",
    pendingStashItem: null,
    activePlayerItem: null,
    keyboardIndex: -1,
  };

  // --- DOM Refs ---
  const $ = (id) => document.getElementById(id);
  const els = {
    modeBadge: $("modeBadge"),
    navDiscoverBtn: $("navDiscoverBtn"),
    openPlaylistsBtn: $("openPlaylistsBtn"),
    openSettingsBtn: $("openSettingsBtn"),
    discoverView: $("discoverView"),
    playlistsView: $("playlistsView"),
    stashCountBadge: $("stashCountBadge"),
    searchInput: $("searchInput"),
    mobileFilterToggle: $("mobileFilterToggle"),
    activeFilterCount: $("activeFilterCount"),
    filterDeck: $("filterDeck"),
    sortSelect: $("sortSelect"),
    reshuffleBtn: $("reshuffleBtn"),
    licenseCheckboxes: $("licenseCheckboxes"),
    nypOnlyToggle: $("nypOnlyToggle"),
    stashedOnlyToggle: $("stashedOnlyToggle"),
    showHiddenToggle: $("showHiddenToggle"),
    tagModeToggle: $("tagModeToggle"),
    clearFiltersBtn: $("clearFiltersBtn"),
    activeTagsBar: $("activeTagsBar"),
    popularTagsBar: $("popularTagsBar"),
    resultsSummary: $("resultsSummary"),
    catalogGrid: $("catalogGrid"),
    loadMoreWrap: $("loadMoreWrap"),
    loadMoreBtn: $("loadMoreBtn"),
    bottomPlayer: $("bottomPlayer"),
    playerCover: $("playerCover"),
    playerTitle: $("playerTitle"),
    playerLicense: $("playerLicense"),
    playerArtist: $("playerArtist"),
    playerEmbedWrap: $("playerEmbedWrap"),
    playerStashBtn: $("playerStashBtn"),
    playerBandcampLink: $("playerBandcampLink"),
    playerCloseBtn: $("playerCloseBtn"),
    stashDialog: $("stashDialog"),
    stashItemSummary: $("stashItemSummary"),
    stashPlaylistChecks: $("stashPlaylistChecks"),
    newPlaylistInlineInput: $("newPlaylistInlineInput"),
    createPlaylistInlineBtn: $("createPlaylistInlineBtn"),
    stashNoteInput: $("stashNoteInput"),
    stashSaveBtn: $("stashSaveBtn"),
    newPlaylistInput: $("newPlaylistInput"),
    createPlaylistBtn: $("createPlaylistBtn"),
    playlistsList: $("playlistsList"),
    playlistDetailHeader: $("playlistDetailHeader"),
    playlistItemsContainer: $("playlistItemsContainer"),
    playlistCreditsBox: $("playlistCreditsBox"),
    creditsPreviewText: $("creditsPreviewText"),
    copyAllCreditsBtn: $("copyAllCreditsBtn"),
    exportPlaylistsBtn: $("exportPlaylistsBtn"),
    importPlaylistsInput: $("importPlaylistsInput"),
    homeServerUrlInput: $("homeServerUrlInput"),
    saveServerUrlBtn: $("saveServerUrlBtn"),
    syncHomeServerBtn: $("syncHomeServerBtn"),
    openHomeServerBtn: $("openHomeServerBtn"),
    lastSyncedLabel: $("lastSyncedLabel"),
    settingsDialog: $("settingsDialog"),
    settingsTabGeneral: $("settingsTabGeneral"),
    settingsTabBackup: $("settingsTabBackup"),
    settingsTabScraper: $("settingsTabScraper"),
    settingsModeLabel: $("settingsModeLabel"),
    settingsHiddenCount: $("settingsHiddenCount"),
    filterHiddenBtn: $("filterHiddenBtn"),
    clearHiddenBtn: $("clearHiddenBtn"),
    scraperPublicNotice: $("scraperPublicNotice"),
    scraperStudioControls: $("scraperStudioControls"),
    studioUrlInput: $("studioUrlInput"),
    studioIndexUrlBtn: $("studioIndexUrlBtn"),
    studioImportPlBtn: $("studioImportPlBtn"),
    studioAddJobBtn: $("studioAddJobBtn"),
    studioJobsList: $("studioJobsList"),
    studioJobForm: $("studioJobForm"),
    studioJobIdInput: $("studioJobIdInput"),
    studioJobNameInput: $("studioJobNameInput"),
    studioJobSourceSelect: $("studioJobSourceSelect"),
    studioJobTagsInput: $("studioJobTagsInput"),
    studioJobLimitInput: $("studioJobLimitInput"),
    studioJobIntervalInput: $("studioJobIntervalInput"),
    studioJobTimeInput: $("studioJobTimeInput"),
    studioJobEnabledToggle: $("studioJobEnabledToggle"),
    studioJobAutoPushToggle: $("studioJobAutoPushToggle"),
    studioJobCancelBtn: $("studioJobCancelBtn"),
    studioStopBtn: $("studioStopBtn"),
    studioPushBtn: $("studioPushBtn"),
    studioStatusText: $("studioStatusText"),
    toast: $("toast"),
  };

  // --- Utilities ---
  function showToast(msg) {
    els.toast.textContent = msg;
    els.toast.hidden = false;
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => {
      els.toast.hidden = true;
    }, 2600);
  }

  function formatDuration(sec) {
    if (!Number.isFinite(sec) || sec <= 0) return "";
    const total = Math.round(sec);
    const m = Math.floor(total / 60);
    const s = total % 60;
    return `${m}:${String(s).padStart(2, "0")}`;
  }

  function licenseBadgeClass(licType) {
    const t = (licType || "").toUpperCase();
    if (t === "CC0") return "lic-cc0";
    if (t === "CC BY") return "lic-ccby";
    if (t === "CC BY-SA") return "lic-ccbysa";
    if (t === "CC BY-NC") return "lic-ccbync";
    if (t === "CC BY-NC-SA") return "lic-ccbyncsa";
    return "lic-nd";
  }

  function formatPrice(minPrice) {
    if (minPrice === 0 || minPrice === 0.0) return "$0 / NYP";
    if (typeof minPrice === "number" && Number.isFinite(minPrice)) return `$${minPrice.toFixed(2)}+`;
    return "";
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }

  async function copyText(text, successMsg = "Copied to clipboard") {
    try {
      await navigator.clipboard.writeText(text);
      showToast(successMsg);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
      showToast(successMsg);
    }
  }

  function buildTasLCredit(item) {
    const title = item.trackTitle || item.albumTitle || "Untitled";
    const artist = item.artist || "Unknown Artist";
    const url = item.trackUrl || item.albumUrl || "";
    const licType = item.licenseType || "CC BY";
    const licVer = item.licenseVersion || (licType === "CC0" ? "1.0" : "4.0");
    const licUrl = item.licenseUrl || "";

    if (licType.toUpperCase() === "CC0") {
      return `Music: "${title}" by ${artist} (${url}) — CC0 / Public Domain (No attribution required).`;
    }

    let line = `Music: "${title}" by ${artist} (${url}) — Licensed under ${licType} ${licVer} (${licUrl}).`;
    if (item.edited !== false) {
      line += " Edited/trimmed for video.";
    }
    if (licType.toUpperCase().includes("-SA")) {
      line += ` This video is shared under ${licType} ${licVer}.`;
    }
    if (item.customCreditNote) {
      line += ` (${item.customCreditNote})`;
    }
    return line;
  }

  // --- Storage & Playlists ---
  function loadPlaylists() {
    let parsed = [];
    try {
      const raw = localStorage.getItem(STORAGE_KEYS.playlists);
      if (raw) parsed = JSON.parse(raw);
    } catch {
      parsed = [];
    }
    if (!Array.isArray(parsed)) parsed = [];
    if (!parsed.some((p) => p.id === "default")) {
      parsed.unshift({
        id: "default",
        name: "General Stash",
        isPinned: true,
        isArchived: false,
        bandcampUrl: "",
        updatedAt: new Date().toISOString(),
        tracks: [],
      });
    }
    state.playlists = parsed;
  }

  function savePlaylists() {
    localStorage.setItem(STORAGE_KEYS.playlists, JSON.stringify(state.playlists));
    updateStashBadge();
  }

  function loadHidden() {
    try {
      const raw = localStorage.getItem(STORAGE_KEYS.hidden);
      if (raw) state.hiddenUrls = new Set(JSON.parse(raw));
    } catch {
      state.hiddenUrls = new Set();
    }
  }

  function saveHidden() {
    localStorage.setItem(STORAGE_KEYS.hidden, JSON.stringify([...state.hiddenUrls]));
  }

  function itemKey(item) {
    return `${item.albumUrl}::${item.itemType === "track" ? item.trackTitle : "__ALBUM__"}`;
  }

  function artistKey(artist) {
    const clean = (artist || "").trim().toLowerCase();
    return clean ? `artist::${clean}` : "";
  }

  function isAlbumStashed(albumUrl) {
    return state.playlists.some((pl) => pl.tracks.some((t) => t.albumUrl === albumUrl));
  }

  function getUsageInfo(albumUrl, trackTitle = null) {
    const names = [];
    for (const pl of state.playlists) {
      const matched = pl.tracks.some((t) => {
        if (!t.usedInCut || t.albumUrl !== albumUrl) return false;
        if (trackTitle === null) return true;
        return t.itemType === "album" || t.trackTitle === trackTitle;
      });
      if (matched) names.push(pl.name);
    }
    return { count: names.length, names };
  }

  function updateStashBadge() {
    const activeCount = state.playlists.filter((pl) => !pl.isArchived).length;
    els.stashCountBadge.textContent = String(activeCount);
  }

  function createPlaylist(name) {
    const clean = name.trim();
    if (!clean) return null;
    const existing = state.playlists.find((p) => p.name.toLowerCase() === clean.toLowerCase());
    if (existing) return existing;
    const pl = {
      id: `pl_${crypto.randomUUID ? crypto.randomUUID().slice(0, 8) : Date.now()}`,
      name: clean,
      isPinned: false,
      isArchived: false,
      bandcampUrl: "",
      updatedAt: new Date().toISOString(),
      tracks: [],
    };
    state.playlists.push(pl);
    savePlaylists();
    return pl;
  }

  function addItemToPlaylist(pl, item) {
    const k = itemKey(item);
    const existing = pl.tracks.find((t) => itemKey(t) === k);
    if (existing) {
      if (item.note !== undefined) existing.note = item.note;
      existing.updatedAt = new Date().toISOString();
    } else {
      pl.tracks.push({
        itemType: item.itemType,
        albumUrl: item.albumUrl,
        albumTitle: item.albumTitle,
        trackTitle: item.trackTitle || "",
        trackUrl: item.trackUrl || item.albumUrl,
        artist: item.artist,
        licenseType: item.licenseType,
        licenseVersion: item.licenseVersion || "",
        licenseUrl: item.licenseUrl || "",
        customCreditNote: item.customCreditNote || "",
        note: item.note || "",
        usedInCut: false,
        timestamp: "",
        edited: true,
        addedAt: new Date().toISOString(),
        updatedAt: new Date().toISOString(),
      });
    }
    pl.updatedAt = new Date().toISOString();
  }

  // --- Dialog Light-Dismiss Fallback (Safari / older browsers) ---
  function setupDialogFallbacks() {
    for (const dlg of document.querySelectorAll("dialog")) {
      dlg.addEventListener("close", () => {
        dlg.returnValue = "";
      });
      if (!("closedBy" in HTMLDialogElement.prototype) && dlg.getAttribute("closedby") === "any") {
        let pressedOutside = false;
        const isOutside = (e) => {
          const r = dlg.getBoundingClientRect();
          return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
        };
        dlg.addEventListener("pointerdown", (e) => {
          pressedOutside = isOutside(e);
        });
        dlg.addEventListener("pointerup", (e) => {
          if (pressedOutside && isOutside(e)) dlg.close();
        });
      }
    }
    for (const btn of document.querySelectorAll("[data-close-dialog]")) {
      btn.addEventListener("click", () => {
        const target = $(btn.dataset.closeDialog);
        if (target && target.open) target.close();
      });
    }
  }

  // --- Filtering & Sorting ---
  function getMatchingTrackDurations(album) {
    const tracks = Array.isArray(album.tracks) ? album.tracks : [];
    return tracks.map((t) => Number(t.duration)).filter((d) => Number.isFinite(d) && d > 0);
  }

  function getFlattenedTracks() {
    const rows = [];
    for (const album of state.catalog) {
      const tracks = Array.isArray(album.tracks) && album.tracks.length > 0
        ? album.tracks
        : [{ title: album.title, track_url: album.album_url, duration: 0 }];
      for (let idx = 0; idx < tracks.length; idx++) {
        const tr = tracks[idx];
        const trackTitle = (tr.title || album.title || "Untitled").trim();
        const trackUrl = tr.track_url || album.album_url;
        const uniqueKey = (tr.track_url && tr.track_url !== album.album_url)
          ? tr.track_url
          : `${album.album_url}::${trackTitle}#${idx}`;
        rows.push({
          key: uniqueKey,
          album,
          track: tr,
          trackTitle,
          trackUrl,
          duration: Number(tr.duration) || 0,
        });
      }
    }
    return rows;
  }

  function isTrackStashed(albumUrl, trackTitle) {
    return state.playlists.some((pl) =>
      pl.tracks.some(
        (t) =>
          t.albumUrl === albumUrl &&
          (t.itemType === "album" || (t.trackTitle || "") === trackTitle)
      )
    );
  }

  function applyFilters({ syncHash = true, preserveView = false } = {}) {
    const f = state.filters;
    const prevRendered = preserveView ? Math.max(BATCH_SIZE, state.renderedCount) : BATCH_SIZE;
    const prevScrollY = preserveView ? window.scrollY : 0;
    const q = f.q.trim().toLowerCase();
    const allTracks = getFlattenedTracks();

    const filtered = allTracks.filter((entry) => {
      const { album, trackTitle, duration } = entry;
      const aKey = artistKey(album.artist);
      const hidden =
        state.hiddenUrls.has(entry.key) ||
        state.hiddenUrls.has(album.album_url) ||
        (aKey && state.hiddenUrls.has(aKey));
      if (f.hiddenOnly) {
        if (!hidden) return false;
        if (q) {
          const hay = [trackTitle, album.title, album.artist, album.license_type, ...(album.tags || [])].join(" ").toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      }
      if (hidden && !f.showHidden) return false;

      if (f.licenses.size > 0 && !f.licenses.has(album.license_type)) {
        return false;
      }

      if (f.nypOnly && album.minimum_price !== 0) {
        return false;
      }

      if (f.stashedOnly && !isTrackStashed(album.album_url, trackTitle)) {
        return false;
      }

      if (f.duration !== "any") {
        if (!duration) return false;
        if (f.duration === "short" && !(duration < 120)) return false;
        if (f.duration === "medium" && !(duration >= 120 && duration <= 300)) return false;
        if (f.duration === "long" && !(duration > 300)) return false;
      }

      const albumTags = (album.tags || []).map((t) => t.toLowerCase());
      for (const ex of f.excludeTags) {
        if (albumTags.includes(ex)) return false;
      }
      if (f.includeTags.size > 0) {
        if (f.tagMode === "AND") {
          for (const inc of f.includeTags) {
            if (!albumTags.includes(inc)) return false;
          }
        } else {
          let anyMatch = false;
          for (const inc of f.includeTags) {
            if (albumTags.includes(inc)) {
              anyMatch = true;
              break;
            }
          }
          if (!anyMatch) return false;
        }
      }

      if (q) {
        const hay = [
          trackTitle,
          album.title,
          album.artist,
          album.license_type,
          ...(album.tags || []),
        ]
          .join(" ")
          .toLowerCase();
        if (!hay.includes(q)) return false;
      }

      return true;
    });

    if (f.sort === "shuffle") {
      for (const entry of filtered) {
        if (!state.shuffleOrder.has(entry.key)) {
          state.shuffleOrder.set(entry.key, Math.random());
        }
      }
    }

    filtered.sort((a, b) => {
      if (f.sort === "newest") {
        return (b.album.release_date || "").localeCompare(a.album.release_date || "");
      }
      if (f.sort === "permissive") {
        return (LICENSE_RANK[a.album.license_type] || 99) - (LICENSE_RANK[b.album.license_type] || 99);
      }
      if (f.sort === "shuffle") {
        return (state.shuffleOrder.get(a.key) || 0) - (state.shuffleOrder.get(b.key) || 0);
      }
      return (b.album.scraped_at || "").localeCompare(a.album.scraped_at || "");
    });

    state.filtered = filtered;
    state.totalTracksCount = allTracks.length;
    state.renderedCount = 0;
    state.keyboardIndex = -1;
    els.catalogGrid.innerHTML = "";
    renderNextBatch(prevRendered);
    updateFilterUI();
    if (preserveView) {
      requestAnimationFrame(() => window.scrollTo(0, prevScrollY));
    }
    if (syncHash) writeHashState();
  }

  function updateResultsSummary() {
    const f = state.filters;
    if (f.hiddenOnly) {
      els.resultsSummary.innerHTML = `Showing ${state.renderedCount.toLocaleString()} of ${state.filtered.length.toLocaleString()} hidden track${state.filtered.length === 1 ? "" : "s"} <button type="button" id="exitHiddenOnlyBtn" class="btn btn-xs btn-secondary" style="margin-left:0.5rem;">Exit Hidden View</button>`;
      const exitBtn = document.getElementById("exitHiddenOnlyBtn");
      if (exitBtn) {
        exitBtn.addEventListener("click", () => {
          state.filters.hiddenOnly = false;
          applyFilters();
        });
      }
    } else {
      els.resultsSummary.textContent = `Showing ${state.renderedCount.toLocaleString()} of ${state.filtered.length.toLocaleString()} tracks`;
    }
  }

  function updateFilterUI() {
    const f = state.filters;
    updateResultsSummary();

    for (const btn of document.querySelectorAll(".preset-btn")) {
      btn.classList.toggle("active", btn.dataset.preset === f.preset);
    }
    for (const btn of document.querySelectorAll(".duration-btn")) {
      btn.classList.toggle("active", btn.dataset.duration === f.duration);
    }
    for (const cb of els.licenseCheckboxes.querySelectorAll("input[type=checkbox]")) {
      cb.checked = f.licenses.has(cb.value);
    }
    els.tagModeToggle.textContent = `Match: ${f.tagMode}`;

    let activeCount = 0;
    if (f.q.trim()) activeCount++;
    if (f.preset !== "vlog") activeCount++;
    if (f.duration !== "any") activeCount++;
    if (f.nypOnly) activeCount++;
    if (f.stashedOnly) activeCount++;
    activeCount += f.includeTags.size + f.excludeTags.size;
    els.activeFilterCount.textContent = `(${activeCount})`;

    renderActiveTagsBar();
  }

  function renderPopularTags() {
    const counts = new Map();
    for (const alb of state.catalog) {
      for (const rawTag of alb.tags || []) {
        const tag = rawTag.toLowerCase().trim();
        if (!tag) continue;
        counts.set(tag, (counts.get(tag) || 0) + 1);
      }
    }
    const top = [...counts.entries()]
      .sort((a, b) => b[1] - a[1])
      .slice(0, 24)
      .map(([tag, count]) => ({ tag, count }));

    els.popularTagsBar.innerHTML = "";
    for (const { tag, count } of top) {
      const wrap = document.createElement("span");
      wrap.className = "tag-chip-wrap";
      const incBtn = document.createElement("button");
      incBtn.type = "button";
      incBtn.className = "tag-chip-btn";
      incBtn.textContent = `${tag} (${count})`;
      incBtn.addEventListener("click", (e) => toggleTag(tag, e.altKey ? "exclude" : "include"));

      const negBtn = document.createElement("button");
      negBtn.type = "button";
      negBtn.className = "tag-neg-btn";
      negBtn.textContent = "−";
      negBtn.title = `Exclude ${tag}`;
      negBtn.addEventListener("click", () => toggleTag(tag, "exclude"));

      wrap.append(incBtn, negBtn);
      els.popularTagsBar.appendChild(wrap);
    }
  }

  function renderActiveTagsBar() {
    const inc = [...state.filters.includeTags];
    const exc = [...state.filters.excludeTags];
    if (inc.length === 0 && exc.length === 0) {
      els.activeTagsBar.hidden = true;
      els.activeTagsBar.innerHTML = "";
      return;
    }
    els.activeTagsBar.hidden = false;
    els.activeTagsBar.innerHTML = "";

    for (const tag of inc) {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "chip active";
      chip.textContent = `+ ${tag} ✕`;
      chip.addEventListener("click", () => {
        state.filters.includeTags.delete(tag);
        applyFilters();
      });
      els.activeTagsBar.appendChild(chip);
    }
    for (const tag of exc) {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "chip excluded";
      chip.textContent = `− ${tag} ✕`;
      chip.addEventListener("click", () => {
        state.filters.excludeTags.delete(tag);
        applyFilters();
      });
      els.activeTagsBar.appendChild(chip);
    }
  }

  function toggleTag(tag, mode = "include") {
    const clean = tag.toLowerCase().trim();
    if (!clean) return;
    if (mode === "exclude") {
      state.filters.includeTags.delete(clean);
      if (state.filters.excludeTags.has(clean)) {
        state.filters.excludeTags.delete(clean);
      } else {
        state.filters.excludeTags.add(clean);
      }
    } else {
      state.filters.excludeTags.delete(clean);
      if (state.filters.includeTags.has(clean)) {
        state.filters.includeTags.delete(clean);
      } else {
        state.filters.includeTags.add(clean);
      }
    }
    applyFilters();
  }

  // --- Hash Sync ---
  function writeHashState() {
    if (location.hash.startsWith("#sync_result=")) return;
    const params = new URLSearchParams();
    const f = state.filters;
    if (f.q.trim()) params.set("q", f.q.trim());
    if (f.preset !== "vlog") params.set("preset", f.preset);
    if (f.preset === "custom") params.set("licenses", [...f.licenses].join(","));
    if (f.duration !== "any") params.set("dur", f.duration);
    if (f.includeTags.size) params.set("inc", [...f.includeTags].join(","));
    if (f.excludeTags.size) params.set("exc", [...f.excludeTags].join(","));
    if (f.tagMode !== "AND") params.set("tm", f.tagMode);
    if (f.nypOnly) params.set("nyp", "1");
    if (f.stashedOnly) params.set("stashed", "1");
    if (f.showHidden) params.set("hidden", "1");
    if (f.hiddenOnly) params.set("hidden_only", "1");
    if (f.sort !== "recent") params.set("sort", f.sort);
    const next = params.toString();
    history.replaceState(null, "", next ? `#${next}` : location.pathname + location.search);
  }

  function readHashState() {
    if (!location.hash || location.hash.startsWith("#sync_result=")) return;
    const params = new URLSearchParams(location.hash.slice(1));
    const f = state.filters;
    if (params.has("q")) f.q = params.get("q") || "";
    if (params.has("preset")) {
      const p = params.get("preset");
      if (PRESETS[p]) {
        f.preset = p;
        f.licenses = new Set(PRESETS[p]);
      } else if (p === "custom" && params.has("licenses")) {
        f.preset = "custom";
        f.licenses = new Set((params.get("licenses") || "").split(",").filter(Boolean));
      }
    }
    if (params.has("dur")) f.duration = params.get("dur") || "any";
    if (params.has("inc")) f.includeTags = new Set((params.get("inc") || "").split(",").filter(Boolean));
    if (params.has("exc")) f.excludeTags = new Set((params.get("exc") || "").split(",").filter(Boolean));
    if (params.has("tm")) f.tagMode = params.get("tm") === "OR" ? "OR" : "AND";
    f.nypOnly = params.get("nyp") === "1";
    f.stashedOnly = params.get("stashed") === "1";
    f.showHidden = params.get("hidden") === "1";
    f.hiddenOnly = params.get("hidden_only") === "1";
    if (params.has("sort")) f.sort = params.get("sort") || "recent";

    els.searchInput.value = f.q;
    els.nypOnlyToggle.checked = f.nypOnly;
    els.stashedOnlyToggle.checked = f.stashedOnly;
    els.showHiddenToggle.checked = f.showHidden;
    els.sortSelect.value = f.sort;
  }

  // --- Card Rendering ---
  function renderNextBatch(batchSize) {
    const size = typeof batchSize === "number" && batchSize > 0 ? batchSize : BATCH_SIZE;
    const start = state.renderedCount;
    const slice = state.filtered.slice(start, start + size);
    const frag = document.createDocumentFragment();

    slice.forEach((entry, offset) => {
      const card = buildTrackCard(entry, start + offset);
      frag.appendChild(card);
    });

    els.catalogGrid.appendChild(frag);
    state.renderedCount += slice.length;
    els.loadMoreWrap.hidden = state.renderedCount >= state.filtered.length;
    updateResultsSummary();
  }

  function buildTrackCard(entry, index) {
    const { album, track, trackTitle, trackUrl, duration } = entry;
    const card = document.createElement("article");
    card.className = "album-card";
    card.dataset.index = String(index);
    card.dataset.albumUrl = album.album_url;

    const usage = getUsageInfo(album.album_url);
    const priceLabel = formatPrice(album.minimum_price);
    const durLabel = formatDuration(duration);
    const isTrackHidden = state.hiddenUrls.has(entry.key);
    const isAlbumHidden = state.hiddenUrls.has(album.album_url);
    const aKey = artistKey(album.artist);
    const isArtistHidden = Boolean(aKey && state.hiddenUrls.has(aKey));
    const isHidden = isTrackHidden || isAlbumHidden || isArtistHidden;
    const stashed = isTrackStashed(album.album_url, trackTitle);

    const coverHtml = album.cover_url
      ? `<img class="album-cover" src="${escapeHtml(album.cover_url)}" alt="${escapeHtml(album.title)} cover" loading="lazy">`
      : `<div class="album-cover-placeholder" aria-hidden="true">♪</div>`;

    const allTags = album.tags || [];
    const primaryTagsHtml = allTags
      .slice(0, 3)
      .map((t) => `<button type="button" class="card-tag-btn" data-tag="${escapeHtml(t.toLowerCase())}">${escapeHtml(t)}</button>`)
      .join("");
    const extraTags = allTags.slice(3);
    const extraTagsHtml = extraTags.length > 0
      ? `<span class="card-tags-more-wrap"><button type="button" class="card-tag-btn card-tag-more-btn" aria-label="${extraTags.length} more tags">…</button><span class="card-tags-popover">${extraTags.map((t) => `<button type="button" class="card-tag-btn" data-tag="${escapeHtml(t.toLowerCase())}">${escapeHtml(t)}</button>`).join("")}</span></span>`
      : "";
    const tagsHtml = primaryTagsHtml + extraTagsHtml;

    const usedHtml = usage.count > 0
      ? `<span class="used-badge" title="Used in: ${escapeHtml(usage.names.join(", "))}">✓ Used in ${usage.count}</span>`
      : "";

    const subtitle = trackTitle !== album.title
      ? `${album.artist} · ${album.title}`
      : album.artist;

    card.innerHTML = `
      <div class="card-top">
        ${coverHtml}
        <div class="card-meta">
          <h2 class="card-title" title="${escapeHtml(trackTitle)}">${escapeHtml(trackTitle)}</h2>
          <p class="card-artist" title="${escapeHtml(subtitle)}">${escapeHtml(subtitle)}</p>
        </div>
      </div>
      <div class="card-tags">${tagsHtml}</div>
      <div class="badge-row">
        <span class="license-badge ${licenseBadgeClass(album.license_type)}" data-tooltip="${escapeHtml(getLicenseTooltip(album.license_type))}" tabindex="0">${escapeHtml(album.license_type)}${album.license_version ? ` ${escapeHtml(album.license_version)}` : ""}</span>
        ${durLabel ? `<span class="meta-pill meta-dur">${escapeHtml(durLabel)}</span>` : ""}
        ${priceLabel ? `<span class="meta-pill">${escapeHtml(priceLabel)}</span>` : ""}
        ${usedHtml}
        ${buildAlbumInfoHtml(album)}
      </div>
    `;

    // Tag click handlers
    for (const tBtn of card.querySelectorAll(".card-tag-btn[data-tag]")) {
      tBtn.addEventListener("click", (e) => toggleTag(tBtn.dataset.tag, e.altKey ? "exclude" : "include"));
    }

    // Actions row
    const actions = document.createElement("div");
    actions.className = "card-actions";

    if (album.embed_id) {
      const previewBtn = document.createElement("button");
      previewBtn.type = "button";
      previewBtn.className = "btn btn-sm btn-secondary";
      previewBtn.title = "Preview track";
      previewBtn.setAttribute("aria-label", `Preview ${trackTitle}`);
      previewBtn.textContent = "▶";
      previewBtn.addEventListener("click", () => openBottomPlayer(album, track));
      actions.appendChild(previewBtn);
    }

    const stashBtn = document.createElement("button");
    stashBtn.type = "button";
    stashBtn.className = "btn btn-sm btn-primary";
    stashBtn.textContent = stashed ? "★ Stashed" : "★ Stash";
    stashBtn.addEventListener("click", () => stashTrack(entry));

    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "btn btn-sm btn-secondary";
    copyBtn.textContent = "Copy Credit";
    copyBtn.addEventListener("click", () => copyTrackCredit(entry));

    const link = document.createElement("a");
    link.className = "btn btn-sm btn-ghost";
    link.href = trackUrl || album.album_url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.title = "Open on Bandcamp";
    link.setAttribute("aria-label", `Open ${trackTitle} on Bandcamp`);
    link.textContent = "↗";

    const hideBtn = document.createElement("button");
    hideBtn.type = "button";
    hideBtn.className = "btn btn-sm btn-ghost";
    hideBtn.textContent = isHidden ? "Unhide" : "Hide";
    hideBtn.addEventListener("click", () => {
      if (isTrackHidden) {
        state.hiddenUrls.delete(entry.key);
      } else if (isAlbumHidden) {
        state.hiddenUrls.delete(album.album_url);
      } else if (isArtistHidden) {
        state.hiddenUrls.delete(aKey);
        showToast(`Unhid artist "${album.artist}"`);
      } else {
        state.hiddenUrls.add(entry.key);
      }
      saveHidden();
      applyFilters({ preserveView: true });
    });

    const moreWrap = document.createElement("div");
    moreWrap.className = "card-more-wrap";

    const moreBtn = document.createElement("button");
    moreBtn.type = "button";
    moreBtn.className = "btn btn-sm btn-ghost card-more-btn";
    moreBtn.setAttribute("aria-label", "More options");
    moreBtn.setAttribute("aria-expanded", "false");
    moreBtn.textContent = "⋯";

    const moreMenu = document.createElement("div");
    moreMenu.className = "card-more-menu";
    moreMenu.hidden = true;

    const hideAlbumItem = document.createElement("button");
    hideAlbumItem.type = "button";
    hideAlbumItem.className = "card-more-item";
    hideAlbumItem.textContent = isAlbumHidden ? "Unhide Entire Album" : "Hide Entire Album";
    hideAlbumItem.addEventListener("click", () => {
      moreMenu.hidden = true;
      if (isAlbumHidden) {
        state.hiddenUrls.delete(album.album_url);
      } else {
        state.hiddenUrls.add(album.album_url);
      }
      saveHidden();
      applyFilters({ preserveView: true });
    });
    moreMenu.appendChild(hideAlbumItem);

    if (aKey) {
      const hideArtistItem = document.createElement("button");
      hideArtistItem.type = "button";
      hideArtistItem.className = "card-more-item";
      hideArtistItem.textContent = isArtistHidden
        ? `Unhide Artist (${album.artist})`
        : `Hide Artist (${album.artist})`;
      hideArtistItem.addEventListener("click", () => {
        moreMenu.hidden = true;
        if (isArtistHidden) {
          state.hiddenUrls.delete(aKey);
          showToast(`Unhid artist "${album.artist}"`);
        } else {
          state.hiddenUrls.add(aKey);
          showToast(`Hidden all tracks by "${album.artist}"`);
        }
        saveHidden();
        applyFilters({ preserveView: true });
      });
      moreMenu.appendChild(hideArtistItem);
    }

    moreBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      const willOpen = moreMenu.hidden;
      for (const m of document.querySelectorAll(".card-more-menu")) {
        m.hidden = true;
      }
      for (const b of document.querySelectorAll(".card-more-btn")) {
        b.setAttribute("aria-expanded", "false");
      }
      moreMenu.hidden = !willOpen;
      moreBtn.setAttribute("aria-expanded", String(willOpen));
    });

    moreWrap.append(moreBtn, moreMenu);
    actions.append(stashBtn, copyBtn, link, hideBtn, moreWrap);
    card.appendChild(actions);
    return card;
  }

  function stashTrack(entry) {
    const { album, trackTitle, trackUrl } = entry;
    openStashDialog({
      itemType: "track",
      albumUrl: album.album_url,
      albumTitle: album.title,
      trackTitle,
      trackUrl: trackUrl || album.album_url,
      artist: album.artist,
      licenseType: album.license_type,
      licenseVersion: album.license_version,
      licenseUrl: album.license_url,
      customCreditNote: album.custom_credit_note,
    });
  }

  function copyTrackCredit(entry) {
    const { album, trackTitle, trackUrl } = entry;
    const credit = buildTasLCredit({
      albumUrl: album.album_url,
      albumTitle: album.title,
      trackTitle,
      trackUrl: trackUrl || album.album_url,
      artist: album.artist,
      licenseType: album.license_type,
      licenseVersion: album.license_version,
      licenseUrl: album.license_url,
      customCreditNote: album.custom_credit_note,
      edited: true,
    });
    copyText(credit, "TASL credit copied");
  }

  // --- Floating Bottom Player ---
  function openBottomPlayer(album, track = null) {
    state.activePlayerItem = { album, track };
    const title = track ? `${track.title} — ${album.title}` : album.title;
    els.playerTitle.textContent = title;
    els.playerArtist.textContent = album.artist;
    els.playerLicense.textContent = `${album.license_type}${album.license_version ? ` ${album.license_version}` : ""}`;
    els.playerLicense.className = `license-badge ${licenseBadgeClass(album.license_type)}`;
    els.playerLicense.dataset.tooltip = getLicenseTooltip(album.license_type);
    els.playerBandcampLink.href = (track && track.track_url) || album.album_url;

    if (album.cover_url) {
      els.playerCover.src = album.cover_url;
      els.playerCover.alt = `${album.title} cover`;
      els.playerCover.hidden = false;
    } else {
      els.playerCover.hidden = true;
    }

    // Unload previous iframe before loading new one so audio never overlaps
    els.playerEmbedWrap.innerHTML = "";
    const playerMetaEl = els.playerCover.closest(".player-meta");
    if (album.embed_id) {
      if (playerMetaEl) playerMetaEl.classList.add("compact");
      const iframe = document.createElement("iframe");
      iframe.title = `Bandcamp player for ${title}`;
      iframe.seamless = true;
      const embedKind = (album.album_url || "").includes("/track/") ? "track" : "album";
      const isDark = document.documentElement.getAttribute("data-theme") === "dark";
      const bgcol = isDark ? "1e211f" : "f6f3ee";
      let trackParam = "";
      if (embedKind === "album" && track && Array.isArray(album.tracks) && album.tracks.length > 1) {
        const idx = album.tracks.findIndex(
          (t) =>
            t === track ||
            (t.track_url && track.track_url && t.track_url === track.track_url) ||
            t.title === track.title
        );
        if (idx >= 0) {
          trackParam = `t=${idx + 1}/`;
        }
      }
      iframe.src = `https://bandcamp.com/EmbeddedPlayer/${embedKind}=${encodeURIComponent(album.embed_id)}/size=large/bgcol=${bgcol}/linkcol=4e8a63/tracklist=false/artwork=small/${trackParam}transparent=true/`;
      els.playerEmbedWrap.appendChild(iframe);
    } else {
      if (playerMetaEl) playerMetaEl.classList.remove("compact");
      const note = document.createElement("span");
      note.className = "muted small-text";
      note.textContent = "No embedded player ID — use ↗ Bandcamp to listen.";
      els.playerEmbedWrap.appendChild(note);
    }

    els.bottomPlayer.hidden = false;

    // Trigger smooth horizontal scroll animation only when title overflows one line (no-embed fallback)
    els.playerTitle.classList.remove("is-scrolling");
    els.playerTitle.style.removeProperty("--marquee-offset");
    els.playerTitle.style.removeProperty("--marquee-duration");
    const marqueeWrap = els.playerTitle.parentElement;
    if (!album.embed_id && marqueeWrap) {
      requestAnimationFrame(() => {
        const overflow = els.playerTitle.scrollWidth - marqueeWrap.clientWidth;
        if (overflow > 4) {
          const duration = Math.max(6, Math.round(overflow / 22));
          els.playerTitle.style.setProperty("--marquee-offset", `-${overflow}px`);
          els.playerTitle.style.setProperty("--marquee-duration", `${duration}s`);
          els.playerTitle.classList.add("is-scrolling");
        }
      });
    }
  }

  // --- Stash Assignment Dialog ---
  function openStashDialog(item) {
    // Immediately ensure item is saved in General Stash ("default")
    const defPl = state.playlists.find((p) => p.id === "default");
    if (defPl) {
      addItemToPlaylist(defPl, item);
      savePlaylists();
    }

    state.pendingStashItem = item;
    const label = item.itemType === "track"
      ? `Track: "${item.trackTitle}" (${item.albumTitle}) by ${item.artist}`
      : `Album: "${item.albumTitle}" by ${item.artist}`;
    els.stashItemSummary.textContent = label;

    const existingInDefault = defPl?.tracks.find((t) => itemKey(t) === itemKey(item));
    els.stashNoteInput.value = existingInDefault?.note || "";

    renderStashPlaylistChecks();
    els.stashDialog.showModal();
  }

  function renderStashPlaylistChecks() {
    const item = state.pendingStashItem;
    if (!item) return;
    const k = itemKey(item);
    els.stashPlaylistChecks.innerHTML = "";

    const activePls = state.playlists.filter((p) => !p.isArchived);
    for (const pl of activePls) {
      const label = document.createElement("label");
      label.className = "cb-label";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.value = pl.id;
      cb.checked = pl.tracks.some((t) => itemKey(t) === k);
      if (pl.id === "default") cb.disabled = true;

      const span = document.createElement("span");
      span.textContent = `${pl.isPinned ? "📌 " : ""}${pl.name} (${pl.tracks.length})`;
      label.append(cb, span);
      els.stashPlaylistChecks.appendChild(label);
    }
  }

  function saveStashDialog() {
    const item = state.pendingStashItem;
    if (!item) return;
    const note = els.stashNoteInput.value.trim();
    const k = itemKey(item);

    for (const cb of els.stashPlaylistChecks.querySelectorAll("input[type=checkbox]")) {
      const pl = state.playlists.find((p) => p.id === cb.value);
      if (!pl) continue;
      if (cb.checked) {
        addItemToPlaylist(pl, { ...item, note });
      } else if (pl.id !== "default") {
        pl.tracks = pl.tracks.filter((t) => itemKey(t) !== k);
        pl.updatedAt = new Date().toISOString();
      }
    }
    savePlaylists();
    els.stashDialog.close();
    showToast("Saved to playlists");
    applyFilters({ syncHash: false, preserveView: true });
  }

  // --- Studio Mode Helpers ---
  const SOURCE_LABELS = {
    musicbrainz: "MusicBrainz CC",
    ccbc: "cc-bc Dataset (Full)",
    enrich: "Enrich Missing (cc-bc)",
    tags: "Bandcamp Tags",
  };
  let studioJobsCache = [];
  let studioStatusRunning = false;

  async function loadStudioConfigAndStatus() {
    if (!state.studioMode) return;
    try {
      const [jobsRes, stRes] = await Promise.all([
        fetch("./api/scraper/jobs"),
        fetch("./api/scraper/status"),
      ]);
      if (jobsRes.ok) {
        const data = await jobsRes.json();
        studioJobsCache = Array.isArray(data.jobs) ? data.jobs : [];
        renderStudioJobs();
      }
      if (stRes.ok) {
        renderStudioStatus(await stRes.json());
      }
    } catch {
      // Ignore transient studio poll errors
    }
  }

  function openStudioJobForm(job = null) {
    els.studioJobIdInput.value = job ? job.id : "";
    els.studioJobNameInput.value = job ? (job.name || "") : "";
    els.studioJobSourceSelect.value = job ? (job.source || "musicbrainz") : "musicbrainz";
    els.studioJobTagsInput.value = job ? (job.tags || []).join(", ") : "";
    els.studioJobLimitInput.value = job ? (job.limit ?? 50) : 50;
    els.studioJobIntervalInput.value = job ? (job.interval_hours ?? 24) : 24;
    els.studioJobTimeInput.value = job ? (job.schedule_time || "03:00") : "03:00";
    els.studioJobEnabledToggle.checked = job ? Boolean(job.enabled) : true;
    els.studioJobAutoPushToggle.checked = job ? Boolean(job.auto_push_github) : false;
    els.studioJobForm.hidden = false;
    els.studioJobNameInput.focus();
  }

  function renderStudioJobs() {
    if (!els.studioJobsList) return;
    if (studioJobsCache.length === 0) {
      els.studioJobsList.innerHTML = `<p class="muted small-text">No scraper jobs configured. Click "+ New Job" to add one.</p>`;
      return;
    }
    els.studioJobsList.innerHTML = studioJobsCache
      .map((job) => {
        const srcLabel = SOURCE_LABELS[job.source] || job.source;
        const tagsStr = (job.tags || []).length ? `tags: ${escapeHtml(job.tags.join(", "))}` : "all tags";
        const limitStr = Number(job.limit) === 0 ? "unlimited" : `limit ${job.limit}`;
        const schedStr = job.enabled
          ? `every ${job.interval_hours || 24}h @ ${escapeHtml(job.schedule_time || "03:00")} UTC`
          : "paused";
        const extra = [];
        if (job.auto_push_github) extra.push("auto-push");
        if (job.next_run_at && job.enabled) extra.push(`next ${escapeHtml(job.next_run_at)}`);
        else if (job.last_run_at) extra.push(`last ${escapeHtml(job.last_run_at)}`);
        return `
          <div class="studio-job-row ${job.enabled ? "" : "is-paused"}" data-job-id="${escapeHtml(job.id)}">
            <div class="studio-job-info">
              <div class="studio-job-title">
                <strong>${escapeHtml(job.name || "Unnamed Job")}</strong>
                <span class="studio-job-badge">${escapeHtml(srcLabel)}</span>
                <span class="studio-job-state ${job.enabled ? "is-on" : ""}">${job.enabled ? "Enabled" : "Paused"}</span>
              </div>
              <div class="studio-job-meta">${tagsStr} · ${limitStr} · ${schedStr}${extra.length ? " · " + extra.join(" · ") : ""}</div>
            </div>
            <div class="studio-job-actions">
              <button type="button" class="btn btn-xs btn-primary" data-job-action="run" data-job-id="${escapeHtml(job.id)}" ${studioStatusRunning ? "disabled" : ""}>▶ Run</button>
              <button type="button" class="btn btn-xs btn-secondary" data-job-action="toggle" data-job-id="${escapeHtml(job.id)}">${job.enabled ? "Pause" : "Enable"}</button>
              <button type="button" class="btn btn-xs btn-secondary" data-job-action="edit" data-job-id="${escapeHtml(job.id)}">Edit</button>
              <button type="button" class="btn btn-xs btn-secondary" data-job-action="delete" data-job-id="${escapeHtml(job.id)}">Delete</button>
            </div>
          </div>
        `;
      })
      .join("");
  }

  function renderStudioStatus(st) {
    const running = Boolean(st.running);
    if (studioStatusRunning !== running) {
      studioStatusRunning = running;
      renderStudioJobs();
    }
    els.studioStopBtn.disabled = !running;
    const parts = [
      running ? `Running (${st.current_focus || "scrape"})` : "Idle",
      `evaluated=${st.evaluated_count || 0}`,
      `saved=${st.saved_count || 0}`,
    ];
    if (st.recent_log) parts.push(st.recent_log);
    if (!running && st.next_run_at) parts.push(`next=${st.next_run_at}`);
    els.studioStatusText.textContent = parts.join(" · ");
    if (running) {
      clearTimeout(renderStudioStatus._timer);
      renderStudioStatus._timer = setTimeout(async () => {
        try {
          const r = await fetch("./api/scraper/status");
          if (r.ok) {
            const nextSt = await r.json();
            renderStudioStatus(nextSt);
            if (!nextSt.running) {
              loadStudioConfigAndStatus();
              const catRes = await fetch("./api/catalog");
              if (catRes.ok) {
                state.catalog = await catRes.json();
                renderPopularTags();
                applyFilters({ syncHash: false });
              }
            }
          }
        } catch {
          // Ignore poll error
        }
      }, 2000);
    }
  }

  // --- Theme & View Switching ---
  function applyTheme(theme) {
    const resolved = theme === "dark" ? "dark" : "light";
    if (resolved === "dark") {
      document.documentElement.setAttribute("data-theme", "dark");
    } else {
      document.documentElement.removeAttribute("data-theme");
    }
    localStorage.setItem(STORAGE_KEYS.theme, resolved);
    for (const btn of document.querySelectorAll(".theme-opt-btn")) {
      btn.classList.toggle("active", btn.dataset.themeOpt === resolved);
    }
  }

  function switchView(viewName) {
    const isPlaylists = viewName === "playlists";
    els.discoverView.hidden = isPlaylists;
    els.playlistsView.hidden = !isPlaylists;
    els.navDiscoverBtn.classList.toggle("active", !isPlaylists);
    els.openPlaylistsBtn.classList.toggle("active", isPlaylists);
    if (isPlaylists) {
      renderPlaylistsSidebar();
      renderSelectedPlaylist();
    } else {
      applyFilters({ syncHash: false });
    }
  }

  function renderPlaylistsSidebar() {
    const showArchived = state.activePlaylistFilter === "archived";
    const list = state.playlists
      .filter((p) => Boolean(p.isArchived) === showArchived)
      .sort((a, b) => {
        if (a.id === "default") return -1;
        if (b.id === "default") return 1;
        return Number(Boolean(b.isPinned)) - Number(Boolean(a.isPinned));
      });

    els.playlistsList.innerHTML = "";
    if (!list.some((p) => p.id === state.selectedPlaylistId) && list.length > 0) {
      state.selectedPlaylistId = list[0].id;
    }

    for (const pl of list) {
      const li = document.createElement("li");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `playlist-nav-item${pl.id === state.selectedPlaylistId ? " active" : ""}`;
      btn.innerHTML = `
        <span>${pl.isPinned ? "📌 " : ""}${escapeHtml(pl.name)}</span>
        <span class="pill-count">${pl.tracks.length}</span>
      `;
      btn.addEventListener("click", () => {
        state.selectedPlaylistId = pl.id;
        renderPlaylistsSidebar();
        renderSelectedPlaylist();
      });
      li.appendChild(btn);
      els.playlistsList.appendChild(li);
    }
  }

  function renderSelectedPlaylist() {
    const pl = state.playlists.find((p) => p.id === state.selectedPlaylistId);
    if (!pl) {
      els.playlistDetailHeader.innerHTML = `<p class="muted">No playlists in this view.</p>`;
      els.playlistItemsContainer.innerHTML = "";
      els.playlistCreditsBox.hidden = true;
      return;
    }

    const isDefault = pl.id === "default";
    els.playlistDetailHeader.innerHTML = `
      <div>
        <strong>${escapeHtml(pl.name)}</strong>
        <span class="muted small-text">(${pl.tracks.length} item${pl.tracks.length === 1 ? "" : "s"})</span>
      </div>
      <div class="header-actions">
        <button type="button" id="plOpenUnpurchasedBtn" class="btn btn-xs btn-secondary">↗ Open Unpurchased on Bandcamp</button>
        ${!isDefault ? `<button type="button" id="plPinBtn" class="btn btn-xs btn-secondary">${pl.isPinned ? "Unpin" : "📌 Pin"}</button>` : ""}
        ${!isDefault ? `<button type="button" id="plArchiveBtn" class="btn btn-xs btn-secondary">${pl.isArchived ? "Unarchive" : "Archive"}</button>` : ""}
        ${!isDefault ? `<button type="button" id="plDeleteBtn" class="btn btn-xs btn-danger">Delete</button>` : ""}
      </div>
    `;

    $("plOpenUnpurchasedBtn").addEventListener("click", () => {
      const urls = [...new Set(pl.tracks.map((t) => t.albumUrl).filter(Boolean))];
      if (urls.length === 0) return showToast("No releases in playlist");
      urls.slice(0, 5).forEach((u) => window.open(u, "_blank", "noopener,noreferrer"));
      if (urls.length > 5) showToast(`Opened first 5 of ${urls.length} releases`);
    });

    if (!isDefault) {
      $("plPinBtn").addEventListener("click", () => {
        pl.isPinned = !pl.isPinned;
        pl.updatedAt = new Date().toISOString();
        savePlaylists();
        renderPlaylistsSidebar();
        renderSelectedPlaylist();
      });
      $("plArchiveBtn").addEventListener("click", () => {
        pl.isArchived = !pl.isArchived;
        pl.updatedAt = new Date().toISOString();
        savePlaylists();
        renderPlaylistsSidebar();
        renderSelectedPlaylist();
      });
      $("plDeleteBtn").addEventListener("click", () => {
        state.playlists = state.playlists.filter((p) => p.id !== pl.id);
        state.selectedPlaylistId = "default";
        savePlaylists();
        renderPlaylistsSidebar();
        renderSelectedPlaylist();
        applyFilters({ syncHash: false });
      });
    }

    els.playlistItemsContainer.innerHTML = "";
    if (pl.tracks.length === 0) {
      els.playlistItemsContainer.innerHTML = `<p class="muted">No tracks or albums stashed here yet.</p>`;
      els.playlistCreditsBox.hidden = true;
      return;
    }

    pl.tracks.forEach((item, idx) => {
      const row = document.createElement("div");
      row.className = "pl-item-card";
      const displayTitle = item.itemType === "track" && item.trackTitle
        ? `${item.trackTitle} — ${item.albumTitle}`
        : `${item.albumTitle} (Full Album)`;

      row.innerHTML = `
        <div class="pl-item-top">
          <div>
            <strong>${escapeHtml(displayTitle)}</strong>
            <div class="muted small-text">${escapeHtml(item.artist)} · <span class="license-badge ${licenseBadgeClass(item.licenseType)}" data-tooltip="${escapeHtml(getLicenseTooltip(item.licenseType))}" tabindex="0">${escapeHtml(item.licenseType)}</span></div>
          </div>
          <div class="header-actions">
            <button type="button" class="btn btn-xs btn-secondary pl-play-btn">▶</button>
            <a class="btn btn-xs btn-secondary" href="${escapeHtml(item.trackUrl || item.albumUrl)}" target="_blank" rel="noopener noreferrer">↗ Bandcamp</a>
            <button type="button" class="btn btn-xs btn-ghost pl-remove-btn" aria-label="Remove">✕</button>
          </div>
        </div>
        <div class="pl-item-controls">
          <label class="cb-label">
            <input type="checkbox" class="pl-used-cb" ${item.usedInCut ? "checked" : ""}>
            <span>✓ Used in Cut</span>
          </label>
          <label class="cb-label">
            <input type="checkbox" class="pl-edited-cb" ${item.edited !== false ? "checked" : ""}>
            <span>Edited/trimmed</span>
          </label>
          <input type="text" class="pl-ts-input" value="${escapeHtml(item.timestamp || "")}" placeholder="Timestamp (0:00 Intro)" aria-label="Chapter timestamp">
        </div>
        <input type="text" class="pl-note-input" value="${escapeHtml(item.note || "")}" placeholder="Vibe note…" aria-label="Vibe note">
      `;

      // Inline track selector for stashed full albums
      if (item.itemType === "album") {
        const albumObj = state.catalog.find((a) => a.album_url === item.albumUrl);
        if (albumObj && Array.isArray(albumObj.tracks) && albumObj.tracks.length > 0) {
          const picker = document.createElement("div");
          picker.className = "album-track-picker";
          const sel = document.createElement("select");
          sel.className = "select-control";
          sel.innerHTML = `<option value="">Pick specific track from album…</option>` +
            albumObj.tracks.map((t) => `<option value="${escapeHtml(t.title)}">${escapeHtml(t.title)}</option>`).join("");
          sel.addEventListener("change", () => {
            if (!sel.value) return;
            const picked = albumObj.tracks.find((t) => t.title === sel.value);
            if (!picked) return;
            item.itemType = "track";
            item.trackTitle = picked.title;
            item.trackUrl = picked.track_url || item.albumUrl;
            item.updatedAt = new Date().toISOString();
            pl.updatedAt = new Date().toISOString();
            savePlaylists();
            renderSelectedPlaylist();
          });
          picker.appendChild(sel);
          row.appendChild(picker);
        }
      }

      row.querySelector(".pl-play-btn").addEventListener("click", () => {
        const alb = state.catalog.find((a) => a.album_url === item.albumUrl) || {
          album_url: item.albumUrl,
          title: item.albumTitle,
          artist: item.artist,
          license_type: item.licenseType,
          license_version: item.licenseVersion,
          embed_id: "",
          cover_url: "",
        };
        openBottomPlayer(alb, item.itemType === "track" ? { title: item.trackTitle, track_url: item.trackUrl } : null);
      });

      row.querySelector(".pl-remove-btn").addEventListener("click", () => {
        pl.tracks.splice(idx, 1);
        pl.updatedAt = new Date().toISOString();
        savePlaylists();
        renderPlaylistsSidebar();
        renderSelectedPlaylist();
        applyFilters({ syncHash: false });
      });

      row.querySelector(".pl-used-cb").addEventListener("change", (e) => {
        item.usedInCut = e.target.checked;
        item.updatedAt = new Date().toISOString();
        pl.updatedAt = new Date().toISOString();
        savePlaylists();
        renderCreditsPreview(pl);
        applyFilters({ syncHash: false });
      });

      row.querySelector(".pl-edited-cb").addEventListener("change", (e) => {
        item.edited = e.target.checked;
        item.updatedAt = new Date().toISOString();
        savePlaylists();
        renderCreditsPreview(pl);
      });

      row.querySelector(".pl-ts-input").addEventListener("input", (e) => {
        item.timestamp = e.target.value;
        item.updatedAt = new Date().toISOString();
        savePlaylists();
        renderCreditsPreview(pl);
      });

      row.querySelector(".pl-note-input").addEventListener("input", (e) => {
        item.note = e.target.value;
        item.updatedAt = new Date().toISOString();
        savePlaylists();
      });

      els.playlistItemsContainer.appendChild(row);
    });

    renderCreditsPreview(pl);
  }

  function renderCreditsPreview(pl) {
    const used = pl.tracks.filter((t) => t.usedInCut);
    const list = used.length > 0 ? used : pl.tracks;
    if (list.length === 0) {
      els.playlistCreditsBox.hidden = true;
      return;
    }
    els.playlistCreditsBox.hidden = false;
    const lines = list.map((item) => {
      const ts = item.timestamp ? `${item.timestamp} — ` : "";
      return `${ts}${buildTasLCredit(item)}`;
    });
    els.creditsPreviewText.textContent = lines.join("\n");
  }

  // --- Backup & Sync UI ---
  function updateSyncUI() {
    const url = localStorage.getItem(STORAGE_KEYS.serverUrl) || "";
    const last = localStorage.getItem(STORAGE_KEYS.lastSyncedAt) || "";
    els.homeServerUrlInput.value = url;
    els.syncHomeServerBtn.hidden = !url;
    if (els.openHomeServerBtn) {
      els.openHomeServerBtn.hidden = !url;
      els.openHomeServerBtn.href = url || "#";
    }
    if (last) {
      els.lastSyncedLabel.hidden = false;
      els.lastSyncedLabel.textContent = `Last synced: ${last}`;
    } else {
      els.lastSyncedLabel.hidden = true;
    }
  }

  function exportPlaylistsJson() {
    const payload = {
      exportedAt: new Date().toISOString(),
      playlists: state.playlists,
      hiddenUrls: [...state.hiddenUrls],
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "opencamp-playlists.json";
    a.click();
    URL.revokeObjectURL(a.href);
    showToast("Exported opencamp-playlists.json");
  }

  function importPlaylistsJson(file) {
    const reader = new FileReader();
    reader.onload = () => {
      try {
        const parsed = JSON.parse(String(reader.result || "{}"));
        const incoming = Array.isArray(parsed) ? parsed : parsed.playlists;
        if (!Array.isArray(incoming)) throw new Error("Invalid format");
        state.playlists = incoming.map((pl) => ({
          id: pl.id || `pl_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
          name: pl.name || "Untitled Playlist",
          isPinned: Boolean(pl.isPinned),
          isArchived: Boolean(pl.isArchived),
          bandcampUrl: pl.bandcampUrl || "",
          updatedAt: pl.updatedAt || new Date().toISOString(),
          tracks: Array.isArray(pl.tracks) ? pl.tracks : [],
        }));
        if (!state.playlists.some((p) => p.id === "default")) {
          state.playlists.unshift({
            id: "default",
            name: "General Stash",
            isPinned: true,
            isArchived: false,
            bandcampUrl: "",
            updatedAt: new Date().toISOString(),
            tracks: [],
          });
        }
        if (Array.isArray(parsed.hiddenUrls)) {
          for (const h of parsed.hiddenUrls) state.hiddenUrls.add(h);
          saveHidden();
        }
        savePlaylists();
        updateStashBadge();
        renderPlaylistsSidebar();
        renderSelectedPlaylist();
        applyFilters({ syncHash: false, preserveView: true });
        const trackCount = state.playlists.reduce((sum, p) => sum + p.tracks.length, 0);
        showToast(`Imported ${state.playlists.length} playlists (${trackCount} tracks)`);
      } catch {
        showToast("Invalid playlists JSON file");
      }
    };
    reader.readAsText(file);
  }

  // --- Keyboard Shortcuts (J/K step, S stash, C copy) ---
  function setupKeyboardShortcuts() {
    document.addEventListener("keydown", (e) => {
      const tag = document.activeElement?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || document.activeElement?.isContentEditable) {
        return;
      }
      if (document.querySelector("dialog[open]")) return;

      const cards = [...els.catalogGrid.querySelectorAll(".album-card")];
      if (cards.length === 0) return;

      const key = e.key.toLowerCase();
      if (key === "j" || key === "k") {
        e.preventDefault();
        if (state.keyboardIndex >= 0 && cards[state.keyboardIndex]) {
          cards[state.keyboardIndex].classList.remove("keyboard-active");
        }
        state.keyboardIndex = key === "j"
          ? Math.min(cards.length - 1, state.keyboardIndex + 1)
          : Math.max(0, state.keyboardIndex - 1);
        const active = cards[state.keyboardIndex];
        active.classList.add("keyboard-active");
        active.scrollIntoView({ block: "nearest", behavior: "smooth" });
      } else if (key === "s" && state.keyboardIndex >= 0) {
        const entry = state.filtered[state.keyboardIndex];
        if (entry) stashTrack(entry);
      } else if (key === "c" && state.keyboardIndex >= 0) {
        const entry = state.filtered[state.keyboardIndex];
        if (entry) copyTrackCredit(entry);
      }
    });
  }

  // --- Event Listeners ---
  function bindEvents() {
    document.addEventListener("click", () => {
      for (const m of document.querySelectorAll(".card-more-menu")) {
        m.hidden = true;
      }
      for (const b of document.querySelectorAll(".card-more-btn")) {
        b.setAttribute("aria-expanded", "false");
      }
    });

    let searchDebounceTimer = null;
    els.searchInput.addEventListener("input", (e) => {
      const val = e.target.value;
      clearTimeout(searchDebounceTimer);
      searchDebounceTimer = setTimeout(() => {
        state.filters.q = val;
        applyFilters();
      }, 150);
    });

    els.mobileFilterToggle.addEventListener("click", () => {
      const open = els.filterDeck.classList.toggle("open");
      els.mobileFilterToggle.setAttribute("aria-expanded", String(open));
    });

    // Tap-to-toggle license tooltips and info (i) popovers on mobile/touch
    document.addEventListener("click", (e) => {
      const licBadge = e.target.closest(".license-badge[data-tooltip]");
      const infoBtn = e.target.closest(".card-info-btn");
      const targetEl = licBadge || (infoBtn ? infoBtn.closest(".card-info-wrap") : null);
      for (const openEl of document.querySelectorAll(".license-badge.is-open, .card-info-wrap.is-open")) {
        if (openEl !== targetEl) openEl.classList.remove("is-open");
      }
      if (targetEl) {
        e.stopPropagation();
        targetEl.classList.toggle("is-open");
      }
    });

    for (const btn of document.querySelectorAll(".preset-btn")) {
      btn.addEventListener("click", () => {
        const p = btn.dataset.preset;
        state.filters.preset = p;
        state.filters.licenses = new Set(PRESETS[p]);
        applyFilters();
      });
    }

    for (const btn of document.querySelectorAll(".duration-btn")) {
      btn.addEventListener("click", () => {
        state.filters.duration = btn.dataset.duration;
        applyFilters();
      });
    }

    els.licenseCheckboxes.addEventListener("change", () => {
      const checked = [...els.licenseCheckboxes.querySelectorAll("input:checked")].map((c) => c.value);
      state.filters.licenses = new Set(checked);
      state.filters.preset = "custom";
      applyFilters();
    });

    els.nypOnlyToggle.addEventListener("change", (e) => {
      state.filters.nypOnly = e.target.checked;
      applyFilters();
    });
    els.stashedOnlyToggle.addEventListener("change", (e) => {
      state.filters.stashedOnly = e.target.checked;
      applyFilters();
    });
    els.showHiddenToggle.addEventListener("change", (e) => {
      state.filters.showHidden = e.target.checked;
      applyFilters();
    });

    els.sortSelect.addEventListener("change", (e) => {
      state.filters.sort = e.target.value;
      if (e.target.value === "shuffle") {
        state.shuffleOrder.clear();
      }
      applyFilters();
    });

    if (els.reshuffleBtn) {
      els.reshuffleBtn.addEventListener("click", () => {
        state.filters.sort = "shuffle";
        els.sortSelect.value = "shuffle";
        state.shuffleOrder.clear();
        applyFilters();
      });
    }

    els.tagModeToggle.addEventListener("click", () => {
      state.filters.tagMode = state.filters.tagMode === "AND" ? "OR" : "AND";
      applyFilters();
    });

    els.clearFiltersBtn.addEventListener("click", () => {
      state.filters = {
        q: "",
        preset: "vlog",
        licenses: new Set(PRESETS.vlog),
        duration: "any",
        includeTags: new Set(),
        excludeTags: new Set(),
        tagMode: "AND",
        nypOnly: false,
        stashedOnly: false,
        showHidden: false,
        hiddenOnly: false,
        sort: "recent",
      };
      els.searchInput.value = "";
      els.nypOnlyToggle.checked = false;
      els.stashedOnlyToggle.checked = false;
      els.showHiddenToggle.checked = false;
      els.sortSelect.value = "recent";
      applyFilters();
    });

    els.loadMoreBtn.addEventListener("click", renderNextBatch);

    els.playerCloseBtn.addEventListener("click", () => {
      els.playerEmbedWrap.innerHTML = "";
      els.bottomPlayer.hidden = true;
    });

    els.playerStashBtn.addEventListener("click", () => {
      if (!state.activePlayerItem) return;
      const { album, track } = state.activePlayerItem;
      if (track) {
        openStashDialog({
          itemType: "track",
          albumUrl: album.album_url,
          albumTitle: album.title,
          trackTitle: track.title,
          trackUrl: track.track_url || album.album_url,
          artist: album.artist,
          licenseType: album.license_type,
          licenseVersion: album.license_version,
          licenseUrl: album.license_url,
          customCreditNote: album.custom_credit_note,
        });
      } else {
        stashTrack({ album, trackTitle: album.title, trackUrl: album.album_url });
      }
    });

    els.navDiscoverBtn.addEventListener("click", () => switchView("discover"));
    els.openPlaylistsBtn.addEventListener("click", () => switchView("playlists"));

    els.openSettingsBtn.addEventListener("click", () => {
      const hiddenArr = [...state.hiddenUrls];
      const artistCount = hiddenArr.filter((k) => k.startsWith("artist::")).length;
      const itemCount = hiddenArr.length - artistCount;
      const n = hiddenArr.length;
      const parts = [];
      if (itemCount > 0 || artistCount === 0) parts.push(`${itemCount} hidden track/album${itemCount === 1 ? "" : "s"}`);
      if (artistCount > 0) parts.push(`${artistCount} hidden artist${artistCount === 1 ? "" : "s"}`);
      els.settingsHiddenCount.textContent = parts.join(" · ");
      els.filterHiddenBtn.textContent = state.filters.hiddenOnly ? "Exit Hidden View" : "Show Hidden Only";
      els.filterHiddenBtn.disabled = n === 0 && !state.filters.hiddenOnly;
      els.clearHiddenBtn.disabled = n === 0;
      els.settingsModeLabel.textContent = state.studioMode
        ? "Studio Mode (Self-Hosted Server)"
        : "Public Mode (Static / GitHub Pages)";
      els.scraperPublicNotice.hidden = state.studioMode;
      els.scraperStudioControls.hidden = !state.studioMode;
      updateSyncUI();
      if (state.studioMode) loadStudioConfigAndStatus();
      els.settingsDialog.showModal();
    });

    els.studioAddJobBtn.addEventListener("click", () => {
      openStudioJobForm(null);
    });

    els.studioJobCancelBtn.addEventListener("click", () => {
      els.studioJobForm.hidden = true;
    });

    els.studioJobForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const jobId = els.studioJobIdInput.value.trim();
      const tags = els.studioJobTagsInput.value.split(",").map((s) => s.trim()).filter(Boolean);
      const payload = {
        name: els.studioJobNameInput.value.trim() || "Scraper Job",
        source: els.studioJobSourceSelect.value,
        tags,
        limit: Number(els.studioJobLimitInput.value),
        interval_hours: Number(els.studioJobIntervalInput.value) || 24,
        schedule_time: els.studioJobTimeInput.value.trim() || "03:00",
        enabled: els.studioJobEnabledToggle.checked,
        auto_push_github: els.studioJobAutoPushToggle.checked,
      };
      const url = jobId ? `./api/scraper/jobs/${encodeURIComponent(jobId)}` : "./api/scraper/jobs";
      const method = jobId ? "PUT" : "POST";
      const res = await fetch(url, {
        method,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (res.ok) {
        const data = await res.json();
        studioJobsCache = Array.isArray(data.jobs) ? data.jobs : studioJobsCache;
        els.studioJobForm.hidden = true;
        renderStudioJobs();
        showToast(jobId ? "Job updated" : "Job created");
      } else {
        showToast("Failed to save job");
      }
    });

    els.studioJobsList.addEventListener("click", async (e) => {
      const btn = e.target.closest("button[data-job-action]");
      if (!btn) return;
      const action = btn.dataset.jobAction;
      const jobId = btn.dataset.jobId;
      const job = studioJobsCache.find((j) => j.id === jobId);
      if (!job) return;

      if (action === "edit") {
        openStudioJobForm(job);
      } else if (action === "run") {
        const res = await fetch(`./api/scraper/jobs/${encodeURIComponent(jobId)}/run`, { method: "POST" });
        if (res.ok) {
          showToast(`Started "${job.name}"`);
          loadStudioConfigAndStatus();
        } else {
          showToast("Scrape already running");
        }
      } else if (action === "toggle") {
        const res = await fetch(`./api/scraper/jobs/${encodeURIComponent(jobId)}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ...job, enabled: !job.enabled }),
        });
        if (res.ok) {
          const data = await res.json();
          studioJobsCache = Array.isArray(data.jobs) ? data.jobs : studioJobsCache;
          renderStudioJobs();
          showToast(job.enabled ? "Job paused" : "Job enabled");
        }
      } else if (action === "delete") {
        const res = await fetch(`./api/scraper/jobs/${encodeURIComponent(jobId)}`, { method: "DELETE" });
        if (res.ok) {
          const data = await res.json();
          studioJobsCache = Array.isArray(data.jobs) ? data.jobs : studioJobsCache;
          renderStudioJobs();
          showToast("Job deleted");
        }
      }
    });

    els.studioStopBtn.addEventListener("click", async () => {
      await fetch("./api/scraper/stop", { method: "POST" });
      showToast("Stopping scrape…");
    });

    els.studioPushBtn.addEventListener("click", async () => {
      const res = await fetch("./api/scraper/push", { method: "POST" });
      const data = await res.json();
      showToast(data.message || "Push complete");
    });

    els.studioIndexUrlBtn.addEventListener("click", async () => {
      const url = els.studioUrlInput.value.trim();
      if (!url) return;
      const res = await fetch("./api/scraper/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source: "url", url }),
      });
      showToast(res.ok ? "Indexing URL…" : "Scraper busy");
      if (res.ok) loadStudioConfigAndStatus();
    });

    els.studioImportPlBtn.addEventListener("click", async () => {
      const url = els.studioUrlInput.value.trim();
      if (!url) return;
      const res = await fetch("./api/bandcamp/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url }),
      });
      if (res.ok) {
        const data = await res.json();
        showToast(`Imported ${data.cc_imported_count || 0} CC releases to "${data.playlist_name}"`);
        const plRes = await fetch("./api/playlists");
        if (plRes.ok) {
          state.playlists = await plRes.json();
          savePlaylists();
        }
      } else {
        showToast("Bandcamp playlist import failed");
      }
    });

    for (const themeBtn of document.querySelectorAll(".theme-opt-btn")) {
      themeBtn.addEventListener("click", () => applyTheme(themeBtn.dataset.themeOpt));
    }

    els.filterHiddenBtn.addEventListener("click", () => {
      state.filters.hiddenOnly = !state.filters.hiddenOnly;
      els.settingsDialog.close();
      switchView("discover");
      applyFilters();
    });

    for (const tabBtn of document.querySelectorAll(".settings-tab-btn")) {
      tabBtn.addEventListener("click", () => {
        const target = tabBtn.dataset.settingsTab;
        for (const b of document.querySelectorAll(".settings-tab-btn")) {
          const isActive = b.dataset.settingsTab === target;
          b.classList.toggle("active", isActive);
          b.setAttribute("aria-selected", String(isActive));
        }
        els.settingsTabGeneral.hidden = target !== "general";
        els.settingsTabBackup.hidden = target !== "backup";
        els.settingsTabScraper.hidden = target !== "scraper";
      });
    }

    els.clearHiddenBtn.addEventListener("click", () => {
      state.hiddenUrls.clear();
      state.filters.hiddenOnly = false;
      saveHidden();
      applyFilters();
      els.settingsHiddenCount.textContent = "0 hidden items";
      els.filterHiddenBtn.disabled = !state.filters.showHidden;
      els.clearHiddenBtn.disabled = true;
      showToast("Cleared all hidden items");
    });

    els.createPlaylistInlineBtn.addEventListener("click", () => {
      const pl = createPlaylist(els.newPlaylistInlineInput.value);
      if (!pl) return;
      els.newPlaylistInlineInput.value = "";
      if (state.pendingStashItem) addItemToPlaylist(pl, state.pendingStashItem);
      savePlaylists();
      renderStashPlaylistChecks();
    });

    els.stashSaveBtn.addEventListener("click", saveStashDialog);

    for (const tab of document.querySelectorAll(".pl-tab")) {
      tab.addEventListener("click", () => {
        for (const t of document.querySelectorAll(".pl-tab")) t.classList.remove("active");
        tab.classList.add("active");
        state.activePlaylistFilter = tab.dataset.plFilter;
        renderPlaylistsSidebar();
        renderSelectedPlaylist();
      });
    }

    els.createPlaylistBtn.addEventListener("click", () => {
      const pl = createPlaylist(els.newPlaylistInput.value);
      if (!pl) return;
      els.newPlaylistInput.value = "";
      state.selectedPlaylistId = pl.id;
      state.activePlaylistFilter = "active";
      renderPlaylistsSidebar();
      renderSelectedPlaylist();
    });

    els.copyAllCreditsBtn.addEventListener("click", () => {
      const text = els.creditsPreviewText.textContent;
      if (text) copyText(text, "All YouTube TASL credits copied");
    });

    els.exportPlaylistsBtn.addEventListener("click", exportPlaylistsJson);
    els.importPlaylistsInput.addEventListener("change", (e) => {
      const file = e.target.files?.[0];
      if (file) importPlaylistsJson(file);
      e.target.value = "";
    });

    els.saveServerUrlBtn.addEventListener("click", () => {
      const val = els.homeServerUrlInput.value.trim().replace(/\/+$/, "");
      if (val) {
        localStorage.setItem(STORAGE_KEYS.serverUrl, val);
        showToast("Home Server URL saved");
      } else {
        localStorage.removeItem(STORAGE_KEYS.serverUrl);
        showToast("Home Server URL cleared");
      }
      updateSyncUI();
    });

    els.syncHomeServerBtn.addEventListener("click", () => {
      const serverUrl = localStorage.getItem(STORAGE_KEYS.serverUrl);
      if (!serverUrl) return;
      const lastSyncedAt = localStorage.getItem(STORAGE_KEYS.lastSyncedAt) || "";
      const delta = state.playlists.map((pl) => ({
        ...pl,
        tracks: lastSyncedAt
          ? pl.tracks.filter((t) => (t.updatedAt || t.addedAt || "") > lastSyncedAt)
          : pl.tracks,
      }));
      const encoded = btoa(unescape(encodeURIComponent(JSON.stringify(delta))));
      const returnUrl = encodeURIComponent(location.origin + location.pathname);
      location.href = `${serverUrl}/sync?return=${returnUrl}#data=${encodeURIComponent(encoded)}`;
    });
  }

  function consumeSyncResult() {
    const m = location.hash.match(/(?:^#|&)sync_result=([^&]+)/);
    if (!m) return false;
    try {
      const b64 = decodeURIComponent(m[1]);
      const merged = JSON.parse(decodeURIComponent(escape(atob(b64))));
      if (Array.isArray(merged) && merged.length > 0) {
        state.playlists = merged;
        localStorage.setItem(STORAGE_KEYS.playlists, JSON.stringify(state.playlists));
        const nowIso = new Date().toISOString();
        localStorage.setItem(STORAGE_KEYS.lastSyncedAt, nowIso);
        updateStashBadge();
        updateSyncUI();
        history.replaceState(null, "", location.pathname + location.search);
        const totalTracks = state.playlists.reduce((s, p) => s + (p.tracks?.length || 0), 0);
        showToast(`Synced ${state.playlists.length} playlists (${totalTracks} tracks) with Home Server`);
        return true;
      }
    } catch {
      showToast("Failed to apply sync result from Home Server");
    }
    history.replaceState(null, "", location.pathname + location.search);
    return false;
  }

  // --- Bootstrap ---
  async function init() {
    applyTheme(localStorage.getItem(STORAGE_KEYS.theme) || "light");
    loadPlaylists();
    loadHidden();
    consumeSyncResult();
    updateStashBadge();
    setupDialogFallbacks();
    setupKeyboardShortcuts();
    bindEvents();
    readHashState();

    // Detect Studio Mode when hosted by server.py (Phase 3)
    try {
      const healthRes = await fetch("./api/health");
      if (healthRes.ok) {
        state.studioMode = true;
        els.modeBadge.hidden = false;
        const plRes = await fetch("./api/playlists");
        if (plRes.ok) {
          const serverPls = await plRes.json();
          if (Array.isArray(serverPls) && serverPls.length > 0) {
            state.playlists = serverPls;
            localStorage.setItem(STORAGE_KEYS.playlists, JSON.stringify(state.playlists));
            updateStashBadge();
          }
        }
      }
    } catch {
      // Public Mode (static hosting)
    }

    try {
      let loadedChunked = false;
      const manifestRes = await fetch("./data/catalog_manifest.json");
      if (manifestRes.ok) {
        const manifest = await manifestRes.json();
        const chunks = Array.isArray(manifest.chunks) ? manifest.chunks : [];
        if (chunks.length > 0) {
          loadedChunked = true;
          const firstRes = await fetch(`./data/${chunks[0]}`);
          if (!firstRes.ok) throw new Error(`HTTP ${firstRes.status}`);
          const firstData = await firstRes.json();
          state.catalog = Array.isArray(firstData) ? firstData : [];
          renderPopularTags();
          applyFilters({ syncHash: false });

          // Stream remaining chunks in background without blocking first paint
          (async () => {
            for (let i = 1; i < chunks.length; i++) {
              try {
                const cRes = await fetch(`./data/${chunks[i]}`);
                if (!cRes.ok) continue;
                const cData = await cRes.json();
                if (Array.isArray(cData) && cData.length > 0) {
                  state.catalog.push(...cData);
                  renderPopularTags();
                  applyFilters({ syncHash: false });
                }
              } catch {
                // Continue loading remaining chunks
              }
            }
          })();
          return;
        }
      }

      if (!loadedChunked) {
        const catalogUrl = state.studioMode ? "./api/catalog" : "./data/catalog.json";
        const res = await fetch(catalogUrl);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        state.catalog = Array.isArray(data) ? data : [];
      }
    } catch (err) {
      els.resultsSummary.textContent = `Failed to load catalog (${err.message}).`;
      return;
    }

    renderPopularTags();
    applyFilters({ syncHash: false });
  }

  init();
})();

