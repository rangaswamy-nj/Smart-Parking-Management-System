const state = {
  data: null,
  activeView: "overview",
  spaceFilter: "all",
  timers: new Map(),
  cameraStream: null,
  cameraTimer: null,
  cameraBusy: false
};

const viewTitles = {
  overview: "Overview",
  spaces: "Parking spaces",
  entries: "Vehicle entries",
  bookings: "Advance bookings",
  search: "Vehicle search"
};

const money = (amount) => `₹${Number(amount || 0).toLocaleString("en-IN")}`;
const vehicleLabel = (type) => type.charAt(0).toUpperCase() + type.slice(1);
const typeIcon = (type) => ({bike: "◉", car: "▰", bus: "▤"})[type] || "◉";
const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, (character) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
})[character]);
const prettyDate = (value) => {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString([], {
    month: "short", day: "numeric", hour: "numeric", minute: "2-digit"
  });
};

async function api(url, options = {}) {
  const headers = {...(options.headers || {})};
  if (!(options.body instanceof FormData)) headers["Content-Type"] = "application/json";
  const response = await fetch(url, {
    ...options,
    headers
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(payload.error || "Something went wrong.");
    error.status = response.status;
    throw error;
  }
  return payload;
}

function toast(message, error = false) {
  const node = document.createElement("div");
  node.className = `toast${error ? " error" : ""}`;
  node.textContent = message;
  document.getElementById("toast-container").append(node);
  window.setTimeout(() => node.remove(), 3500);
}

function setView(view) {
  if (!viewTitles[view]) return;
  state.activeView = view;
  document.querySelectorAll(".view-panel").forEach((panel) => {
    panel.classList.toggle("active", panel.id === `view-${view}`);
  });
  document.querySelectorAll(".nav-link").forEach((link) => {
    link.classList.toggle("active", link.dataset.view === view);
  });
  document.getElementById("current-page").textContent = viewTitles[view];
  if (view === "entries") document.getElementById("entry-form-panel").hidden = false;
  window.scrollTo({top: 0, behavior: "smooth"});
}

function emptyState(title, subtitle, icon = "⌖") {
  return `<div class="empty-state"><span class="empty-state-icon">${icon}</span><strong>${title}</strong><span>${subtitle}</span></div>`;
}

function renderDashboard() {
  const {slots, active_entries: entries, bookings, history, stats} = state.data;
  for (const [key, value] of Object.entries(stats)) {
    const node = document.getElementById(`stat-${key}`);
    if (node) node.textContent = value;
  }
  renderMiniSpaces(slots);
  renderSpaces();
  renderEntries(entries);
  renderBookings(bookings);
  renderHistory(history);
  document.getElementById("today-label").textContent = new Date().toLocaleDateString([], {
    weekday: "short", month: "short", day: "numeric"
  });
  updateBookingEstimate();
  updateEntryRecommendation();
}

function renderMiniSpaces(slots) {
  const target = document.getElementById("mini-spaces");
  target.innerHTML = slots.map((slot) => `
    <div class="mini-space ${escapeHtml(slot.status)}" title="${escapeHtml(slot.id)} · ${escapeHtml(slot.status)}">
      <strong>${escapeHtml(slot.id)}</strong><small>${escapeHtml(slot.vehicle_type)}</small>
    </div>`).join("");
}

function renderSpaces() {
  const slots = state.data.slots.filter((slot) =>
    state.spaceFilter === "all" || slot.vehicle_type === state.spaceFilter);
  document.getElementById("space-filters").innerHTML = ["all", "bike", "car", "bus"].map((filter) => `
    <button class="filter-pill ${state.spaceFilter === filter ? "active" : ""}" data-filter="${filter}">
      ${filter === "all" ? "All spaces" : `${vehicleLabel(filter)}s`}
    </button>`).join("");
  document.getElementById("spaces-grid").innerHTML = slots.map((slot) => `
    <article class="space-card ${escapeHtml(slot.status)}">
      <div class="space-card-top"><span class="space-symbol">${typeIcon(slot.vehicle_type)}</span>
        <span class="badge ${escapeHtml(slot.status)}">${escapeHtml(slot.status)}</span></div>
      <h3>${escapeHtml(slot.id)}</h3>
      <p>${escapeHtml(slot.zone)} · ${escapeHtml(vehicleLabel(slot.vehicle_type))}</p>
    </article>`).join("");
}

function entryRow(entry, withAction = true) {
  const type = escapeHtml(entry.vehicle_type);
  const action = withAction
    ? `<button class="row-action" data-pay-entry="${entry.id}">Pay & exit</button>`
    : `<span class="badge ${escapeHtml(entry.status)}">${escapeHtml(entry.status)}</span>`;
  return `<tr>
    <td>${escapeHtml(entry.plate)}</td>
    <td><span class="type-label"><i class="type-marker ${type}"></i>${vehicleLabel(type)}</span></td>
    <td>${escapeHtml(entry.slot_id)}</td>
    <td>${prettyDate(entry.started_at)}</td>
    <td>${withAction ? `<span class="duration-live" data-started="${escapeHtml(entry.started_at)}">—</span>` : money(entry.fee)}</td>
    <td>${action}</td>
  </tr>`;
}

function tableOrEmpty(rows, title, subtitle, headers, icon) {
  if (!rows.length) return emptyState(title, subtitle, icon);
  return `<div class="table-wrap"><table class="data-table"><thead><tr>${headers.map((header) => `<th>${header}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`;
}

function renderEntries(entries) {
  document.getElementById("active-entry-count").textContent = `${entries.length} ${entries.length === 1 ? "vehicle" : "vehicles"}`;
  const table = tableOrEmpty(entries.map((entry) => entryRow(entry)), "No active vehicles",
    "New arrivals will appear here as soon as they check in.", ["Number plate", "Vehicle", "Space", "Arrived", "Time parked", "Action"], "↙");
  document.getElementById("entries-list").innerHTML = table;
  document.getElementById("overview-entries").innerHTML = tableOrEmpty(
    entries.slice(0, 4).map((entry) => entryRow(entry)),
    "The lot is clear", "There are no vehicles parked right now.", ["Number plate", "Vehicle", "Space", "Arrived", "Time parked", "Action"], "⌖"
  );
  startDurationTimers();
}

function renderHistory(history) {
  document.getElementById("history-list").innerHTML = tableOrEmpty(
    history.map((entry) => `<tr><td>${escapeHtml(entry.plate)}</td>
      <td><span class="type-label"><i class="type-marker ${escapeHtml(entry.vehicle_type)}"></i>${vehicleLabel(escapeHtml(entry.vehicle_type))}</span></td>
      <td>${escapeHtml(entry.slot_id)}</td><td>${prettyDate(entry.started_at)}</td>
      <td>${Number(entry.duration_hours)} hr</td><td>${money(entry.fee)}</td><td><span class="badge paid">paid</span></td></tr>`),
    "No completed visits yet", "Paid parking tickets will appear here.", ["Number plate", "Vehicle", "Space", "Arrived", "Duration", "Fee", "Status"], "✓"
  );
}

function renderBookings(bookings) {
  document.getElementById("booking-count").textContent = `${bookings.length} ${bookings.length === 1 ? "booking" : "bookings"}`;
  if (!bookings.length) {
    document.getElementById("bookings-list").innerHTML = emptyState("No upcoming bookings",
      "Reserve a space above and it will appear here.", "▣");
    return;
  }
  document.getElementById("bookings-list").innerHTML = `<div class="table-wrap"><table class="data-table">
    <thead><tr><th>Number plate</th><th>Vehicle</th><th>Space</th><th>Arrival</th><th>Fee</th><th>Status</th><th>Action</th></tr></thead>
    <tbody>${bookings.map((booking) => {
      let action = "";
      if (booking.status === "pending_payment") action = `<button class="row-action" data-pay-booking="${booking.id}">Pay & ticket</button>`;
      else if (booking.status === "reserved") action = `<button class="row-action" data-checkin-booking="${booking.id}">Check in</button>`;
      else if (booking.status === "checked_in") action = `<span class="badge occupied">checked in</span>`;
      if (["pending_payment", "reserved"].includes(booking.status)) action += ` <button class="row-action danger" data-cancel-booking="${booking.id}" aria-label="Cancel booking">Cancel</button>`;
      return `<tr><td>${escapeHtml(booking.plate)}</td>
        <td><span class="type-label"><i class="type-marker ${escapeHtml(booking.vehicle_type)}"></i>${vehicleLabel(escapeHtml(booking.vehicle_type))}</span></td>
        <td>${escapeHtml(booking.slot_id)}</td><td>${prettyDate(booking.starts_at)}</td><td>${money(booking.amount)}</td>
        <td><span class="badge ${escapeHtml(booking.status)}">${escapeHtml(booking.status.replace("_", " "))}</span></td><td>${action}</td></tr>`;
    }).join("")}</tbody></table></div>`;
}

function startDurationTimers() {
  if (state.timers.interval) clearInterval(state.timers.interval);
  const update = () => document.querySelectorAll(".duration-live").forEach((node) => {
    const started = new Date(node.dataset.started);
    if (Number.isNaN(started.getTime())) return;
    const minutes = Math.max(0, Math.floor((Date.now() - started.getTime()) / 60_000));
    node.textContent = minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
  });
  update();
  state.timers.interval = setInterval(update, 30_000);
}

function updateBookingEstimate() {
  const form = document.getElementById("booking-form");
  if (!form || !state.data) return;
  const type = form.elements.vehicle_type.value;
  const hours = Number(form.elements.hours.value);
  document.getElementById("booking-estimate").textContent = money(state.data.rates[type] * hours);
}

function setDefaultBookingDate() {
  const initialDate = new Date(Date.now() + 60 * 60_000);
  initialDate.setMinutes(Math.ceil(initialDate.getMinutes() / 15) * 15, 0, 0);
  document.querySelector('#booking-form input[name="starts_at"]').value =
    new Date(initialDate.getTime() - initialDate.getTimezoneOffset() * 60_000)
      .toISOString().slice(0, 16);
}

async function updateEntryRecommendation() {
  const form = document.getElementById("entry-form");
  const hint = document.getElementById("entry-recommendation");
  if (!form || !state.data) return;
  try {
    const result = await api(`/api/recommendation?vehicle_type=${encodeURIComponent(form.elements.vehicle_type.value)}`);
    hint.textContent = `Recommended: ${result.slot.id}, ${result.slot.zone}. ${result.slot.direction}.`;
  } catch (error) {
    hint.textContent = error.message;
  }
}

function showTicket(ticket) {
  const entries = [
    ["Number plate", ticket.plate],
    ["Vehicle", vehicleLabel(ticket.vehicle_type)],
    ["Parking space", ticket.slot_id],
    ...(ticket.zone ? [["Zone", ticket.zone]] : []),
    ...(ticket.direction ? [["Direction", ticket.direction]] : []),
    ticket.booking ? ["Arrival", prettyDate(ticket.starts_at)] : ["Duration", `${ticket.duration_hours} ${ticket.duration_hours === 1 ? "hour" : "hours"}`],
    ["Amount paid", money(ticket.amount)]
  ];
  document.getElementById("ticket-title").textContent = ticket.booking ? "Your space is reserved." : "You’re all set.";
  document.getElementById("ticket-code").textContent = ticket.code;
  document.getElementById("ticket-details").innerHTML = entries.map(([label, value]) =>
    `<div class="ticket-detail"><span>${escapeHtml(label)}</span><strong>${escapeHtml(value)}</strong></div>`).join("");
  document.getElementById("ticket-modal").hidden = false;
}

async function refresh() {
  state.data = await api("/api/dashboard");
  renderDashboard();
}

async function submitEntry(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const submit = form.querySelector('[type="submit"]');
  submit.disabled = true;
  try {
    const result = await api("/api/entries", {
      method: "POST",
      body: JSON.stringify({
        vehicle_type: form.elements.vehicle_type.value,
        plate: form.elements.plate.value
      })
    });
    form.reset();
    toast(`${result.entry.plate} assigned to ${result.entry.slot_id}. ${result.entry.direction}.`);
    await refresh();
    setView("entries");
  } catch (error) {
    toast(error.message, true);
  } finally {
    submit.disabled = false;
  }
}

function updateScanStatus(message, isError = false) {
  const status = document.getElementById("arrival-scan-status");
  status.textContent = message;
  status.classList.toggle("error", isError);
}

function stopArrivalCamera() {
  if (state.cameraTimer) clearTimeout(state.cameraTimer);
  state.cameraTimer = null;
  if (state.cameraStream) {
    state.cameraStream.getTracks().forEach((track) => track.stop());
    state.cameraStream = null;
  }
  const preview = document.getElementById("arrival-camera-preview");
  preview.srcObject = null;
  preview.hidden = true;
  document.getElementById("camera-start-button").hidden = false;
  document.getElementById("camera-stop-button").hidden = true;
}

async function handleRecognizedArrival(result) {
  stopArrivalCamera();
  const arrival = result.arrival;
  const resultPanel = document.getElementById("arrival-scan-result");
  const reservationText = arrival.reserved
    ? "Matched paid reservation"
    : arrival.already_parked ? "Already checked in" : "Available space assigned";
  resultPanel.classList.remove("error");
  resultPanel.innerHTML = `<strong>${reservationText}</strong><br>
    ${escapeHtml(vehicleLabel(arrival.vehicle_type))} · ${escapeHtml(arrival.plate)} ·
    ${escapeHtml(arrival.slot_id)} (${escapeHtml(arrival.zone)})<br>
    Direction: ${escapeHtml(arrival.direction)}<br>
    Plate confidence: ${Math.round(result.detection.confidence * 100)}%
    · Matched frames: ${result.detection.frames_confirmed || 1}`;
  resultPanel.hidden = false;
  updateScanStatus("Vehicle recognized. Follow the directions to its assigned space.");
  toast(`${arrival.plate} → ${arrival.slot_id}. ${arrival.direction}`);
  setView("entries");
  try {
    await refresh();
  } catch (error) {
    toast(error.message, true);
  }
}

async function postArrivalMedia(media, filename) {
  const formData = new FormData();
  formData.append("media", media, filename);
  return api("/api/arrivals/scan", {method: "POST", body: formData});
}

async function scanLiveCameraFrame() {
  if (!state.cameraStream || state.cameraBusy) return;
  state.cameraBusy = true;
  try {
    const video = document.getElementById("arrival-camera-preview");
    const canvas = document.getElementById("arrival-camera-canvas");
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
    const frame = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.85));
    if (!frame) throw new Error("Could not capture a camera frame.");
    const result = await postArrivalMedia(frame, "camera.jpg");
    state.cameraBusy = false;
    await handleRecognizedArrival(result);
    return;
  } catch (error) {
    state.cameraBusy = false;
    if (error.status === 422 && state.cameraStream) {
      updateScanStatus("Looking for a clear vehicle and plate…");
      state.cameraTimer = setTimeout(scanLiveCameraFrame, 1200);
      return;
    }
    updateScanStatus(error.message, true);
    stopArrivalCamera();
  }
}

async function startArrivalCamera() {
  if (!navigator.mediaDevices?.getUserMedia) {
    updateScanStatus("Live camera is unavailable. Use localhost or HTTPS, or upload a video.", true);
    return;
  }
  try {
    state.cameraStream = await navigator.mediaDevices.getUserMedia({
      audio: false,
      video: {facingMode: {ideal: "environment"}}
    });
    const preview = document.getElementById("arrival-camera-preview");
    preview.srcObject = state.cameraStream;
    preview.hidden = false;
    await preview.play();
    if (preview.readyState < 2 || !preview.videoWidth) {
      await new Promise((resolve) => preview.addEventListener("loadeddata", resolve, {once: true}));
    }
    document.getElementById("camera-start-button").hidden = true;
    document.getElementById("camera-stop-button").hidden = false;
    updateScanStatus("Camera ready. Move the vehicle and its plate clearly into view.");
    scanLiveCameraFrame();
  } catch (error) {
    stopArrivalCamera();
    updateScanStatus(`Could not start camera: ${error.message}`, true);
  }
}

async function submitBooking(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const submit = form.querySelector('[type="submit"]');
  submit.disabled = true;
  try {
    const booking = await api("/api/bookings", {
      method: "POST",
      body: JSON.stringify({
        vehicle_type: form.elements.vehicle_type.value,
        plate: form.elements.plate.value,
        starts_at: form.elements.starts_at.value,
        hours: form.elements.hours.value
      })
    });
    const payment = await api(`/api/bookings/${booking.booking.id}/pay`, {method: "POST"});
    showTicket(payment.ticket);
    form.reset();
    setDefaultBookingDate();
    updateBookingEstimate();
    await refresh();
  } catch (error) {
    toast(error.message, true);
  } finally {
    submit.disabled = false;
  }
}

async function searchPlate(event) {
  event.preventDefault();
  const plate = event.currentTarget.elements.plate.value.trim();
  const results = document.getElementById("search-results");
  results.innerHTML = `<div class="inline-empty">Searching records…</div>`;
  try {
    const response = await api(`/api/search?plate=${encodeURIComponent(plate)}`);
    if (!response.results.length) {
      results.innerHTML = `<div class="search-empty"><span class="empty-icon">⌕</span><strong>No matching vehicles</strong><span>No entries or bookings found for ${escapeHtml(plate.toUpperCase())}.</span></div>`;
      return;
    }
    results.innerHTML = response.results.map((record) => {
      const when = record.record_type === "entry" ? record.started_at : record.starts_at;
      const description = record.record_type === "entry"
        ? record.ended_at ? `Exited ${prettyDate(record.ended_at)}` : "Currently parked"
        : `${record.hours} hour${record.hours === 1 ? "" : "s"} · ${record.status.replace("_", " ")}`;
      return `<article class="search-result-card"><div class="search-result-top"><strong>${escapeHtml(record.plate)}</strong>
        <span class="badge ${escapeHtml(record.status)}">${escapeHtml(record.status.replace("_", " "))}</span></div>
        <div class="search-result-meta"><span>${vehicleLabel(escapeHtml(record.vehicle_type))}</span><span>Space <strong>${escapeHtml(record.slot_id)}</strong></span>
        <span>${record.record_type === "entry" ? "Entry" : "Booking"}: ${prettyDate(when)}</span><span>${escapeHtml(description)}</span>
        ${record.ticket_code ? `<span>Ticket <strong>${escapeHtml(record.ticket_code)}</strong></span>` : ""}</div></article>`;
    }).join("");
  } catch (error) {
    results.innerHTML = `<div class="inline-empty">${escapeHtml(error.message)}</div>`;
  }
}

document.addEventListener("click", async (event) => {
  const target = event.target.closest("button");
  if (!target) return;
  if (target.dataset.view) setView(target.dataset.view);
  if (target.dataset.navigate) setView(target.dataset.navigate);
  if (target.dataset.filter) {
    state.spaceFilter = target.dataset.filter;
    renderSpaces();
  }
  if (target.dataset.action === "new-entry") {
    setView("entries");
    document.getElementById("entry-form-panel").hidden = false;
    document.getElementById("entry-form").elements.plate.focus();
  }
  if (target.dataset.payEntry) {
    target.disabled = true;
    try {
      const result = await api(`/api/entries/${target.dataset.payEntry}/pay`, {method: "POST"});
      showTicket(result.ticket);
      await refresh();
    } catch (error) {
      toast(error.message, true);
      target.disabled = false;
    }
  }
  if (target.dataset.payBooking) {
    target.disabled = true;
    try {
      const result = await api(`/api/bookings/${target.dataset.payBooking}/pay`, {method: "POST"});
      showTicket(result.ticket);
      await refresh();
    } catch (error) {
      toast(error.message, true);
      target.disabled = false;
    }
  }
  if (target.dataset.checkinBooking) {
    target.disabled = true;
    try {
      await api(`/api/bookings/${target.dataset.checkinBooking}/check-in`, {method: "POST"});
      toast("Booking checked in. Parking time is now running.");
      await refresh();
    } catch (error) {
      toast(error.message, true);
      target.disabled = false;
    }
  }
  if (target.dataset.cancelBooking) {
    target.disabled = true;
    try {
      await api(`/api/bookings/${target.dataset.cancelBooking}/cancel`, {method: "POST"});
      toast("Booking cancelled and the space released.");
      await refresh();
    } catch (error) {
      toast(error.message, true);
      target.disabled = false;
    }
  }
});

document.getElementById("entry-form").addEventListener("submit", submitEntry);
document.getElementById("booking-form").addEventListener("submit", submitBooking);
document.getElementById("search-form").addEventListener("submit", searchPlate);
document.getElementById("entry-form-toggle").addEventListener("click", () => {
  document.getElementById("entry-form-panel").hidden = false;
  document.getElementById("entry-form").elements.plate.focus();
});
document.querySelector('#entry-form select[name="vehicle_type"]').addEventListener("change", updateEntryRecommendation);
document.querySelectorAll('#booking-form select[name="vehicle_type"], #booking-form select[name="hours"]').forEach((element) => {
  element.addEventListener("change", updateBookingEstimate);
});
document.getElementById("arrival-video-input").addEventListener("change", async (event) => {
  const input = event.currentTarget;
  const file = input.files[0];
  if (!file) return;
  stopArrivalCamera();
  document.getElementById("arrival-scan-result").hidden = true;
  updateScanStatus(`Processing ${file.name}…`);
  try {
    const result = await postArrivalMedia(file, file.name);
    await handleRecognizedArrival(result);
  } catch (error) {
    updateScanStatus(error.message, true);
  } finally {
    input.value = "";
  }
});
document.getElementById("camera-start-button").addEventListener("click", startArrivalCamera);
document.getElementById("camera-stop-button").addEventListener("click", () => {
  stopArrivalCamera();
  updateScanStatus("Live camera stopped.");
});
document.addEventListener("visibilitychange", () => {
  if (document.hidden && state.cameraStream) {
    stopArrivalCamera();
    updateScanStatus("Camera stopped because this tab is no longer active.");
  }
});
document.getElementById("ticket-close").addEventListener("click", () => {
  document.getElementById("ticket-modal").hidden = true;
});
document.getElementById("ticket-done").addEventListener("click", () => {
  document.getElementById("ticket-modal").hidden = true;
});
document.getElementById("ticket-modal").addEventListener("click", (event) => {
  if (event.target.id === "ticket-modal") event.currentTarget.hidden = true;
});
const bookingStartInput = document.querySelector('#booking-form input[name="starts_at"]');
setDefaultBookingDate();
bookingStartInput.min = new Date(Date.now() - new Date().getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
bookingStartInput.max = new Date(Date.now() + 30 * 24 * 60 * 60_000 - new Date().getTimezoneOffset() * 60_000).toISOString().slice(0, 16);

refresh().catch((error) => toast(error.message, true));
