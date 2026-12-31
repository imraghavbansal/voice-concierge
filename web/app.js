"use strict";

const $ = (id) => document.getElementById(id);
const state = {
  room: null,
  connecting: false,
  meterTimer: null,
  agentJoinTimer: null,
  refreshTimer: null,
  toastTimer: null,
  searchTimer: null,
  lineById: new Map(),
  pendingOffer: null,
  pendingMutation: null,
  verifiedLookup: null,
  eventCount: 0,
  lastDashboard: null,
  staffSessionLoaded: false,
  staffAuthRequired: false,
  staffAuthenticated: false,
  callStartedAt: null,
  browserFirstAudioMeasured: false,
};

function node(tag, text, className) {
  const element = document.createElement(tag);
  element.textContent = text ?? "";
  if (className) element.className = className;
  return element;
}

function localISODate(offset = 0) {
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Kolkata",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(new Date());
  const values = Object.fromEntries(parts.map(({ type, value }) => [type, value]));
  const date = new Date(Date.UTC(Number(values.year), Number(values.month) - 1, Number(values.day) + offset));
  return date.toISOString().slice(0, 10);
}

function formatDate(value) {
  return new Intl.DateTimeFormat("en-IN", {
    dateStyle: "medium",
    timeZone: "Asia/Kolkata",
  }).format(new Date(`${value}T12:00:00+05:30`));
}

function setCallState(text, active = false) {
  const badge = $("conversationState");
  badge.classList.toggle("active", active);
  badge.querySelector("span").textContent = text;
}

function showToast(message, isError = false) {
  const toast = $("toast");
  toast.textContent = message;
  toast.classList.toggle("error", isError);
  toast.classList.add("visible");
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => toast.classList.remove("visible"), 4200);
}

function apiErrorMessage(payload, statusCode) {
  if (typeof payload?.detail === "string") return payload.detail;
  if (payload?.detail?.message) {
    const missing = payload.detail.missing;
    return `${payload.detail.message}${Array.isArray(missing) ? ` Add ${missing.join(", ")} to .env.` : ""}`;
  }
  if (typeof payload?.error === "string") {
    const fields = Array.isArray(payload.fields)
      ? payload.fields.map((field) => `${field.field}: ${field.message}`).join(" ")
      : "";
    return fields ? `${payload.error} ${fields}` : payload.error;
  }
  return `Request failed (${statusCode}). Please try again.`;
}

async function api(path, options = {}) {
  let response;
  try {
    response = await fetch(path, {
      cache: "no-store",
      ...options,
      headers: {
        ...(options.body ? { "Content-Type": "application/json" } : {}),
        ...options.headers,
      },
    });
  } catch {
    throw new Error("The demo service could not be reached. Check that the web server is running.");
  }
  let payload = {};
  try {
    payload = await response.json();
  } catch {
    throw new Error(`The demo service returned an unreadable response (${response.status}).`);
  }
  if (!response.ok) {
    const error = new Error(apiErrorMessage(payload, response.status));
    error.statusCode = response.status;
    throw error;
  }
  return payload;
}

function clearChildren(element) {
  element.replaceChildren();
}

async function loadHealth() {
  const badge = $("agentBadge");
  try {
    const health = await api("/api/health");
    if (health.public_demo_mode && health.demo_booking_identity) {
      $("guestName").value = health.demo_booking_identity.name;
      $("guestName").readOnly = true;
      $("guestPhone").value = health.demo_booking_identity.phone;
      $("guestPhone").readOnly = true;
      $("publicDemoIdentity").textContent =
        ` Hosted demo test identity: ${health.demo_booking_identity.name} / ${health.demo_booking_identity.phone}.`;
      $("publicDemoIdentity").hidden = false;
    }
    const configured = health.voice_configured;
    badge.classList.toggle("ready", configured);
    badge.classList.toggle("missing", !configured);
    badge.querySelector("span").textContent = configured ? "Voice configured" : "Setup needed";
    $("callHint").textContent = configured
      ? "LiveKit and Gemini credentials are configured; worker availability is not monitored. Allow microphone access to try a call."
      : "Voice needs a LiveKit project and Google Gemini API key. The demo desk and sample booking tools still work.";
    $("livekitPill")?.classList.toggle("ready", health.configuration.livekit);
    $("modelPill")?.classList.toggle("ready", health.configuration.google);
  } catch (error) {
    badge.classList.remove("ready");
    badge.classList.add("missing");
    badge.querySelector("span").textContent = "Service unavailable";
    $("callHint").textContent = error.message;
  }
}

