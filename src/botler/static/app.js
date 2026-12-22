/* Botler Web Console & Admin UI */

const state = {
  user: null,
  authMode: "local",
  status: null,
  sessions: [],
  activeSessionId: null,
  activeView: "chat",
  activeAdminTab: "settings",
  roles: [],
  groups: [],
  permissions: [],
  ollamaModels: [],
  llmModels: [],
  llmProviders: [],
  llmGroups: [],
  memoryGroups: [],
  memoryCount: 0,
  canManageAllMemories: false,
  canManageAllLLMs: false,
  selectedProviderId: localStorage.getItem("botler_provider_id") || "",
  selectedModelId: localStorage.getItem("botler_model_id") || "",
};

// ---------------- Theme Management (Multi-Theme & Custom Themes) ----------------
const THEME_PRESETS = [
  { id: "dark", name: "Obsidian Dark", mode: "dark", canvas: "#070B14", primary: "#00E5FF", secondary: "#7B61FF" },
  { id: "light", name: "Titanium Light", mode: "light", canvas: "#F3F6FB", primary: "#0088A8", secondary: "#6246EA" },
  { id: "emerald", name: "Emerald Telemetry", mode: "dark", canvas: "#06110E", primary: "#10B981", secondary: "#06B6D4" },
  { id: "amber", name: "Solar Command", mode: "dark", canvas: "#110D08", primary: "#F59E0B", secondary: "#FB7185" },
];

function hexToRgbTriplet(hex) {
  const clean = String(hex || "#00E5FF").replace("#", "").trim();
  const full = clean.length === 3 ? clean.split("").map((c) => c + c).join("") : clean;
  const num = parseInt(full, 16);
  if (Number.isNaN(num)) return "0, 229, 255";
  return `${(num >> 16) & 255}, ${(num >> 8) & 255}, ${num & 255}`;
}

function getContrastText(hex) {
  const [r, g, b] = hexToRgbTriplet(hex).split(",").map((v) => Number(v.trim()) / 255);
  const lum = 0.2126 * r + 0.7152 * g + 0.0722 * b;
  return lum > 0.54 ? "#070B14" : "#FFFFFF";
}

function getCustomThemeConfig() {
  try {
    const parsed = JSON.parse(localStorage.getItem("botler_custom_theme") || "{}");
    return {
      mode: parsed.mode === "light" ? "light" : "dark",
      primary: /^#[0-9a-fA-F]{6}$/.test(parsed.primary || "") ? parsed.primary : "#00E5FF",
      secondary: /^#[0-9a-fA-F]{6}$/.test(parsed.secondary || "") ? parsed.secondary : "#7B61FF",
    };
  } catch {
    return { mode: "dark", primary: "#00E5FF", secondary: "#7B61FF" };
  }
}

function clearCustomThemeVars() {
  const root = document.documentElement;
  root.removeAttribute("data-theme-mode");
  for (const prop of ["--color-primary", "--color-primary-rgb", "--color-on-primary", "--color-secondary", "--color-secondary-rgb"]) {
    root.style.removeProperty(prop);
  }
}

function applyTheme(theme) {
  const root = document.documentElement;
  clearCustomThemeVars();

  let activeLabel = "Theme";
  let metaColor = "#070B14";

  if (theme === "custom") {
    const cfg = getCustomThemeConfig();
    root.setAttribute("data-theme", "custom");
    root.setAttribute("data-theme-mode", cfg.mode);
    root.style.setProperty("--color-primary", cfg.primary);
    root.style.setProperty("--color-primary-rgb", hexToRgbTriplet(cfg.primary));
    root.style.setProperty("--color-on-primary", getContrastText(cfg.primary));
    root.style.setProperty("--color-secondary", cfg.secondary);
    root.style.setProperty("--color-secondary-rgb", hexToRgbTriplet(cfg.secondary));
    activeLabel = "Custom";
    metaColor = cfg.mode === "light" ? "#F3F6FB" : "#070B14";
  } else {
    const preset = THEME_PRESETS.find((p) => p.id === theme) || THEME_PRESETS[0];
    root.setAttribute("data-theme", preset.id);
    activeLabel = preset.name.split(" ")[0];
    metaColor = preset.canvas;
  }

  localStorage.setItem("botler_theme", theme);
  const metaTheme = document.querySelector('meta[name="theme-color"]');
  if (metaTheme) metaTheme.setAttribute("content", metaColor);
  document.querySelectorAll(".theme-btn-label").forEach((el) => {
    el.textContent = activeLabel;
  });
  renderThemeDropdownMenu();
  if (state.status) renderMcpSidebarList();
}

function getActiveThemeBaseMode() {
  const root = document.documentElement;
  const theme = root.getAttribute("data-theme") || "dark";
  if (theme === "light") return "light";
  if (theme === "custom") return root.getAttribute("data-theme-mode") === "light" ? "light" : "dark";
  return "dark";
}

function pickMcpIcon(icons) {
  if (!Array.isArray(icons) || !icons.length) return null;
  const valid = icons.filter((ic) => {
    if (!ic || typeof ic.src !== "string") return false;
    const s = ic.src.trim().toLowerCase();
    return s.startsWith("https://") || s.startsWith("http://") || s.startsWith("data:image/");
  });
  if (!valid.length) return null;
  const mode = getActiveThemeBaseMode();
  const matched = valid.find((ic) => ic.theme === mode) || valid.find((ic) => !ic.theme) || valid[0];
  return matched.src.trim();
}

function renderThemeDropdownMenu() {
  const panel = document.getElementById("theme-menu-panel");
  if (!panel) return;
  const current = document.documentElement.getAttribute("data-theme") || "dark";
  const hasCustom = Boolean(localStorage.getItem("botler_custom_theme"));
  const customCfg = getCustomThemeConfig();

  const items = THEME_PRESETS.map(
    (p) => `
      <button type="button" class="dropdown-item ${current === p.id ? "active" : ""}" data-quick-theme="${p.id}" role="menuitem">
        <span class="dropdown-item-left">
          <span class="theme-swatch" style="background:${p.primary};width:12px;height:12px;"></span>
          <span>${esc(p.name)}</span>
        </span>
        <span class="mono" style="font-size:0.7rem;">${current === p.id ? "✓" : p.mode}</span>
      </button>
    `
  );

  if (hasCustom || current === "custom") {
    items.push(`
      <button type="button" class="dropdown-item ${current === "custom" ? "active" : ""}" data-quick-theme="custom" role="menuitem">
        <span class="dropdown-item-left">
          <span class="theme-swatch" style="background:${esc(customCfg.primary)};width:12px;height:12px;"></span>
          <span>Custom Theme</span>
        </span>
        <span class="mono" style="font-size:0.7rem;">${current === "custom" ? "✓" : customCfg.mode}</span>
      </button>
    `);
  }

  panel.innerHTML = `
    ${items.join("")}
    <div class="dropdown-divider"></div>
    <button id="theme-menu-edit" type="button" class="dropdown-item" role="menuitem">
      <span class="dropdown-item-left">
        <svg class="mi sm" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 17v2h6v-2H3zM3 5v2h10V5H3zm10 16v-2h8v-2h-8v-2h-2v6h2zM7 9v2H3v2h4v2h2V9H7zm14 4v-2H11v2h10zm-6-4h2V7h4V5h-4V3h-2v6z"/></svg>
        <span>Edit / Customize...</span>
      </span>
    </button>
  `;

  panel.querySelectorAll("[data-quick-theme]").forEach((btn) => {
    btn.addEventListener("click", () => {
      applyTheme(btn.dataset.quickTheme);
      closeAllDropdowns();
    });
  });
  panel.querySelector("#theme-menu-edit")?.addEventListener("click", () => {
    closeAllDropdowns();
    openThemeModal();
  });
}

function closeAllDropdowns() {
  for (const [btnId, panelId] of [
    ["theme-menu-btn", "theme-menu-panel"],
    ["user-menu-btn", "user-menu-panel"],
  ]) {
    document.getElementById(btnId)?.setAttribute("aria-expanded", "false");
    document.getElementById(panelId)?.classList.add("hidden");
  }
}

function toggleDropdown(btnId, panelId) {
  const btn = document.getElementById(btnId);
  const panel = document.getElementById(panelId);
  if (!btn || !panel) return;
  const isOpen = !panel.classList.contains("hidden");
  closeAllDropdowns();
  if (!isOpen) {
    panel.classList.remove("hidden");
    btn.setAttribute("aria-expanded", "true");
  }
}

function openThemeModal() {
  const current = document.documentElement.getAttribute("data-theme") || "dark";
  const cfg = getCustomThemeConfig();

  const presetsHtml = THEME_PRESETS.map(
    (p) => `
      <button type="button" class="theme-preset-btn ${current === p.id ? "active" : ""}" data-theme-id="${p.id}">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:0.5rem;">
          <strong style="font-size:0.86rem;">${esc(p.name)}</strong>
          <span class="mono" style="font-size:0.7rem;color:var(--text-muted);">${p.mode}</span>
        </div>
        <div class="theme-swatches">
          <span class="theme-swatch" style="background:${p.canvas};" title="Canvas"></span>
          <span class="theme-swatch" style="background:${p.primary};" title="Primary Accent"></span>
          <span class="theme-swatch" style="background:${p.secondary};" title="Secondary Accent"></span>
        </div>
      </button>
    `
  ).join("");

  openModal(
    "Appearance & Color Theme",
    `
      <p style="margin:0 0 0.85rem;color:var(--text-secondary);font-size:0.84rem;">
        Choose a built-in theme preset or configure a custom color theme. All surfaces, glows, borders, and Material menu icons adapt automatically.
      </p>
      <div class="theme-grid">${presetsHtml}</div>
      <div class="custom-theme-box">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:0.5rem;">
          <strong style="font-size:0.86rem;">Custom Theme Builder</strong>
          <span class="mono" style="font-size:0.72rem;color:var(--text-muted);">live CSS tokens</span>
        </div>
        <div class="custom-theme-row">
          <div class="field" style="margin-bottom:0;">
            <label for="custom-theme-mode">Base Mode</label>
            <select id="custom-theme-mode">
              <option value="dark" ${cfg.mode === "dark" ? "selected" : ""}>Dark Canvas</option>
              <option value="light" ${cfg.mode === "light" ? "selected" : ""}>Light Canvas</option>
            </select>
          </div>
          <div class="field" style="margin-bottom:0;">
            <label for="custom-theme-primary">Primary Accent</label>
            <input id="custom-theme-primary" type="color" value="${esc(cfg.primary)}" />
          </div>
          <div class="field" style="margin-bottom:0;">
            <label for="custom-theme-secondary">Secondary Accent</label>
            <input id="custom-theme-secondary" type="color" value="${esc(cfg.secondary)}" />
          </div>
        </div>
        <div style="margin-top:0.85rem;display:flex;justify-content:flex-end;gap:0.5rem;">
          <button id="apply-custom-theme-btn" class="btn primary sm" type="button">Apply Custom Theme</button>
        </div>
      </div>
    `
  );

  document.querySelectorAll(".theme-preset-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      applyTheme(btn.dataset.themeId);
      document.querySelectorAll(".theme-preset-btn").forEach((b) => b.classList.toggle("active", b === btn));
    });
  });

  const applyCustomFromInputs = () => {
    const next = {
      mode: document.getElementById("custom-theme-mode").value,
      primary: document.getElementById("custom-theme-primary").value,
      secondary: document.getElementById("custom-theme-secondary").value,
    };
    localStorage.setItem("botler_custom_theme", JSON.stringify(next));
    applyTheme("custom");
    document.querySelectorAll(".theme-preset-btn").forEach((b) => b.classList.remove("active"));
  };

  document.getElementById("custom-theme-mode").addEventListener("change", applyCustomFromInputs);
  document.getElementById("custom-theme-primary").addEventListener("input", applyCustomFromInputs);
  document.getElementById("custom-theme-secondary").addEventListener("input", applyCustomFromInputs);
  document.getElementById("apply-custom-theme-btn").addEventListener("click", () => {
    applyCustomFromInputs();
    toast("Custom theme applied");
    closeModal();
  });
}

