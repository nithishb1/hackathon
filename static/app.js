// =====================================================
// Ayushman Bharat Fraud Detection — Shared JS
// =====================================================

const API = "";  // same origin

// ── AUTH ──
const Auth = {
  getToken: () => localStorage.getItem("ab_token"),
  getUser: () => { try { return JSON.parse(localStorage.getItem("ab_user") || "{}"); } catch { return {}; } },
  isLoggedIn: () => !!localStorage.getItem("ab_token"),
  save: (data) => {
    localStorage.setItem("ab_token", data.access_token);
    localStorage.setItem("ab_user", JSON.stringify({ username: data.username, role: data.role }));
  },
  clear: () => { localStorage.removeItem("ab_token"); localStorage.removeItem("ab_user"); },
  headers: () => {
    const t = localStorage.getItem("ab_token");
    return t ? { "Authorization": `Bearer ${t}` } : {};
  },
  requireAuth: () => {
    if (!localStorage.getItem("ab_token")) { window.location.href = "/"; return false; }
    return true;
  }
};

// ── API CALLS ──
async function apiGet(path) {
  const res = await fetch(API + path, { headers: Auth.headers() });
  if (res.status === 401) { Auth.clear(); window.location.href = "/"; }
  return res.json();
}

async function apiPost(path, data) {
  const res = await fetch(API + path, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...Auth.headers() },
    body: JSON.stringify(data)
  });
  return res.json();
}

// ── TOAST NOTIFICATIONS ──
function showToast(msg, type = "info") {
  let container = document.getElementById("toast-container");
  if (!container) {
    container = document.createElement("div");
    container.id = "toast-container";
    container.className = "toast-container";
    document.body.appendChild(container);
  }
  const icons = { success: "✅", error: "❌", info: "ℹ️", warning: "⚠️" };
  const toast = document.createElement("div");
  toast.className = `toast ${type}`;
  toast.innerHTML = `<span>${icons[type] || "ℹ️"}</span><span>${msg}</span>`;
  container.appendChild(toast);
  setTimeout(() => { toast.style.opacity = "0"; toast.style.transition = "opacity 0.3s"; setTimeout(() => toast.remove(), 350); }, 3500);
}

// ── LOADING ──
function showLoading(text = "Processing...") {
  let el = document.getElementById("loading-overlay");
  if (!el) {
    el = document.createElement("div");
    el.id = "loading-overlay";
    el.className = "loading-overlay";
    el.innerHTML = `<div class="spinner"></div><div class="loading-text" id="loading-text">${text}</div>`;
    document.body.appendChild(el);
  }
  document.getElementById("loading-text").textContent = text;
  el.classList.add("show");
}
function hideLoading() { const el = document.getElementById("loading-overlay"); if (el) el.classList.remove("show"); }

// ── FORMAT HELPERS ──
function fmtCurrency(n) {
  n = Number(n) || 0;
  if (n >= 1e7) return `₹${(n/1e7).toFixed(2)}Cr`;
  if (n >= 1e5) return `₹${(n/1e5).toFixed(2)}L`;
  return `₹${n.toLocaleString('en-IN')}`;
}

function fmtDate(d) { if (!d) return "—"; const dt = new Date(d); return isNaN(dt) ? d : dt.toLocaleDateString("en-IN"); }

function riskBadge(level) {
  const map = { High: "badge-high", Medium: "badge-medium", Low: "badge-low" };
  const icons = { High: "🔴", Medium: "🟡", Low: "🟢" };
  return `<span class="badge ${map[level] || 'badge-low'}">${icons[level] || "🟢"} ${level}</span>`;
}

function riskScoreBar(score) {
  const level = score >= 70 ? "high" : score >= 41 ? "medium" : "low";
  const color = { high: "#e63946", medium: "#f4a261", low: "#2a9d5c" }[level];
  return `<div class="risk-bar"><span class="risk-score-val ${level}">${score.toFixed(0)}</span><div class="progress-bar" style="flex:1;"><div class="progress-fill ${level}" style="width:${score}%"></div></div></div>`;
}

