(() => {
  "use strict";

  const STORAGE_KEYS = {
    playlists: "opencamp_playlists_v1",
    hidden: "opencamp_hidden_v1",
    serverUrl: "opencamp_server_url_v1",
    lastSyncedAt: "opencamp_last_synced_v1",
  };

  const PRESETS = {
    vlog: ["CC0", "CC BY", "CC BY-NC"],
    monetize: ["CC0", "CC BY"],
    all: ["CC0", "CC BY", "CC BY-NC", "CC BY-SA", "CC BY-ND", "CC BY-NC-SA", "CC BY-NC-ND"],
  };

  const LICENSE_RANK = {
    "CC0": 1,
    "CC BY": 2,
    "CC BY-SA": 3,
    "CC BY-ND": 4,
    "CC BY-NC": 5,
    "CC BY-NC-SA": 6,
    "CC BY-NC-ND": 7,
  };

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
      playableOnly: true,
      nypOnly: false,
      stashedOnly: false,
      showHidden: false,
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
    openPlaylistsBtn: $("openPlaylistsBtn"),
    openScraperBtn: $("openScraperBtn"),
    stashCountBadge: $("stashCountBadge"),
    searchInput: $("searchInput"),
    mobileFilterToggle: $("mobileFilterToggle"),
    activeFilterCount: $("activeFilterCount"),
    filterDeck: $("filterDeck"),
    sortSelect: $("sortSelect"),
    licenseCheckboxes: $("licenseCheckboxes"),
    playableOnlyToggle: $("playableOnlyToggle"),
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
    playlistsDialog: $("playlistsDialog"),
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
    lastSyncedLabel: $("lastSyncedLabel"),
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
    const unique = new Set();
    for (const pl of state.playlists) {
      for (const t of pl.tracks) {
        unique.add(itemKey(t));
      }
    }
    els.stashCountBadge.textContent = String(unique.size);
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

  function applyFilters({ syncHash = true } = {}) {
    const f = state.filters;
    const q = f.q.trim().toLowerCase();

    const filtered = state.catalog.filter((album) => {
      const hidden = state.hiddenUrls.has(album.album_url);
      if (hidden && !f.showHidden) return false;

      if (f.playableOnly && !album.embed_id) {
        return false;
      }

      if (f.licenses.size > 0 && !f.licenses.has(album.license_type)) {
        return false;
      }

      if (f.nypOnly && album.minimum_price !== 0) {
        return false;
      }

      if (f.stashedOnly && !isAlbumStashed(album.album_url)) {
        return false;
      }

      if (f.duration !== "any") {
        const durs = getMatchingTrackDurations(album);
        if (durs.length === 0) return false;
        const matchesDur = durs.some((d) => {
          if (f.duration === "short") return d < 120;
          if (f.duration === "medium") return d >= 120 && d <= 300;
          if (f.duration === "long") return d > 300;
          return true;
        });
        if (!matchesDur) return false;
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
          album.title,
          album.artist,
          album.license_type,
          ...(album.tags || []),
          ...(album.tracks || []).map((t) => t.title),
        ]
          .join(" ")
          .toLowerCase();
        if (!hay.includes(q)) return false;
      }

      return true;
    });

    filtered.sort((a, b) => {
      if (f.sort === "newest") {
        return (b.release_date || "").localeCompare(a.release_date || "");
      }
      if (f.sort === "permissive") {
        return (LICENSE_RANK[a.license_type] || 99) - (LICENSE_RANK[b.license_type] || 99);
      }
      if (f.sort === "shuffle") {
        return (state.shuffleOrder.get(a.album_url) || 0) - (state.shuffleOrder.get(b.album_url) || 0);
      }
      return (b.scraped_at || "").localeCompare(a.scraped_at || "");
    });

    state.filtered = filtered;
    state.renderedCount = 0;
    state.keyboardIndex = -1;
    els.catalogGrid.innerHTML = "";
    renderNextBatch();
    updateFilterUI();
    if (syncHash) writeHashState();
  }

  function updateFilterUI() {
    const f = state.filters;
    els.resultsSummary.textContent = `Showing ${state.filtered.length} of ${state.catalog.length} releases`;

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
    if (!f.playableOnly) params.set("unplayable", "1");
    if (f.nypOnly) params.set("nyp", "1");
    if (f.stashedOnly) params.set("stashed", "1");
    if (f.showHidden) params.set("hidden", "1");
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
    f.playableOnly = params.get("unplayable") !== "1";
    f.nypOnly = params.get("nyp") === "1";
    f.stashedOnly = params.get("stashed") === "1";
    f.showHidden = params.get("hidden") === "1";
    if (params.has("sort")) f.sort = params.get("sort") || "recent";

    els.searchInput.value = f.q;
    els.playableOnlyToggle.checked = f.playableOnly;
    els.nypOnlyToggle.checked = f.nypOnly;
    els.stashedOnlyToggle.checked = f.stashedOnly;
    els.showHiddenToggle.checked = f.showHidden;
    els.sortSelect.value = f.sort;
  }

  // --- Card Rendering ---
  function renderNextBatch() {
    const start = state.renderedCount;
    const slice = state.filtered.slice(start, start + BATCH_SIZE);
    const frag = document.createDocumentFragment();

    slice.forEach((album, offset) => {
      const card = buildAlbumCard(album, start + offset);
      frag.appendChild(card);
    });

    els.catalogGrid.appendChild(frag);
    state.renderedCount += slice.length;
    els.loadMoreWrap.hidden = state.renderedCount >= state.filtered.length;
  }

  function buildAlbumCard(album, index) {
    const card = document.createElement("article");
    card.className = "album-card";
    card.dataset.index = String(index);
    card.dataset.albumUrl = album.album_url;

    const usage = getUsageInfo(album.album_url);
    const priceLabel = formatPrice(album.minimum_price);
    const isHidden = state.hiddenUrls.has(album.album_url);
    const stashed = isAlbumStashed(album.album_url);

    const coverHtml = album.cover_url
      ? `<img class="album-cover" src="${escapeHtml(album.cover_url)}" alt="${escapeHtml(album.title)} cover" loading="lazy">`
      : `<div class="album-cover-placeholder" aria-hidden="true">♪</div>`;

    const tagsHtml = (album.tags || [])
      .slice(0, 6)
      .map((t) => `<button type="button" class="card-tag-btn" data-tag="${escapeHtml(t.toLowerCase())}">${escapeHtml(t)}</button>`)
      .join("");

    const usedHtml = usage.count > 0
      ? `<span class="used-badge" title="Used in: ${escapeHtml(usage.names.join(", "))}">✓ Used in ${usage.count} playlist${usage.count > 1 ? "s" : ""}</span>`
      : "";

    card.innerHTML = `
      <div class="card-top">
        ${coverHtml}
        <div class="card-meta">
          <h2 class="card-title">${escapeHtml(album.title)}</h2>
          <p class="card-artist">${escapeHtml(album.artist)}</p>
          <div class="badge-row">
            <span class="license-badge ${licenseBadgeClass(album.license_type)}">${escapeHtml(album.license_type)}${album.license_version ? ` ${escapeHtml(album.license_version)}` : ""}</span>
            ${priceLabel ? `<span class="meta-pill">${escapeHtml(priceLabel)}</span>` : ""}
            ${album.release_date ? `<span class="meta-pill">${escapeHtml(album.release_date)}</span>` : ""}
            ${usedHtml}
          </div>
        </div>
      </div>
      <div class="card-tags">${tagsHtml}</div>
    `;

    // Tracklist
    const tracks = Array.isArray(album.tracks) ? album.tracks : [];
    if (tracks.length > 0) {
      const toggleBtn = document.createElement("button");
      toggleBtn.type = "button";
      toggleBtn.className = "tracklist-toggle";
      const expandedByDefault = tracks.length <= 4;
      toggleBtn.textContent = `${expandedByDefault ? "▾" : "▸"} ${tracks.length} track${tracks.length > 1 ? "s" : ""}`;

      const list = document.createElement("ul");
      list.className = "tracklist";
      list.hidden = !expandedByDefault;

      for (const tr of tracks) {
        const li = document.createElement("li");
        li.className = "track-row";
        const dur = formatDuration(tr.duration);
        li.innerHTML = `
          <span class="track-name" title="${escapeHtml(tr.title)}">${escapeHtml(tr.title)}</span>
          ${dur ? `<span class="track-dur">${dur}</span>` : ""}
          <button type="button" class="btn btn-xs btn-secondary track-play-btn" aria-label="Preview ${escapeHtml(tr.title)}">▶</button>
          <button type="button" class="btn btn-xs btn-primary track-stash-btn" aria-label="Stash ${escapeHtml(tr.title)}">★</button>
        `;
        li.querySelector(".track-play-btn").addEventListener("click", () => {
          openBottomPlayer(album, tr);
        });
        li.querySelector(".track-stash-btn").addEventListener("click", () => {
          openStashDialog({
            itemType: "track",
            albumUrl: album.album_url,
            albumTitle: album.title,
            trackTitle: tr.title,
            trackUrl: tr.track_url || album.album_url,
            artist: album.artist,
            licenseType: album.license_type,
            licenseVersion: album.license_version,
            licenseUrl: album.license_url,
            customCreditNote: album.custom_credit_note,
          });
        });
        list.appendChild(li);
      }

      toggleBtn.addEventListener("click", () => {
        list.hidden = !list.hidden;
        toggleBtn.textContent = `${list.hidden ? "▸" : "▾"} ${tracks.length} track${tracks.length > 1 ? "s" : ""}`;
      });
      card.append(toggleBtn, list);
    }

    // Tag click handlers
    for (const tBtn of card.querySelectorAll(".card-tag-btn")) {
      tBtn.addEventListener("click", (e) => toggleTag(tBtn.dataset.tag, e.altKey ? "exclude" : "include"));
    }

    // Actions row
    const actions = document.createElement("div");
    actions.className = "card-actions";

    if (album.embed_id) {
      const previewBtn = document.createElement("button");
      previewBtn.type = "button";
      previewBtn.className = "btn btn-sm btn-secondary";
      previewBtn.textContent = "▶ Preview";
      previewBtn.addEventListener("click", () => openBottomPlayer(album, tracks[0] || null));
      actions.appendChild(previewBtn);
    }

    const stashBtn = document.createElement("button");
    stashBtn.type = "button";
    stashBtn.className = "btn btn-sm btn-primary";
    stashBtn.textContent = stashed ? "★ Stashed" : "★ Stash Album";
    stashBtn.addEventListener("click", () => stashAlbum(album));

    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "btn btn-sm btn-secondary";
    copyBtn.textContent = "Copy Credit";
    copyBtn.addEventListener("click", () => copyAlbumCredit(album));

    const link = document.createElement("a");
    link.className = "btn btn-sm btn-ghost";
    link.href = album.album_url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = "↗ Bandcamp";

    const hideBtn = document.createElement("button");
    hideBtn.type = "button";
    hideBtn.className = "btn btn-sm btn-ghost";
    hideBtn.textContent = isHidden ? "Unhide" : "Hide";
    hideBtn.addEventListener("click", () => {
      if (state.hiddenUrls.has(album.album_url)) {
        state.hiddenUrls.delete(album.album_url);
      } else {
        state.hiddenUrls.add(album.album_url);
      }
      saveHidden();
      applyFilters();
    });

    actions.append(stashBtn, copyBtn, link, hideBtn);
    card.appendChild(actions);
    return card;
  }

  function stashAlbum(album) {
    openStashDialog({
      itemType: "album",
      albumUrl: album.album_url,
      albumTitle: album.title,
      trackTitle: "",
      trackUrl: album.album_url,
      artist: album.artist,
      licenseType: album.license_type,
      licenseVersion: album.license_version,
      licenseUrl: album.license_url,
      customCreditNote: album.custom_credit_note,
    });
  }

  function copyAlbumCredit(album) {
    const credit = buildTasLCredit({
      albumUrl: album.album_url,
      albumTitle: album.title,
      trackTitle: album.title,
      trackUrl: album.album_url,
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
    if (album.embed_id) {
      const iframe = document.createElement("iframe");
      iframe.title = `Bandcamp player for ${title}`;
      iframe.seamless = true;
      iframe.src = `https://bandcamp.com/EmbeddedPlayer/album=${encodeURIComponent(album.embed_id)}/size=small/bgcol=1e211f/linkcol=4e8a63/transparent=true/`;
      els.playerEmbedWrap.appendChild(iframe);
    } else {
      const note = document.createElement("span");
      note.className = "muted small-text";
      note.textContent = "No embedded player ID — use ↗ Bandcamp to listen.";
      els.playerEmbedWrap.appendChild(note);
    }

    els.bottomPlayer.hidden = false;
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
    applyFilters({ syncHash: false });
  }

  // --- Playlists Manager Dialog ---
  function openPlaylistsDialog() {
    renderPlaylistsSidebar();
    renderSelectedPlaylist();
    updateSyncUI();
    els.playlistsDialog.showModal();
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
            <div class="muted small-text">${escapeHtml(item.artist)} · <span class="license-badge ${licenseBadgeClass(item.licenseType)}">${escapeHtml(item.licenseType)}</span></div>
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
        state.playlists = incoming;
        loadPlaylists(); // ensure default exists
        savePlaylists();
        loadPlaylists();
        renderPlaylistsSidebar();
        renderSelectedPlaylist();
        applyFilters({ syncHash: false });
        showToast("Imported playlists successfully");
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
        const album = state.filtered[state.keyboardIndex];
        if (album) stashAlbum(album);
      } else if (key === "c" && state.keyboardIndex >= 0) {
        const album = state.filtered[state.keyboardIndex];
        if (album) copyAlbumCredit(album);
      }
    });
  }

  // --- Event Listeners ---
  function bindEvents() {
    els.searchInput.addEventListener("input", (e) => {
      state.filters.q = e.target.value;
      applyFilters();
    });

    els.mobileFilterToggle.addEventListener("click", () => {
      const open = els.filterDeck.classList.toggle("open");
      els.mobileFilterToggle.setAttribute("aria-expanded", String(open));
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

    els.playableOnlyToggle.addEventListener("change", (e) => {
      state.filters.playableOnly = e.target.checked;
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
        state.catalog.forEach((a) => state.shuffleOrder.set(a.album_url, Math.random()));
      }
      applyFilters();
    });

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
        playableOnly: true,
        nypOnly: false,
        stashedOnly: false,
        showHidden: false,
        sort: "recent",
      };
      els.searchInput.value = "";
      els.playableOnlyToggle.checked = true;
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
        stashAlbum(album);
      }
    });

    els.openPlaylistsBtn.addEventListener("click", openPlaylistsDialog);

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
      location.href = `${serverUrl}/sync?return=${returnUrl}#data=${encoded}`;
    });
  }

  // --- Bootstrap ---
  async function init() {
    loadPlaylists();
    loadHidden();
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
        els.openScraperBtn.hidden = false;
      }
    } catch {
      // Public Mode (static hosting)
    }

    try {
      const catalogUrl = state.studioMode ? "./api/catalog" : "./data/catalog.json";
      const res = await fetch(catalogUrl);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      state.catalog = Array.isArray(data) ? data : [];
    } catch (err) {
      els.resultsSummary.textContent = `Failed to load catalog.json (${err.message}).`;
      return;
    }

    renderPopularTags();
    applyFilters({ syncHash: false });
  }

  init();
})();