function renderOffers(offers, checkIn, checkOut, guests) {
  const container = $("offers");
  clearChildren(container);
  $("offerDateLabel").textContent = `${formatDate(checkIn)} — ${formatDate(checkOut)}`;
  if (!offers.length) {
    const empty = node("div", "", "offer-empty");
    empty.append(node("span", "✳"));
    empty.append(node("strong", "Nothing available for these dates."));
    empty.append(node("small", "Try different dates or fewer guests, and Priya can check with you."));
    container.append(empty);
    return;
  }
  for (const offer of offers) {
    const card = node("article", "", `offer-card${state.pendingOffer?.room === offer.room ? " selected" : ""}`);
    const roomDetails = document.createElement("div");
    roomDetails.append(node("div", offer.room, "offer-name"));
    roomDetails.append(node("div", `Up to ${offer.max_guests} guests · ${offer.available_rooms} left`, "offer-capacity"));
    const price = document.createElement("div");
    price.className = "offer-price";
    price.append(node("strong", `₹${offer.total_before_tax_inr.toLocaleString("en-IN")}`));
    price.append(node("small", `₹${offer.per_night_inr.toLocaleString("en-IN")} / night · before tax`));
    const select = node("button", "", "offer-select");
    select.type = "button";
    select.append(node("span", "Choose this room"));
    select.append(node("span", "→"));
    select.addEventListener("click", () => {
      state.pendingOffer = { ...offer, check_in: checkIn, check_out: checkOut, guests };
      renderOffers(offers, checkIn, checkOut, guests);
      $("selectedOffer").textContent =
        `${offer.room[0].toUpperCase()}${offer.room.slice(1)} · ${formatDate(checkIn)} to ${formatDate(checkOut)} · ${guests} ${guests === 1 ? "guest" : "guests"} · ₹${offer.total_before_tax_inr.toLocaleString("en-IN")} before tax`;
      $("bookingForm").hidden = false;
      $("bookingForm").scrollIntoView({ behavior: "smooth", block: "center" });
      $("guestName").focus({ preventScroll: true });
    });
    card.append(roomDetails, price, select);
    container.append(card);
  }
}

async function checkAvailability(event) {
  event.preventDefault();
  const checkIn = $("checkIn").value;
  const checkOut = $("checkOut").value;
  const guests = Number($("guestCount").value);
  if (!checkIn || !checkOut || checkOut <= checkIn) {
    showToast("Choose a check-out date after your check-in.", true);
    $("checkOut").focus();
    return;
  }
  const submit = $("availabilitySubmit");
  submit.disabled = true;
  submit.textContent = "Checking…";
  state.pendingOffer = null;
  $("bookingForm").hidden = true;
  try {
    const result = await api(
      `/api/availability?check_in=${encodeURIComponent(checkIn)}&check_out=${encodeURIComponent(checkOut)}&guests=${guests}`,
    );
    renderOffers(result.offers, checkIn, checkOut, guests);
  } catch (error) {
    $("offerDateLabel").textContent = "Availability could not be checked";
    $("offers").replaceChildren(node("p", error.message, "inline-error"));
  } finally {
    submit.disabled = false;
    submit.replaceChildren(node("span", "Check availability"), node("span", "→"));
  }
}

