/* RideMesh Frontend Controller — XSS-safe DOM rendering (textContent only) */
(() => {
  "use strict";

  const CFG = window.RIDEMESH_CONFIG || {};
  const API_BASE = (CFG.apiBaseUrl || "/api").replace(/\/$/, "");

  const state = {
    hubs: [],
    hubMap: {},
    rides: [],
    selectedRideId: null,
    activeTab: "board",
    windowFilter: "",
    token: localStorage.getItem("rm_token") || "",
    user: JSON.parse(localStorage.getItem("rm_user") || "null"),
    map: null,
    routeLayer: null,
    markersLayer: null,
    activeJoinRideId: null,
    activeReportRideId: null,
  };

  const $ = (id) => document.getElementById(id);

  function showToast(msg) {
    const t = $("toast");
    t.textContent = msg;
    t.hidden = false;
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => {
      t.hidden = true;
    }, 3400);
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  async function apiFetch(path, options = {}) {
    const headers = Object.assign({ "Content-Type": "application/json" }, options.headers || {});
    if (state.token) {
      if (CFG.mode === "local") {
        headers["X-Local-Demo-Token"] = state.token;
      } else {
        headers["Authorization"] = `Bearer ${state.token}`;
      }
    }
    const res = await fetch(`${API_BASE}${path}`, {
      method: options.method || "GET",
      headers,
      body: options.body ? JSON.stringify(options.body) : undefined,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || `Request failed (${res.status})`);
    }
    return data;
  }

  function setAuth(token, user) {
    state.token = token;
    state.user = user;
    if (token && user) {
      localStorage.setItem("rm_token", token);
      localStorage.setItem("rm_user", JSON.stringify(user));
    } else {
      localStorage.removeItem("rm_token");
      localStorage.removeItem("rm_user");
    }
    renderAuthButton();
  }

  function renderAuthButton() {
    const btn = $("authTriggerBtn");
    if (state.user) {
      btn.textContent = `${state.user.name.split(" ")[0]} · ${state.user.hostel || "KIIT"}`;
    } else {
      btn.textContent = "Sign In";
    }
  }

  function switchTab(tab) {
    const isMapOnlyMobile = tab === "map";
    const resolvedTab = isMapOnlyMobile ? "board" : tab;
    state.activeTab = tab;

    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("active", p.id === `tab-${resolvedTab}`);
    });
    document.querySelectorAll(".nav-pill").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === resolvedTab);
    });
    document.querySelectorAll(".mob-nav-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tab);
    });

    const heroStrip = document.querySelector(".hero-strip");
    if (heroStrip) {
      heroStrip.style.display = resolvedTab === "board" ? "block" : "none";
    }

    const mapAside = $("mapAside");
    const boardCol = document.querySelector(".board-col");
    if (window.innerWidth < 1024) {
      mapAside.classList.toggle("mobile-visible", isMapOnlyMobile);
      boardCol.style.display = isMapOnlyMobile ? "none" : "block";
    } else {
      mapAside.classList.remove("mobile-visible");
      boardCol.style.display = "block";
    }

    if (state.map && (resolvedTab === "board" || isMapOnlyMobile)) {
      setTimeout(() => state.map.invalidateSize(), 120);
    }
    if (resolvedTab === "trips" && state.user) {
      loadMyActivity();
    }
  }

  function populateHubSelect(selectEl, includeBlankLabel) {
    selectEl.replaceChildren();
    if (includeBlankLabel) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = includeBlankLabel;
      selectEl.appendChild(opt);
    }
    for (const h of state.hubs) {
      const opt = document.createElement("option");
      opt.value = h.id;
      opt.textContent = `${h.name} (${h.zone})`;
      selectEl.appendChild(opt);
    }
  }

  function initMap() {
    if (typeof L === "undefined" || state.map) return;
    state.map = L.map("corridorMap", { zoomControl: true }).setView([20.308, 85.826], 12);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: "&copy; OpenStreetMap",
      maxZoom: 18,
    }).addTo(state.map);
    state.markersLayer = L.layerGroup().addTo(state.map);
    state.routeLayer = L.layerGroup().addTo(state.map);
    drawAllHubs();
  }

  function drawAllHubs() {
    if (!state.markersLayer) return;
    state.markersLayer.clearLayers();
    for (const h of state.hubs) {
      L.circleMarker([h.lat, h.lon], {
        radius: 6,
        color: "#15171a",
        weight: 2,
        fillColor: "#c2590a",
        fillOpacity: 0.9,
      })
        .bindPopup(`${h.name}`)
        .addTo(state.markersLayer);
    }
  }

  async function inspectRideOnMap(ride) {
    state.selectedRideId = ride.rideId;
    document.querySelectorAll(".ride-card").forEach((c) => {
      c.classList.toggle("selected", c.dataset.rideId === ride.rideId);
    });

    $("mapRouteTitle").textContent = `${ride.originShort} → ${ride.destShort}`;
    $("statDist").textContent = `${ride.distanceKm} km`;
    $("statEta").textContent = `${ride.durationMin} min`;
    $("statFare").textContent = `₹${ride.estimatedSplitPerRiderInr}`;

    try {
      const data = await apiFetch(
        `/route-preview?originId=${encodeURIComponent(ride.originId)}&destId=${encodeURIComponent(ride.destId)}`
      );
      const r = data.route;
      $("mapSourceTag").textContent = r.source === "amazon-location-service" ? "AWS Location" : "Corridor Engine";
      if (state.map && state.routeLayer) {
        state.routeLayer.clearLayers();
        const latlngs = (r.geometry || []).map((pt) => [pt[1], pt[0]]);
        if (latlngs.length >= 2) {
          const line = L.polyline(latlngs, { color: "#0f766e", weight: 5, opacity: 0.85 }).addTo(state.routeLayer);
          state.map.fitBounds(line.getBounds(), { padding: [28, 28] });
        }
      }
    } catch {
      // Keep basic stats if preview fails
    }
  }

  function renderRides() {
    const container = $("ridesList");
    container.replaceChildren();
    $("boardSummary").textContent = `${state.rides.length} verified ride${state.rides.length === 1 ? "" : "s"} · Estimated split only (no in-app payments)`;

    if (!state.rides.length) {
      const empty = el("div", "panel-card");
      empty.appendChild(el("strong", "", "No rides match this corridor & window yet."));
      empty.appendChild(el("p", "muted", "Post your ride or click '+ Watch Window' to get an SQS/SNS alert when someone posts."));
      container.appendChild(empty);
      return;
    }

    for (const ride of state.rides) {
      const card = el("article", "ride-card");
      card.dataset.rideId = ride.rideId;
      if (state.selectedRideId === ride.rideId) card.classList.add("selected");

      // Top row
      const top = el("div", "ride-top");
      const timeBlock = el("div", "time-block");
      timeBlock.appendChild(el("span", "dep-time", ride.departureTime));
      timeBlock.appendChild(el("span", "dep-date", `${ride.departureDate} · ${ride.vehicleType}`));
      top.appendChild(timeBlock);

      const badges = el("div", "badge-row");
      if (ride.matchType === "CORRIDOR_STOP") {
        badges.appendChild(el("span", "tag tag-match", `${ride.matchScore}% Corridor Match`));
      } else if (ride.matchType === "EXACT_ROUTE") {
        badges.appendChild(el("span", "tag tag-match", "Exact Route"));
      }
      if (ride.womenOnly) badges.appendChild(el("span", "tag tag-women", "Women-Only"));
      if (ride.status === "FULL" || ride.seatsAvailable < 1) {
        badges.appendChild(el("span", "tag tag-full", "Full"));
      } else {
        badges.appendChild(el("span", "tag", `${ride.seatsAvailable}/${ride.totalSeats} seats left`));
      }
      top.appendChild(badges);
      card.appendChild(top);

      // Route line
      const routeLine = el("div", "route-line");
      routeLine.appendChild(el("span", "", ride.originName));
      routeLine.appendChild(el("span", "route-arrow", "→"));
      routeLine.appendChild(el("span", "", ride.destName));
      card.appendChild(routeLine);

      // Meta
      const meta = el("div", "ride-meta");
      meta.appendChild(el("span", "", `Host: ${ride.hostName} (${ride.hostHostel}) ✓`));
      meta.appendChild(el("span", "", `Pickup: ${ride.pickupPoint}`));
      card.appendChild(meta);

      if (ride.notes) {
        card.appendChild(el("div", "ride-notes", ride.notes));
      }

      // Bottom row
      const bottom = el("div", "ride-bottom");
      const fareBox = el("div", "fare-box");
      fareBox.appendChild(el("span", "fare-split", `Est. ₹${ride.estimatedSplitPerRiderInr} / person`));
      fareBox.appendChild(el("span", "fare-sub", `Est. total ₹${ride.estimatedTotalFareInr} (${ride.distanceKm} km)`));
      bottom.appendChild(fareBox);

      const actions = el("div", "ride-actions");
      const traceBtn = el("button", "btn-outline", "Map");
      traceBtn.type = "button";
      traceBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        inspectRideOnMap(ride);
        if (window.innerWidth < 1024) switchTab("map");
      });
      actions.appendChild(traceBtn);

      if (!ride.isOwnRide && ride.seatsAvailable > 0 && ride.status === "OPEN") {
        const joinBtn = el("button", "btn-primary", "Request Seat");
        joinBtn.type = "button";
        joinBtn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          openJoinModal(ride);
        });
        actions.appendChild(joinBtn);
      }

      const repBtn = el("button", "btn-ghost", "Report");
      repBtn.type = "button";
      repBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        openReportModal(ride);
      });
      actions.appendChild(repBtn);

      bottom.appendChild(actions);
      card.appendChild(bottom);

      card.addEventListener("click", () => inspectRideOnMap(ride));
      container.appendChild(card);
    }

    if (!state.selectedRideId && state.rides.length) {
      inspectRideOnMap(state.rides[0]);
    }
  }

  async function loadRides() {
    const params = new URLSearchParams();
    const o = $("filterOrigin").value;
    const d = $("filterDest").value;
    const dt = $("filterDate").value;
    const wo = $("filterWomenOnly").checked;
    if (o) params.set("originId", o);
    if (d) params.set("destId", d);
    if (dt) params.set("date", dt);
    if (state.windowFilter) params.set("windowId", state.windowFilter);
    if (wo) params.set("womenOnly", "true");

    const q = params.toString();
    const data = await apiFetch(`/rides${q ? `?${q}` : ""}`);
    state.rides = data.rides || [];
    renderRides();
  }

  function openModal(id) {
    $(id).hidden = false;
  }

  function closeModal(id) {
    $(id).hidden = true;
  }

  function requireAuthOrPrompt() {
    if (state.user && state.token) return true;
    openModal("authModal");
    showToast("Sign in with a verified campus account first.");
    return false;
  }

  function openJoinModal(ride) {
    if (!requireAuthOrPrompt()) return;
    state.activeJoinRideId = ride.rideId;
    $("joinRideSummary").textContent = `${ride.originShort} → ${ride.destShort} on ${ride.departureDate} at ${ride.departureTime}`;
    $("joinPickupHub").value = $("filterOrigin").value || ride.originId;
    openModal("joinModal");
  }

  function openReportModal(ride) {
    if (!requireAuthOrPrompt()) return;
    state.activeReportRideId = ride.rideId;
    $("reportRideSummary").textContent = `Reporting ride ${ride.rideId} (${ride.hostName} · ${ride.originShort} → ${ride.destShort})`;
    openModal("reportModal");
  }

  async function loadMyActivity() {
    const actBox = $("activityContainer");
    const tripBox = $("tripRecordsContainer");
    actBox.replaceChildren();
    tripBox.replaceChildren();

    if (!state.user) {
      actBox.appendChild(el("p", "muted", "Sign in to view your posted rides, requests, and confirmed Trip Records."));
      return;
    }

    try {
      const data = await apiFetch("/my/activity");

      // Hosted rides + incoming requests
      if (data.hosted && data.hosted.length) {
        for (const block of data.hosted) {
          const card = el("div", "trip-card");
          card.appendChild(
            el("strong", "", `Hosting: ${block.ride.originShort} → ${block.ride.destShort} (${block.ride.departureDate} ${block.ride.departureTime})`)
          );
          card.appendChild(el("span", "muted", `Seats remaining: ${block.ride.seatsAvailable} · Pickup: ${block.ride.pickupPoint}`));

          if (!block.requests.length) {
            card.appendChild(el("span", "muted", "No join requests yet."));
          } else {
            for (const req of block.requests) {
              const row = el("div", "ride-bottom");
              const info = el("div", "", `${req.riderName} (${req.riderHostel}) · Stop: ${req.pickupHubId} [${req.status}]`);
              row.appendChild(info);
              if (req.status === "PENDING") {
                const btns = el("div", "ride-actions");
                const appBtn = el("button", "btn-emerald", "Confirm Pickup");
                appBtn.type = "button";
                appBtn.addEventListener("click", async () => {
                  try {
                    await apiFetch(`/rides/${block.ride.rideId}/requests/${req.reqId}/approve`, { method: "POST" });
                    showToast("Rider confirmed and Trip Record updated!");
                    loadMyActivity();
                    loadRides();
                  } catch (err) {
                    showToast(err.message);
                  }
                });
                const rejBtn = el("button", "btn-ghost", "Decline");
                rejBtn.type = "button";
                rejBtn.addEventListener("click", async () => {
                  try {
                    await apiFetch(`/rides/${block.ride.rideId}/requests/${req.reqId}/reject`, { method: "POST" });
                    showToast("Request declined.");
                    loadMyActivity();
                  } catch (err) {
                    showToast(err.message);
                  }
                });
                btns.appendChild(appBtn);
                btns.appendChild(rejBtn);
                row.appendChild(btns);
              }
              card.appendChild(row);
            }
          }
          actBox.appendChild(card);
        }
      }

      // Outgoing requests
      if (data.myRequests && data.myRequests.length) {
        for (const req of data.myRequests) {
          const card = el("div", "trip-card");
          card.appendChild(el("strong", "", `Your seat request for ${req.rideId}`));
          card.appendChild(el("span", "muted", `Pickup hub: ${req.pickupHubId} · Status: ${req.status}`));
          actBox.appendChild(card);
        }
      }

      if (!actBox.children.length) {
        actBox.appendChild(el("p", "muted", "No hosted rides or outgoing requests yet."));
      }

      // Verified Trip Records
      if (data.confirmedTrips && data.confirmedTrips.length) {
        for (const trip of data.confirmedTrips) {
          const card = el("div", "trip-card");
          const head = el("div", "ride-top");
          head.appendChild(el("strong", "", `Trip Record · ${trip.rideId}`));
          head.appendChild(el("span", "pin-pill", `PIN ${trip.tripPin}`));
          card.appendChild(head);
          card.appendChild(
            el("span", "", `${state.hubMap[trip.originId]?.short || trip.originId} → ${state.hubMap[trip.destId]?.short || trip.destId} · ${trip.departureDate} ${trip.departureTime}`)
          );
          card.appendChild(el("span", "muted", `Host: ${trip.hostName} (${trip.hostHostel}) · Gate: ${trip.pickupPoint}`));
          if (trip.contactHint) card.appendChild(el("span", "muted", `Coordination: ${trip.contactHint}`));

          const pax = trip.passengers || [];
          card.appendChild(
            el("span", "", `Confirmed co-riders (${pax.length}): ${pax.length ? pax.map((p) => `${p.name} @ ${p.pickupHubName}`).join(", ") : "Waiting for co-riders"}`)
          );

          const actions = el("div", "ride-actions");
          const sosBtn = el("button", "btn-danger", trip.sosTriggered ? "SOS Sent ✓" : "Trigger Trip SOS");
          sosBtn.type = "button";
          sosBtn.addEventListener("click", async () => {
            try {
              await apiFetch(`/sos/${trip.rideId}`, {
                method: "POST",
                body: { note: "Live Trip Record SOS check-in" },
              });
              showToast("SOS logged and dispatched via SNS!");
              loadMyActivity();
            } catch (err) {
              showToast(err.message);
            }
          });
          actions.appendChild(sosBtn);
          card.appendChild(actions);
          tripBox.appendChild(card);
        }
      } else {
        tripBox.appendChild(el("p", "muted", "Confirmed Trip Records and safety PINs appear here."));
      }
    } catch (err) {
      showToast(err.message);
    }
  }

  async function cognitoSignIn(email, password) {
    const endpoint = `https://cognito-idp.${CFG.region || "eu-north-1"}.amazonaws.com/`;
    const res = await fetch(endpoint, {
      method: "POST",
      headers: {
        "Content-Type": "application/x-amz-json-1.1",
        "X-Amz-Target": "AWSCognitoIdentityProviderService.InitiateAuth",
      },
      body: JSON.stringify({
        AuthFlow: "USER_PASSWORD_AUTH",
        ClientId: CFG.cognitoClientId,
        AuthParameters: { USERNAME: email, PASSWORD: password },
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.message || "Cognito sign-in failed.");
    const idToken = data.AuthenticationResult.IdToken;
    const payload = JSON.parse(atob(idToken.split(".")[1].replace(/-/g, "+").replace(/_/g, "/")));
    setAuth(idToken, {
      sub: payload.sub,
      email: payload.email || email,
      name: payload.name || email.split("@")[0],
      hostel: payload["custom:hostel"] || "KIIT Hostel",
    });
  }

  function renderDemoPersonas() {
    const box = $("demoPersonaButtons");
    box.replaceChildren();
    const list = CFG.demoStudents || [];
    if (!list.length) {
      $("demoPersonasBox").hidden = true;
      return;
    }
    for (const p of list) {
      const btn = el("button", "btn-outline", p.label);
      btn.type = "button";
      btn.addEventListener("click", async () => {
        try {
          if (CFG.mode === "local") {
            setAuth(p.id, { sub: p.id, name: p.name, email: p.email, hostel: p.hostel });
          } else if (p.password && CFG.cognitoClientId) {
            await cognitoSignIn(p.email, p.password);
          } else {
            showToast("Use Cognito email/password below.");
            return;
          }
          closeModal("authModal");
          showToast(`Signed in as ${p.name}`);
          loadRides();
          if (state.activeTab === "trips") loadMyActivity();
        } catch (err) {
          showToast(err.message);
        }
      });
      box.appendChild(btn);
    }
  }

  function bindEvents() {
    document.querySelectorAll(".nav-pill, .mob-nav-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    document.querySelectorAll("[data-close-modal]").forEach((btn) => {
      btn.addEventListener("click", () => closeModal(btn.dataset.closeModal));
    });

    $("authTriggerBtn").addEventListener("click", () => openModal("authModal"));

    $("filterForm").addEventListener("submit", (e) => {
      e.preventDefault();
      loadRides().catch((err) => showToast(err.message));
    });

    $("resetFiltersBtn").addEventListener("click", () => {
      $("filterOrigin").value = "";
      $("filterDest").value = "";
      $("filterDate").value = "";
      $("filterWomenOnly").checked = false;
      state.windowFilter = "";
      document.querySelectorAll("#windowChips .chip").forEach((c) => {
        c.classList.toggle("active", c.dataset.window === "");
      });
      loadRides().catch((err) => showToast(err.message));
    });

    document.querySelectorAll("#windowChips .chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        state.windowFilter = chip.dataset.window || "";
        document.querySelectorAll("#windowChips .chip").forEach((c) => c.classList.remove("active"));
        chip.classList.add("active");
        loadRides().catch((err) => showToast(err.message));
      });
    });

    $("cognitoLoginForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const email = $("loginEmail").value.trim();
      const pwd = $("loginPassword").value;
      if (CFG.mode === "local") {
        showToast("Use an Instant Demo Student button above in local mode.");
        return;
      }
      try {
        await cognitoSignIn(email, pwd);
        closeModal("authModal");
        showToast("Signed in via Amazon Cognito!");
        loadRides();
      } catch (err) {
        showToast(err.message);
      }
    });

    $("postRideForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!requireAuthOrPrompt()) return;
      try {
        await apiFetch("/rides", {
          method: "POST",
          body: {
            originId: $("postOrigin").value,
            destId: $("postDest").value,
            pickupPoint: $("postPickup").value,
            departureDate: $("postDate").value,
            departureTime: $("postTime").value,
            totalSeats: Number($("postSeats").value),
            vehicleType: $("postVehicle").value,
            notes: $("postNotes").value,
            contactHint: $("postContact").value,
            womenOnly: $("postWomenOnly").checked,
          },
        });
        e.target.reset();
        $("postDate").value = "2026-12-14";
        $("postTime").value = "10:00";
        $("postSeats").value = "3";
        showToast("Ride published to Term-Break Board!");
        switchTab("board");
        await loadRides();
      } catch (err) {
        showToast(err.message);
      }
    });

    $("joinForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!state.activeJoinRideId) return;
      try {
        await apiFetch(`/rides/${state.activeJoinRideId}/join`, {
          method: "POST",
          body: {
            pickupHubId: $("joinPickupHub").value,
            pickupNote: $("joinPickupNote").value,
          },
        });
        closeModal("joinModal");
        $("joinPickupNote").value = "";
        showToast("Seat & pickup request sent to host!");
      } catch (err) {
        showToast(err.message);
      }
    });

    $("reportForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!state.activeReportRideId) return;
      try {
        await apiFetch("/reports", {
          method: "POST",
          body: {
            rideId: state.activeReportRideId,
            reason: $("reportReason").value,
            details: $("reportDetails").value,
          },
        });
        closeModal("reportModal");
        $("reportDetails").value = "";
        showToast("Safety report recorded & alert queued.");
      } catch (err) {
        showToast(err.message);
      }
    });

    $("openAlertModalBtn").addEventListener("click", () => {
      if (!requireAuthOrPrompt()) return;
      openModal("alertModal");
    });

    $("alertForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await apiFetch("/watchlist", {
          method: "POST",
          body: {
            originId: $("alertOrigin").value,
            destId: $("alertDest").value,
            departureDate: $("alertDate").value,
            windowId: $("alertWindow").value,
          },
        });
        closeModal("alertModal");
        showToast("Departure-window alert saved!");
      } catch (err) {
        showToast(err.message);
      }
    });

    $("refreshActivityBtn").addEventListener("click", loadMyActivity);
    window.addEventListener("resize", () => switchTab(state.activeTab));
  }

  async function init() {
    renderAuthButton();
    renderDemoPersonas();
    bindEvents();

    const hubData = await apiFetch("/hubs");
    state.hubs = hubData.hubs || [];
    for (const h of state.hubs) state.hubMap[h.id] = h;

    populateHubSelect($("filterOrigin"), "Any Campus / Stop");
    populateHubSelect($("filterDest"), "Station / Airport / Stop");
    populateHubSelect($("postOrigin"), null);
    populateHubSelect($("postDest"), null);
    populateHubSelect($("joinPickupHub"), null);
    populateHubSelect($("alertOrigin"), null);
    populateHubSelect($("alertDest"), null);

    $("postOrigin").value = "campus25";
    $("postDest").value = "airport";
    $("postDate").value = "2026-12-14";
    $("postTime").value = "10:00";
    $("alertOrigin").value = "patia";
    $("alertDest").value = "station";
    $("alertDate").value = "2026-12-14";

    initMap();
    await loadRides();
  }

  init().catch((err) => showToast(err.message || "Failed to load RideMesh."));
})();