// ---------------- Utilities ----------------
function esc(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function renderMarkdown(md) {
  let text = esc(md);
  // Fenced code blocks
  text = text.replace(/```(\w*)\n([\s\S]*?)```/g, (_, lang, code) => {
    return `<pre><code class="lang-${lang}">${code}</code></pre>`;
  });
  // Inline code
  text = text.replace(/`([^`]+)`/g, "<code>$1</code>");
  // Bold & italic
  text = text.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  text = text.replace(/\*([^*]+)\*/g, "<em>$1</em>");
  // Bullet lines
  text = text.replace(/^(?:- |\* )(.+)$/gm, "<li>$1</li>");
  text = text.replace(/(<li>[\s\S]*?<\/li>)/g, "<ul>$1</ul>").replace(/<\/ul>\s*<ul>/g, "");
  // Paragraphs / line breaks
  text = text.replace(/\n\n+/g, "</p><p>").replace(/\n/g, "<br/>");
  return `<p>${text}</p>`;
}

function toast(message, kind = "ok") {
  const stack = document.getElementById("toast-stack");
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = message;
  stack.appendChild(el);
  setTimeout(() => el.remove(), 3500);
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  if (res.status === 401 && !path.startsWith("/api/auth/")) {
    showAuthScreen();
    throw new Error("Session expired. Please sign in.");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || `HTTP ${res.status}`);
  }
  return data;
}

function hasPerm(code) {
  return Boolean(state.user && state.user.permissions && state.user.permissions.includes(code));
}

const PAGE_PERMISSIONS = {
  chat: "pages.chat",
  memory: "pages.memory",
  models: "pages.models",
  skills: "pages.skills",
  admin: "pages.admin",
};

const ADMIN_TAB_PERMISSIONS = {
  settings: "settings.view",
  mcp: "mcp.servers.view",
  users: "users.view",
  roles: "users.view",
  permissions: "users.view",
  groups: "users.view",
  audit: "audit.view",
};

function canAccessView(view) {
  const perm = PAGE_PERMISSIONS[view];
  if (!perm) return false;
  return hasPerm(perm);
}

function getFirstPermittedView() {
  for (const v of ["chat", "memory", "models", "admin"]) {
    if (canAccessView(v)) return v;
  }
  return null;
}

function getFirstPermittedAdminTab() {
  for (const [tab, perm] of Object.entries(ADMIN_TAB_PERMISSIONS)) {
    if (hasPerm(perm)) return tab;
  }
  return null;
}

function openModal(title, htmlContent, options = {}) {
  const modalEl = document.querySelector("#modal-backdrop .modal");
  if (modalEl) modalEl.classList.toggle("modal-lg", Boolean(options.large));
  document.getElementById("modal-title").textContent = title;
  document.getElementById("modal-body").innerHTML = htmlContent;
  document.getElementById("modal-backdrop").classList.remove("hidden");
}

function closeModal() {
  document.getElementById("modal-backdrop").classList.add("hidden");
  document.querySelector("#modal-backdrop .modal")?.classList.remove("modal-lg");
}

// ---------------- Boot & Auth ----------------
async function boot() {
  const savedTheme = localStorage.getItem("botler_theme");
  applyTheme(savedTheme || "dark");

  const me = await api("/api/auth/me");
  state.authMode = me.auth_mode || "local";
  if (!savedTheme && me.default_theme) applyTheme(me.default_theme);
  document.getElementById("brand-name").textContent = me.agent_name || "Botler";
  const verEl = document.getElementById("version-chip");
  if (verEl && me.version) {
    verEl.textContent = `v${me.version}`;
    verEl.title = `Botler v${me.version}`;
  }

  renderSSOButtons(me.sso_providers || []);

  if (!me.authenticated) {
    showAuthScreen();
    return;
  }

  state.user = me.user;
  showAppShell();
  await Promise.all([refreshStatus(), refreshLLMModels(), refreshSessions(), refreshMemoryCount()]);

  const hashView = window.location.hash.replace(/^#\/?/, "").trim().toLowerCase();
  const initialView = PAGE_PERMISSIONS[hashView] ? hashView : (getFirstPermittedView() || "chat");
  if (initialView === "chat" && canAccessView("chat")) {
    renderChatWelcome();
  }
  switchView(initialView);
}

function renderSSOButtons(providers) {
  const wrap = document.getElementById("sso-buttons");
  wrap.innerHTML = "";
  for (const p of providers) {
    const a = document.createElement("a");
    a.className = "btn full";
    a.href = `/api/auth/sso/${encodeURIComponent(p.id)}/login`;
    a.textContent = `Continue with ${p.name} (${p.provider_type.toUpperCase()})`;
    wrap.appendChild(a);
  }
}

function showAuthScreen() {
  document.getElementById("app-shell").classList.add("hidden");
  document.getElementById("auth-screen").classList.remove("hidden");
}

function syncUserHeaderUI() {
  if (!state.user) return;
  const displayName = state.user.display_name || state.user.username;
  const roleNames = (state.user.roles || []).map((r) => r.name).join(", ") || "User";
  const dispEl = document.getElementById("user-display");
  const menuNameEl = document.getElementById("user-menu-name");
  const menuEmailEl = document.getElementById("user-menu-email");
  const rolesEl = document.getElementById("user-roles");
  if (dispEl) dispEl.textContent = displayName;
  if (menuNameEl) menuNameEl.textContent = displayName;
  if (menuEmailEl) menuEmailEl.textContent = state.user.email || `@${state.user.username}`;
  if (rolesEl) rolesEl.textContent = roleNames;
}

function showAppShell() {
  document.getElementById("auth-screen").classList.add("hidden");
  document.getElementById("app-shell").classList.remove("hidden");
  document.getElementById("topbar-login-btn")?.classList.add("hidden");
  document.getElementById("user-dropdown")?.classList.remove("hidden");
  syncUserHeaderUI();

  // Gate every left-sidebar navigation item and accordion by its page permission
  document.querySelectorAll(".nav-item[data-view]").forEach((btn) => {
    btn.classList.toggle("hidden", !canAccessView(btn.dataset.view));
  });
  document.getElementById("sidebar-sessions-accordion")?.classList.toggle("hidden", !hasPerm("pages.chat"));
  document.querySelector(".sidebar-mcp")?.classList.toggle("hidden", !hasPerm("pages.mcp"));

  // Gate Admin Console sub-tabs by their respective permissions
  document.querySelectorAll("#admin-tabs .tab-btn").forEach((btn) => {
    const reqPerm = ADMIN_TAB_PERMISSIONS[btn.dataset.tab];
    btn.classList.toggle("hidden", Boolean(reqPerm) && !hasPerm(reqPerm));
  });
}

function openProfileModal() {
  if (!state.user) return;
  const u = state.user;
  const isSso = Boolean(u.sso_provider);
  const roles = u.roles || [];
  const groups = u.groups || [];
  const perms = u.permissions || [];
  const createdStr = u.created_at ? new Date(u.created_at).toLocaleString() : "—";
  const lastLoginStr = u.last_login_at ? new Date(u.last_login_at).toLocaleString() : "—";

  openModal(
    "User Profile & Access",
    `
      <form id="self-profile-form">
        <div class="profile-section">
          <div class="profile-section-title">
            <span>Profile Information</span>
            <span class="badge mono accent">Editable</span>
          </div>
          <div class="grid-2" style="gap:0.75rem;">
            <div class="field" style="margin-bottom:0;">
              <label for="prof-display-name">Display Name</label>
              <input id="prof-display-name" type="text" maxlength="120" value="${esc(u.display_name || "")}" placeholder="${esc(u.username)}" />
            </div>
            <div class="field" style="margin-bottom:0;">
              <label for="prof-email">Email Address</label>
              <input id="prof-email" type="email" maxlength="160" value="${esc(u.email || "")}" required />
            </div>
          </div>

          <div style="margin-top:1rem;padding-top:0.85rem;border-top:1px solid var(--border);">
            <div style="font-size:0.78rem;font-weight:700;color:var(--text-secondary);text-transform:uppercase;letter-spacing:0.05em;margin-bottom:0.55rem;">
              Password Update (Optional)
            </div>
            ${
              isSso
                ? `<p style="margin:0;font-size:0.8rem;color:var(--text-muted);">Password authentication is managed externally via SSO provider <code class="mono">${esc(u.sso_provider)}</code>.</p>`
                : `
                  <div class="grid-3" style="gap:0.65rem;">
                    <div class="field" style="margin-bottom:0;">
                      <label for="prof-cur-pw">Current Password</label>
                      <input id="prof-cur-pw" type="password" autocomplete="current-password" placeholder="Required to change" />
                    </div>
                    <div class="field" style="margin-bottom:0;">
                      <label for="prof-new-pw">New Password</label>
                      <input id="prof-new-pw" type="password" autocomplete="new-password" placeholder="Min 8 characters" />
                    </div>
                    <div class="field" style="margin-bottom:0;">
                      <label for="prof-confirm-pw">Confirm Password</label>
                      <input id="prof-confirm-pw" type="password" autocomplete="new-password" placeholder="Repeat new password" />
                    </div>
                  </div>
                `
            }
          </div>

          <p id="prof-error" class="hidden" style="color:var(--danger);font-size:0.82rem;margin:0.75rem 0 0;"></p>
          <div style="margin-top:0.9rem;display:flex;justify-content:flex-end;">
            <button id="prof-save-btn" class="btn primary sm" type="submit">Save Profile Changes</button>
          </div>
        </div>
      </form>

      <div class="profile-section" style="margin-bottom:0;">
        <div class="profile-section-title">
          <span>Roles, Groups, Permissions &amp; Security</span>
          <span class="badge mono">Read-Only</span>
        </div>
        <p class="readonly-notice">Only an administrator can modify roles, groups, permissions, or account security settings in the Admin Console.</p>

        <div class="profile-kv-grid">
          <div class="profile-kv">
            <div class="profile-kv-label">Username</div>
            <div class="profile-kv-value mono">${esc(u.username)}</div>
          </div>
          <div class="profile-kv">
            <div class="profile-kv-label">Authentication Source</div>
            <div class="profile-kv-value mono">${isSso ? `SSO (${esc(u.sso_provider)})` : "Local Password"}</div>
          </div>
          <div class="profile-kv">
            <div class="profile-kv-label">Account Status</div>
            <div class="profile-kv-value"><span class="badge mono ${u.is_active ? "ok" : "err"}">${u.is_active ? "Active" : "Disabled"}</span></div>
          </div>
          <div class="profile-kv">
            <div class="profile-kv-label">System Auth Mode</div>
            <div class="profile-kv-value mono">${esc(state.authMode)}</div>
          </div>
          <div class="profile-kv">
            <div class="profile-kv-label">Account Created</div>
            <div class="profile-kv-value mono" style="font-size:0.74rem;">${esc(createdStr)}</div>
          </div>
          <div class="profile-kv">
            <div class="profile-kv-label">Last Login</div>
            <div class="profile-kv-value mono" style="font-size:0.74rem;">${esc(lastLoginStr)}</div>
          </div>
        </div>

        <div class="grid-2" style="gap:0.75rem;margin-bottom:0.85rem;">
          <div>
            <div class="profile-kv-label">Assigned Roles (${roles.length})</div>
            <div class="profile-chip-row">
              ${roles.length ? roles.map((r) => `<span class="badge mono accent">${esc(r.name)}</span>`).join("") : `<span class="badge mono">None</span>`}
            </div>
          </div>
          <div>
            <div class="profile-kv-label">Group Memberships (${groups.length})</div>
            <div class="profile-chip-row">
              ${groups.length ? groups.map((g) => `<span class="badge mono" title="${g.inherited ? "Inherited via nested group membership" : "Direct group membership"}">${esc(g.name)}${g.inherited ? " (inherited)" : ""}</span>`).join("") : `<span class="badge mono">None</span>`}
            </div>
          </div>
        </div>

        <div>
          <div class="profile-kv-label" style="margin-bottom:0.35rem;">Effective Permissions (${perms.length})</div>
          <div class="profile-perm-box">
            ${perms.length ? perms.map((p) => `<span class="badge mono">${esc(p)}</span>`).join("") : `<span style="font-size:0.8rem;color:var(--text-muted);">No permissions assigned.</span>`}
          </div>
        </div>
      </div>
    `,
    { large: true }
  );

  document.getElementById("self-profile-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = document.getElementById("prof-error");
    const saveBtn = document.getElementById("prof-save-btn");
    errEl.classList.add("hidden");

    const displayName = document.getElementById("prof-display-name").value.trim();
    const email = document.getElementById("prof-email").value.trim();
    const curPw = document.getElementById("prof-cur-pw")?.value || "";
    const newPw = document.getElementById("prof-new-pw")?.value || "";
    const confirmPw = document.getElementById("prof-confirm-pw")?.value || "";

    if (newPw || confirmPw || curPw) {
      if (newPw.length < 8) {
        errEl.textContent = "New password must be at least 8 characters long.";
        errEl.classList.remove("hidden");
        return;
      }
      if (newPw !== confirmPw) {
        errEl.textContent = "New password and confirmation do not match.";
        errEl.classList.remove("hidden");
        return;
      }
      if (!curPw) {
        errEl.textContent = "Enter your current password to set a new password.";
        errEl.classList.remove("hidden");
        return;
      }
    }

    saveBtn.disabled = true;
    try {
      const res = await api("/api/auth/profile", {
        method: "PUT",
        body: JSON.stringify({
          display_name: displayName,
          email,
          current_password: curPw || null,
          new_password: newPw || null,
        }),
      });
      state.user = res.user;
      syncUserHeaderUI();
      toast("Profile updated");
      closeModal();
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    } finally {
      saveBtn.disabled = false;
    }
  });
}

// ---------------- Status & Collapsible MCP Sidebar ----------------
function applySessionsSidebarCollapse(collapsed) {
  const wrap = document.getElementById("sidebar-sessions-accordion");
  const btn = document.getElementById("sessions-collapse-btn");
  const list = document.getElementById("session-list");
  if (!btn || !list) return;
  btn.setAttribute("aria-expanded", collapsed ? "false" : "true");
  list.classList.toggle("collapsed", collapsed);
  wrap?.classList.toggle("is-collapsed", collapsed);
  localStorage.setItem("botler_sessions_collapsed", collapsed ? "1" : "0");
}

function applyMcpSidebarCollapse(collapsed, persist = false) {
  const btn = document.getElementById("mcp-collapse-btn");
  const list = document.getElementById("mcp-strip");
  if (!btn || !list) return;
  btn.setAttribute("aria-expanded", collapsed ? "false" : "true");
  list.classList.toggle("collapsed", collapsed);
  if (persist) {
    localStorage.setItem("botler_mcp_expanded", collapsed ? "0" : "1");
  }
}

function canManageAllMcps() {
  return hasPerm("mcp.servers.manage_all") || hasPerm("mcp.servers.manage");
}

function canManageOwnMcps() {
  return hasPerm("mcp.servers.manage_own") || canManageAllMcps();
}

function formatMcpScopeLabel(srv) {
  const scope = srv?.scope || "global";
  if (scope === "group") {
    return srv?.owner_group_name ? `Group · ${srv.owner_group_name}` : "Group";
  }
  if (scope === "user") {
    return srv?.owner_username ? `Personal · ${srv.owner_username}` : "Personal";
  }
  return "Global";
}

function renderMcpSidebarList() {
  const servers = state.status?.mcp_servers || [];
  const connected = servers.filter((s) => s.connected).length;
  const totalTools = servers.reduce((acc, s) => acc + (s.connected ? (s.tool_count || 0) : 0), 0);
  const chip = document.getElementById("mcp-count-chip");
  if (chip) {
    chip.textContent = servers.length
      ? `${connected}/${servers.length} · ${totalTools}t`
      : "0/0";
    chip.title = `${connected} of ${servers.length} MCP servers connected · ${totalTools} tools available`;
  }

  const strip = document.getElementById("mcp-strip");
  if (!strip) return;
  strip.innerHTML = "";
  if (!servers.length) {
    strip.innerHTML = `<div style="font-size:0.74rem;color:var(--text-muted);padding:0.25rem 0.4rem;">No MCP servers configured.</div>`;
  } else {
    for (const srv of servers) {
      const el = document.createElement("button");
      el.type = "button";
      el.className = `mcp-sidebar-item ${srv.connected ? "ok" : srv.enabled ? "err" : ""}`;
      el.title = srv.connected
        ? `${srv.url} [${formatMcpScopeLabel(srv)}] (${srv.tool_count} tools) — Click for details`
        : `${srv.url} [${formatMcpScopeLabel(srv)}] — ${srv.error || "disabled"} — Click for details`;
      const iconUrl = pickMcpIcon(srv.icons);
      const iconHtml = iconUrl
        ? `<img src="${esc(iconUrl)}" alt="" class="mcp-server-icon" width="16" height="16" onerror="this.remove()" />`
        : "";
      el.innerHTML = `
        <span class="mcp-sidebar-name">
          <span class="dot ${srv.connected ? "ok" : srv.enabled ? "err" : ""}"></span>
          ${iconHtml}
          <span>${esc(srv.name)}</span>
        </span>
        <span class="mcp-sidebar-tools mono">${srv.connected ? `${srv.tool_count}` : srv.enabled ? "err" : "off"}</span>
      `;
      el.addEventListener("click", () => openMCPDetailModal(srv.id));
      strip.appendChild(el);
    }
  }
  if (canManageOwnMcps()) {
    const addBtn = document.createElement("button");
    addBtn.type = "button";
    addBtn.className = "mcp-sidebar-item";
    addBtn.style.justifyContent = "center";
    addBtn.style.color = "var(--accent)";
    addBtn.style.fontWeight = "600";
    addBtn.textContent = canManageAllMcps() ? "+ Add MCP Server" : "+ Add Personal MCP";
    addBtn.addEventListener("click", () => openMCPModal(null, { defaultScope: canManageAllMcps() ? "global" : "user" }));
    strip.appendChild(addBtn);
  }
}

async function refreshStatus() {
  try {
    state.status = await api("/api/status");
    renderMcpSidebarList();
  } catch (err) {
    toast(err.message, "err");
  }
}

async function openMCPDetailModal(serverId) {
  openModal("MCP Server Details", `<p style="color:var(--text-secondary);font-size:0.86rem;">Loading server details...</p>`, { large: true });
  try {
    const res = await api(`/api/mcp-servers/${encodeURIComponent(serverId)}`);
    const srv = res.server;
    const statusLabel = srv.connected ? "Connected" : srv.enabled ? "Error" : "Disabled";
    const statusClass = srv.connected ? "ok" : srv.enabled ? "err" : "";
    const tools = srv.tools || [];
    const canManage = Boolean(srv.can_edit);
    const iconUrl = pickMcpIcon(srv.icons);
    const iconHtml = iconUrl
      ? `<img src="${esc(iconUrl)}" alt="" class="mcp-detail-icon" width="28" height="28" onerror="this.remove()" />`
      : "";
    const showOfficialTitle = srv.server_title && srv.server_title.trim().toLowerCase() !== srv.name.trim().toLowerCase();
    const versionBadge = srv.server_version
      ? `<span class="badge mono">v${esc(srv.server_version)}</span>`
      : "";
    const websiteKv = srv.website_url
      ? `<div class="profile-kv">
           <div class="profile-kv-label">Website</div>
           <div class="profile-kv-value mono" style="font-size:0.78rem;">
             <a href="${esc(srv.website_url)}" target="_blank" rel="noopener noreferrer" style="color:var(--accent);text-decoration:none;">${esc(srv.website_url)}</a>
           </div>
         </div>`
      : "";
    const instructionsBlock = srv.instructions
      ? `<details class="mcp-instructions-details">
           <summary>Server Instructions</summary>
           <div class="mcp-instructions-body">${esc(srv.instructions)}</div>
         </details>`
      : "";

    const toolsHtml = tools.length
      ? tools
          .map(
            (t) => `
            <div class="mcp-tool-row ${t.enabled ? "" : "disabled"}" data-tool-search="${esc((t.name + " " + (t.description || "")).toLowerCase())}">
              <div style="min-width:0;flex:1;">
                <div class="mcp-tool-name mono">${esc(t.name)}</div>
                ${t.description ? `<div class="mcp-tool-desc">${esc(t.description)}</div>` : ""}
              </div>
              <span class="badge mono ${t.enabled ? "ok" : ""}" style="flex-shrink:0;">${t.enabled ? "Enabled" : "Disabled"}</span>
            </div>
          `
          )
          .join("")
      : `<div style="padding:0.75rem;font-size:0.82rem;color:var(--text-muted);">${
          srv.connected
            ? "No tools exposed by this MCP server."
            : srv.enabled
            ? "Server is not currently connected. Tools will appear once reachable."
            : "Server is disabled. Enable it to connect and inspect tools."
        }</div>`;

    openModal(
      `MCP Server · ${srv.name}`,
      `
        <div class="profile-section">
          <div class="profile-section-title">
            <span style="display:inline-flex;align-items:center;gap:0.55rem;">
              <span class="dot ${statusClass}"></span>
              ${iconHtml}
              <span>${esc(srv.name)}</span>
              ${showOfficialTitle ? `<span style="font-size:0.78rem;font-weight:500;color:var(--text-muted);">(${esc(srv.server_title)})</span>` : ""}
            </span>
            <span style="display:inline-flex;align-items:center;gap:0.4rem;">
              ${versionBadge}
              <span class="badge mono ${statusClass}">${statusLabel}</span>
            </span>
          </div>
          <p style="margin:0 0 0.85rem;font-size:0.85rem;color:var(--text-secondary);">
            ${srv.description ? esc(srv.description) : `<span style="color:var(--text-muted);font-style:italic;">No description set.</span>`}
          </p>
          <div class="profile-kv-grid" style="margin-bottom:0;">
            <div class="profile-kv">
              <div class="profile-kv-label">Endpoint URL</div>
              <div class="profile-kv-value mono" style="font-size:0.78rem;">${esc(srv.url)}</div>
            </div>
            <div class="profile-kv">
              <div class="profile-kv-label">Timeout</div>
              <div class="profile-kv-value mono">${esc(srv.request_timeout)}s</div>
            </div>
            <div class="profile-kv">
              <div class="profile-kv-label">Authentication</div>
              <div class="profile-kv-value mono">${esc(srv.auth_summary || "None")}</div>
            </div>
            <div class="profile-kv">
              <div class="profile-kv-label">Scope</div>
              <div class="profile-kv-value mono">${esc(formatMcpScopeLabel(srv))}</div>
            </div>
            <div class="profile-kv">
              <div class="profile-kv-label">Active Tools</div>
              <div class="profile-kv-value mono">${srv.tool_count}${srv.total_tool_count > srv.tool_count ? ` / ${srv.total_tool_count}` : ""}</div>
            </div>
            ${websiteKv}
          </div>
          ${instructionsBlock}
          ${
            srv.error
              ? `<div style="margin-top:0.75rem;padding:0.55rem 0.7rem;border-radius:var(--radius-sm);border:1px solid rgba(244,63,94,0.4);background:var(--danger-soft);color:var(--danger);font-size:0.78rem;" class="mono">${esc(srv.error)}</div>`
              : ""
          }
        </div>

        <div class="profile-section" style="margin-bottom:0;">
          <div class="profile-section-title">
            <span>Tools (${tools.length})</span>
            ${tools.length > 6 ? `<input id="mcp-detail-tool-filter" type="text" placeholder="Filter tools..." style="padding:0.28rem 0.55rem;font-size:0.76rem;width:200px;" />` : ""}
          </div>
          <div id="mcp-detail-tools-list" class="mcp-tools-list">${toolsHtml}</div>
        </div>

        <div class="modal-footer">
          ${
            canManage
              ? `<button id="mcp-detail-toggle-btn" class="btn ${srv.enabled ? "danger" : "primary"}" type="button">${srv.enabled ? "Disable Server" : "Enable Server"}</button>
                 <button id="mcp-detail-edit-btn" class="btn" type="button">Edit</button>
                 <button id="mcp-detail-del-btn" class="btn danger" type="button">Delete</button>`
              : ""
          }
          <button class="btn" type="button" onclick="closeModal()">Close</button>
        </div>
      `,
      { large: true }
    );

    document.getElementById("mcp-detail-tool-filter")?.addEventListener("input", (e) => {
      const q = e.target.value.trim().toLowerCase();
      document.querySelectorAll("#mcp-detail-tools-list .mcp-tool-row").forEach((row) => {
        row.classList.toggle("hidden", Boolean(q) && !row.dataset.toolSearch.includes(q));
      });
    });

    document.getElementById("mcp-detail-toggle-btn")?.addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      btn.textContent = srv.enabled ? "Disabling..." : "Enabling...";
      try {
        await api(`/api/mcp-servers/${encodeURIComponent(srv.id)}/toggle`, {
          method: "PATCH",
          body: JSON.stringify({ enabled: !srv.enabled }),
        });
        toast(`MCP server ${srv.enabled ? "disabled" : "enabled"}`);
        await refreshStatus();
        if (state.activeView === "admin" && state.activeAdminTab === "mcp") {
          await renderAdminMCP(document.getElementById("admin-tab-content"));
        }
        await openMCPDetailModal(srv.id);
      } catch (err) {
        toast(err.message, "err");
        btn.disabled = false;
      }
    });

    document.getElementById("mcp-detail-edit-btn")?.addEventListener("click", () => {
      openMCPModal(srv);
    });

    document.getElementById("mcp-detail-del-btn")?.addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      try {
        await api(`/api/mcp-servers/${encodeURIComponent(srv.id)}`, { method: "DELETE" });
        closeModal();
        toast("MCP server removed & runtime reloaded");
        await refreshStatus();
        if (state.activeView === "admin" && state.activeAdminTab === "mcp") {
          await renderAdminMCP(document.getElementById("admin-tab-content"));
        }
      } catch (err) {
        toast(err.message, "err");
        btn.disabled = false;
      }
    });
  } catch (err) {
    document.getElementById("modal-body").innerHTML = `<div style="color:var(--danger)">${esc(err.message)}</div>`;
  }
}

// ---------------- Chat & Sessions ----------------
async function refreshSessions() {
  const data = await api("/api/sessions");
  state.sessions = data.sessions || [];
  const countChip = document.getElementById("sessions-count-chip");
  if (countChip) countChip.textContent = String(state.sessions.length);
  const list = document.getElementById("session-list");
  list.innerHTML = "";
  for (const s of state.sessions) {
    const row = document.createElement("div");
    row.className = `session-item ${s.id === state.activeSessionId ? "active" : ""}`;
    row.innerHTML = `<span class="session-title">${esc(s.title)}</span><button class="session-del" title="Delete">&times;</button>`;
    row.querySelector(".session-title").addEventListener("click", () => loadSession(s.id));
    row.querySelector(".session-del").addEventListener("click", async (e) => {
      e.stopPropagation();
      await api(`/api/sessions/${encodeURIComponent(s.id)}`, { method: "DELETE" });
      if (state.activeSessionId === s.id) {
        state.activeSessionId = null;
        renderChatWelcome();
      }
      await refreshSessions();
    });
    list.appendChild(row);
  }
}

async function loadSession(sessionId) {
  state.activeSessionId = sessionId;
  switchView("chat");
  await refreshSessions();
  const data = await api(`/api/sessions/${encodeURIComponent(sessionId)}/messages`);
  const container = document.getElementById("chat-container");
  container.innerHTML = "";
  for (const m of data.messages || []) {
    appendChatMessage(m.role, m.content, "", false, m.stats || null);
  }
}

function buildMcpStarterPrompt(srv) {
  const lower = (srv.name || "").toLowerCase();
  if (lower.includes("learn") || lower.includes("docs")) {
    return `Search ${srv.name} documentation for: `;
  }
  return `Using the ${srv.name} MCP server, `;
}

function autoResizeChatInput(input) {
  if (!input) return;
  const cs = window.getComputedStyle(input);
  const lineHeight = parseFloat(cs.lineHeight) || 22;
  const vertPad = (parseFloat(cs.paddingTop) || 0) + (parseFloat(cs.paddingBottom) || 0);
  const maxHeight = Math.ceil(lineHeight * 7 + vertPad);

  input.style.height = "auto";
  const needed = input.scrollHeight;
  if (needed > maxHeight) {
    input.style.height = `${maxHeight}px`;
    input.style.overflowY = "auto";
  } else {
    input.style.height = `${needed}px`;
    input.style.overflowY = "hidden";
  }
}

function prefillChatPrompt(promptText) {
  const input = document.getElementById("chat-input");
  if (!input) return;
  input.value = promptText;
  input.focus();
  input.setSelectionRange(input.value.length, input.value.length);
  autoResizeChatInput(input);
}

function renderChatWelcome() {
  const container = document.getElementById("chat-container");
  if (!container) return;
  const agentName = document.getElementById("brand-name")?.textContent || "Botler";
  const servers = state.status?.mcp_servers || [];
  const connectedServers = servers.filter((s) => s.connected);
  const errorServers = servers.filter((s) => s.enabled && !s.connected);
  const totalTools = connectedServers.reduce((acc, s) => acc + (s.tool_count || 0), 0);

  const selectedModel = state.llmModels.find(
    (m) => m.provider_id === state.selectedProviderId && m.model_id === state.selectedModelId
  );
  const activeModelName =
    selectedModel?.display_name ||
    selectedModel?.model_id ||
    state.selectedModelId ||
    state.status?.default_model_id ||
    state.status?.ollama_model_id ||
    "Not configured";
  const activeProviderLabel = selectedModel
    ? `${selectedModel.provider_name} · ${selectedModel.provider_type}`
    : `${state.llmModels.length} model${state.llmModels.length === 1 ? "" : "s"} available`;

  const recentSessions = (state.sessions || []).slice(0, 3);
  const recentHtml = recentSessions.length
    ? `
      <div>
        <div class="console-section-head">
          <span class="console-section-title">Resume Recent Conversations</span>
          <span class="console-section-hint">${state.sessions.length} saved</span>
        </div>
        <div class="recent-sessions-grid">
          ${recentSessions
            .map(
              (s) => `
            <button type="button" class="recent-session-card" data-resume-session="${esc(s.id)}">
              <span class="recent-session-title">${esc(s.title)}</span>
              <span class="mono" style="font-size:0.72rem;color:var(--accent);flex-shrink:0;">Resume →</span>
            </button>`
            )
            .join("")}
        </div>
      </div>`
    : "";

  const starters = [];
  for (const srv of connectedServers.slice(0, 3)) {
    const prefill = buildMcpStarterPrompt(srv);
    const iconUrl = pickMcpIcon(srv.icons);
    const desc = srv.description
      ? srv.description.length > 92
        ? `${srv.description.slice(0, 89)}...`
        : srv.description
      : `${srv.tool_count} tool${srv.tool_count === 1 ? "" : "s"} ready`;
    starters.push({
      title: srv.name,
      iconUrl,
      desc,
      prefill,
    });
  }
  starters.push({
    title: "Memory Vault Context",
    iconUrl: null,
    desc: "Inspect facts and preferences currently active for your account",
    prefill: "List the facts and preferences currently stored in my accessible Memory Vault.",
  });

  const setupActions = [];
  if (state.llmModels.length === 0) {
    setupActions.push(`<button type="button" class="btn sm primary" data-console-nav="models">+ Add LLM Provider</button>`);
  }
  if (connectedServers.length === 0 && hasPerm("mcp.servers.manage")) {
    setupActions.push(`<button type="button" class="btn sm" data-console-admin="mcp">+ Configure MCP Servers</button>`);
  }
  if (state.memoryCount === 0 && hasPerm("memory.write")) {
    setupActions.push(`<button type="button" class="btn sm" data-console-nav="memory">+ Add First Memory</button>`);
  }
  const setupHtml = setupActions.length
    ? `
      <div class="console-setup-strip">
        <span style="font-size:0.8rem;color:var(--text-secondary);">Quick Setup:</span>
        <div style="display:flex;gap:0.45rem;flex-wrap:wrap;">${setupActions.join("")}</div>
      </div>`
    : "";

  container.innerHTML = `
    <div class="welcome-panel">
      <div class="welcome-hero">
        <div class="welcome-hero-head">
          <img src="/static/images/icons/botler-emblem-64.webp" alt="Botler Emblem" class="brand-emblem" width="38" height="38" />
          <div>
            <h2>${esc(agentName)} Command Console</h2>
          </div>
        </div>
        <p>Multi-provider AI agent grounded in your connected MCP servers and scoped Memory Vault.</p>
      </div>
      <div class="welcome-body">
        <div class="console-stats-grid">
          <button type="button" class="console-stat-card" data-console-nav="models">
            <span class="console-stat-label"><span>Active Model</span><span class="mono" style="color:var(--accent);">Change →</span></span>
            <span class="console-stat-value">${esc(activeModelName)}</span>
            <span class="console-stat-sub mono">${esc(activeProviderLabel)}</span>
          </button>
          <button type="button" class="console-stat-card" data-console-nav="memory">
            <span class="console-stat-label"><span>Memory Vault</span><span class="mono" style="color:var(--accent);">Open →</span></span>
            <span class="console-stat-value">${state.memoryCount} Active ${state.memoryCount === 1 ? "Memory" : "Memories"}</span>
            <span class="console-stat-sub">Global, group &amp; personal context</span>
          </button>
          <button type="button" class="console-stat-card ${errorServers.length ? "warn" : ""}" id="console-mcp-card">
            <span class="console-stat-label">
              <span>MCP Connectors</span>
              <span class="dot ${errorServers.length ? "err" : connectedServers.length ? "ok" : ""}"></span>
            </span>
            <span class="console-stat-value">${connectedServers.length}/${servers.length} Online · ${totalTools} Tools</span>
            <span class="console-stat-sub">${
              errorServers.length
                ? `${errorServers.length} enabled server${errorServers.length === 1 ? "" : "s"} unreachable`
                : connectedServers.length
                ? "All enabled connectors healthy"
                : "No MCP servers connected"
            }</span>
          </button>
        </div>

        ${recentHtml}

        <div>
          <div class="console-section-head">
            <span class="console-section-title">Quick Prompt Starters</span>
            <span class="console-section-hint">Click to prefill composer — edit before sending</span>
          </div>
          <div class="prompt-grid">
            ${starters
              .map(
                (st) => `
              <button type="button" class="prompt-chip" data-prefill="${esc(st.prefill)}">
                <div class="prompt-chip-title" style="display:flex;align-items:center;gap:0.42rem;">
                  ${st.iconUrl ? `<img src="${esc(st.iconUrl)}" alt="" class="mcp-server-icon" width="16" height="16" onerror="this.remove()" />` : ""}
                  <span>${esc(st.title)}</span>
                </div>
                <div class="prompt-chip-text">${esc(st.desc)}</div>
                <div class="starter-preview mono">"${esc(st.prefill)}"</div>
              </button>`
              )
              .join("")}
          </div>
        </div>

        ${setupHtml}
      </div>
    </div>
  `;

  container.querySelectorAll("[data-console-nav]").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.consoleNav));
  });
  container.querySelectorAll("[data-console-admin]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.activeAdminTab = btn.dataset.consoleAdmin;
      switchView("admin");
    });
  });
  container.querySelector("#console-mcp-card")?.addEventListener("click", () => {
    if (hasPerm("mcp.servers.manage")) {
      state.activeAdminTab = "mcp";
      switchView("admin");
    } else {
      applyMcpSidebarCollapse(false);
    }
  });
  container.querySelectorAll("[data-resume-session]").forEach((btn) => {
    btn.addEventListener("click", () => loadSession(btn.dataset.resumeSession));
  });
  container.querySelectorAll(".prompt-chip[data-prefill]").forEach((btn) => {
    btn.addEventListener("click", () => prefillChatPrompt(btn.dataset.prefill));
  });
}

function formatMessageStatsHtml(stats) {
  if (!stats || typeof stats !== "object") return "";
  const items = [];
  if (stats.model) {
    items.push(`<span class="msg-stats-item">${esc(stats.model)}</span>`);
  }
  const inTok = Number(stats.input_tokens || 0);
  const outTok = Number(stats.output_tokens || 0);
  const totTok = Number(stats.total_tokens || (inTok + outTok));
  if (totTok > 0) {
    const tokLabel = inTok || outTok
      ? `${inTok.toLocaleString()} in / ${outTok.toLocaleString()} out (${totTok.toLocaleString()} tok)`
      : `${totTok.toLocaleString()} tok`;
    items.push(`<span class="msg-stats-item">${tokLabel}</span>`);
  }
  if (typeof stats.duration_s === "number") {
    items.push(`<span class="msg-stats-item">${stats.duration_s.toFixed(1)}s</span>`);
  }
  if (typeof stats.ttft_s === "number") {
    items.push(`<span class="msg-stats-item" title="Time to first token">TTFT ${stats.ttft_s.toFixed(2)}s</span>`);
  }
  if (typeof stats.tokens_per_sec === "number" && stats.tokens_per_sec > 0) {
    items.push(`<span class="msg-stats-item">${stats.tokens_per_sec.toFixed(1)} tok/s</span>`);
  }
  if (Number(stats.tool_calls || 0) > 0) {
    const n = Number(stats.tool_calls);
    items.push(`<span class="msg-stats-item msg-stats-accent">${n} tool${n === 1 ? "" : "s"}</span>`);
  }
  if (typeof stats.estimated_cost_usd === "number") {
    const costLabel =
      stats.provider_type === "ollama"
        ? "local ($0.00)"
        : stats.estimated_cost_usd < 0.0001
        ? "~<$0.0001"
        : `~$${stats.estimated_cost_usd.toFixed(4)}`;
    items.push(`<span class="msg-stats-item msg-stats-accent" title="Estimated API cost based on token usage">${costLabel}</span>`);
  }
  return items.join(`<span style="opacity:0.4;">·</span>`);
}

function appendChatMessage(role, content, meta = "", isThinking = false, stats = null, initialStatus = "") {
  const container = document.getElementById("chat-container");
  const welcome = container.querySelector(".welcome-panel");
  if (welcome) welcome.remove();

  const row = document.createElement("div");
  row.className = `msg-row ${role}`;
  const label = role === "user" ? state.user?.username || "You" : (document.getElementById("brand-name")?.textContent || "Botler");
  const avatarHtml = role === "assistant"
    ? `<img src="/static/images/icons/botler-emblem-64.webp" alt="" class="msg-avatar" width="18" height="18" />`
    : "";
  const statusText = initialStatus || "Waiting for model...";
  const bodyHtml = isThinking
    ? `<div class="stream-status thinking-indicator"><img src="/static/images/animated/animated_icon.webp" alt="Status" class="thinking-emblem" width="44" height="25" /><span class="dot syncing"></span><span class="mono stream-status-text">${esc(statusText)}</span></div><details class="thinking-panel hidden" open><summary class="thinking-summary mono">Thinking</summary><div class="thinking-body"></div></details><div class="stream-answer"></div>`
    : (role === "user" ? esc(content).replaceAll("\n", "<br/>") : renderMarkdown(content));
  const statsHtml = role === "assistant" ? formatMessageStatsHtml(stats) : "";
  row.innerHTML = `
    <div class="msg-meta mono">${avatarHtml}<span>${esc(label)}${meta ? ` · ${esc(meta)}` : ""}</span></div>
    <div class="msg-bubble">${bodyHtml}</div>
    ${role === "assistant" ? `<div class="msg-stats mono ${statsHtml ? "" : "hidden"}">${statsHtml}</div>` : ""}
  `;
  container.appendChild(row);
  const scroll = document.getElementById("chat-scroll");
  scroll.scrollTop = scroll.scrollHeight;
  return row.querySelector(".msg-bubble");
}

async function sendChatMessage(message) {
  if (!state.activeSessionId) {
    state.activeSessionId = crypto.randomUUID();
  }
  appendChatMessage("user", message);
  const t0 = performance.now();
  const activeModelLabel = state.selectedModelId || state.status?.default_model_id || state.status?.ollama_model_id || "";
  const initialStatus = activeModelLabel ? `Waiting for ${activeModelLabel}...` : "Waiting for model...";
  const bubble = appendChatMessage("assistant", "", "", true, null, initialStatus);
  const statusEl = bubble.querySelector(".stream-status");
  const statusTextEl = bubble.querySelector(".stream-status-text");
  const thinkingPanel = bubble.querySelector(".thinking-panel");
  const thinkingSummaryEl = bubble.querySelector(".thinking-summary");
  const thinkingBodyEl = bubble.querySelector(".thinking-body");
  const answerEl = bubble.querySelector(".stream-answer");
  const sendBtn = document.getElementById("send-btn");
  sendBtn.disabled = true;

  let fullText = "";
  let thinkingText = "";
  let thinkingAutoCollapsed = false;
  const scrollToBottom = () => {
    const scroll = document.getElementById("chat-scroll");
    if (scroll) scroll.scrollTop = scroll.scrollHeight;
  };
  try {
    const res = await fetch("/api/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message,
        session_id: state.activeSessionId,
        provider_id: state.selectedProviderId || null,
        model_id: state.selectedModelId || null,
      }),
    });
    if (!res.ok || !res.body) {
      const errJson = await res.json().catch(() => ({}));
      throw new Error(errJson.detail || `HTTP ${res.status}`);
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    let finalStats = null;
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split("\n\n");
      buffer = parts.pop() || "";
      for (const part of parts) {
        if (!part.startsWith("data: ")) continue;
        const payload = JSON.parse(part.slice(6));
        if (payload.status) {
          if (statusTextEl) statusTextEl.textContent = payload.status;
          if (statusEl) {
            statusEl.classList.toggle("hidden", payload.stage === "responding" && Boolean(fullText));
          }
          scrollToBottom();
        } else if (payload.thinking) {
          thinkingText += payload.thinking;
          if (thinkingPanel && thinkingBodyEl) {
            thinkingPanel.classList.remove("hidden");
            thinkingBodyEl.innerHTML = renderMarkdown(thinkingText);
          }
          scrollToBottom();
        } else if (payload.token) {
          if (statusEl) statusEl.classList.add("hidden");
          if (thinkingPanel && !thinkingAutoCollapsed && thinkingText) {
            thinkingPanel.open = false;
            thinkingAutoCollapsed = true;
            if (thinkingSummaryEl) thinkingSummaryEl.textContent = "Thought process";
          }
          fullText += payload.token;
          if (answerEl) {
            answerEl.innerHTML = renderMarkdown(fullText);
          } else {
            bubble.innerHTML = renderMarkdown(fullText);
          }
          scrollToBottom();
        } else if (payload.stats) {
          finalStats = payload.stats;
        } else if (payload.done) {
          if (statusEl) statusEl.classList.add("hidden");
          if (thinkingSummaryEl && thinkingText) thinkingSummaryEl.textContent = "Thought process";
        } else if (payload.error) {
          if (statusEl) statusEl.classList.add("hidden");
          bubble.parentElement.className = "msg-row error";
          if (thinkingText && answerEl) {
            if (thinkingPanel) thinkingPanel.open = false;
            if (thinkingSummaryEl) thinkingSummaryEl.textContent = "Thought process";
            answerEl.textContent = `Error: ${payload.error}`;
          } else {
            bubble.textContent = `Error: ${payload.error}`;
          }
        }
      }
    }
    if (statusEl) statusEl.classList.add("hidden");
    const elapsed = Number(((performance.now() - t0) / 1000).toFixed(2));
    const statsToShow = finalStats || {
      model: activeModelLabel,
      duration_s: elapsed,
    };
    const statsEl = bubble.parentElement.querySelector(".msg-stats");
    const statsHtml = formatMessageStatsHtml(statsToShow);
    if (statsEl && statsHtml) {
      statsEl.innerHTML = statsHtml;
      statsEl.classList.remove("hidden");
    }
    await Promise.all([refreshSessions(), refreshMemoryCount()]);
  } catch (err) {
    if (statusEl) statusEl.classList.add("hidden");
    bubble.parentElement.className = "msg-row error";
    bubble.textContent = `Request failed: ${err.message}`;
  } finally {
    sendBtn.disabled = false;
  }
}

// ---------------- Memory Vault ----------------
async function refreshMemoryCount() {
  if (!hasPerm("pages.memory") || !hasPerm("memory.read")) return;
  try {
    const data = await api("/api/memories");
    state.memoryCount = (data.memories || []).length;
    document.getElementById("nav-mem-count").textContent = String(state.memoryCount);
  } catch (_) {}
}

async function renderMemoryView() {
  const q = document.getElementById("memory-search").value.trim();
  const scope = document.getElementById("memory-scope-filter").value;
  const data = await api(`/api/memories?q=${encodeURIComponent(q)}&scope=${encodeURIComponent(scope)}`);
  const list = document.getElementById("memory-list");
  const memories = data.memories || [];
  state.memoryGroups = data.groups || [];
  state.canManageAllMemories = Boolean(data.can_manage_all);
  document.getElementById("nav-mem-count").textContent = String(memories.length);

  if (!memories.length) {
    list.innerHTML = `<div class="card"><p style="color:var(--text-secondary);margin:0;">No memories found. Add one manually or ask Botler to remember a fact.</p></div>`;
    return;
  }

  list.innerHTML = memories
    .map(
      (m) => `
    <div class="card" style="margin:0;">
      <div class="card-header">
        <div>
          <div class="card-title">${esc(m.key)}</div>
          <div class="mono" style="font-size:0.72rem;color:var(--text-muted);margin-top:0.15rem;">
            ${esc(m.category)} · scope:${esc(m.scope)}${m.scope === "group" && m.owner_group_name ? ` (${esc(m.owner_group_name)})` : ""} · priority:${m.importance}/5
          </div>
        </div>
        <div style="display:flex;gap:0.35rem;">
          <button class="btn sm mem-edit" data-id="${m.id}">Edit</button>
          <button class="btn sm danger mem-del" data-id="${m.id}">Delete</button>
        </div>
      </div>
      <div style="font-size:0.86rem;line-height:1.5;white-space:pre-wrap;">${esc(m.content)}</div>
      <div style="margin-top:0.65rem;display:flex;flex-wrap:wrap;gap:0.3rem;">
        ${(m.tags || []).map((t) => `<span class="badge mono">#${esc(t)}</span>`).join("")}
      </div>
    </div>`
    )
    .join("");

  list.querySelectorAll(".mem-edit").forEach((btn) => {
    const mem = memories.find((x) => x.id === btn.dataset.id);
    btn.addEventListener("click", () => openMemoryModal(mem));
  });
  list.querySelectorAll(".mem-del").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/memories/${encodeURIComponent(btn.dataset.id)}`, { method: "DELETE" });
      toast("Memory deleted");
      await renderMemoryView();
    });
  });
}