// ── SIDEBAR UPDATER ──
function initSidebar() {
  const user = Auth.getUser();
  const nameEl = document.getElementById("sidebar-username");
  const roleEl = document.getElementById("sidebar-role");
  const avatarEl = document.getElementById("sidebar-avatar");
  if (nameEl) nameEl.textContent = user.username || "User";
  if (roleEl) roleEl.textContent = user.role || "Analyst";
  if (avatarEl) avatarEl.textContent = (user.username || "U").charAt(0).toUpperCase();
}

// ── ALERTS BADGE ──
async function refreshAlertsBadge() {
  try {
    const data = await apiGet("/api/dashboard/stats");
    const count = data.unread_alerts || 0;
    document.querySelectorAll(".alert-count").forEach(el => {
      el.textContent = count;
      el.style.display = count > 0 ? "flex" : "none";
    });
    document.querySelectorAll(".nav-badge").forEach(el => {
      if (el.dataset.type === "alerts") { el.textContent = count; el.style.display = count > 0 ? "" : "none"; }
    });
  } catch (e) {}
}

// ── WEBSOCKET ──
let ws = null;
let wsListeners = [];

function connectWS(onMessage) {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws`);
  ws.onopen = () => console.log("🔌 WebSocket connected");
  ws.onmessage = (e) => {
    const data = JSON.parse(e.data);
    onMessage && onMessage(data);
    wsListeners.forEach(fn => fn(data));
  };
  ws.onclose = () => { setTimeout(() => connectWS(onMessage), 3000); };
  ws.onerror = () => ws.close();
}

function addWSListener(fn) { wsListeners.push(fn); }

// ── CHART HELPERS ──
const ChartDefaults = {
  font: { family: "'Inter', sans-serif", size: 12 },
  colors: {
    primary: "#1a3a6b",
    accent: "#e63946",
    warning: "#f4a261",
    success: "#2a9d5c",
    light: ["#1a3a6b", "#2451a3", "#e63946", "#f4a261", "#2a9d5c", "#7c3aed", "#0891b2"]
  }
};

function makeLineChart(ctx, labels, datasets, title = "") {
  return new Chart(ctx, {
    type: "line",
    data: { labels, datasets: datasets.map(d => ({ tension: 0.4, fill: true, ...d })) },
    options: {
      responsive: true, maintainAspectRatio: false,
      plugins: { legend: { display: datasets.length > 1 }, title: { display: !!title, text: title, font: { size: 13, weight: "bold" } } },
      scales: { y: { beginAtZero: true, grid: { color: "#f0f4f8" } }, x: { grid: { display: false } } }
    }
  });
}

function makePieChart(ctx, labels, data, colors) {
  return new Chart(ctx, {
    type: "doughnut",
    data: {
      labels,
      datasets: [{ data, backgroundColor: colors || ["#e63946", "#f4a261", "#2a9d5c"], borderWidth: 2, borderColor: "#fff" }]
    },
    options: {
      responsive: true, maintainAspectRatio: false,
      plugins: { legend: { position: "bottom", labels: { padding: 16, font: ChartDefaults.font } } },
      cutout: "65%"
    }
  });
}

function makeBarChart(ctx, labels, data, label = "Risk Score", color = "#1a3a6b") {
  return new Chart(ctx, {
    type: "bar",
    data: {
      labels,
      datasets: [{ label, data, backgroundColor: data.map(v => v >= 70 ? "#e63946" : v >= 41 ? "#f4a261" : "#2a9d5c"), borderRadius: 6 }]
    },
    options: {
      responsive: true, maintainAspectRatio: false,
      plugins: { legend: { display: false } },
      scales: { y: { beginAtZero: true, max: 100, grid: { color: "#f0f4f8" } }, x: { grid: { display: false } } }
    }
  });
}

// ── INIT ──
document.addEventListener("DOMContentLoaded", () => {
  initSidebar();
  refreshAlertsBadge();

  // Logout
  document.querySelectorAll(".logout-btn").forEach(btn => {
    btn.addEventListener("click", () => { Auth.clear(); window.location.href = "/"; });
  });

  // Active nav
  const path = location.pathname;
  document.querySelectorAll(".nav-item").forEach(a => {
    if (a.getAttribute("href") === path) a.classList.add("active");
  });
});