function showConfirmation({ title, description, rows, confirmLabel, action }) {
  const dialog = $("confirmDialog");
  $("dialogTitle").textContent = title;
  const body = $("dialogBody");
  clearChildren(body);
  body.append(node("p", description));
  if (rows?.length) {
    const summary = document.createElement("dl");
    summary.className = "dialog-summary";
    for (const [label, value] of rows) {
      const row = document.createElement("div");
      row.append(node("dt", label), node("dd", value));
      summary.append(row);
    }
    body.append(summary);
  }
  $("dialogConfirm").textContent = confirmLabel;
  state.pendingMutation = action;
  if (!dialog.open) dialog.showModal();
}

async function confirmMutation() {
  if (!state.pendingMutation) return;
  const confirm = $("dialogConfirm");
  confirm.disabled = true;
  confirm.textContent = "Please wait…";
  try {
    await state.pendingMutation();
    $("confirmDialog").close();
  } catch (error) {
    showToast(error.message, true);
  } finally {
    state.pendingMutation = null;
    confirm.disabled = false;
    confirm.textContent = "Confirm";
  }
}

function resetBookingForm() {
  state.pendingOffer = null;
  $("bookingForm").reset();
  $("bookingForm").hidden = true;
}

function reviewBooking(event) {
  event.preventDefault();
  if (!state.pendingOffer) {
    showToast("Choose an available room first.", true);
    return;
  }
  const payload = {
    name: $("guestName").value.trim(),
    phone: $("guestPhone").value.trim(),
    room: state.pendingOffer.room,
    check_in: state.pendingOffer.check_in,
    check_out: state.pendingOffer.check_out,
    guests: state.pendingOffer.guests,
    confirmed: true,
  };
  showConfirmation({
    title: "Confirm your sample stay",
    description: "Please check each detail. The demo reservation is only created when you confirm below.",
    rows: [
      ["Guest", payload.name],
      ["Mobile", payload.phone],
      ["Room", payload.room],
      ["Stay", `${formatDate(payload.check_in)} — ${formatDate(payload.check_out)}`],
      ["Guests", String(payload.guests)],
      ["Total before tax", `₹${state.pendingOffer.total_before_tax_inr.toLocaleString("en-IN")}`],
    ],
    confirmLabel: "Confirm sample booking",
    action: async () => {
      const booking = await api("/api/bookings", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      resetBookingForm();
      showToast(`Sample reservation confirmed · ${booking.ref}`);
      await refreshDashboard();
    },
  });
}

function renderLookup(booking) {
  const result = $("lookupResult");
  clearChildren(result);
  const card = node("article", "", "lookup-card");
  const title = node("div", "", "lookup-card-title");
  title.append(node("strong", booking.ref));
  const status = node("span", "", `status-pill ${booking.status}`);
  status.append(node("i"), node("span", booking.status));
  title.append(status);
  card.append(title);

  const facts = document.createElement("dl");
  facts.className = "lookup-facts";
  const values = [
    ["Guest", booking.name],
    ["Room", booking.room],
    ["Stay", `${formatDate(booking.check_in)} — ${formatDate(booking.check_out)}`],
    ["Guests", String(booking.guests)],
    ["Mobile", `••••••${booking.phone.slice(-4)}`],
    ["Before tax", `₹${booking.total_before_tax_inr.toLocaleString("en-IN")}`],
  ];
  for (const [label, value] of values) {
    const item = document.createElement("div");
    item.append(node("dt", label), node("dd", value));
    facts.append(item);
  }
  card.append(facts);
  if (booking.status === "confirmed") {
    const cancel = node("button", "Request cancellation", "button button-outline lookup-cancel");
    cancel.type = "button";
    cancel.addEventListener("click", () => {
      const lookup = state.verifiedLookup;
      if (!lookup) return;
      showConfirmation({
        title: "Cancel this sample stay?",
        description: "This action can’t be undone. Cancellation is not available within 48 hours of arrival.",
        rows: [
          ["Reference", booking.ref],
          ["Room", booking.room],
          ["Arrival", formatDate(booking.check_in)],
        ],
        confirmLabel: "Confirm cancellation",
        action: async () => {
          await api("/api/bookings/cancel", {
            method: "POST",
            body: JSON.stringify({
              reference: lookup.reference,
              phone: lookup.phone,
              confirmed: true,
            }),
          });
          showToast(`Sample reservation ${lookup.reference} cancelled.`);
          await lookupBooking(lookup.reference, lookup.phone);
          await refreshDashboard();
        },
      });
    });
    card.append(cancel);
  }
  result.append(card);
}

async function lookupBooking(reference, phone) {
  const booking = await api("/api/bookings/lookup", {
    method: "POST",
    body: JSON.stringify({ reference, phone }),
  });
  state.verifiedLookup = { reference, phone };
  renderLookup(booking);
  return booking;
}

async function submitLookup(event) {
  event.preventDefault();
  const reference = $("lookupRef").value.trim().toUpperCase();
  const phone = $("lookupPhone").value.trim();
  const button = $("lookupForm").querySelector("button[type=submit]");
  const result = $("lookupResult");
  button.disabled = true;
  button.textContent = "Looking up…";
  state.verifiedLookup = null;
  clearChildren(result);
  try {
    await lookupBooking(reference, phone);
  } catch (error) {
    result.append(node("p", error.message, "inline-error"));
  } finally {
    button.disabled = false;
    button.replaceChildren(node("span", "Look up reservation"), node("span", "→"));
  }
}

function renderInventory(rooms) {
  const grid = $("inventoryGrid");
  clearChildren(grid);
  for (const room of rooms) {
    const card = node("article", "", "inventory-card");
    const top = node("div", "", "inventory-card-top");
    top.append(node("strong", room.room), node("small", `₹${room.rate.toLocaleString("en-IN")} / night`));
    const free = Math.max(0, room.total - room.sold);
    card.append(top, node("div", `${free} of ${room.total} available · max ${room.max_guests} guests`, "inventory-count"));
    const track = node("div", "", "inventory-track");
    const fill = document.createElement("span");
    fill.style.width = `${room.total ? Math.min(100, (room.sold / room.total) * 100) : 0}%`;
    track.append(fill);
    card.append(track);
    grid.append(card);
  }
}

function renderBookings(bookings) {
  const body = $("bookingRows");
  clearChildren(body);
  if (!bookings.length) {
    const row = document.createElement("tr");
    const cell = node("td", "No matching demo reservations yet. Try searching by guest or reference.", "table-empty");
    cell.colSpan = 8;
    row.append(cell);
    body.append(row);
    return;
  }
  for (const booking of bookings) {
    const row = document.createElement("tr");
    row.append(node("td", booking.ref, "booking-ref"));
    row.append(node("td", booking.name));
    row.append(node("td", booking.phone));
    row.append(node("td", booking.room));
    row.append(node("td", `${formatDate(booking.check_in)} — ${formatDate(booking.check_out)}`));
    row.append(node("td", String(booking.guests)));
    row.append(node("td", `₹${booking.total_before_tax_inr.toLocaleString("en-IN")}`));
    const status = node("span", "", `status-pill ${booking.status}`);
    status.append(node("i"), node("span", booking.status));
    const statusCell = document.createElement("td");
    statusCell.append(status);
    row.append(statusCell);
    body.append(row);
  }
}

function clearDashboardData() {
  state.lastDashboard = null;
  $("inventoryGrid").replaceChildren();
  $("bookingRows").replaceChildren();
  $("confirmedCount").textContent = "—";
  $("inventoryCount").textContent = "—";
  $("cancelledCount").textContent = "—";
}

async function refreshDashboard() {
  if (!state.staffSessionLoaded || (state.staffAuthRequired && !state.staffAuthenticated)) return;
  const search = $("bookingSearch").value.trim();
  const day = $("inventoryDate").value || localISODate();
  try {
    const dashboard = await api(
      `/api/dashboard?day=${encodeURIComponent(day)}&search=${encodeURIComponent(search)}&limit=100`,
    );
    state.lastDashboard = dashboard;
    renderInventory(dashboard.rooms);
    renderBookings(dashboard.bookings);
    $("confirmedCount").textContent = dashboard.summary.confirmed;
    $("inventoryCount").textContent = dashboard.rooms.length;
    $("cancelledCount").textContent = dashboard.summary.cancelled;
    $("dashboardUpdated").textContent = `Updated ${new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })} · demo records`;
  } catch (error) {
    if (error.statusCode === 401) {
      state.staffAuthenticated = false;
      $("dashboardContent").hidden = true;
      clearDashboardData();
      $("staffLogout").hidden = true;
      $("staffLoginForm").hidden = false;
      $("staffAuthMessage").textContent = "Your staff session expired. Sign in again to continue.";
      $("staffAuthMessage").hidden = false;
      $("dashboardUpdated").textContent = "Staff sign-in required";
      return;
    }
    $("dashboardUpdated").textContent = "Demo desk unavailable";
    $("inventoryGrid").replaceChildren(node("p", error.message, "inline-error"));
    const row = document.createElement("tr");
    const cell = node("td", "Could not load demo reservations.", "table-empty");
    cell.colSpan = 8;
    row.append(cell);
    $("bookingRows").replaceChildren(row);
  }
}

async function loadStaffSession() {
  const session = await api("/api/auth/session");
  state.staffSessionLoaded = true;
  state.staffAuthRequired = session.required;
  state.staffAuthenticated = session.authenticated;
  $("staffLoginForm").hidden = !session.required || session.authenticated;
  $("staffLogout").hidden = !session.required || !session.authenticated;
  $("dashboardContent").hidden = session.required && !session.authenticated;
  $("staffAuthMessage").hidden = true;
  if (session.required && !session.authenticated) {
    $("dashboardUpdated").textContent = "Staff sign-in required";
    return;
  }
  await refreshDashboard();
}

async function submitStaffLogin(event) {
  event.preventDefault();
  const form = $("staffLoginForm");
  const submit = form.querySelector('button[type="submit"]');
  const message = $("staffAuthMessage");
  submit.disabled = true;
  submit.textContent = "Signing in…";
  message.hidden = true;
  try {
    await api("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({
        username: $("staffUsername").value.trim(),
        password: $("staffPassword").value,
      }),
    });
    form.reset();
    await loadStaffSession();
    showToast("Signed in to the staff dashboard.");
  } catch (error) {
    message.textContent = error.message;
    message.hidden = false;
  } finally {
    submit.disabled = false;
    submit.textContent = "Sign in";
  }
}

