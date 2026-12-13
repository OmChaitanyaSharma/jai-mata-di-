/* RideMesh Frontend Controller — XSS-safe DOM rendering (textContent only) */
(() => {
  "use strict";

  const CFG = window.RIDEMESH_CONFIG || {};
  const API_BASE = (CFG.apiBaseUrl || "/api").replace(/\/$/, "");

  const WINDOW_META = [
    { id: "EARLY_MORNING", label: "Early Morning", range: "04:00 - 07:59" },
    { id: "MIDDAY", label: "Midday", range: "08:00 - 13:59" },
    { id: "EVENING", label: "Evening", range: "14:00 - 18:59" },
    { id: "LATE_NIGHT", label: "Late Night", range: "19:00 - 23:59" },
  ];

  const state = {
    hubs: [],
    hubMap: {},
    rides: [],
    selectedRide: null,
    activeTab: "board",
    windowFilter: "",
    token: localStorage.getItem("rm_token") || "",
    user: JSON.parse(localStorage.getItem("rm_user") || "null"),
    pendingSignupEmail: "",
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
    renderAuthState();
  }

  function renderAuthState() {
    const btn = $("authTriggerBtn");
    const signedPanel = $("signedInPanel");
    if (state.user) {
      btn.textContent = `${state.user.name.split(" ")[0]} · ${state.user.hostel || "KIIT"}`;
      signedPanel.hidden = false;
      $("signedInSummary").textContent = `${state.user.name} (${state.user.email}) · Verified Campus Account`;
    } else {
      btn.textContent = "Sign In";
      signedPanel.hidden = true;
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

    const heroStrip = $("heroStrip");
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
    if (resolvedTab === "trips") {
      loadMyActivity();
    }
    if (resolvedTab === "post") {
      updatePostSplitPreview();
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
      const marker = L.circleMarker([h.lat, h.lon], {
        radius: 7,
        color: "#15171a",
        weight: 2,
        fillColor: "#c2590a",
        fillOpacity: 0.92,
      });

      const popup = el("div", "stack-gap");
      popup.appendChild(el("strong", "", h.name));
      popup.appendChild(el("span", "muted", h.zone));
      const row = el("div", "ride-actions");

      const fromBtn = el("button", "btn-outline", "From Here");
      fromBtn.type = "button";
      fromBtn.addEventListener("click", () => {
        $("filterOrigin").value = h.id;
        loadRides().catch((err) => showToast(err.message));
        marker.closePopup();
        showToast(`Filtering from ${h.short}`);
      });

      const toBtn = el("button", "btn-primary", "To Here");
      toBtn.type = "button";
      toBtn.addEventListener("click", () => {
        $("filterDest").value = h.id;
        loadRides().catch((err) => showToast(err.message));
        marker.closePopup();
        showToast(`Filtering to ${h.short}`);
      });

      row.appendChild(fromBtn);
      row.appendChild(toBtn);
      popup.appendChild(row);
      marker.bindPopup(popup).addTo(state.markersLayer);
    }
  }

  async function inspectRideOnMap(ride) {
    state.selectedRide = ride;
    document.querySelectorAll(".ride-card").forEach((c) => {
      c.classList.toggle("selected", c.dataset.rideId === ride.rideId);
    });

    $("mapRouteTitle").textContent = `${ride.originShort} → ${ride.destShort}`;
    $("statDist").textContent = `${ride.distanceKm} km`;
    $("statEta").textContent = `${ride.durationMin} min`;
    $("statFare").textContent = `₹${ride.estimatedSplitPerRiderInr}`;

    const strip = $("mapActionStrip");
    const reqBtn = $("mapRequestSeatBtn");
    strip.hidden = false;
    reqBtn.disabled = ride.isOwnRide || ride.seatsAvailable < 1 || ride.status !== "OPEN";
    reqBtn.textContent = ride.isOwnRide ? "Your Ride" : ride.seatsAvailable > 0 ? "Request Seat" : "Full";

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
      // Keep cached card metrics
    }
  }

  function renderLoadingSkeletons() {
    const container = $("ridesList");
    container.replaceChildren();
    for (let i = 0; i < 3; i += 1) {
      container.appendChild(el("div", "skeleton-card"));
    }
  }

  function buildRideCard(ride) {
    const card = el("article", "ride-card");
    card.dataset.rideId = ride.rideId;
    if (state.selectedRide && state.selectedRide.rideId === ride.rideId) {
      card.classList.add("selected");
    }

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

    const routeLine = el("div", "route-line");
    routeLine.appendChild(el("span", "", ride.originName));
    routeLine.appendChild(el("span", "route-arrow", "→"));
    routeLine.appendChild(el("span", "", ride.destName));
    card.appendChild(routeLine);

    const meta = el("div", "ride-meta");
    meta.appendChild(el("span", "", `Host: ${ride.hostName} (${ride.hostHostel}) ✓`));
    meta.appendChild(el("span", "", `Pickup: ${ride.pickupPoint}`));
    card.appendChild(meta);

    if (ride.notes) {
      card.appendChild(el("div", "ride-notes", ride.notes));
    }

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
    return card;
  }

  function renderRides() {
    const container = $("ridesList");
    container.replaceChildren();

    const openSeatsTotal = state.rides.reduce((acc, r) => acc + Math.max(0, Number(r.seatsAvailable || 0)), 0);
    $("kpiRides").textContent = String(state.rides.length);
    $("kpiSeats").textContent = String(openSeatsTotal);
    $("boardSummary").textContent = `${state.rides.length} verified ride${state.rides.length === 1 ? "" : "s"} grouped by departure window · No in-app payments`;

    if (!state.rides.length) {
      const empty = el("div", "panel-card stack-gap");
      empty.appendChild(el("strong", "", "No rides match this corridor and departure window yet."));
      empty.appendChild(el("p", "muted", "Post your departure or create a Watch Window alert to get notified when a match appears."));
      const btnRow = el("div", "ride-actions");
      const postBtn = el("button", "btn-primary", "Post a Ride");
      postBtn.type = "button";
      postBtn.addEventListener("click", () => switchTab("post"));
      const watchBtn = el("button", "btn-outline", "+ Watch Window");
      watchBtn.type = "button";
      watchBtn.addEventListener("click", () => {
        if (requireAuthOrPrompt()) openModal("alertModal");
      });
      btnRow.appendChild(postBtn);
      btnRow.appendChild(watchBtn);
      empty.appendChild(btnRow);
      container.appendChild(empty);
      return;
    }

    // Group rides by Term-Break Departure Window
    for (const win of WINDOW_META) {
      const bucket = state.rides.filter((r) => r.windowId === win.id);
      if (!bucket.length) continue;

      const group = el("section", "window-group");
      const head = el("div", "window-group-head");
      head.appendChild(el("span", "window-group-title", `${win.label} (${bucket.length})`));
      head.appendChild(el("span", "window-group-range", win.range));
      group.appendChild(head);

      for (const ride of bucket) {
        group.appendChild(buildRideCard(ride));
      }
      container.appendChild(group);
    }

    if (!state.selectedRide && state.rides.length) {
      inspectRideOnMap(state.rides[0]);
    }
  }

  function updateFilterCounter() {
    let count = 0;
    if ($("filterOrigin").value) count += 1;
    if ($("filterDest").value) count += 1;
    if ($("filterDate").value) count += 1;
    if ($("filterWomenOnly").checked) count += 1;
    $("filterActiveCount").textContent = count ? `${count} active` : "All";
  }

  async function loadRides() {
    updateFilterCounter();
    renderLoadingSkeletons();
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
    try {
      const data = await apiFetch(`/rides${q ? `?${q}` : ""}`);
      state.rides = data.rides || [];
      renderRides();
    } catch (err) {
      const container = $("ridesList");
      container.replaceChildren();
      const errCard = el("div", "panel-card stack-gap");
      errCard.appendChild(el("strong", "", "Could not load departure board."));
      errCard.appendChild(el("p", "muted", err.message));
      const retry = el("button", "btn-primary", "Retry");
      retry.type = "button";
      retry.addEventListener("click", () => loadRides());
      errCard.appendChild(retry);
      container.appendChild(errCard);
    }
  }

  async function updatePostSplitPreview() {
    const o = $("postOrigin").value;
    const d = $("postDest").value;
    const seats = Math.max(1, Number($("postSeats").value || 3));
    if (!o || !d || o === d) {
      $("postPreviewText").textContent = "Choose distinct start and destination hubs";
      return;
    }
    try {
      const data = await apiFetch(`/route-preview?originId=${encodeURIComponent(o)}&destId=${encodeURIComponent(d)}`);
      const r = data.route;
      const split = Math.max(30, Math.round(r.estimatedTotalFareInr / (seats + 1)));
      $("postPreviewText").textContent = `${r.distanceKm} km · ~${r.durationMin} min · Est. ₹${r.estimatedTotalFareInr} cab (~₹${split}/person when full)`;
    } catch {
      $("postPreviewText").textContent = "Route preview ready";
    }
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

  async function shareTripRecord(trip) {
    const oName = state.hubMap[trip.originId]?.short || trip.originId;
    const dName = state.hubMap[trip.destId]?.short || trip.destId;
    const pax = (trip.passengers || []).map((p) => p.name).join(", ") || "None yet";
    const summary = `RideMesh Verified Trip (${trip.rideId})\nRoute: ${oName} -> ${dName}\nWhen: ${trip.departureDate} ${trip.departureTime}\nPickup Gate: ${trip.pickupPoint}\nHost: ${trip.hostName} (${trip.hostHostel})\nCo-riders: ${pax}\nSafety PIN: ${trip.tripPin}`;
    if (navigator.share) {
      try {
        await navigator.share({ title: `RideMesh Trip ${trip.rideId}`, text: summary });
        return;
      } catch {
        // Fallback to clipboard
      }
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(summary);
      showToast("Trip Pass copied to clipboard for sharing!");
    } else {
      showToast(summary);
    }
  }

  async function loadMyActivity() {
    const actBox = $("activityContainer");
    const tripBox = $("tripRecordsContainer");
    actBox.replaceChildren();
    tripBox.replaceChildren();

    if (!state.user) {
      const p = el("p", "muted", "Sign in to manage ride requests, cancel hosted rides, and view verified Trip Records.");
      const btn = el("button", "btn-primary", "Sign In Now");
      btn.type = "button";
      btn.addEventListener("click", () => openModal("authModal"));
      actBox.appendChild(p);
      actBox.appendChild(btn);
      tripBox.appendChild(el("p", "muted", "Confirmed Trip Records and safety PINs appear after sign-in."));
      return;
    }

    try {
      const data = await apiFetch("/my/activity");

      if (data.hosted && data.hosted.length) {
        for (const block of data.hosted) {
          const r = block.ride;
          const card = el("div", "trip-card");
          const top = el("div", "ride-top");
          top.appendChild(el("strong", "", `Hosting: ${r.originShort} → ${r.destShort} (${r.departureDate} ${r.departureTime})`));
          top.appendChild(el("span", r.status === "CANCELLED" ? "tag tag-full" : "tag", r.status));
          card.appendChild(top);
          card.appendChild(el("span", "muted", `Seats remaining: ${r.seatsAvailable} · Pickup: ${r.pickupPoint}`));

          if (!block.requests.length) {
            card.appendChild(el("span", "muted", "No join requests yet."));
          } else {
            for (const req of block.requests) {
              const row = el("div", "ride-bottom");
              row.appendChild(el("div", "", `${req.riderName} (${req.riderHostel}) · Stop: ${req.pickupHubId} [${req.status}]`));
              if (req.status === "PENDING") {
                const btns = el("div", "ride-actions");
                const appBtn = el("button", "btn-emerald", "Confirm Pickup");
                appBtn.type = "button";
                appBtn.addEventListener("click", async () => {
                  try {
                    await apiFetch(`/rides/${r.rideId}/requests/${req.reqId}/approve`, { method: "POST" });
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
                    await apiFetch(`/rides/${r.rideId}/requests/${req.reqId}/reject`, { method: "POST" });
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

          if (r.status !== "CANCELLED") {
            const cancelBtn = el("button", "btn-ghost", "Cancel Hosted Ride");
            cancelBtn.type = "button";
            cancelBtn.addEventListener("click", async () => {
              try {
                await apiFetch(`/rides/${r.rideId}/cancel`, { method: "POST" });
                showToast("Ride cancelled.");
                loadMyActivity();
                loadRides();
              } catch (err) {
                showToast(err.message);
              }
            });
            card.appendChild(cancelBtn);
          }

          actBox.appendChild(card);
        }
      }

      if (data.myRequests && data.myRequests.length) {
        for (const req of data.myRequests) {
          const card = el("div", "trip-card");
          card.appendChild(el("strong", "", `Your seat request for ${req.rideId}`));
          card.appendChild(el("span", "muted", `Pickup hub: ${req.pickupHubId} · Status: ${req.status}`));
          if (req.status === "PENDING") {
            const wdBtn = el("button", "btn-ghost", "Withdraw Request");
            wdBtn.type = "button";
            wdBtn.addEventListener("click", async () => {
              try {
                await apiFetch(`/rides/${req.rideId}/requests/${req.reqId}/withdraw`, { method: "POST" });
                showToast("Request withdrawn.");
                loadMyActivity();
              } catch (err) {
                showToast(err.message);
              }
            });
            card.appendChild(wdBtn);
          }
          actBox.appendChild(card);
        }
      }

      if (!actBox.children.length) {
        actBox.appendChild(el("p", "muted", "No hosted rides or outgoing requests yet."));
      }

      if (data.confirmedTrips && data.confirmedTrips.length) {
        for (const trip of data.confirmedTrips) {
          const card = el("div", "trip-card");
          const head = el("div", "ride-top");
          head.appendChild(el("strong", "", `Trip Pass · ${trip.rideId}`));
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
          const shareBtn = el("button", "btn-outline", "Share Trip Pass");
          shareBtn.type = "button";
          shareBtn.addEventListener("click", () => shareTripRecord(trip));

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
          actions.appendChild(shareBtn);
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

  async function cognitoCall(target, body) {
    const endpoint = `https://cognito-idp.${CFG.region || "eu-north-1"}.amazonaws.com/`;
    const res = await fetch(endpoint, {
      method: "POST",
      headers: {
        "Content-Type": "application/x-amz-json-1.1",
        "X-Amz-Target": `AWSCognitoIdentityProviderService.${target}`,
      },
      body: JSON.stringify(body),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.message || "Cognito request failed.");
    return data;
  }

  async function cognitoSignIn(email, password) {
    const data = await cognitoCall("InitiateAuth", {
      AuthFlow: "USER_PASSWORD_AUTH",
      ClientId: CFG.cognitoClientId,
      AuthParameters: { USERNAME: email, PASSWORD: password },
    });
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
    document.querySelectorAll(".nav-pill, .mob-nav-btn, .safety-quick-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    document.querySelectorAll("[data-close-modal]").forEach((btn) => {
      btn.addEventListener("click", () => closeModal(btn.dataset.closeModal));
    });

    $("authTriggerBtn").addEventListener("click", () => openModal("authModal"));
    $("signOutBtn").addEventListener("click", () => {
      setAuth("", null);
      closeModal("authModal");
      showToast("Signed out.");
      loadRides();
      if (state.activeTab === "trips") loadMyActivity();
    });

    $("showSignInTab").addEventListener("click", () => {
      $("showSignInTab").classList.add("active");
      $("showSignUpTab").classList.remove("active");
      $("cognitoLoginForm").hidden = false;
      $("cognitoSignUpForm").hidden = true;
      $("cognitoConfirmForm").hidden = true;
    });

    $("showSignUpTab").addEventListener("click", () => {
      $("showSignUpTab").classList.add("active");
      $("showSignInTab").classList.remove("active");
      $("cognitoLoginForm").hidden = true;
      $("cognitoSignUpForm").hidden = false;
      $("cognitoConfirmForm").hidden = true;
    });

    $("toggleFiltersBtn").addEventListener("click", () => {
      const form = $("filterForm");
      const open = form.classList.toggle("mobile-open");
      $("toggleFiltersBtn").setAttribute("aria-expanded", String(open));
    });

    $("mapBackToBoardBtn").addEventListener("click", () => switchTab("board"));
    $("mapRequestSeatBtn").addEventListener("click", () => {
      if (state.selectedRide) openJoinModal(state.selectedRide);
    });

    $("filterForm").addEventListener("submit", (e) => {
      e.preventDefault();
      $("filterForm").classList.remove("mobile-open");
      $("toggleFiltersBtn").setAttribute("aria-expanded", "false");
      loadRides();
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
      loadRides();
    });

    document.querySelectorAll("#windowChips .chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        state.windowFilter = chip.dataset.window || "";
        document.querySelectorAll("#windowChips .chip").forEach((c) => c.classList.remove("active"));
        chip.classList.add("active");
        loadRides();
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

    $("cognitoSignUpForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (CFG.mode === "local") {
        showToast("Switch to AWS deployment mode or use Demo Students above.");
        return;
      }
      const email = $("regEmail").value.trim();
      try {
        await cognitoCall("SignUp", {
          ClientId: CFG.cognitoClientId,
          Username: email,
          Password: $("regPassword").value,
          UserAttributes: [
            { Name: "email", Value: email },
            { Name: "name", Value: $("regName").value.trim() },
            { Name: "custom:hostel", Value: $("regHostel").value.trim() },
          ],
        });
        state.pendingSignupEmail = email;
        $("cognitoSignUpForm").hidden = true;
        $("cognitoConfirmForm").hidden = false;
        showToast("Check your email for the 6-digit verification code.");
      } catch (err) {
        showToast(err.message);
      }
    });

    $("cognitoConfirmForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await cognitoCall("ConfirmSignUp", {
          ClientId: CFG.cognitoClientId,
          Username: state.pendingSignupEmail,
          ConfirmationCode: $("confirmCode").value.trim(),
        });
        $("cognitoConfirmForm").hidden = true;
        $("cognitoLoginForm").hidden = false;
        $("loginEmail").value = state.pendingSignupEmail;
        showToast("Email verified! Now sign in.");
      } catch (err) {
        showToast(err.message);
      }
    });

    ["postOrigin", "postDest", "postSeats"].forEach((id) => {
      $(id).addEventListener("change", updatePostSplitPreview);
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
        $("postOrigin").value = "campus25";
        $("postDest").value = "airport";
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

    const openAlert = () => {
      if (!requireAuthOrPrompt()) return;
      openModal("alertModal");
    };
    $("openAlertModalBtn").addEventListener("click", openAlert);
    $("openAlertModalBtnMob").addEventListener("click", openAlert);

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
    renderAuthState();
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