function openMemoryModal(mem = null) {
  const groups = state.memoryGroups.length ? state.memoryGroups : (state.user?.groups || []);
  const canGlobal = state.canManageAllMemories || hasPerm("memory.manage_all");
  const defaultScope = mem?.scope || (canGlobal ? "global" : "user");
  const groupOptions = groups.length
    ? `<option value="">-- Select target group --</option>` +
      groups
        .map(
          (g) =>
            `<option value="${esc(g.id)}" ${mem?.owner_group_id === g.id ? "selected" : ""}>${esc(g.name)}</option>`
        )
        .join("")
    : `<option value="">No groups available</option>`;

  openModal(
    mem ? "Edit Memory" : "New Memory",
    `
    <form id="mem-form">
      <div class="field"><label>Key / Title</label><input name="key" type="text" value="${esc(mem?.key || "")}" required /></div>
      <div class="field">
        <label>Scope</label>
        <select id="mem-scope-select" name="scope">
          ${canGlobal ? `<option value="global" ${defaultScope === "global" ? "selected" : ""}>Global (All Users)</option>` : ""}
          <option value="user" ${defaultScope === "user" ? "selected" : ""}>Personal (Only Me)</option>
          <option value="group" ${defaultScope === "group" ? "selected" : ""}>Group</option>
        </select>
      </div>
      <div id="mem-group-field" class="field ${defaultScope === "group" ? "" : "hidden"}">
        <label for="mem-group-select">Target Group (Required for Group Scope)</label>
        <select id="mem-group-select" name="owner_group_id" ${defaultScope === "group" ? "required" : ""}>
          ${groupOptions}
        </select>
      </div>
      <div class="field"><label>Category</label><input name="category" type="text" value="${esc(mem?.category || "general")}" /></div>
      <div class="grid-2">
        <div class="field"><label>Importance (1-5)</label><input name="importance" type="number" min="1" max="5" value="${mem?.importance || 3}" /></div>
        <div class="field"><label>Tags (comma-separated)</label><input name="tags" type="text" value="${esc((mem?.tags || []).join(", "))}" /></div>
      </div>
      <div class="field"><label>Content</label><textarea name="content" required>${esc(mem?.content || "")}</textarea></div>
      <div class="modal-footer">
        <button class="btn" type="button" onclick="closeModal()">Cancel</button>
        <button class="btn primary" type="submit">Save Memory</button>
      </div>
    </form>`
  );

  const scopeSel = document.getElementById("mem-scope-select");
  const groupWrap = document.getElementById("mem-group-field");
  const groupSel = document.getElementById("mem-group-select");
  scopeSel.addEventListener("change", () => {
    const isGroup = scopeSel.value === "group";
    groupWrap.classList.toggle("hidden", !isGroup);
    groupSel.required = isGroup;
  });

  document.getElementById("mem-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const scopeVal = fd.get("scope");
    const groupVal = String(fd.get("owner_group_id") || "").trim();
    if (scopeVal === "group" && !groupVal) {
      toast("Select a target group for group-scoped memories.", "err");
      return;
    }
    const payload = {
      key: fd.get("key"),
      scope: scopeVal,
      owner_group_id: scopeVal === "group" ? groupVal : null,
      category: fd.get("category") || "general",
      importance: Number(fd.get("importance") || 3),
      tags: String(fd.get("tags") || "").split(",").map((s) => s.trim()).filter(Boolean),
      content: fd.get("content"),
    };
    try {
      if (mem) {
        await api(`/api/memories/${encodeURIComponent(mem.id)}`, { method: "PUT", body: JSON.stringify(payload) });
      } else {
        await api("/api/memories", { method: "POST", body: JSON.stringify(payload) });
      }
      closeModal();
      toast("Memory saved");
      await renderMemoryView();
    } catch (err) {
      toast(err.message, "err");
    }
  });
}