async function signOutStaff() {
  try {
    await api("/api/auth/logout", { method: "POST" });
    state.staffAuthenticated = false;
    $("dashboardContent").hidden = true;
    clearDashboardData();
    $("staffLogout").hidden = true;
    $("staffLoginForm").hidden = false;
    $("staffAuthMessage").textContent = "You have been signed out.";
    $("staffAuthMessage").hidden = false;
    $("dashboardUpdated").textContent = "Staff sign-in required";
  } catch (error) {
    showToast(error.message, true);
  }
}

function showActivity(event) {
  const log = $("activityLog");
  $("activityEmpty")?.remove();
  const entry = node("article", "", `activity-entry${event.ok ? "" : " fail"}`);
  entry.append(document.createElement("i"));
  const description = document.createElement("div");
  description.append(node("strong", String(event.tool || "agent event").replaceAll("_", " ")));
  description.append(node("small", event.detail || "Action completed."));
  entry.append(description);
  log.append(entry);
  state.eventCount += 1;
  $("activityCount").textContent = state.eventCount > 99 ? "99+" : String(state.eventCount);
  while (log.children.length > 36) log.firstElementChild.remove();
  log.scrollTop = log.scrollHeight;
  refreshDashboard();
}

function resetCall(message, disconnect = true) {
  const activeRoom = state.room;
  state.room = null;
  state.connecting = false;
  clearInterval(state.meterTimer);
  state.meterTimer = null;
  clearTimeout(state.agentJoinTimer);
  state.agentJoinTimer = null;
  if (disconnect && activeRoom) activeRoom.disconnect();
  $("voiceConsent").checked = false;
  $("voiceConsent").disabled = false;
  $("voiceLanguage").disabled = false;
  $("callButton").classList.remove("is-live");
  $("callButton").disabled = false;
  $("callButton").style.setProperty("--level", 0);
  $("callButton").setAttribute("aria-label", "Start a voice call with Priya");
  $("callLabel").textContent = "Start a call";
  $("callStatus").textContent = message;
  setCallState("Not connected");
}

function transcriptionHandler(localIdentity) {
  return async (reader, participant) => {
    const segmentId = reader.info.attributes["lk.segment_id"] || reader.info.id;
    if (!state.lineById.has(segmentId)) {
      $("transcriptEmpty")?.remove();
      const message = node("p", "", `message ${participant.identity === localIdentity ? "guest" : "agent"}`);
      message.dir = "auto";
      const language = $("voiceLanguage").value;
      if (language === "hi") message.lang = "hi-IN";
      if (language === "en") message.lang = "en-IN";
      state.lineById.set(segmentId, message);
      $("transcript").append(message);
    }
    let text = "";
    for await (const chunk of reader) {
      text += chunk;
      state.lineById.get(segmentId).textContent = text;
      $("transcript").scrollTop = $("transcript").scrollHeight;
    }
  };
}

async function startCall() {
  if (state.connecting || state.room) return;
  if (!$("voiceConsent").checked) {
    $("callStatus").textContent = "Please review and accept the microphone and provider-processing notice before starting.";
    $("voiceConsent").focus();
    return;
  }
  if (!window.LivekitClient) {
    throw new Error("The LiveKit browser client did not load. Check your connection and refresh.");
  }
  if (!navigator.mediaDevices?.getUserMedia) {
    throw new Error("Microphone access needs a supported browser on localhost or HTTPS.");
  }
  state.connecting = true;
  state.callStartedAt = performance.now();
  state.browserFirstAudioMeasured = false;
  $("metricSetup").textContent = "Measuring…";
  $("metricAgentJoin").textContent = "Measuring…";
  $("metricModelTtft").textContent = "Waiting…";
  $("metricBrowserAudio").textContent = "Waiting…";
  $("voiceConsent").disabled = true;
  $("callButton").disabled = true;
  $("voiceLanguage").disabled = true;
  $("callStatus").textContent = "Preparing your demo session…";
  $("callHint").textContent = "Your browser will ask for microphone access.";
  $("transcript").replaceChildren();
  state.lineById.clear();
  $("activityLog").replaceChildren();
  state.eventCount = 0;
  $("activityCount").textContent = "0";
  setCallState("Connecting…");

  const credentials = await api("/api/rtc/token", {
    method: "POST",
    body: JSON.stringify({ language: $("voiceLanguage").value }),
  });
  const { Room, RoomEvent, Track } = window.LivekitClient;
  const activeRoom = new Room();
  let agentJoined = false;
  state.room = activeRoom;

  activeRoom
    .on(RoomEvent.TrackSubscribed, (track) => {
      if (track.kind !== Track.Kind.Audio) return;
      const audio = track.attach();
      audio.autoplay = true;
      audio.playsInline = true;
      $("audioHost").append(audio);
    })
    .on(RoomEvent.TrackUnsubscribed, (track) => {
      for (const element of track.detach()) element.remove();
    })
    .on(RoomEvent.Disconnected, () => {
      if (state.room === activeRoom) {
        resetCall("Voice connection lost. Your transcript is preserved; start a new call to continue.", false);
      }
    })
    .on(RoomEvent.ParticipantDisconnected, (participant) => {
      if (participant.identity !== activeRoom.localParticipant.identity) {
        resetCall("Priya's voice connection ended. Your transcript is preserved; start a new call to continue.");
      }
    })
    .on(RoomEvent.ParticipantConnected, (participant) => {
      if (state.room !== activeRoom || participant.identity === activeRoom.localParticipant.identity) return;
      agentJoined = true;
      clearTimeout(state.agentJoinTimer);
      state.agentJoinTimer = null;
      $("metricAgentJoin").textContent = `${Math.round(performance.now() - state.callStartedAt)} ms`;
      $("callStatus").textContent = "Priya is here. Go ahead and speak naturally.";
      setCallState("Priya is here", true);
    })
    .on(RoomEvent.Reconnected, () => {
      $("callStatus").textContent = "Connection restored. Please repeat anything that may have been missed.";
      setCallState("Connection restored", true);
    })
    .on(RoomEvent.ConnectionStateChanged, (connectionState) => {
      if (connectionState === "reconnecting") {
        $("callStatus").textContent = "Your network connection was interrupted. Reconnecting; please repeat anything that was cut off.";
        setCallState("Reconnecting…");
      }
    })
    .on(RoomEvent.ParticipantAttributesChanged, (_changed, participant) => {
      const agentState = participant.attributes["lk.agent.state"];
      if (agentState) $("callStatus").textContent = `Priya is ${agentState}.`;
    })
    .on(RoomEvent.DataReceived, (data, _participant, _kind, topic) => {
      if (topic !== "ui" && topic !== "metrics") return;
      try {
        const event = JSON.parse(new TextDecoder().decode(data));
        if (topic === "metrics" && event.type === "model_latency") {
          if (Number.isFinite(event.ttft_ms)) {
            $("metricModelTtft").textContent = `${Math.round(event.ttft_ms)} ms`;
          }
          return;
        }
        if (topic === "ui") {
          showActivity(event);
          if (event.tool === "voice_session" && !event.ok) {
            resetCall("Priya's live connection was interrupted. Your transcript is preserved; start a new call to continue.");
          }
        }
      } catch {
        if (topic === "ui") {
          showActivity({ tool: "agent_event", ok: false, detail: "Could not read an agent activity event." });
        } else {
          console.error("Could not read a voice latency event.");
        }
      }
    });

  activeRoom.registerTextStreamHandler("lk.transcription", transcriptionHandler(activeRoom.localParticipant.identity));
  try {
    await activeRoom.connect(credentials.url, credentials.token);
    if (!agentJoined) {
      state.agentJoinTimer = setTimeout(() => {
        if (state.room === activeRoom && !agentJoined) {
          resetCall(
            "Priya could not join this call. Check that the voice worker is running, then try again.",
          );
        }
      }, 25000);
    }
    await activeRoom.localParticipant.setMicrophoneEnabled(true);
    await activeRoom.startAudio();
    $("metricSetup").textContent = `${Math.round(performance.now() - state.callStartedAt)} ms`;
    state.connecting = false;
    $("callButton").disabled = false;
    $("callButton").classList.add("is-live");
    $("callButton").setAttribute("aria-label", "End the voice call with Priya");
    $("callLabel").textContent = "End call";
    $("callStatus").textContent = "Connected. Priya is joining…";
    $("callHint").textContent = "You’re in a demo room. Ask naturally; you can end the call at any time.";
    setCallState("Connected · joining", true);
    state.meterTimer = setInterval(() => {
      if (!state.room) return;
      const levels = [...state.room.remoteParticipants.values()].map((person) => person.audioLevel);
      if (!state.browserFirstAudioMeasured && levels.some((level) => level > 0.03)) {
        state.browserFirstAudioMeasured = true;
        $("metricBrowserAudio").textContent = `${Math.round(performance.now() - state.callStartedAt)} ms`;
      }
      levels.push(state.room.localParticipant.audioLevel);
      $("callButton").style.setProperty("--level", Math.min(1, Math.max(0, ...levels)));
    }, 100);
  } catch (error) {
    resetCall(
      error.name === "NotAllowedError"
        ? "Microphone access was denied. Allow microphone access in your browser and try again."
        : `Could not connect: ${error.message}`,
    );
  }
}