// ---------------- Admin Console ----------------
async function renderAdminTab(tab) {
  if (!canAccessView("admin")) {
    toast("Access denied: you do not have permission to access Admin Console.", "err");
    switchView(getFirstPermittedView() || "chat");
    return;
  }
  const reqPerm = ADMIN_TAB_PERMISSIONS[tab];
  if (reqPerm && !hasPerm(reqPerm)) {
    const fallback = getFirstPermittedAdminTab();
    if (!fallback) {
      document.getElementById("admin-tab-content").innerHTML = `<div class="card"><span style="color:var(--danger)">Access denied: no permitted Admin Console sections.</span></div>`;
      return;
    }
    tab = fallback;
  }
  state.activeAdminTab = tab;
  document.querySelectorAll("#admin-tabs .tab-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === tab);
  });
  const host = document.getElementById("admin-tab-content");
  host.innerHTML = `<div class="card"><span class="mono" style="color:var(--text-muted)">Loading ${esc(tab)}...</span></div>`;

  try {
    if (tab === "settings") await renderAdminSettings(host);
    else if (tab === "mcp") await renderAdminMCP(host);
    else if (tab === "users") await renderAdminUsersAndSSO(host);
    else if (tab === "roles") await renderAdminRoles(host);
    else if (tab === "permissions") await renderAdminPermissions(host);
    else if (tab === "groups") await renderAdminGroups(host);
    else if (tab === "audit") await renderAdminAudit(host);
  } catch (err) {
    host.innerHTML = `<div class="card"><span style="color:var(--danger)">${esc(err.message)}</span></div>`;
  }
}

async function renderAdminSettings(host) {
  const [settingsRes, ollamaRes] = await Promise.all([
    api("/api/admin/settings"),
    api("/api/ollama/models").catch(() => ({ reachable: false, models: [] })),
  ]);
  state.ollamaModels = ollamaRes.models || [];
  const grouped = {};
  for (const s of settingsRes.settings || []) {
    (grouped[s.category] ||= []).push(s);
  }

  const categoryTitles = {
    inference: "Inference & Local Ollama",
    agent: "Agent Persona & Context",
    memory: "Memory Vault Policy",
    mcp: "MCP Server & Client",
    security: "Security & Authentication",
    ui: "Interface & Telemetry",
  };

  let html = `<form id="settings-form">`;
  for (const [cat, items] of Object.entries(grouped)) {
    html += `<div class="card"><div class="card-header"><h3 class="card-title">${esc(categoryTitles[cat] || cat)}</h3>`;
    if (cat === "inference") {
      html += `<span class="badge mono ${ollamaRes.reachable ? "ok" : "err"}">${ollamaRes.reachable ? `Ollama Online (${state.ollamaModels.length} models)` : "Ollama Unreachable"}</span>`;
    }
    html += `</div><div class="grid-2">`;

    for (const s of items) {
      let inputHtml = "";
      if (s.key === "ollama_model_id" && state.ollamaModels.length) {
        const opts = state.ollamaModels
          .map((m) => `<option value="${esc(m.name)}" ${m.name === s.value ? "selected" : ""}>${esc(m.name)}</option>`)
          .join("");
        const hasCurrent = state.ollamaModels.some((m) => m.name === s.value);
        inputHtml = `<select name="${esc(s.key)}">${hasCurrent ? "" : `<option value="${esc(s.value)}" selected>${esc(s.value)} (configured)</option>`}${opts}</select>`;
      } else if (s.value_type === "boolean") {
        inputHtml = `<select name="${esc(s.key)}"><option value="true" ${s.value === "true" ? "selected" : ""}>Enabled (true)</option><option value="false" ${s.value !== "true" ? "selected" : ""}>Disabled (false)</option></select>`;
      } else if (s.value_type.startsWith("select:")) {
        const choices = s.value_type.slice(7).split(",");
        inputHtml = `<select name="${esc(s.key)}">${choices.map((c) => `<option value="${esc(c)}" ${c === s.value ? "selected" : ""}>${esc(c)}</option>`).join("")}</select>`;
      } else if (s.value_type === "textarea") {
        inputHtml = `<textarea name="${esc(s.key)}">${esc(s.value)}</textarea>`;
      } else {
        inputHtml = `<input name="${esc(s.key)}" type="${s.value_type === "number" ? "number" : "text"}" step="any" value="${esc(s.value)}" />`;
      }

      html += `
        <div class="field">
          <label>${esc(s.key)}</label>
          ${inputHtml}
          <span style="font-size:0.75rem;color:var(--text-muted)">${esc(s.description)}</span>
        </div>`;
    }
    html += `</div></div>`;
  }

  if (hasPerm("settings.manage")) {
    html += `<div style="display:flex;justify-content:flex-end;gap:0.6rem;"><button class="btn primary" type="submit">Save &amp; Hot-Apply Settings</button></div>`;
  }
  html += `</form>`;
  host.innerHTML = html;

  document.getElementById("settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const updates = {};
    for (const [k, v] of new FormData(e.target).entries()) updates[k] = String(v);
    try {
      await api("/api/admin/settings", {
        method: "PUT",
        body: JSON.stringify({ updates, reload_runtime: true }),
      });
      toast("Settings saved and hot-applied");
      await refreshStatus();
      await renderAdminSettings(host);
    } catch (err) {
      toast(err.message, "err");
    }
  });
}

async function renderAdminMCP(host) {
  const data = await api("/api/mcp-servers");
  const servers = data.servers || [];
  state.mcpGroups = data.groups || [];
  const connectedCount = servers.filter((s) => s.connected).length;
  const totalTools = servers.reduce((acc, s) => acc + (s.connected ? (s.tool_count || 0) : 0), 0);

  host.innerHTML = `
    <div class="card">
      <div class="mcp-hub-strip">
        <div class="mcp-hub-info">
          <div class="hub-motion-preview" title="MCP Connector Core (animated_logo_2.webp)">
            <img src="/static/images/animated/animated_logo_2.webp" alt="Botler MCP Core" class="motion-anim" loading="lazy" />
            <img src="/static/images/ui/connectors-hub-optimized.webp" alt="Botler MCP Core" class="motion-static" loading="lazy" />
          </div>
          <div>
            <span class="telemetry-eyebrow mono">[ mcp://downstream-registry ]</span>
            <h3 class="card-title" style="margin-bottom:0.25rem;">Downstream Streamable HTTP MCP Servers</h3>
            <div style="display:flex;flex-wrap:wrap;gap:0.45rem;margin-top:0.35rem;">
              <span class="badge mono ok"><span class="dot ok"></span>connected · ${connectedCount}/${servers.length}</span>
              <span class="badge mono accent">tools · ${totalTools}</span>
            </div>
          </div>
        </div>
        ${canManageOwnMcps() ? `<button id="add-mcp-btn" class="btn primary sm" type="button">+ Add MCP Server</button>` : ""}
      </div>
    </div>
    <div class="card">
      <div class="table-wrap">
        <table>
          <thead><tr><th>Name</th><th>Endpoint URL</th><th>Scope</th><th>Auth</th><th>Status</th><th>Tools</th><th>Timeout</th><th>Actions</th></tr></thead>
          <tbody>
            ${servers
              .map(
                (s) => `
              <tr>
                <td><strong>${esc(s.name)}</strong><div style="font-size:0.74rem;color:var(--text-muted)">${esc(s.description)}</div></td>
                <td class="mono" style="font-size:0.8rem">${esc(s.url)}</td>
                <td><span class="badge mono">${esc(formatMcpScopeLabel(s))}</span></td>
                <td><span class="badge mono ${s.auth_type && s.auth_type !== "none" ? "accent" : ""}">${esc(s.auth_summary || "None")}</span></td>
                <td><span class="badge mono ${s.connected ? "ok" : s.enabled ? "err" : ""}" title="${esc(s.error || "")}">${s.connected ? "Connected" : s.enabled ? "Error" : "Disabled"}</span></td>
                <td class="mono">${s.tool_count}</td>
                <td class="mono">${s.request_timeout}s</td>
                <td style="white-space:nowrap;">
                  ${s.can_edit ? `<button class="btn sm mcp-edit" data-id="${s.id}">Edit</button> <button class="btn sm danger mcp-del" data-id="${s.id}">Delete</button>` : "—"}
                </td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>
    </div>
  `;

  document.getElementById("add-mcp-btn")?.addEventListener("click", () => openMCPModal());
  host.querySelectorAll(".mcp-edit").forEach((b) => {
    const srv = servers.find((x) => x.id === b.dataset.id);
    b.addEventListener("click", () => openMCPModal(srv));
  });
  host.querySelectorAll(".mcp-del").forEach((b) => {
    b.addEventListener("click", async () => {
      await api(`/api/mcp-servers/${encodeURIComponent(b.dataset.id)}`, { method: "DELETE" });
      toast("MCP server removed & runtime reloaded");
      await refreshStatus();
      await renderAdminMCP(host);
    });
  });
}

async function openMCPModal(srv = null, opts = {}) {
  let fullSrv = srv;
  if (srv && !Array.isArray(srv.tools)) {
    try {
      const detailRes = await api(`/api/mcp-servers/${encodeURIComponent(srv.id)}`);
      fullSrv = detailRes.server || srv;
    } catch {
      fullSrv = srv;
    }
  }
  if (!Array.isArray(state.mcpGroups) && canManageAllMcps()) {
    try {
      const listRes = await api("/api/mcp-servers");
      state.mcpGroups = listRes.groups || [];
    } catch {
      state.mcpGroups = [];
    }
  }
  const availableGroups = state.mcpGroups || [];
  const allowAllScopes = canManageAllMcps();
  const existingScope = fullSrv?.scope || (opts.defaultScope || (allowAllScopes ? "global" : "user"));
  const existingGroupId = fullSrv?.owner_group_id || "";

  const tools = fullSrv?.tools || [];
  const disabledSet = new Set(fullSrv?.disabled_tools || []);
  const allToolNames = new Set(tools.map((t) => t.name));
  // Preserve any previously disabled tools even if currently disconnected
  const orphanedDisabled = [...disabledSet].filter((name) => !allToolNames.has(name));

  const toolToggleSection = fullSrv
    ? `
      <div class="field" style="margin-top:0.85rem;">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:0.5rem;flex-wrap:wrap;margin-bottom:0.35rem;">
          <label style="margin:0;">Tools (${tools.length})</label>
          ${
            tools.length
              ? `<div style="display:flex;align-items:center;gap:0.4rem;">
                   <input id="mcp-edit-tool-filter" type="text" placeholder="Filter tools..." style="padding:0.22rem 0.5rem;font-size:0.74rem;width:160px;" />
                   <button id="mcp-tools-enable-all" class="btn sm" type="button">Enable All</button>
                   <button id="mcp-tools-disable-all" class="btn sm" type="button">Disable All</button>
                 </div>`
              : ""
          }
        </div>
        ${
          tools.length
            ? `<div id="mcp-edit-tools-list" class="mcp-tools-list">
                ${tools
                  .map(
                    (t) => `
                  <label class="mcp-tool-check-row" data-tool-search="${esc((t.name + " " + (t.description || "")).toLowerCase())}">
                    <input type="checkbox" class="mcp-tool-cb" value="${esc(t.name)}" ${t.enabled ? "checked" : ""} />
                    <div style="min-width:0;flex:1;">
                      <div class="mcp-tool-name mono">${esc(t.name)}</div>
                      ${t.description ? `<div class="mcp-tool-desc">${esc(t.description)}</div>` : ""}
                    </div>
                  </label>
                `
                  )
                  .join("")}
              </div>`
            : `<p style="margin:0;font-size:0.78rem;color:var(--text-muted);">Connect this server to discover and toggle individual tools.</p>`
        }
      </div>
    `
    : "";

  const existingAuthType = fullSrv?.auth_type || "none";
  const existingAuthConfig = fullSrv?.auth_config || {};

  openModal(
    fullSrv ? `Edit MCP Server: ${fullSrv.name}` : "Add Streamable HTTP MCP Server",
    `
    <form id="mcp-form">
      <div class="grid-2">
        <div class="field"><label>Name</label><input name="name" type="text" value="${esc(fullSrv?.name || "")}" required /></div>
        <div class="field"><label>Timeout (sec)</label><input name="request_timeout" type="number" value="${fullSrv?.request_timeout || 30}" /></div>
      </div>
      <div class="field"><label>Streamable HTTP URL</label><input name="url" type="url" placeholder="https://mcp.example.com/mcp" value="${esc(fullSrv?.url || "")}" required /></div>
      <div class="field">
        <label>Description</label>
        <input name="description" type="text" placeholder="${fullSrv ? "Optional summary of this MCP server" : "Leave blank to auto-generate via AI from server name & tools"}" value="${esc(fullSrv?.description || "")}" />
      </div>
      <div class="grid-2">
        <div class="field">
          <label>Visibility Scope</label>
          <select id="mcp-scope-select" name="scope" ${allowAllScopes ? "" : "disabled"}>
            <option value="user" ${existingScope === "user" ? "selected" : ""}>Personal (Only Me)</option>
            ${allowAllScopes ? `<option value="group" ${existingScope === "group" ? "selected" : ""}>Group (Members Only)</option>` : ""}
            ${allowAllScopes ? `<option value="global" ${existingScope === "global" ? "selected" : ""}>Global (All Users)</option>` : ""}
          </select>
        </div>
        <div class="field ${existingScope === "group" && allowAllScopes ? "" : "hidden"}" id="mcp-group-field">
          <label>Target Group</label>
          <select name="owner_group_id" id="mcp-group-select">
            <option value="">Select group...</option>
            ${availableGroups.map((g) => `<option value="${esc(g.id)}" ${existingGroupId === g.id ? "selected" : ""}>${esc(g.name)}</option>`).join("")}
          </select>
        </div>
      </div>
      <div class="grid-2">
        <div class="field">
          <label>Authentication</label>
          <select id="mcp-auth-type" name="auth_type">
            <option value="none" ${existingAuthType === "none" ? "selected" : ""}>None (No Authentication)</option>
            <option value="bearer" ${existingAuthType === "bearer" ? "selected" : ""}>Bearer Token (Authorization: Bearer)</option>
            <option value="api_key" ${existingAuthType === "api_key" ? "selected" : ""}>API Key Header (e.g. X-API-Key)</option>
            <option value="basic" ${existingAuthType === "basic" ? "selected" : ""}>HTTP Basic Auth</option>
            <option value="custom_headers" ${existingAuthType === "custom_headers" ? "selected" : ""}>Custom HTTP Headers</option>
            <option value="oauth2_client_credentials" ${existingAuthType === "oauth2_client_credentials" ? "selected" : ""}>OAuth 2.0 (Client Credentials)</option>
          </select>
        </div>
        <div class="field">
          <label>Enabled</label>
          <select name="enabled">
            <option value="true" ${fullSrv?.enabled !== false ? "selected" : ""}>Enabled</option>
            <option value="false" ${fullSrv?.enabled === false ? "selected" : ""}>Disabled</option>
          </select>
        </div>
      </div>
      <div id="mcp-auth-fields"></div>
      ${toolToggleSection}
      <div class="modal-footer">
        <button class="btn" type="button" onclick="closeModal()">Cancel</button>
        <button id="mcp-save-btn" class="btn primary" type="submit">Save &amp; Connect</button>
      </div>
    </form>`,
    { large: true }
  );

  const authFieldsHost = document.getElementById("mcp-auth-fields");
  const authTypeSelect = document.getElementById("mcp-auth-type");

  function addCustomHeaderRow(container, name = "", placeholder = "Header value", hasSaved = false) {
    const row = document.createElement("div");
    row.className = "mcp-header-row";
    row.innerHTML = `
      <input type="text" class="mcp-hdr-name" placeholder="Header-Name (e.g. X-API-Key)" value="${esc(name)}" autocomplete="off" />
      <input type="password" class="mcp-hdr-value" placeholder="${esc(placeholder)}" data-has-saved="${hasSaved ? "1" : "0"}" autocomplete="new-password" />
      <button type="button" class="btn sm danger mcp-hdr-remove" title="Remove header">&times;</button>
    `;
    row.querySelector(".mcp-hdr-remove")?.addEventListener("click", () => {
      row.remove();
      if (!container.querySelector(".mcp-header-row")) {
        addCustomHeaderRow(container);
      }
    });
    container.appendChild(row);
  }

  function renderAuthFields(authType) {
    if (!authFieldsHost) return;
    const isSameSaved = Boolean(fullSrv && existingAuthType === authType);
    const cfg = isSameSaved ? existingAuthConfig : {};

    if (authType === "none") {
      authFieldsHost.innerHTML = "";
      return;
    }

    if (authType === "bearer") {
      const hasToken = Boolean(cfg.has_token);
      const placeholder = hasToken
        ? `Saved (${cfg.token_preview || "••••"}) — leave blank to keep`
        : "Paste bearer token";
      authFieldsHost.innerHTML = `
        <div class="mcp-auth-box">
          <div class="field">
            <label>Bearer Token</label>
            <input name="auth_token" type="password" placeholder="${esc(placeholder)}" autocomplete="new-password" ${hasToken ? "" : "required"} />
          </div>
          <p class="mcp-auth-hint">Sent as <span class="mono">Authorization: Bearer &lt;token&gt;</span>. Encrypted at rest and scoped to the server origin.</p>
        </div>
      `;
      return;
    }

    if (authType === "api_key") {
      const hasKey = Boolean(cfg.has_api_key);
      const placeholder = hasKey
        ? `Saved (${cfg.api_key_preview || "••••"}) — leave blank to keep`
        : "Paste API key";
      authFieldsHost.innerHTML = `
        <div class="mcp-auth-box">
          <div class="grid-2">
            <div class="field">
              <label>Header Name</label>
              <input name="auth_header_name" type="text" value="${esc(cfg.header_name || "X-API-Key")}" placeholder="X-API-Key" required />
            </div>
            <div class="field">
              <label>Value Prefix (optional)</label>
              <input name="auth_key_prefix" type="text" value="${esc(cfg.key_prefix || "")}" placeholder="e.g. ApiKey  (leave blank for raw key)" />
            </div>
          </div>
          <div class="field">
            <label>API Key</label>
            <input name="auth_api_key" type="password" placeholder="${esc(placeholder)}" autocomplete="new-password" ${hasKey ? "" : "required"} />
          </div>
          <p class="mcp-auth-hint">Encrypted at rest and sent only to the configured server origin.</p>
        </div>
      `;
      return;
    }

    if (authType === "basic") {
      const hasPassword = Boolean(cfg.has_password);
      const placeholder = hasPassword ? "Saved (••••) — leave blank to keep" : "Password";
      authFieldsHost.innerHTML = `
        <div class="mcp-auth-box">
          <div class="grid-2">
            <div class="field">
              <label>Username</label>
              <input name="auth_username" type="text" value="${esc(cfg.username || "")}" placeholder="username" autocomplete="off" required />
            </div>
            <div class="field">
              <label>Password</label>
              <input name="auth_password" type="password" placeholder="${esc(placeholder)}" autocomplete="new-password" ${hasPassword ? "" : "required"} />
            </div>
          </div>
          <p class="mcp-auth-hint">Sent as RFC 7617 <span class="mono">Authorization: Basic &lt;base64&gt;</span>. Encrypted at rest.</p>
        </div>
      `;
      return;
    }

    if (authType === "custom_headers") {
      authFieldsHost.innerHTML = `
        <div class="mcp-auth-box">
          <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:0.5rem;">
            <label style="margin:0;font-size:0.78rem;font-weight:600;color:var(--text-secondary);">Custom HTTP Headers</label>
            <button id="mcp-add-hdr-btn" class="btn sm" type="button">+ Add Header</button>
          </div>
          <div id="mcp-custom-headers-rows"></div>
          <p class="mcp-auth-hint">Useful for multi-header schemes (e.g. <span class="mono">CF-Access-Client-Id</span> + <span class="mono">CF-Access-Client-Secret</span>). All values are encrypted at rest.</p>
        </div>
      `;
      const rowsContainer = document.getElementById("mcp-custom-headers-rows");
      const savedHeaders = Array.isArray(cfg.headers) ? cfg.headers : [];
      if (savedHeaders.length > 0) {
        savedHeaders.forEach((h) => {
          const ph = h.has_value
            ? `Saved (${h.value_preview || "••••"}) — leave blank to keep`
            : "Header value";
          addCustomHeaderRow(rowsContainer, h.name || "", ph, Boolean(h.has_value));
        });
      } else {
        addCustomHeaderRow(rowsContainer);
      }
      document.getElementById("mcp-add-hdr-btn")?.addEventListener("click", () => {
        addCustomHeaderRow(rowsContainer);
      });
      return;
    }

    if (authType === "oauth2_client_credentials") {
      const hasSecret = Boolean(cfg.has_client_secret);
      const placeholder = hasSecret
        ? `Saved (${cfg.client_secret_preview || "••••"}) — leave blank to keep`
        : "Client secret";
      const tokenAuthMethod = cfg.token_auth_method || "client_secret_post";
      authFieldsHost.innerHTML = `
        <div class="mcp-auth-box">
          <div class="field">
            <label>Token Endpoint URL</label>
            <input name="auth_token_url" type="url" value="${esc(cfg.token_url || "")}" placeholder="https://auth.example.com/oauth/token" required />
          </div>
          <div class="grid-2">
            <div class="field">
              <label>Client ID</label>
              <input name="auth_client_id" type="text" value="${esc(cfg.client_id || "")}" placeholder="client_id" autocomplete="off" required />
            </div>
            <div class="field">
              <label>Client Secret</label>
              <input name="auth_client_secret" type="password" placeholder="${esc(placeholder)}" autocomplete="new-password" ${hasSecret ? "" : "required"} />
            </div>
          </div>
          <div class="grid-2">
            <div class="field">
              <label>Scopes (optional)</label>
              <input name="auth_scopes" type="text" value="${esc(cfg.scopes || "")}" placeholder="e.g. mcp:read mcp:write" />
            </div>
            <div class="field">
              <label>Audience / Resource (optional)</label>
              <input name="auth_audience" type="text" value="${esc(cfg.audience || "")}" placeholder="https://mcp.example.com" />
            </div>
          </div>
          <div class="field">
            <label>Client Authentication Method</label>
            <select name="auth_token_auth_method">
              <option value="client_secret_post" ${tokenAuthMethod === "client_secret_post" ? "selected" : ""}>Form Body (client_secret_post)</option>
              <option value="client_secret_basic" ${tokenAuthMethod === "client_secret_basic" ? "selected" : ""}>HTTP Basic Header (client_secret_basic)</option>
            </select>
          </div>
          <p class="mcp-auth-hint">Botler automatically requests, caches, and refreshes OAuth 2.0 Bearer tokens (including automatic retry on HTTP 401).</p>
        </div>
      `;
    }
  }

  renderAuthFields(existingAuthType);
  authTypeSelect?.addEventListener("change", (e) => renderAuthFields(e.target.value));
  document.getElementById("mcp-scope-select")?.addEventListener("change", (e) => {
    document.getElementById("mcp-group-field")?.classList.toggle("hidden", e.target.value !== "group");
  });

  document.getElementById("mcp-edit-tool-filter")?.addEventListener("input", (e) => {
    const q = e.target.value.trim().toLowerCase();
    document.querySelectorAll("#mcp-edit-tools-list .mcp-tool-check-row").forEach((row) => {
      row.classList.toggle("hidden", Boolean(q) && !row.dataset.toolSearch.includes(q));
    });
  });
  document.getElementById("mcp-tools-enable-all")?.addEventListener("click", () => {
    document.querySelectorAll("#mcp-edit-tools-list .mcp-tool-cb").forEach((cb) => (cb.checked = true));
  });
  document.getElementById("mcp-tools-disable-all")?.addEventListener("click", () => {
    document.querySelectorAll("#mcp-edit-tools-list .mcp-tool-cb").forEach((cb) => (cb.checked = false));
  });

  document.getElementById("mcp-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const saveBtn = document.getElementById("mcp-save-btn");
    const fd = new FormData(e.target);
    const descVal = String(fd.get("description") || "").trim();
    const authType = String(fd.get("auth_type") || "none").trim();

    let authConfig = {};
    if (authType === "bearer") {
      authConfig = { token: String(fd.get("auth_token") || "").trim() };
    } else if (authType === "api_key") {
      authConfig = {
        header_name: String(fd.get("auth_header_name") || "X-API-Key").trim(),
        key_prefix: String(fd.get("auth_key_prefix") || ""),
        api_key: String(fd.get("auth_api_key") || "").trim(),
      };
    } else if (authType === "basic") {
      authConfig = {
        username: String(fd.get("auth_username") || "").trim(),
        password: String(fd.get("auth_password") || ""),
      };
    } else if (authType === "custom_headers") {
      const hdrList = [];
      document.querySelectorAll("#mcp-custom-headers-rows .mcp-header-row").forEach((row) => {
        const name = String(row.querySelector(".mcp-hdr-name")?.value || "").trim();
        const value = String(row.querySelector(".mcp-hdr-value")?.value || "");
        if (name) {
          hdrList.push({ name, value });
        }
      });
      if (hdrList.length === 0) {
        toast("Add at least one custom HTTP header.", "err");
        return;
      }
      authConfig = { headers: hdrList };
    } else if (authType === "oauth2_client_credentials") {
      authConfig = {
        token_url: String(fd.get("auth_token_url") || "").trim(),
        client_id: String(fd.get("auth_client_id") || "").trim(),
        client_secret: String(fd.get("auth_client_secret") || "").trim(),
        scopes: String(fd.get("auth_scopes") || "").trim(),
        audience: String(fd.get("auth_audience") || "").trim(),
        token_auth_method: String(fd.get("auth_token_auth_method") || "client_secret_post").trim(),
      };
    }

    let disabledTools = fullSrv?.disabled_tools || [];
    const checkboxes = document.querySelectorAll("#mcp-edit-tools-list .mcp-tool-cb");
    if (checkboxes.length > 0) {
      disabledTools = [...orphanedDisabled];
      checkboxes.forEach((cb) => {
        if (!cb.checked) disabledTools.push(cb.value);
      });
    }

    const selectedScope = allowAllScopes ? String(fd.get("scope") || "global") : "user";
    const selectedGroupId = selectedScope === "group" ? String(fd.get("owner_group_id") || "").trim() || null : null;
    if (selectedScope === "group" && !selectedGroupId) {
      toast("Select a target group for a group-scoped MCP server.", "err");
      return;
    }

    const payload = {
      name: fd.get("name"),
      url: fd.get("url"),
      description: descVal,
      request_timeout: Number(fd.get("request_timeout") || 30),
      enabled: fd.get("enabled") === "true",
      scope: selectedScope,
      owner_group_id: selectedGroupId,
      auth_type: authType,
      auth_config: authConfig,
      disabled_tools: disabledTools,
    };

    saveBtn.disabled = true;
    saveBtn.textContent = !fullSrv && !descVal ? "Connecting & Describing..." : "Saving...";
    try {
      let res;
      if (fullSrv) {
        res = await api(`/api/mcp-servers/${encodeURIComponent(fullSrv.id)}`, {
          method: "PUT",
          body: JSON.stringify(payload),
        });
      } else {
        res = await api("/api/mcp-servers", {
          method: "POST",
          body: JSON.stringify(payload),
        });
      }
      closeModal();
      const descToast =
        res?.description_source === "mcp_server"
          ? "MCP server added (description loaded from MCP server)"
          : res?.auto_described
          ? "MCP server added & description generated via AI"
          : "MCP server saved & reconnected";
      toast(descToast);
      await refreshStatus();
      if (state.activeView === "admin" && state.activeAdminTab === "mcp") {
        await renderAdminMCP(document.getElementById("admin-tab-content"));
      }
    } catch (err) {
      toast(err.message, "err");
      saveBtn.disabled = false;
      saveBtn.textContent = "Save & Connect";
    }
  });
}

async function renderAdminUsersAndSSO(host) {
  const [usersRes, rolesRes, groupsRes, ssoRes] = await Promise.all([
    api("/api/admin/users"),
    api("/api/admin/roles"),
    api("/api/admin/groups"),
    hasPerm("sso.manage") ? api("/api/admin/sso-providers") : Promise.resolve({ providers: [] }),
  ]);
  state.roles = rolesRes.roles || [];
  state.groups = groupsRes.groups || [];
  const users = usersRes.users || [];
  const providers = ssoRes.providers || [];

  host.innerHTML = `
    <div class="card">
      <div class="card-header">
        <h3 class="card-title">Users Directory</h3>
        ${hasPerm("users.manage") ? `<button id="add-user-btn" class="btn primary sm" type="button">+ Add User</button>` : ""}
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>User</th><th>Auth</th><th>Roles</th><th>Groups</th><th>Status</th><th>Actions</th></tr></thead>
          <tbody>
            ${users
              .map(
                (u) => `
              <tr>
                <td><strong>${esc(u.username)}</strong><div style="font-size:0.75rem;color:var(--text-muted)">${esc(u.email)}</div></td>
                <td class="mono" style="font-size:0.78rem">${esc(u.sso_provider || "local")}</td>
                <td>${(u.roles || []).map((r) => `<span class="badge accent">${esc(r.name)}</span>`).join(" ")}</td>
                <td>${(u.groups || []).map((g) => `<span class="badge">${esc(g.name)}</span>`).join(" ")}</td>
                <td><span class="badge ${u.is_active ? "ok" : "err"}">${u.is_active ? "Active" : "Disabled"}</span></td>
                <td style="white-space:nowrap;">
                  ${hasPerm("users.manage") ? `<button class="btn sm u-edit" data-id="${u.id}">Edit</button> <button class="btn sm danger u-del" data-id="${u.id}">Delete</button>` : "—"}
                </td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>
    </div>

    ${
      hasPerm("sso.manage")
        ? `
    <div class="card">
      <div class="card-header">
        <h3 class="card-title">SSO Identity Providers (OIDC / Entra ID / Authentik / Authelia / Cloudflare Access)</h3>
        <button id="add-sso-btn" class="btn primary sm" type="button">+ Add SSO Provider</button>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Provider</th><th>Type</th><th>Issuer URL</th><th>Group Claim</th><th>Status</th><th>Actions</th></tr></thead>
          <tbody>
            ${
              providers.length
                ? providers
                    .map(
                      (p) => `
                <tr>
                  <td><strong>${esc(p.name)}</strong></td>
                  <td class="mono">${esc(p.provider_type)}</td>
                  <td class="mono" style="font-size:0.78rem">${esc(p.issuer_url)}</td>
                  <td class="mono">${esc(p.group_claim)}</td>
                  <td><span class="badge ${p.enabled ? "ok" : ""}">${p.enabled ? "Enabled" : "Disabled"}</span></td>
                  <td style="white-space:nowrap;">
                    <button class="btn sm sso-edit" data-id="${p.id}">Edit</button>
                    <button class="btn sm danger sso-del" data-id="${p.id}">Delete</button>
                  </td>
                </tr>`
                    )
                    .join("")
                : `<tr><td colspan="6" style="color:var(--text-muted)">No OIDC SSO providers configured yet. Add Authentik, Authelia, Entra ID, Keycloak, or enable Trusted Proxy Headers in Settings.</td></tr>`
            }
          </tbody>
        </table>
      </div>
    </div>`
        : ""
    }
  `;

  document.getElementById("add-user-btn")?.addEventListener("click", () => openUserModal());
  host.querySelectorAll(".u-edit").forEach((b) => {
    const u = users.find((x) => x.id === b.dataset.id);
    b.addEventListener("click", () => openUserModal(u));
  });
  host.querySelectorAll(".u-del").forEach((b) => {
    b.addEventListener("click", async () => {
      try {
        await api(`/api/admin/users/${encodeURIComponent(b.dataset.id)}`, { method: "DELETE" });
        toast("User deleted");
        await renderAdminUsersAndSSO(host);
      } catch (err) {
        toast(err.message, "err");
      }
    });
  });

  document.getElementById("add-sso-btn")?.addEventListener("click", () => openSSOModal());
  host.querySelectorAll(".sso-edit").forEach((b) => {
    const p = providers.find((x) => x.id === b.dataset.id);
    b.addEventListener("click", () => openSSOModal(p));
  });
  host.querySelectorAll(".sso-del").forEach((b) => {
    b.addEventListener("click", async () => {
      await api(`/api/admin/sso-providers/${encodeURIComponent(b.dataset.id)}`, { method: "DELETE" });
      toast("SSO provider deleted");
      await renderAdminUsersAndSSO(host);
    });
  });
}

function openUserModal(user = null) {
  const userRoleIds = new Set((user?.roles || []).map((r) => r.id));
  const userGroupIds = new Set((user?.groups || []).map((g) => g.id));
  openModal(
    user ? `Edit User: ${user.username}` : "Create User",
    `
    <form id="user-form">
      <div class="grid-2">
        <div class="field"><label>Username</label><input name="username" type="text" value="${esc(user?.username || "")}" ${user ? "disabled" : "required"} /></div>
        <div class="field"><label>Email</label><input name="email" type="email" value="${esc(user?.email || "")}" required /></div>
      </div>
      <div class="grid-2">
        <div class="field"><label>Display Name</label><input name="display_name" type="text" value="${esc(user?.display_name || "")}" /></div>
        <div class="field"><label>${user ? "New Password (optional)" : "Password (blank for SSO-only)"}</label><input name="password" type="password" /></div>
      </div>
      <div class="field">
        <label>Direct Roles</label>
        <div class="perm-grid">
          ${state.roles.map((r) => `<label class="check-item"><input type="checkbox" name="role_ids" value="${r.id}" ${userRoleIds.has(r.id) ? "checked" : ""} />${esc(r.name)}</label>`).join("")}
        </div>
      </div>
      <div class="field">
        <label>Groups</label>
        <div class="perm-grid">
          ${state.groups.map((g) => `<label class="check-item"><input type="checkbox" name="group_ids" value="${g.id}" ${userGroupIds.has(g.id) ? "checked" : ""} />${esc(g.name)}</label>`).join("")}
        </div>
      </div>
      <div class="field">
        <label>Status</label>
        <select name="is_active">
          <option value="true" ${user?.is_active !== false ? "selected" : ""}>Active</option>
          <option value="false" ${user?.is_active === false ? "selected" : ""}>Disabled</option>
        </select>
      </div>
      <div class="modal-footer">
        <button class="btn" type="button" onclick="closeModal()">Cancel</button>
        <button class="btn primary" type="submit">Save User</button>
      </div>
    </form>`
  );
  document.getElementById("user-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const payload = {
      email: fd.get("email"),
      display_name: fd.get("display_name"),
      is_active: fd.get("is_active") === "true",
      role_ids: fd.getAll("role_ids"),
      group_ids: fd.getAll("group_ids"),
    };
    if (fd.get("password")) payload.password = fd.get("password");
    try {
      if (user) {
        await api(`/api/admin/users/${encodeURIComponent(user.id)}`, { method: "PUT", body: JSON.stringify(payload) });
      } else {
        payload.username = fd.get("username");
        await api("/api/admin/users", { method: "POST", body: JSON.stringify(payload) });
      }
      closeModal();
      toast("User saved");
      await renderAdminUsersAndSSO(document.getElementById("admin-tab-content"));
    } catch (err) {
      toast(err.message, "err");
    }
  });
}

function openSSOModal(provider = null) {
  openModal(
    provider ? `Edit SSO Provider: ${provider.name}` : "Add SSO Provider",
    `
    <form id="sso-form">
      <div class="grid-2">
        <div class="field"><label>Display Name</label><input name="name" type="text" placeholder="Authentik" value="${esc(provider?.name || "")}" required /></div>
        <div class="field">
          <label>Provider Type</label>
          <select name="provider_type">
            ${["oidc", "authentik", "authelia", "entra", "keycloak", "cloudflare_access"]
              .map((t) => `<option value="${t}" ${provider?.provider_type === t ? "selected" : ""}>${t}</option>`)
              .join("")}
          </select>
        </div>
      </div>
      <div class="field"><label>OIDC Issuer URL</label><input name="issuer_url" type="url" placeholder="https://auth.example.com/application/o/botler/" value="${esc(provider?.issuer_url || "")}" required /></div>
      <div class="grid-2">
        <div class="field"><label>Client ID</label><input name="client_id" type="text" value="${esc(provider?.client_id || "")}" required /></div>
        <div class="field"><label>Client Secret</label><input name="client_secret" type="password" value="${esc(provider?.client_secret || "")}" /></div>
      </div>
      <div class="grid-2">
        <div class="field"><label>Scopes</label><input name="scopes" type="text" value="${esc(provider?.scopes || "openid profile email groups")}" /></div>
        <div class="field"><label>Group Claim</label><input name="group_claim" type="text" value="${esc(provider?.group_claim || "groups")}" /></div>
      </div>
      <div class="grid-2">
        <div class="field">
          <label>Default Role</label>
          <select name="default_role_id">
            <option value="">Viewer (default)</option>
            ${state.roles.map((r) => `<option value="${r.id}" ${provider?.default_role_id === r.id ? "selected" : ""}>${esc(r.name)}</option>`).join("")}
          </select>
        </div>
        <div class="field">
          <label>Status</label>
          <select name="enabled">
            <option value="true" ${provider?.enabled ? "selected" : ""}>Enabled</option>
            <option value="false" ${!provider?.enabled ? "selected" : ""}>Disabled</option>
          </select>
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn" type="button" onclick="closeModal()">Cancel</button>
        <button class="btn primary" type="submit">Save Provider</button>
      </div>
    </form>`
  );
  document.getElementById("sso-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const payload = {
      name: fd.get("name"),
      provider_type: fd.get("provider_type"),
      issuer_url: fd.get("issuer_url"),
      client_id: fd.get("client_id"),
      client_secret: fd.get("client_secret"),
      scopes: fd.get("scopes"),
      group_claim: fd.get("group_claim"),
      default_role_id: fd.get("default_role_id") || null,
      auto_provision: true,
      enabled: fd.get("enabled") === "true",
    };
    try {
      if (provider) {
        await api(`/api/admin/sso-providers/${encodeURIComponent(provider.id)}`, { method: "PUT", body: JSON.stringify(payload) });
      } else {
        await api("/api/admin/sso-providers", { method: "POST", body: JSON.stringify(payload) });
      }
      closeModal();
      toast("SSO provider saved");
      await renderAdminUsersAndSSO(document.getElementById("admin-tab-content"));
    } catch (err) {
      toast(err.message, "err");
    }
  });
}