function endCall() {
  resetCall("Call ended by you.");
}

function setupDateInputs() {
  const today = localISODate();
  const checkIn = $("checkIn");
  const checkOut = $("checkOut");
  checkIn.min = today;
  checkIn.value = localISODate(7);
  checkOut.min = localISODate(8);
  checkOut.value = localISODate(9);
  $("inventoryDate").value = today;
  checkIn.addEventListener("change", () => {
    checkOut.min = localISODate(0) < checkIn.value ? checkIn.value : localISODate();
    if (!checkOut.value || checkOut.value <= checkIn.value) {
      const next = new Date(`${checkIn.value}T00:00:00Z`);
      next.setUTCDate(next.getUTCDate() + 1);
      checkOut.value = next.toISOString().slice(0, 10);
    }
  });
  $("inventoryDate").addEventListener("change", refreshDashboard);
}

function setupRevealAnimations() {
  if (!("IntersectionObserver" in window)) return;
  document.body.classList.add("reveal-ready");
  const observer = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (entry.isIntersecting) {
        entry.target.classList.add("is-visible");
        observer.unobserve(entry.target);
      }
    }
  }, { threshold: 0.12 });
  document.querySelectorAll("[data-reveal]").forEach((element) => observer.observe(element));
}

function initialize() {
  setupDateInputs();
  setupRevealAnimations();
  loadHealth();
  loadStaffSession().catch((error) => {
    state.staffSessionLoaded = false;
    $("dashboardContent").hidden = true;
    $("dashboardUpdated").textContent = "Could not verify staff access";
    $("staffAuthMessage").textContent = error.message;
    $("staffAuthMessage").hidden = false;
  });
  state.refreshTimer = setInterval(refreshDashboard, 20000);

  $("availabilityForm").addEventListener("submit", checkAvailability);
  $("bookingForm").addEventListener("submit", reviewBooking);
  $("lookupForm").addEventListener("submit", submitLookup);
  $("staffLoginForm").addEventListener("submit", submitStaffLogin);
  $("staffLogout").addEventListener("click", signOutStaff);
  $("bookingSearch").addEventListener("input", () => {
    clearTimeout(state.searchTimer);
    state.searchTimer = setTimeout(refreshDashboard, 250);
  });
  $("callButton").addEventListener("click", () => {
    if (state.room) {
      endCall();
      return;
    }
    startCall().catch((error) => resetCall(`Could not start the call: ${error.message}`, false));
  });
  document.querySelectorAll(".suggestion").forEach((button) => {
    button.addEventListener("click", () => {
      const phrase = button.dataset.say;
      if (state.room) {
        $("callStatus").textContent = `Try asking Priya: “${phrase}”`;
        $("callButton").focus();
        return;
      }
      if (state.connecting) return;
      $("callStatus").textContent = `Starting a call. When Priya joins, try: “${phrase}”`;
      startCall().catch((error) => resetCall(`Could not start the call: ${error.message}`, false));
    });
  });
  $("dialogCancel").addEventListener("click", () => {
    state.pendingMutation = null;
    $("confirmDialog").close();
  });
  $("dialogConfirm").addEventListener("click", confirmMutation);
  $("confirmDialog").addEventListener("click", (event) => {
    if (event.target === $("confirmDialog")) {
      state.pendingMutation = null;
      $("confirmDialog").close();
    }
  });
  $("menuToggle").addEventListener("click", () => {
    const expanded = $("menuToggle").getAttribute("aria-expanded") === "true";
    $("menuToggle").setAttribute("aria-expanded", String(!expanded));
    $("menuToggle").setAttribute("aria-label", expanded ? "Open navigation" : "Close navigation");
    $("siteNav").classList.toggle("open", !expanded);
  });
  $("siteNav").addEventListener("click", (event) => {
    if (event.target.closest("a")) {
      $("menuToggle").setAttribute("aria-expanded", "false");
      $("menuToggle").setAttribute("aria-label", "Open navigation");
      $("siteNav").classList.remove("open");
    }
  });
  window.addEventListener("pagehide", () => {
    if (state.room) state.room.disconnect();
  });
}

initialize();