async function renderAdminRoles(host) {
  const [rolesRes, permsRes, usersRes, groupsRes] = await Promise.all([
    api("/api/admin/roles"),
    api("/api/admin/permissions"),
    api("/api/admin/users").catch(() => ({ users: [] })),
    api("/api/admin/groups").catch(() => ({ groups: [] })),
  ]);
  state.roles = rolesRes.roles || [];
  state.permissions = permsRes.permissions || [];
  state.adminUsers = usersRes.users || [];
  state.groups = groupsRes.groups || [];

  host.innerHTML = `
    <div class="card">
      <div class="card-header">
        <div>
          <h3 class="card-title">Roles</h3>
          <div style="font-size:0.78rem;color:var(--text-muted);margin-top:0.15rem;">
            Manage RBAC roles, their purpose descriptions, assigned permissions, and direct user/group assignments.
          </div>
        </div>
        ${hasPerm("roles.manage") ? `<button id="add-role-btn" class="btn primary sm" type="button">+ New Role</button>` : ""}
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Role</th>
              <th>Dot Name</th>
              <th>Description</th>
              <th>Permissions</th>
              <th>Users</th>
              <th>Groups</th>
              <th>Actions</th>
            </tr>
          </thead>
          <tbody>
            ${state.roles
              .map(
                (r) => `
              <tr>
                <td>
                  <strong>${esc(r.name)}</strong>
                  ${r.is_system ? `<span class="badge mono" style="margin-left:0.3rem;">system</span>` : ""}
                </td>
                <td class="mono" style="font-size:0.78rem;color:var(--accent);">${esc(r.code || "")}</td>
                <td style="font-size:0.82rem;color:var(--text-secondary);max-width:340px;">${esc(r.description || "—")}</td>
                <td class="mono">${(r.permissions || []).length}</td>
                <td>
                  ${
                    (r.users || []).length
                      ? r.users.map((u) => `<span class="badge mono">${esc(u.username)}</span>`).join(" ")
                      : `<span style="color:var(--text-muted)">—</span>`
                  }
                </td>
                <td>
                  ${
                    (r.groups || []).length
                      ? r.groups.map((g) => `<span class="badge mono accent">${esc(g.name)}</span>`).join(" ")
                      : `<span style="color:var(--text-muted)">—</span>`
                  }
                </td>
                <td style="white-space:nowrap;">
                  ${hasPerm("roles.manage") ? `<button class="btn sm role-edit" data-id="${r.id}">Edit</button>` : "—"}
                  ${hasPerm("roles.manage") && !r.is_system ? `<button class="btn sm danger role-del" data-id="${r.id}">Delete</button>` : ""}
                </td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>
    </div>
  `;

  document.getElementById("add-role-btn")?.addEventListener("click", () => openRoleModal());
  host.querySelectorAll(".role-edit").forEach((b) => {
    const r = state.roles.find((x) => x.id === b.dataset.id);
    b.addEventListener("click", () => openRoleModal(r));
  });
  host.querySelectorAll(".role-del").forEach((b) => {
    b.addEventListener("click", async () => {
      await api(`/api/admin/roles/${encodeURIComponent(b.dataset.id)}`, { method: "DELETE" });
      toast("Role deleted");
      await renderAdminRoles(host);
    });
  });
}

function openRoleModal(role = null) {
  const assignedPerms = new Set(role?.permissions || []);
  const assignedUserIds = new Set((role?.users || []).map((u) => u.id));
  const assignedGroupIds = new Set((role?.groups || []).map((g) => g.id));
  const allUsers = state.adminUsers || [];
  const allGroups = state.groups || [];

  openModal(
    role ? `Edit Role: ${role.name}` : "Create Role",
    `
    <form id="role-form">
      <div class="grid-2">
        <div class="field">
          <label>Friendly Name</label>
          <input name="name" type="text" placeholder="MCP Server Admin" value="${esc(role?.name || "")}" required />
        </div>
        <div class="field">
          <label>Dot Name (Code)</label>
          <input name="code" type="text" class="mono" placeholder="role.mcp_admin (auto-generated if blank)" value="${esc(role?.code || "")}" />
        </div>
      </div>
      <div class="field">
        <label>Description (Purpose of Role)</label>
        <input name="description" type="text" placeholder="Role that can add and manage MCP service connectors and settings." value="${esc(role?.description || "")}" />
      </div>

      <div class="field">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:0.5rem;margin-bottom:0.35rem;">
          <label style="margin:0;">Assigned Permissions (${assignedPerms.size}/${state.permissions.length})</label>
          <input id="role-perm-filter" type="text" placeholder="Filter permissions..." style="padding:0.24rem 0.5rem;font-size:0.74rem;width:190px;" />
        </div>
        <div id="role-perm-list" class="mcp-tools-list" style="max-height:210px;">
          ${state.permissions
            .map(
              (p) => `
            <label class="mcp-tool-check-row" data-perm-search="${esc((p.code + " " + (p.display_name || "") + " " + (p.description || "")).toLowerCase())}">
              <input type="checkbox" name="permissions" value="${esc(p.code)}" ${assignedPerms.has(p.code) ? "checked" : ""} />
              <div style="min-width:0;flex:1;">
                <div style="display:flex;align-items:center;gap:0.45rem;flex-wrap:wrap;">
                  <span class="mcp-tool-name">${esc(p.display_name || p.code)}</span>
                  <span class="mono" style="font-size:0.72rem;color:var(--accent);">${esc(p.code)}</span>
                </div>
                ${p.description ? `<div class="mcp-tool-desc">${esc(p.description)}</div>` : ""}
              </div>
            </label>`
            )
            .join("")}
        </div>
      </div>

      <div class="grid-2">
        <div class="field">
          <label>Applied to Users (${assignedUserIds.size})</label>
          <div class="mcp-tools-list" style="max-height:150px;">
            ${
              allUsers.length
                ? allUsers
                    .map(
                      (u) => `
                  <label class="check-item">
                    <input type="checkbox" name="user_ids" value="${u.id}" ${assignedUserIds.has(u.id) ? "checked" : ""} />
                    <span>${esc(u.display_name || u.username)} <span class="mono" style="font-size:0.72rem;color:var(--text-muted);">(${esc(u.username)})</span></span>
                  </label>`
                    )
                    .join("")
                : `<span style="font-size:0.78rem;color:var(--text-muted);padding:0.35rem;">No users found.</span>`
            }
          </div>
        </div>
        <div class="field">
          <label>Applied to Groups (${assignedGroupIds.size})</label>
          <div class="mcp-tools-list" style="max-height:150px;">
            ${
              allGroups.length
                ? allGroups
                    .map(
                      (g) => `
                  <label class="check-item">
                    <input type="checkbox" name="group_ids" value="${g.id}" ${assignedGroupIds.has(g.id) ? "checked" : ""} />
                    <span>${esc(g.name)}</span>
                  </label>`
                    )
                    .join("")
                : `<span style="font-size:0.78rem;color:var(--text-muted);padding:0.35rem;">No groups found.</span>`
            }
          </div>
        </div>
      </div>

      <div class="modal-footer">
        <button class="btn" type="button" onclick="closeModal()">Cancel</button>
        <button class="btn primary" type="submit">Save Role</button>
      </div>
    </form>`,
    { large: true }
  );

  document.getElementById("role-perm-filter")?.addEventListener("input", (e) => {
    const q = e.target.value.trim().toLowerCase();
    document.querySelectorAll("#role-perm-list .mcp-tool-check-row").forEach((row) => {
      row.classList.toggle("hidden", Boolean(q) && !row.dataset.permSearch.includes(q));
    });
  });

  document.getElementById("role-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const payload = {
      name: fd.get("name"),
      code: String(fd.get("code") || "").trim(),
      description: fd.get("description"),
      permissions: fd.getAll("permissions"),
      user_ids: fd.getAll("user_ids"),
      group_ids: fd.getAll("group_ids"),
    };
    try {
      if (role) {
        await api(`/api/admin/roles/${encodeURIComponent(role.id)}`, { method: "PUT", body: JSON.stringify(payload) });
      } else {
        await api("/api/admin/roles", { method: "POST", body: JSON.stringify(payload) });
      }
      closeModal();
      toast("Role saved");
      await renderAdminRoles(document.getElementById("admin-tab-content"));
    } catch (err) {
      toast(err.message, "err");
    }
  });
}

async function renderAdminPermissions(host) {
  const [permsRes, rolesRes] = await Promise.all([
    api("/api/admin/permissions"),
    api("/api/admin/roles"),
  ]);
  state.permissions = permsRes.permissions || [];
  state.roles = rolesRes.roles || [];

  host.innerHTML = `
    <div class="card">
      <div class="card-header">
        <div>
          <h3 class="card-title">Permissions</h3>
          <div style="font-size:0.78rem;color:var(--text-muted);margin-top:0.15rem;">
            View and edit permission dot names, friendly display names, descriptions, and which roles each permission is applied to.
          </div>
        </div>
        <div style="display:flex;align-items:center;gap:0.5rem;flex-wrap:wrap;">
          <input id="perm-table-filter" type="text" placeholder="Filter permissions..." style="padding:0.32rem 0.6rem;font-size:0.8rem;width:210px;" />
          ${hasPerm("roles.manage") ? `<button id="add-perm-btn" class="btn primary sm" type="button">+ New Permission</button>` : ""}
        </div>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Dot Name</th>
              <th>Friendly Name</th>
              <th>Category</th>
              <th>Description</th>
              <th>Applied Roles</th>
              <th>Actions</th>
            </tr>
          </thead>
          <tbody id="perm-table-body">
            ${state.permissions
              .map(
                (p) => `
              <tr data-perm-row="${esc((p.code + " " + (p.display_name || "") + " " + p.category + " " + (p.description || "")).toLowerCase())}">
                <td class="mono" style="font-size:0.79rem;color:var(--accent);white-space:nowrap;">${esc(p.code)}</td>
                <td><strong>${esc(p.display_name || p.code)}</strong></td>
                <td><span class="badge mono">${esc(p.category)}</span></td>
                <td style="font-size:0.82rem;color:var(--text-secondary);max-width:340px;">${esc(p.description || "—")}</td>
                <td>
                  ${
                    (p.roles || []).length
                      ? p.roles.map((r) => `<span class="badge accent">${esc(r.name)}</span>`).join(" ")
                      : `<span style="color:var(--text-muted)">—</span>`
                  }
                </td>
                <td style="white-space:nowrap;">
                  ${hasPerm("roles.manage") ? `<button class="btn sm perm-edit" data-id="${p.id}">Edit</button>` : "—"}
                  ${hasPerm("roles.manage") && !p.is_system ? `<button class="btn sm danger perm-del" data-id="${p.id}">Delete</button>` : ""}
                </td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>
    </div>
  `;

  document.getElementById("perm-table-filter")?.addEventListener("input", (e) => {
    const q = e.target.value.trim().toLowerCase();
    document.querySelectorAll("#perm-table-body tr").forEach((tr) => {
      tr.classList.toggle("hidden", Boolean(q) && !tr.dataset.permRow.includes(q));
    });
  });

  document.getElementById("add-perm-btn")?.addEventListener("click", () => openPermissionModal());
  host.querySelectorAll(".perm-edit").forEach((b) => {
    const p = state.permissions.find((x) => x.id === b.dataset.id);
    b.addEventListener("click", () => openPermissionModal(p));
  });
  host.querySelectorAll(".perm-del").forEach((b) => {
    b.addEventListener("click", async () => {
      await api(`/api/admin/permissions/${encodeURIComponent(b.dataset.id)}`, { method: "DELETE" });
      toast("Permission deleted");
      await renderAdminPermissions(host);
    });
  });
}

function openPermissionModal(perm = null) {
  const assignedRoleIds = new Set((perm?.roles || []).map((r) => r.id));
  openModal(
    perm ? `Edit Permission: ${perm.code}` : "Create Permission",
    `
    <form id="perm-form">
      <div class="grid-2">
        <div class="field">
          <label>Dot Name (Code)</label>
          <input name="code" type="text" class="mono" placeholder="mcp.servers.view" value="${esc(perm?.code || "")}" required />
        </div>
        <div class="field">
          <label>Friendly Name</label>
          <input name="display_name" type="text" placeholder="View MCP Servers" value="${esc(perm?.display_name || "")}" required />
        </div>
      </div>
      <div class="field">
        <label>Category</label>
        <input name="category" type="text" placeholder="mcp, chat, memory, iam, custom" value="${esc(perm?.category || "custom")}" required />
      </div>
      <div class="field">
        <label>Description</label>
        <textarea name="description" rows="2" placeholder="Describe what this permission provides...">${esc(perm?.description || "")}</textarea>
      </div>
      <div class="field">
        <label>Applied to Roles (${assignedRoleIds.size}/${state.roles.length})</label>
        <div class="perm-grid">
          ${state.roles
            .map(
              (r) => `
            <label class="check-item" title="${esc(r.description || "")}">
              <input type="checkbox" name="role_ids" value="${r.id}" ${assignedRoleIds.has(r.id) ? "checked" : ""} />
              <span>${esc(r.name)}</span>
            </label>`
            )
            .join("")}
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn" type="button" onclick="closeModal()">Cancel</button>
        <button class="btn primary" type="submit">Save Permission</button>
      </div>
    </form>`,
    { large: true }
  );

  document.getElementById("perm-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const payload = {
      code: String(fd.get("code") || "").trim(),
      display_name: String(fd.get("display_name") || "").trim(),
      category: String(fd.get("category") || "custom").trim(),
      description: String(fd.get("description") || "").trim(),
      role_ids: fd.getAll("role_ids"),
    };
    try {
      if (perm) {
        await api(`/api/admin/permissions/${encodeURIComponent(perm.id)}`, {
          method: "PUT",
          body: JSON.stringify(payload),
        });
      } else {
        await api("/api/admin/permissions", {
          method: "POST",
          body: JSON.stringify(payload),
        });
      }
      closeModal();
      toast("Permission saved");
      await renderAdminPermissions(document.getElementById("admin-tab-content"));
    } catch (err) {
      toast(err.message, "err");
    }
  });
}

async function renderAdminGroups(host) {
  const [groupsRes, rolesRes] = await Promise.all([api("/api/admin/groups"), api("/api/admin/roles")]);
  state.groups = groupsRes.groups || [];
  state.roles = rolesRes.roles || [];

  host.innerHTML = `
    <div class="card">
      <div class="card-header">
        <h3 class="card-title">Groups &amp; SSO Claim Mapping</h3>
        ${hasPerm("groups.manage") ? `<button id="add-group-btn" class="btn primary sm" type="button">+ New Group</button>` : ""}
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Group</th><th>SSO Group Claim</th><th>Parent Groups (Nested Under)</th><th>Inherited Roles</th><th>Members</th><th>Actions</th></tr></thead>
          <tbody>
            ${state.groups
              .map(
                (g) => `
              <tr>
                <td><strong>${esc(g.name)}</strong><div style="font-size:0.75rem;color:var(--text-muted)">${esc(g.description)}</div></td>
                <td class="mono">${esc(g.sso_group_claim || "—")}</td>
                <td>${(g.parent_groups || []).length ? g.parent_groups.map((p) => `<span class="badge mono">${esc(p.name)}</span>`).join(" ") : `<span style="color:var(--text-muted)">—</span>`}</td>
                <td>${(g.roles || []).map((r) => `<span class="badge accent">${esc(r.name)}</span>`).join(" ")}</td>
                <td class="mono">${g.member_count}</td>
                <td style="white-space:nowrap;">
                  ${hasPerm("groups.manage") ? `<button class="btn sm g-edit" data-id="${g.id}">Edit</button> <button class="btn sm danger g-del" data-id="${g.id}">Delete</button>` : "—"}
                </td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>
    </div>
  `;

  document.getElementById("add-group-btn")?.addEventListener("click", () => openGroupModal());
  host.querySelectorAll(".g-edit").forEach((b) => {
    const g = state.groups.find((x) => x.id === b.dataset.id);
    b.addEventListener("click", () => openGroupModal(g));
  });
  host.querySelectorAll(".g-del").forEach((b) => {
    b.addEventListener("click", async () => {
      await api(`/api/admin/groups/${encodeURIComponent(b.dataset.id)}`, { method: "DELETE" });
      toast("Group deleted");
      await renderAdminGroups(host);
    });
  });
}

function openGroupModal(group = null) {
  const roleIds = new Set((group?.roles || []).map((r) => r.id));
  const parentIds = new Set((group?.parent_groups || []).map((p) => p.id));
  const otherGroups = state.groups.filter((g) => !group || g.id !== group.id);
  openModal(
    group ? `Edit Group: ${group.name}` : "Create Group",
    `
    <form id="group-form">
      <div class="field"><label>Group Name</label><input name="name" type="text" value="${esc(group?.name || "")}" required /></div>
      <div class="field"><label>Description</label><input name="description" type="text" value="${esc(group?.description || "")}" /></div>
      <div class="field"><label>SSO Group Claim (auto-maps external OIDC/Proxy groups)</label><input name="sso_group_claim" type="text" placeholder="botler-admins" value="${esc(group?.sso_group_claim || "")}" /></div>
      <div class="field">
        <label>Parent Groups (Members Inherit Access &amp; Roles From)</label>
        <div class="perm-grid">
          ${
            otherGroups.length
              ? otherGroups
                  .map(
                    (pg) =>
                      `<label class="check-item"><input type="checkbox" name="parent_group_ids" value="${pg.id}" ${parentIds.has(pg.id) ? "checked" : ""} />${esc(pg.name)}</label>`
                  )
                  .join("")
              : `<span style="font-size:0.8rem;color:var(--text-muted);">No other groups available to nest under.</span>`
          }
        </div>
      </div>
      <div class="field">
        <label>Inherited Roles</label>
        <div class="perm-grid">
          ${state.roles.map((r) => `<label class="check-item"><input type="checkbox" name="role_ids" value="${r.id}" ${roleIds.has(r.id) ? "checked" : ""} />${esc(r.name)}</label>`).join("")}
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn" type="button" onclick="closeModal()">Cancel</button>
        <button class="btn primary" type="submit">Save Group</button>
      </div>
    </form>`
  );
  document.getElementById("group-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const payload = {
      name: fd.get("name"),
      description: fd.get("description"),
      sso_group_claim: fd.get("sso_group_claim"),
      role_ids: fd.getAll("role_ids"),
      parent_group_ids: fd.getAll("parent_group_ids"),
    };
    try {
      if (group) {
        await api(`/api/admin/groups/${encodeURIComponent(group.id)}`, { method: "PUT", body: JSON.stringify(payload) });
      } else {
        await api("/api/admin/groups", { method: "POST", body: JSON.stringify(payload) });
      }
      closeModal();
      toast("Group saved");
      await renderAdminGroups(document.getElementById("admin-tab-content"));
    } catch (err) {
      toast(err.message, "err");
    }
  });
}

async function renderAdminAudit(host) {
  const data = await api("/api/admin/audit-logs?limit=100");
  const logs = data.logs || [];
  host.innerHTML = `
    <div class="card">
      <div class="card-header">
        <h3 class="card-title">Security &amp; Administrative Audit Log</h3>
        <button id="audit-refresh-btn" class="btn sm" type="button">Refresh</button>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Timestamp (UTC)</th><th>Actor</th><th>Action</th><th>Target</th><th>Details</th></tr></thead>
          <tbody>
            ${logs
              .map(
                (l) => `
              <tr>
                <td class="mono" style="font-size:0.75rem;white-space:nowrap;">${esc(l.created_at.replace("T", " ").slice(0, 19))}</td>
                <td class="mono">${esc(l.actor)}</td>
                <td><span class="badge mono">${esc(l.action)}</span></td>
                <td class="mono">${esc(l.target)}</td>
                <td class="mono" style="font-size:0.75rem;color:var(--text-muted)">${esc(JSON.stringify(l.details))}</td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>
    </div>
  `;
  document.getElementById("audit-refresh-btn")?.addEventListener("click", () => renderAdminAudit(host));
}

// ---------------- Navigation & Event Bindings ----------------
function switchView(view) {
  if (!canAccessView(view)) {
    const fallback = getFirstPermittedView();
    toast("Access denied: you do not have permission to view that page.", "err");
    if (!fallback) {
      ["chat", "memory", "models", "skills", "admin"].forEach((v) => {
        document.getElementById(`view-${v}`)?.classList.add("hidden");
      });
      document.getElementById("topbar-title").textContent = "Access Denied";
      return;
    }
    view = fallback;
  }
  state.activeView = view;
  if (window.location.hash !== `#${view}`) {
    history.replaceState(null, "", `#${view}`);
  }
  document.querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  ["chat", "memory", "models", "skills", "admin"].forEach((v) => {
    document.getElementById(`view-${v}`)?.classList.toggle("hidden", v !== view);
  });
  const titles = {
    chat: "Chat Console",
    memory: "Memory Vault",
    models: "Models & Providers",
    skills: "Skills & Plugins",
    admin: "Admin Console",
  };
  document.getElementById("topbar-title").textContent = titles[view] || "Botler";
  if (view === "chat" && !state.activeSessionId && !document.querySelector("#chat-container .msg-row")) {
    renderChatWelcome();
  }
  if (view === "memory") renderMemoryView();
  if (view === "models") renderModelsView();
  if (view === "skills") renderSkillsView();
  if (view === "admin") renderAdminTab(state.activeAdminTab);
}

// ---------------- Skills & Declarative Plugins ----------------
async function renderSkillsView() {
  const host = document.getElementById("skills-host");
  if (!host) return;
  try {
    const data = await api("/api/skills");
    const skills = data.skills || [];
    state.skillGroups = data.groups || [];
    const canManageOwn = Boolean(data.can_manage_own);
    document.getElementById("add-skill-btn")?.classList.toggle("hidden", !canManageOwn);
    document.getElementById("import-plugin-btn")?.classList.toggle("hidden", !canManageOwn);

    if (!skills.length) {
      host.innerHTML = `<div class="card"><p style="margin:0;color:var(--text-secondary);font-size:0.86rem;">No skills configured yet. Create a skill to invoke it via <span class="mono">/slug</span> in Chat Console or enable Auto-Apply.</p></div>`;
    } else {
      host.innerHTML = `
        <div class="card">
          <div class="table-wrap">
            <table>
              <thead><tr><th>Slash / Name</th><th>Scope</th><th>Mode</th><th>Preferred MCPs</th><th>Actions</th></tr></thead>
              <tbody>
                ${skills
                  .map(
                    (s) => `
                  <tr>
                    <td>
                      <strong class="mono">/${esc(s.slug)}</strong> · <strong>${esc(s.name)}</strong>
                      <div style="font-size:0.75rem;color:var(--text-muted)">${esc(s.description || "")}</div>
                    </td>
                    <td><span class="badge mono">${esc(formatMcpScopeLabel(s))}</span></td>
                    <td><span class="badge mono ${s.auto_apply ? "accent" : s.enabled ? "ok" : ""}">${s.enabled ? (s.auto_apply ? "Auto-Apply" : "On-Demand") : "Disabled"}</span></td>
                    <td class="mono" style="font-size:0.76rem">${esc((s.allowed_mcp_servers || []).join(", ") || "—")}</td>
                    <td style="white-space:nowrap;">
                      ${s.can_edit ? `<button class="btn sm sk-edit" data-id="${esc(s.id)}">Edit</button> <button class="btn sm danger sk-del" data-id="${esc(s.id)}">Delete</button>` : "—"}
                    </td>
                  </tr>`
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
        </div>
      `;
      host.querySelectorAll(".sk-edit").forEach((b) => {
        b.addEventListener("click", () => openSkillModal(skills.find((x) => x.id === b.dataset.id), data));
      });
      host.querySelectorAll(".sk-del").forEach((b) => {
        b.addEventListener("click", async () => {
          await api(`/api/skills/${encodeURIComponent(b.dataset.id)}`, { method: "DELETE" });
          toast("Skill deleted");
          renderSkillsView();
        });
      });
    }

    const addBtn = document.getElementById("add-skill-btn");
    if (addBtn) addBtn.onclick = () => openSkillModal(null, data);
    const impBtn = document.getElementById("import-plugin-btn");
    if (impBtn) impBtn.onclick = () => openPluginImportModal(data);
  } catch (err) {
    host.innerHTML = `<div class="card" style="color:var(--danger)">${esc(err.message)}</div>`;
  }
}

function openSkillModal(sk = null, meta = {}) {
  const allowAll = Boolean(meta.can_manage_all);
  const groups = meta.groups || state.skillGroups || [];
  const scope = sk?.scope || (allowAll ? "global" : "user");
  openModal(
    sk ? `Edit Skill: /${sk.slug}` : "Create Botler Skill",
    `
    <form id="skill-form">
      <div class="grid-2">
        <div class="field"><label>Slug (invoked as /slug)</label><input name="slug" value="${esc(sk?.slug || "")}" placeholder="homelab-health" required /></div>
        <div class="field"><label>Display Name</label><input name="name" value="${esc(sk?.name || "")}" placeholder="Homelab Health Check" required /></div>
      </div>
      <div class="field"><label>Description</label><input name="description" value="${esc(sk?.description || "")}" placeholder="Short summary shown to Botler & users" /></div>
      <div class="grid-2">
        <div class="field">
          <label>Visibility Scope</label>
          <select id="sk-scope" name="scope" ${allowAll ? "" : "disabled"}>
            <option value="user" ${scope === "user" ? "selected" : ""}>Personal (Only Me)</option>
            ${allowAll ? `<option value="group" ${scope === "group" ? "selected" : ""}>Group</option>` : ""}
            ${allowAll ? `<option value="global" ${scope === "global" ? "selected" : ""}>Global</option>` : ""}
          </select>
        </div>
        <div class="field ${scope === "group" && allowAll ? "" : "hidden"}" id="sk-group-wrap">
          <label>Target Group</label>
          <select name="owner_group_id">
            <option value="">Select group...</option>
            ${groups.map((g) => `<option value="${esc(g.id)}" ${sk?.owner_group_id === g.id ? "selected" : ""}>${esc(g.name)}</option>`).join("")}
          </select>
        </div>
      </div>
      <div class="grid-2">
        <div class="field"><label>Preferred MCP Servers (comma-separated, optional)</label><input name="allowed_mcp_servers" value="${esc((sk?.allowed_mcp_servers || []).join(", "))}" placeholder="proxmox, unifi, komodo" /></div>
        <div class="field">
          <label>Invocation Mode</label>
          <select name="auto_apply">
            <option value="false" ${!sk?.auto_apply ? "selected" : ""}>On-Demand (/slug or load_skill)</option>
            <option value="true" ${sk?.auto_apply ? "selected" : ""}>Auto-Apply (Every Turn)</option>
          </select>
        </div>
      </div>
      <div class="field"><label>Skill Instructions (Markdown / Procedure)</label><textarea name="instructions" rows="7" required placeholder="Step-by-step instructions, guardrails, and output format...">${esc(sk?.instructions || "")}</textarea></div>
      <div class="modal-footer">
        <button class="btn" type="button" onclick="closeModal()">Cancel</button>
        <button class="btn primary" type="submit">Save Skill</button>
      </div>
    </form>`,
    { large: true }
  );
  document.getElementById("sk-scope")?.addEventListener("change", (e) => {
    document.getElementById("sk-group-wrap")?.classList.toggle("hidden", e.target.value !== "group");
  });
  document.getElementById("skill-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const selScope = allowAll ? String(fd.get("scope") || "user") : "user";
    const payload = {
      slug: String(fd.get("slug") || "").trim().toLowerCase(),
      name: String(fd.get("name") || "").trim(),
      description: String(fd.get("description") || "").trim(),
      instructions: String(fd.get("instructions") || "").trim(),
      allowed_mcp_servers: String(fd.get("allowed_mcp_servers") || "").split(",").map((s) => s.trim()).filter(Boolean),
      scope: selScope,
      owner_group_id: selScope === "group" ? String(fd.get("owner_group_id") || "").trim() || null : null,
      auto_apply: fd.get("auto_apply") === "true",
      enabled: true,
    };
    try {
      if (sk) await api(`/api/skills/${encodeURIComponent(sk.id)}`, { method: "PUT", body: JSON.stringify(payload) });
      else await api("/api/skills", { method: "POST", body: JSON.stringify(payload) });
      closeModal();
      toast("Skill saved");
      renderSkillsView();
    } catch (err) {
      toast(err.message, "err");
    }
  });
}

function openPluginImportModal(meta = {}) {
  const allowAll = Boolean(meta.can_manage_all);
  const sample = JSON.stringify(
    {
      name: "Sample Homelab Plugin",
      scope: allowAll ? "global" : "user",
      skills: [
        {
          slug: "cluster-audit",
          name: "Cluster Audit",
          description: "Audit Proxmox and Komodo health",
          instructions: "Inspect Proxmox cluster nodes and Komodo stacks, then summarize warnings.",
          allowed_mcp_servers: ["proxmox", "komodo"],
        },
      ],
      mcp_servers: [],
    },
    null,
    2
  );
  openModal(
    "Import Botler Plugin Bundle (JSON)",
    `
    <form id="plugin-import-form">
      <p style="margin:0 0 0.75rem;font-size:0.82rem;color:var(--text-secondary);">Paste a declarative Botler Plugin manifest containing <span class="mono">skills</span> and/or remote/<span class="mono">botler-bridge</span> <span class="mono">mcp_servers</span>.</p>
      <div class="field"><label>Plugin Manifest JSON</label><textarea name="manifest" rows="12" class="mono" required>${esc(sample)}</textarea></div>
      <div class="modal-footer">
        <button class="btn" type="button" onclick="closeModal()">Cancel</button>
        <button class="btn primary" type="submit">Import Bundle</button>
      </div>
    </form>`,
    { large: true }
  );
  document.getElementById("plugin-import-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const parsed = JSON.parse(String(new FormData(e.target).get("manifest") || "{}"));
      const res = await api("/api/skills/import-bundle", { method: "POST", body: JSON.stringify(parsed) });
      closeModal();
      toast(`Imported ${(res.skills || []).length} skill(s) and ${(res.mcp_servers || []).length} MCP server(s)`);
      await refreshStatus();
      renderSkillsView();
    } catch (err) {
      toast(err.message, "err");
    }
  });
}

// ---------------- Multi-Provider LLMs & Model Switcher ----------------
const PROVIDER_META = {
  gemini: {
    label: "Google Gemini",
    defaultUrl: "",
    urlPlaceholder: "(Optional — leave blank for native Gemini API)",
    modelPlaceholder: "gemini-2.5-pro",
    hint: "Uses Google AI Studio API key (aistudio.google.com/apikey). Note: Gemini API keys are separate from the Gemini consumer web subscription.",
  },
  openai: {
    label: "OpenAI",
    defaultUrl: "",
    urlPlaceholder: "https://api.openai.com/v1 (optional)",
    modelPlaceholder: "gpt-4o",
    hint: "Uses an OpenAI API key from platform.openai.com.",
  },
  anthropic: {
    label: "Anthropic Claude",
    defaultUrl: "",
    urlPlaceholder: "https://api.anthropic.com (optional)",
    modelPlaceholder: "claude-sonnet-4-5",
    hint: "Uses an Anthropic API key from console.anthropic.com.",
  },
  ollama: {
    label: "Ollama (Local / Remote)",
    defaultUrl: "http://host.docker.internal:11434",
    urlPlaceholder: "http://host.docker.internal:11434",
    modelPlaceholder: "qwen3:8b",
    hint: "Connects to any Ollama server. No API key required.",
  },
  openai_compatible: {
    label: "OpenAI-Compatible (OpenRouter, Groq, vLLM, LM Studio)",
    defaultUrl: "",
    urlPlaceholder: "https://openrouter.ai/api/v1",
    modelPlaceholder: "google/gemini-2.5-pro",
    hint: "Works with OpenRouter, Groq, Together, vLLM, LM Studio, LiteLLM, or any /v1/chat/completions endpoint.",
  },
};

function setSelectedModel(providerId, modelId) {
  state.selectedProviderId = providerId || "";
  state.selectedModelId = modelId || "";
  localStorage.setItem("botler_provider_id", state.selectedProviderId);
  localStorage.setItem("botler_model_id", state.selectedModelId);
  const sel = document.getElementById("chat-model-select");
  if (sel) {
    const val = providerId && modelId ? `${providerId}::${modelId}` : "";
    if (Array.from(sel.options).some((o) => o.value === val)) {
      sel.value = val;
    }
  }
}

async function refreshLLMModels() {
  try {
    const data = await api("/api/llm/models");
    const models = data.models || [];
    state.llmModels = models;
    const countEl = document.getElementById("nav-models-count");
    if (countEl) countEl.textContent = String(models.length);

    const sel = document.getElementById("chat-model-select");
    if (!sel) return;
    sel.innerHTML = "";

    if (!models.length) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = state.status?.ollama_model_id || "No models configured";
      sel.appendChild(opt);
      return;
    }

    const grouped = new Map();
    for (const m of models) {
      const key = m.provider_id;
      if (!grouped.has(key)) {
        grouped.set(key, {
          label: `${m.provider_name} (${m.provider_type} · ${m.provider_scope})`,
          items: [],
        });
      }
      grouped.get(key).items.push(m);
    }

    for (const [, grp] of grouped.entries()) {
      const og = document.createElement("optgroup");
      og.label = grp.label;
      for (const m of grp.items) {
        const opt = document.createElement("option");
        opt.value = `${m.provider_id}::${m.model_id}`;
        const scopeTag = m.scope && m.scope !== "inherit" ? ` [${m.scope}]` : "";
        opt.textContent = `${m.display_name || m.model_id}${scopeTag}`;
        og.appendChild(opt);
      }
      sel.appendChild(og);
    }

    const savedKey = state.selectedProviderId && state.selectedModelId
      ? `${state.selectedProviderId}::${state.selectedModelId}`
      : "";
    const defaultKey = data.default_provider_id && data.default_model_id
      ? `${data.default_provider_id}::${data.default_model_id}`
      : "";

    const validValues = new Set(Array.from(sel.options).map((o) => o.value));
    if (savedKey && validValues.has(savedKey)) {
      sel.value = savedKey;
    } else if (defaultKey && validValues.has(defaultKey)) {
      sel.value = defaultKey;
      setSelectedModel(data.default_provider_id, data.default_model_id);
    } else if (models.length) {
      setSelectedModel(models[0].provider_id, models[0].model_id);
    }
  } catch (err) {
    toast(err.message, "err");
  }
}

async function renderModelsView() {
  const scopeFilter = document.getElementById("provider-scope-filter")?.value || "";
  const container = document.getElementById("llm-providers-list");
  container.innerHTML = `<div class="card" style="color:var(--text-secondary)">Loading LLM providers...</div>`;
  try {
    const data = await api("/api/llm/providers");
    state.llmProviders = data.providers || [];
    state.llmGroups = data.groups || [];
    state.canManageAllLLMs = Boolean(data.can_manage_all);

    const addBtn = document.getElementById("add-provider-btn");
    if (addBtn) addBtn.classList.toggle("hidden", !data.can_manage_own);

    const groupNames = new Map((state.llmGroups || []).map((g) => [g.id, g.name]));
    const filtered = scopeFilter
      ? state.llmProviders.filter((p) => p.scope === scopeFilter)
      : state.llmProviders;

    if (!filtered.length) {
      container.innerHTML = `<div class="card" style="color:var(--text-secondary)">No LLM providers found for this scope. Click <strong>+ Add Provider</strong> to connect Google Gemini, OpenAI, Anthropic, Ollama, or another provider.</div>`;
      return;
    }

    container.innerHTML = "";
    for (const p of filtered) {
      const card = document.createElement("div");
      card.className = "provider-card";
      const scopeLabel =
        p.scope === "group"
          ? `group: ${groupNames.get(p.owner_group_id) || p.owner_group_id || "unknown"}`
          : p.scope;
      const keyInfo = p.has_api_key
        ? `<span class="badge ok mono">key: ${esc(p.api_key_preview || "set")}</span>`
        : p.provider_type === "ollama"
        ? `<span class="badge mono">no key needed</span>`
        : `<span class="badge warn mono">no key set</span>`;
      const models = p.models || [];

      card.innerHTML = `
        <div class="provider-header">
          <div>
            <div style="display:flex;align-items:center;gap:0.5rem;flex-wrap:wrap;">
              <strong style="font-size:1rem;">${esc(p.name)}</strong>
              <span class="badge accent mono">${esc(p.provider_type)}</span>
              <span class="badge mono">${esc(scopeLabel)}</span>
              ${p.is_default ? `<span class="badge ok mono">global default</span>` : ""}
              ${!p.enabled ? `<span class="badge err mono">disabled</span>` : ""}
              ${keyInfo}
            </div>
            <div class="mono" style="font-size:0.78rem;color:var(--text-muted);margin-top:0.35rem;">
              ${p.base_url ? esc(p.base_url) : "Default vendor API endpoint"}${p.default_model ? ` · default model: ${esc(p.default_model)}` : ""}
            </div>
          </div>
          <div style="display:flex;gap:0.45rem;flex-wrap:wrap;">
            ${p.can_edit ? `<button class="btn sm discover-btn" type="button">Discover Models</button>` : ""}
            ${p.can_edit ? `<button class="btn sm add-model-btn" type="button">+ Add Model</button>` : ""}
            ${p.can_edit ? `<button class="btn sm edit-provider-btn" type="button">Edit</button>` : ""}
            ${p.can_edit ? `<button class="btn sm danger del-provider-btn" type="button">Delete</button>` : ""}
          </div>
        </div>
        <div class="model-pill-list"></div>
      `;

      const pillList = card.querySelector(".model-pill-list");
      if (!models.length) {
        pillList.innerHTML = `<span style="font-size:0.8rem;color:var(--text-muted)">No models registered yet. Click <strong>Discover Models</strong> or <strong>+ Add Model</strong>.</span>`;
      } else {
        for (const m of models) {
          const pill = document.createElement("div");
          pill.className = `model-pill ${m.enabled ? "" : "disabled"}`;
          const mScope =
            m.scope === "group"
              ? `group:${groupNames.get(m.owner_group_id) || "group"}`
              : m.scope !== "inherit"
              ? m.scope
              : "";
          pill.innerHTML = `
            <span class="mono">${esc(m.display_name || m.model_id)}</span>
            ${mScope ? `<span class="badge mono" style="font-size:0.68rem;">${esc(mScope)}</span>` : ""}
            ${m.enabled && p.enabled ? `<button class="btn sm use-model-btn" type="button">Use</button>` : ""}
            ${p.can_edit ? `<button class="btn sm edit-model-btn" type="button">Edit</button>` : ""}
            ${p.can_edit ? `<button class="btn sm danger del-model-btn" type="button">&times;</button>` : ""}
          `;
          pill.querySelector(".use-model-btn")?.addEventListener("click", () => {
            setSelectedModel(p.id, m.model_id);
            switchView("chat");
            toast(`Switched to ${p.name} · ${m.display_name || m.model_id}`);
          });
          pill.querySelector(".edit-model-btn")?.addEventListener("click", () => openModelModal(p, m));
          pill.querySelector(".del-model-btn")?.addEventListener("click", async () => {
            if (!confirm(`Remove model '${m.model_id}' from '${p.name}'?`)) return;
            await api(`/api/llm/providers/${encodeURIComponent(p.id)}/models/${encodeURIComponent(m.id)}`, {
              method: "DELETE",
            });
            toast(`Removed ${m.model_id}`);
            await Promise.all([renderModelsView(), refreshLLMModels()]);
          });
          pillList.appendChild(pill);
        }
      }

      card.querySelector(".discover-btn")?.addEventListener("click", () => openDiscoverModelsModal(p));
      card.querySelector(".add-model-btn")?.addEventListener("click", () => openModelModal(p, null));
      card.querySelector(".edit-provider-btn")?.addEventListener("click", () => openProviderModal(p));
      card.querySelector(".del-provider-btn")?.addEventListener("click", async () => {
        if (!confirm(`Delete provider '${p.name}' and all its registered models?`)) return;
        await api(`/api/llm/providers/${encodeURIComponent(p.id)}`, { method: "DELETE" });
        toast(`Deleted provider ${p.name}`);
        await Promise.all([renderModelsView(), refreshLLMModels(), refreshStatus()]);
      });
      container.appendChild(card);
    }
  } catch (err) {
    container.innerHTML = `<div class="card" style="color:var(--danger)">${esc(err.message)}</div>`;
  }
}

function openProviderModal(existing = null) {
  const isAdmin = state.canManageAllLLMs;
  const ptype = existing?.provider_type || "gemini";
  const scope = existing?.scope || (isAdmin ? "global" : "user");
  const groups = state.llmGroups || [];
  const meta = PROVIDER_META[ptype] || PROVIDER_META.gemini;

  openModal(
    existing ? `Edit Provider: ${existing.name}` : "Add LLM Provider",
    `
    <form id="provider-form">
      <div class="field">
        <label>Provider Name</label>
        <input type="text" name="name" value="${esc(existing?.name || "")}" placeholder="Google Gemini" required />
      </div>
      <div class="field">
        <label>Service / Provider Type</label>
        <select name="provider_type" id="prov-type-select">
          ${Object.entries(PROVIDER_META)
            .map(([k, v]) => `<option value="${k}" ${ptype === k ? "selected" : ""}>${esc(v.label)}</option>`)
            .join("")}
        </select>
        <div id="prov-type-hint" style="font-size:0.76rem;color:var(--text-secondary);margin-top:0.3rem;">${esc(meta.hint)}</div>
      </div>
      <div class="field">
        <label>API Key ${existing?.has_api_key ? `(saved: ${esc(existing.api_key_preview)} — leave blank to keep)` : ""}</label>
        <input name="api_key" type="password" autocomplete="new-password" placeholder="${existing?.has_api_key ? "Leave blank to keep existing key" : "Paste API key..."}" />
      </div>
      <div class="field">
        <label>Base URL (optional for Gemini/OpenAI/Anthropic; required for Ollama &amp; OpenAI-Compatible)</label>
        <input type="text" name="base_url" id="prov-base-url" value="${esc(existing?.base_url || "")}" placeholder="${esc(meta.urlPlaceholder)}" />
      </div>
      <div class="field">
        <label>Default Model ID</label>
        <input type="text" name="default_model" id="prov-default-model" value="${esc(existing?.default_model || "")}" placeholder="${esc(meta.modelPlaceholder)}" />
      </div>
      ${
        isAdmin
          ? `
        <div class="field">
          <label>Visibility Scope</label>
          <select name="scope" id="prov-scope-select">
            <option value="global" ${scope === "global" ? "selected" : ""}>Global (all users)</option>
            <option value="group" ${scope === "group" ? "selected" : ""}>Group (specific group)</option>
            <option value="user" ${scope === "user" ? "selected" : ""}>Personal (only me)</option>
          </select>
        </div>
        <div class="field ${scope === "group" ? "" : "hidden"}" id="prov-group-wrap">
          <label>Target Group</label>
          <select name="owner_group_id">
            <option value="">-- Select group --</option>
            ${groups
              .map(
                (g) =>
                  `<option value="${esc(g.id)}" ${existing?.owner_group_id === g.id ? "selected" : ""}>${esc(g.name)}</option>`
              )
              .join("")}
          </select>
        </div>
        <div class="field field-check" id="prov-default-wrap">
          <input type="checkbox" name="is_default" id="prov-is-default" ${existing?.is_default ? "checked" : ""} />
          <label for="prov-is-default">Set as Global Default Provider (used by /mcp &amp; new sessions)</label>
        </div>
      `
          : `<input type="hidden" name="scope" value="user" />`
      }
      <div class="field field-check">
        <input type="checkbox" name="enabled" id="prov-enabled" ${existing ? (existing.enabled ? "checked" : "") : "checked"} />
        <label for="prov-enabled">Enabled</label>
      </div>
      <button class="btn primary full" type="submit">${existing ? "Save Provider" : "Create Provider"}</button>
    </form>
  `
  );

  const typeSel = document.getElementById("prov-type-select");
  typeSel?.addEventListener("change", () => {
    const m = PROVIDER_META[typeSel.value] || PROVIDER_META.gemini;
    document.getElementById("prov-type-hint").textContent = m.hint;
    const urlInput = document.getElementById("prov-base-url");
    urlInput.placeholder = m.urlPlaceholder;
    if (!existing && !urlInput.value && m.defaultUrl) urlInput.value = m.defaultUrl;
    document.getElementById("prov-default-model").placeholder = m.modelPlaceholder;
  });

  const scopeSel = document.getElementById("prov-scope-select");
  scopeSel?.addEventListener("change", () => {
    document.getElementById("prov-group-wrap")?.classList.toggle("hidden", scopeSel.value !== "group");
  });

  document.getElementById("provider-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const payload = {
      name: fd.get("name"),
      provider_type: fd.get("provider_type"),
      scope: fd.get("scope") || "user",
      owner_group_id: fd.get("owner_group_id") || null,
      base_url: fd.get("base_url") || "",
      api_key: fd.get("api_key") || null,
      default_model: fd.get("default_model") || "",
      enabled: document.getElementById("prov-enabled").checked,
      is_default: Boolean(document.getElementById("prov-is-default")?.checked),
    };
    try {
      if (existing) {
        await api(`/api/llm/providers/${encodeURIComponent(existing.id)}`, {
          method: "PUT",
          body: JSON.stringify(payload),
        });
        toast(`Updated provider ${payload.name}`);
      } else {
        await api("/api/llm/providers", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        toast(`Added provider ${payload.name}`);
      }
      closeModal();
      await Promise.all([renderModelsView(), refreshLLMModels(), refreshStatus()]);
    } catch (err) {
      toast(err.message, "err");
    }
  });
}

function openModelModal(provider, existing = null) {
  const isAdmin = state.canManageAllLLMs;
  const scope = existing?.scope || "inherit";
  const groups = state.llmGroups || [];

  openModal(
    existing ? `Edit Model: ${existing.model_id}` : `Add Model to ${provider.name}`,
    `
    <form id="model-form">
      <div class="field">
        <label>Model ID</label>
        <input type="text" name="model_id" value="${esc(existing?.model_id || "")}" placeholder="${esc((PROVIDER_META[provider.provider_type] || PROVIDER_META.gemini).modelPlaceholder)}" required />
      </div>
      <div class="field">
        <label>Display Name (optional)</label>
        <input type="text" name="display_name" value="${esc(existing?.display_name || "")}" placeholder="Gemini 2.5 Pro" />
      </div>
      <div class="field">
        <label>Context Window Override (0 = provider default)</label>
        <input name="context_window" type="number" min="0" value="${esc(existing?.context_window ?? 0)}" />
      </div>
      ${
        isAdmin
          ? `
        <div class="field">
          <label>Model Visibility Scope</label>
          <select name="scope" id="model-scope-select">
            <option value="inherit" ${scope === "inherit" ? "selected" : ""}>Inherit from provider (${esc(provider.scope)})</option>
            <option value="global" ${scope === "global" ? "selected" : ""}>Global (publish to all users)</option>
            <option value="group" ${scope === "group" ? "selected" : ""}>Group (publish to specific group)</option>
            <option value="user" ${scope === "user" ? "selected" : ""}>Personal (only me)</option>
          </select>
        </div>
        <div class="field ${scope === "group" ? "" : "hidden"}" id="model-group-wrap">
          <label>Target Group</label>
          <select name="owner_group_id">
            <option value="">-- Select group --</option>
            ${groups
              .map(
                (g) =>
                  `<option value="${esc(g.id)}" ${existing?.owner_group_id === g.id ? "selected" : ""}>${esc(g.name)}</option>`
              )
              .join("")}
          </select>
        </div>
      `
          : `<input type="hidden" name="scope" value="inherit" />`
      }
      <div class="field field-check">
        <input type="checkbox" name="enabled" id="model-enabled" ${existing ? (existing.enabled ? "checked" : "") : "checked"} />
        <label for="model-enabled">Enabled</label>
      </div>
      <button class="btn primary full" type="submit">${existing ? "Save Model" : "Add Model"}</button>
    </form>
  `
  );

  const scopeSel = document.getElementById("model-scope-select");
  scopeSel?.addEventListener("change", () => {
    document.getElementById("model-group-wrap")?.classList.toggle("hidden", scopeSel.value !== "group");
  });

  document.getElementById("model-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const payload = {
      model_id: fd.get("model_id"),
      display_name: fd.get("display_name") || "",
      scope: fd.get("scope") || "inherit",
      owner_group_id: fd.get("owner_group_id") || null,
      context_window: Number(fd.get("context_window") || 0),
      enabled: document.getElementById("model-enabled").checked,
    };
    try {
      const base = `/api/llm/providers/${encodeURIComponent(provider.id)}/models`;
      if (existing) {
        await api(`${base}/${encodeURIComponent(existing.id)}`, {
          method: "PUT",
          body: JSON.stringify(payload),
        });
        toast(`Updated ${payload.model_id}`);
      } else {
        await api(base, { method: "POST", body: JSON.stringify(payload) });
        toast(`Added ${payload.model_id}`);
      }
      closeModal();
      await Promise.all([renderModelsView(), refreshLLMModels()]);
    } catch (err) {
      toast(err.message, "err");
    }
  });
}

async function openDiscoverModelsModal(provider) {
  openModal(
    `Discover Models: ${provider.name}`,
    `<div style="color:var(--text-secondary)">Querying ${esc(provider.name)} (${esc(provider.provider_type)}) for available models...</div>`
  );
  try {
    const res = await api(`/api/llm/providers/${encodeURIComponent(provider.id)}/discover`, {
      method: "POST",
    });
    if (!res.reachable) {
      document.getElementById("modal-body").innerHTML = `
        <div style="color:var(--danger);margin-bottom:0.75rem;">Discovery failed: ${esc(res.error || "Unknown error")}</div>
        <p style="font-size:0.82rem;color:var(--text-secondary)">You can still add models manually using <strong>+ Add Model</strong>.</p>
      `;
      return;
    }
    const discovered = res.models || [];
    const existingIds = new Set((provider.models || []).map((m) => m.model_id));
    if (!discovered.length) {
      document.getElementById("modal-body").innerHTML = `<p style="color:var(--text-secondary)">No models returned by provider.</p>`;
      return;
    }

    const isAdmin = state.canManageAllLLMs;
    const groups = state.llmGroups || [];
    const hasNonRecommended = discovered.some((m) => m.recommended === false);
    const recommendedCount = discovered.filter(
      (m) => m.recommended !== false || existingIds.has(m.model_id)
    ).length;
    const categoryLabels = {
      alias: "Alias",
      recommended: "Recommended",
      stable: "Stable",
      older: "Older",
      preview: "Preview",
      "open-weight": "Open-Weight",
      specialized: "Specialized",
      other: "Other",
    };

    document.getElementById("modal-body").innerHTML = `
      <form id="discover-form">
        <div class="field">
          <input id="discover-filter" type="text" placeholder="Filter models (e.g. flash, pro, helium, 4)..." />
        </div>
        ${
          hasNonRecommended
            ? `
          <label class="discover-toggle">
            <input type="checkbox" id="discover-recommended-only" checked style="width:auto;" />
            <span>Recommended chat models only <span id="discover-count" class="discover-count">(${recommendedCount} of ${discovered.length})</span></span>
          </label>
        `
            : ""
        }
        ${
          isAdmin
            ? `
          <div class="field">
            <label>Scope for Selected Models</label>
            <select name="scope" id="discover-scope">
              <option value="inherit">Inherit from provider (${esc(provider.scope)})</option>
              <option value="global">Global (all users)</option>
              <option value="group">Group</option>
            </select>
          </div>
          <div class="field hidden" id="discover-group-wrap">
            <label>Target Group</label>
            <select name="owner_group_id">
              <option value="">-- Select group --</option>
              ${groups.map((g) => `<option value="${esc(g.id)}">${esc(g.name)}</option>`).join("")}
            </select>
          </div>
        `
            : `<input type="hidden" name="scope" value="inherit" />`
        }
        <div class="discover-list" id="discover-list">
          ${discovered
            .map((m) => {
              const isRec = m.recommended !== false || existingIds.has(m.model_id);
              const cat = m.category || "";
              const catLabel = categoryLabels[cat] || "";
              return `
            <label class="discover-row" data-recommended="${isRec ? "1" : "0"}" data-search="${esc((m.model_id + " " + (m.display_name || "") + " " + catLabel).toLowerCase())}">
              <span style="display:flex;align-items:center;gap:0.5rem;min-width:0;">
                <input type="checkbox" name="model" value="${esc(m.model_id)}" data-display="${esc(m.display_name || m.model_id)}" data-ctx="${esc(m.context_window || 0)}" ${existingIds.has(m.model_id) ? "checked" : ""} style="width:auto;" />
                <span class="mono">${esc(m.model_id)}</span>
                ${catLabel ? `<span class="discover-badge discover-badge-${esc(cat)}">${esc(catLabel)}</span>` : ""}
              </span>
              <span style="font-size:0.75rem;color:var(--text-muted);text-align:right;">${esc(m.display_name !== m.model_id ? m.display_name : "")}</span>
            </label>
          `;
            })
            .join("")}
        </div>
        <button class="btn primary full" type="submit" style="margin-top:0.85rem;">Add / Enable Selected Models</button>
      </form>
    `;

    const applyDiscoverFilters = () => {
      const q = (document.getElementById("discover-filter")?.value || "").trim().toLowerCase();
      const recOnly = Boolean(document.getElementById("discover-recommended-only")?.checked);
      let visibleCount = 0;
      document.querySelectorAll("#discover-list .discover-row").forEach((row) => {
        const matchesQuery = !q || row.dataset.search.includes(q);
        const matchesRec = !recOnly || row.dataset.recommended === "1";
        const visible = matchesQuery && matchesRec;
        row.classList.toggle("hidden", !visible);
        if (visible) visibleCount += 1;
      });
      const countEl = document.getElementById("discover-count");
      if (countEl) {
        countEl.textContent = `(${visibleCount} of ${discovered.length})`;
      }
    };

    document.getElementById("discover-filter")?.addEventListener("input", applyDiscoverFilters);
    document.getElementById("discover-recommended-only")?.addEventListener("change", applyDiscoverFilters);
    applyDiscoverFilters();

    const dScope = document.getElementById("discover-scope");
    dScope?.addEventListener("change", () => {
      document.getElementById("discover-group-wrap")?.classList.toggle("hidden", dScope.value !== "group");
    });

    document.getElementById("discover-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      const scope = fd.get("scope") || "inherit";
      const ownerGroupId = fd.get("owner_group_id") || null;
      const checked = Array.from(e.target.querySelectorAll('input[name="model"]:checked'));
      if (!checked.length) {
        toast("Select at least one model to add.", "err");
        return;
      }
      try {
        for (const cb of checked) {
          await api(`/api/llm/providers/${encodeURIComponent(provider.id)}/models`, {
            method: "POST",
            body: JSON.stringify({
              model_id: cb.value,
              display_name: cb.dataset.display || cb.value,
              scope,
              owner_group_id: ownerGroupId,
              context_window: Number(cb.dataset.ctx || 0),
              enabled: true,
            }),
          });
        }
        toast(`Saved ${checked.length} model(s) on ${provider.name}`);
        closeModal();
        await Promise.all([renderModelsView(), refreshLLMModels()]);
      } catch (err) {
        toast(err.message, "err");
      }
    });
  } catch (err) {
    document.getElementById("modal-body").innerHTML = `<div style="color:var(--danger)">${esc(err.message)}</div>`;
  }
}

document.addEventListener("DOMContentLoaded", () => {
  document.getElementById("brand-home-btn")?.addEventListener("click", () => {
    window.location.assign("/");
  });
  document.getElementById("auth-theme-toggle")?.addEventListener("click", openThemeModal);
  document.getElementById("theme-menu-btn")?.addEventListener("click", (e) => {
    e.stopPropagation();
    toggleDropdown("theme-menu-btn", "theme-menu-panel");
  });
  document.getElementById("user-menu-btn")?.addEventListener("click", (e) => {
    e.stopPropagation();
    toggleDropdown("user-menu-btn", "user-menu-panel");
  });
  document.getElementById("user-menu-profile")?.addEventListener("click", () => {
    closeAllDropdowns();
    openProfileModal();
  });
  document.getElementById("topbar-login-btn")?.addEventListener("click", showAuthScreen);

  // Sessions defaults to expanded; MCP Servers always starts collapsed by default
  applySessionsSidebarCollapse(localStorage.getItem("botler_sessions_collapsed") === "1");
  document.getElementById("sessions-collapse-btn")?.addEventListener("click", () => {
    const isCollapsed = document.getElementById("session-list")?.classList.contains("collapsed");
    applySessionsSidebarCollapse(!isCollapsed);
  });

  localStorage.removeItem("botler_mcp_collapsed");
  applyMcpSidebarCollapse(true, false);
  document.getElementById("mcp-collapse-btn")?.addEventListener("click", () => {
    const isCollapsed = document.getElementById("mcp-strip")?.classList.contains("collapsed");
    applyMcpSidebarCollapse(!isCollapsed, true);
  });

  document.addEventListener("click", (e) => {
    if (!e.target.closest(".dropdown")) closeAllDropdowns();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeAllDropdowns();
  });

  window.addEventListener("hashchange", () => {
    if (!state.user) return;
    const hashView = window.location.hash.replace(/^#\/?/, "").trim().toLowerCase();
    if (PAGE_PERMISSIONS[hashView] && hashView !== state.activeView) {
      switchView(hashView);
    }
  });

  document.getElementById("modal-close").addEventListener("click", closeModal);
  document.getElementById("modal-backdrop").addEventListener("click", (e) => {
    if (e.target.id === "modal-backdrop") closeModal();
  });

  document.getElementById("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = document.getElementById("login-error");
    errEl.classList.add("hidden");
    try {
      await api("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({
          identifier: document.getElementById("login-id").value.trim(),
          password: document.getElementById("login-pw").value,
        }),
      });
      await boot();
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  });

  document.getElementById("logout-btn").addEventListener("click", async () => {
    closeAllDropdowns();
    await api("/api/auth/logout", { method: "POST" });
    state.user = null;
    showAuthScreen();
  });

  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });

  document.querySelectorAll("#admin-tabs .tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => renderAdminTab(btn.dataset.tab));
  });

  document.getElementById("new-session-btn").addEventListener("click", () => {
    state.activeSessionId = null;
    switchView("chat");
    renderChatWelcome();
    refreshSessions();
  });

  const chatInput = document.getElementById("chat-input");
  chatInput.addEventListener("input", () => autoResizeChatInput(chatInput));
  chatInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.ctrlKey) {
      e.preventDefault();
      const start = chatInput.selectionStart ?? chatInput.value.length;
      const end = chatInput.selectionEnd ?? chatInput.value.length;
      chatInput.value = chatInput.value.slice(0, start) + "\n" + chatInput.value.slice(end);
      chatInput.setSelectionRange(start + 1, start + 1);
      autoResizeChatInput(chatInput);
    } else if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      document.getElementById("chat-form").requestSubmit();
    }
  });

  document.getElementById("chat-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = chatInput.value.trim();
    if (!text) return;
    chatInput.value = "";
    autoResizeChatInput(chatInput);
    await sendChatMessage(text);
  });

  document.getElementById("add-memory-btn").addEventListener("click", () => openMemoryModal());
  document.getElementById("memory-refresh-btn").addEventListener("click", () => renderMemoryView());
  document.getElementById("memory-scope-filter").addEventListener("change", () => renderMemoryView());
  document.getElementById("memory-search").addEventListener("keydown", (e) => {
    if (e.key === "Enter") renderMemoryView();
  });

  document.getElementById("add-provider-btn")?.addEventListener("click", () => openProviderModal(null));
  document.getElementById("providers-refresh-btn")?.addEventListener("click", () => renderModelsView());
  document.getElementById("provider-scope-filter")?.addEventListener("change", () => renderModelsView());
  document.getElementById("chat-model-select")?.addEventListener("change", (e) => {
    const val = e.target.value || "";
    const sep = val.indexOf("::");
    if (sep > 0) {
      setSelectedModel(val.slice(0, sep), val.slice(sep + 2));
      if (document.querySelector("#chat-container .welcome-panel")) renderChatWelcome();
    }
  });

  document.getElementById("admin-reload-mcp-btn").addEventListener("click", async () => {
    try {
      await api("/api/admin/mcp-servers/reload", { method: "POST" });
      toast("Botler runtime & MCP servers reloaded");
      await refreshStatus();
      if (state.activeAdminTab === "mcp") await renderAdminTab("mcp");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  boot();
});
