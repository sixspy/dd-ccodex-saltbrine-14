/**
 * 盐田晒卤结晶台 — 前端共用脚本（Vue3 CDN + 原生 DOM）
 */
(function () {
  const TOKEN_KEY = "saltbrine_session_token";
  const USER_KEY = "saltbrine_session_user";

  function getToken() {
    return localStorage.getItem(TOKEN_KEY) || "";
  }

  function setSession(token, profile) {
    localStorage.setItem(TOKEN_KEY, token);
    localStorage.setItem(USER_KEY, JSON.stringify(profile || {}));
  }

  function clearSession() {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(USER_KEY);
  }

  function getUser() {
    try {
      return JSON.parse(localStorage.getItem(USER_KEY) || "{}");
    } catch (_e) {
      return {};
    }
  }

  async function api(path, options) {
    const opts = Object.assign({ headers: {} }, options || {});
    const token = getToken();
    if (token) {
      opts.headers["X-Saltbrine-Token"] = token;
    }
    if (opts.body && typeof opts.body === "object" && !(opts.body instanceof FormData)) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.body);
    }
    const res = await fetch(path, opts);
    let data = null;
    const ct = res.headers.get("content-type") || "";
    if (ct.includes("application/json")) {
      data = await res.json();
    } else {
      data = { raw: await res.text() };
    }
    if (!res.ok) {
      const msg =
        (data && data.detail && (data.detail.message || data.detail)) ||
        (data && data.message) ||
        "请求失败";
      const err = new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
      err.status = res.status;
      err.payload = data;
      throw err;
    }
    return data;
  }

  function requireAuth(redirectLogin) {
    if (!getToken()) {
      if (redirectLogin !== false) {
        window.location.href = "/login";
      }
      return false;
    }
    return true;
  }

  function mountTopbar(active) {
    const el = document.getElementById("sb-topbar-mount");
    if (!el) return;
    const user = getUser();
    const links = [
      { href: "/index", label: "总览", key: "index" },
      { href: "/ponds", label: "纳潮池账", key: "ponds" },
      { href: "/evaporate", label: "蒸发卤度", key: "evaporate" },
      { href: "/seal", label: "卤度封存", key: "seal" },
      { href: "/crystal", label: "结晶分级", key: "crystal" },
      { href: "/mounds", label: "堆坨入库", key: "mounds" },
      { href: "/ship", label: "发运扣坨", key: "ship" },
      { href: "/stubs", label: "外置空桩", key: "stubs" },
    ];
    const nav = links
      .map(function (l) {
        const cls = l.key === active ? "sb-active" : "";
        return '<a class="' + cls + '" href="' + l.href + '">' + l.label + "</a>";
      })
      .join("");
    el.innerHTML =
      '<header class="sb-topbar">' +
      '<span class="sb-brand">盐田晒卤结晶台</span>' +
      '<nav class="sb-nav">' +
      nav +
      "</nav>" +
      '<div class="sb-user">' +
      (user.display_name || user.username || "未命名") +
      " · " +
      (user.role === "writer" ? "写权限" : "只读") +
      '<br><button type="button" class="sb-btn sb-btn-secondary" id="sb-logout-btn" style="margin-top:4px;padding:2px 8px;font-size:12px">退出</button>' +
      "</div>" +
      "</header>";
    const logout = document.getElementById("sb-logout-btn");
    if (logout) {
      logout.addEventListener("click", async function () {
        try {
          await api("/api/auth/logout", { method: "POST" });
        } catch (_e) {
          /* 忽略 */
        }
        clearSession();
        window.location.href = "/login";
      });
    }
  }

  function showAlert(containerId, message, isError) {
    const box = document.getElementById(containerId);
    if (!box) return;
    box.className = "sb-alert " + (isError ? "sb-alert-error" : "sb-alert-ok");
    box.textContent = message;
    box.classList.remove("sb-hidden");
  }

  function formatTon(v) {
    const n = Number(v);
    if (Number.isNaN(n)) return "—";
    return n.toFixed(2) + " 吨";
  }

  function renderTable(tbodyId, rows, columns) {
    const tb = document.getElementById(tbodyId);
    if (!tb) return;
    if (!rows || !rows.length) {
      tb.innerHTML = '<tr><td colspan="' + columns.length + '">暂无数据</td></tr>';
      return;
    }
    tb.innerHTML = rows
      .map(function (row) {
        const tds = columns
          .map(function (col) {
            let val = row[col.key];
            if (col.format) val = col.format(val, row);
            return "<td>" + (val == null ? "—" : val) + "</td>";
          })
          .join("");
        return "<tr>" + tds + "</tr>";
      })
      .join("");
  }

  async function pageIndex() {
    requireAuth();
    mountTopbar("index");
    const data = await api("/api/dashboard/summary");
    const meta = await api("/api/meta");
    document.getElementById("sb-meta-name").textContent = meta.name;
    document.getElementById("sb-meta-chain").textContent = meta.main_chain;
    document.getElementById("sb-stat-ponds").textContent = (data.ponds || []).length;
    document.getElementById("sb-stat-unsealed").textContent = data.unsealed_evap_count || 0;
    document.getElementById("sb-stat-yards").textContent = (data.yards || []).length;
    document.getElementById("sb-stat-ships").textContent = (data.recent_shipments || []).length;
    renderTable("sb-ship-tbody", data.recent_shipments, [
      { key: "ship_code" },
      { key: "consignee" },
      { key: "ship_ton", format: formatTon },
      { key: "shipped_at" },
    ]);
  }

  async function pageLogin() {
    const form = document.getElementById("sb-login-form");
    if (!form) return;
    form.addEventListener("submit", async function (ev) {
      ev.preventDefault();
      const fd = new FormData(form);
      try {
        const res = await api("/api/auth/login", {
          method: "POST",
          body: {
            username: fd.get("username"),
            password: fd.get("password"),
          },
        });
        setSession(res.token, {
          username: res.username,
          role: res.role,
          display_name: res.display_name,
        });
        window.location.href = "/index";
      } catch (err) {
        showAlert("sb-login-alert", err.message || "登录失败", true);
      }
    });
  }

  async function pagePonds() {
    requireAuth();
    mountTopbar("ponds");
    const list = await api("/api/tide/ledgers");
    renderTable("sb-tide-tbody", list.items, [
      { key: "pond_code" },
      { key: "tide_date" },
      { key: "inflow_cubic" },
      { key: "salinity_start" },
      { key: "salinity_end" },
      { key: "recorder" },
    ]);
    const user = getUser();
  const form = document.getElementById("sb-tide-form");
    if (form && user.role === "writer") {
      form.classList.remove("sb-hidden");
      form.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        const fd = new FormData(form);
        try {
          await api("/api/tide/ledgers", {
            method: "POST",
            body: {
              pond_code: fd.get("pond_code"),
              tide_date: fd.get("tide_date"),
              inflow_cubic: parseFloat(fd.get("inflow_cubic")),
              salinity_start: parseFloat(fd.get("salinity_start")),
              salinity_end: parseFloat(fd.get("salinity_end")),
              note: fd.get("note") || "",
            },
          });
          showAlert("sb-ponds-alert", "纳潮账已登记", false);
          pagePonds();
        } catch (err) {
          showAlert("sb-ponds-alert", err.message, true);
        }
      });
    }
  }

  async function pageEvaporate() {
    requireAuth();
    mountTopbar("evaporate");
    const list = await api("/api/evap/readings");
    renderTable("sb-evap-tbody", list.items, [
      { key: "pool_code" },
      { key: "sampled_at" },
      { key: "brix_value" },
      { key: "refract_source" },
      { key: "operator_name" },
    ]);
    const form = document.getElementById("sb-evap-form");
    const user = getUser();
    if (form && user.role === "writer") {
      form.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        const fd = new FormData(form);
        try {
          await api("/api/evap/readings/manual", {
            method: "POST",
            body: {
              pool_code: fd.get("pool_code"),
              brix_value: parseFloat(fd.get("brix_value")),
              surface_temp_c: parseFloat(fd.get("surface_temp_c")),
              tide_ledger_id: fd.get("tide_ledger_id")
                ? parseInt(fd.get("tide_ledger_id"), 10)
                : null,
            },
          });
          showAlert("sb-evap-alert", "卤度采集已保存", false);
          pageEvaporate();
        } catch (err) {
          showAlert("sb-evap-alert", err.message, true);
        }
      });
    }
  }

  async function pageSeal() {
    requireAuth();
    mountTopbar("seal");
    const sealed = await api("/api/seal/list");
    renderTable("sb-seal-tbody", sealed.items, [
      { key: "seal_code" },
      { key: "pool_code" },
      { key: "sealed_brix" },
      { key: "witness" },
      { key: "status" },
    ]);
    const unsealed = await api("/api/evap/unsealed");
    const tb = document.getElementById("sb-unsealed-tbody");
    const user = getUser();
    if (tb) {
      if (!unsealed.items || !unsealed.items.length) {
        tb.innerHTML = '<tr><td colspan="5">全部采集已封存</td></tr>';
      } else {
        tb.innerHTML = unsealed.items
          .map(function (row) {
            const btn =
              user.role === "writer"
                ? '<button type="button" class="sb-btn" data-seal-id="' +
                  row.id +
                  '">封存快照</button>'
                : "—";
            return (
              "<tr><td>" +
              row.id +
              "</td><td>" +
              row.pool_code +
              "</td><td>" +
              row.brix_value +
              "</td><td>" +
              row.sampled_at +
              "</td><td>" +
              btn +
              "</td></tr>"
            );
          })
          .join("");
      }
      tb.querySelectorAll("[data-seal-id]").forEach(function (btn) {
        btn.addEventListener("click", async function () {
          const id = parseInt(btn.getAttribute("data-seal-id"), 10);
          try {
            await api("/api/seal/create", {
              method: "POST",
              body: { evap_reading_id: id, witness: "" },
            });
            showAlert("sb-seal-alert", "快照已封存", false);
            pageSeal();
          } catch (err) {
            showAlert("sb-seal-alert", err.message, true);
          }
        });
      });
    }
  }

  async function pageCrystal() {
    requireAuth();
    mountTopbar("crystal");
    const certs = await api("/api/crystal/certs");
    renderTable("sb-cert-tbody", certs.items, [
      { key: "cert_code" },
      { key: "seal_code" },
      { key: "grade_class" },
      { key: "net_ton", format: formatTon },
      { key: "qualified", format: function (v) {
          return v ? "合格" : "不合格";
        } },
    ]);
    const form = document.getElementById("sb-grade-form");
    const user = getUser();
    if (form && user.role === "writer") {
      form.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        const fd = new FormData(form);
        try {
          await api("/api/crystal/issue", {
            method: "POST",
            body: {
              brine_seal_id: parseInt(fd.get("brine_seal_id"), 10),
              grade_class: fd.get("grade_class"),
              net_ton: parseFloat(fd.get("net_ton")),
              moisture_pct: parseFloat(fd.get("moisture_pct")),
            },
          });
          showAlert("sb-crystal-alert", "正式分级证已签发", false);
          pageCrystal();
        } catch (err) {
          showAlert("sb-crystal-alert", err.message, true);
        }
      });
    }
  }

  async function pageMounds() {
    requireAuth();
    mountTopbar("mounds");
    const mounds = await api("/api/mound/list");
    renderTable("sb-mound-tbody", mounds.items, [
      { key: "mound_code" },
      { key: "yard_slot" },
      { key: "cert_code" },
      { key: "stacked_ton", format: formatTon },
      { key: "remain_ton", format: formatTon },
      { key: "dual_shadow_ok", format: function (v, row) {
          return v ? "已校准" : "停秤待修（差 " + (row.shadow_drift_ton || 0) + " 吨）";
        } },
    ]);
    const form = document.getElementById("sb-mound-form");
    const user = getUser();
    if (form && user.role === "writer") {
      form.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        const fd = new FormData(form);
        try {
          await api("/api/mound/stack", {
            method: "POST",
            body: {
              grade_cert_id: parseInt(fd.get("grade_cert_id"), 10),
              yard_slot: fd.get("yard_slot"),
              stacked_ton: parseFloat(fd.get("stacked_ton")),
            },
          });
          showAlert("sb-mound-alert", "堆坨入库完成", false);
          pageMounds();
        } catch (err) {
          showAlert("sb-mound-alert", err.message, true);
        }
      });
    }
  }

  async function pageShip() {
    requireAuth();
    mountTopbar("ship");
    const ships = await api("/api/ship/list");
    renderTable("sb-ship-tbody", ships.items, [
      { key: "ship_code" },
      { key: "mound_code" },
      { key: "ship_ton", format: formatTon },
      { key: "remain_after", format: formatTon },
      { key: "consignee" },
      { key: "shipped_at" },
      { key: "dual_shadow_ok", format: function (v) {
          return v ? "一致" : "停秤待修";
        } },
    ]);
    // 木尺与廊柱刻度差超半斤：同窗亮停秤告警，不得假绿
    if ((ships.items || []).some(function (it) { return it.dual_shadow_ok === false; })) {
      showAlert("sb-ship-alert", "木尺与廊柱刻度差超半斤：已停秤报修，校准复秤前禁止出库", true);
    }
    const form = document.getElementById("sb-ship-form");
    const user = getUser();
    if (form && user.role === "writer") {
      form.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        const fd = new FormData(form);
        try {
          await api("/api/ship/dispatch", {
            method: "POST",
            body: {
              mound_id: parseInt(fd.get("mound_id"), 10),
              ship_ton: parseFloat(fd.get("ship_ton")),
              consignee: fd.get("consignee"),
            },
          });
          showAlert("sb-ship-alert", "发运扣坨已记账", false);
          pageShip();
        } catch (err) {
          showAlert("sb-ship-alert", err.message, true);
        }
      });
    }
  }

  async function pageStubs() {
    requireAuth();
    mountTopbar("stubs");
    async function refresh() {
      const r = await api("/api/stubs/refract/status");
      const h = await api("/api/stubs/humidity/status");
      document.getElementById("sb-refract-status").textContent = JSON.stringify(r, null, 2);
      document.getElementById("sb-humidity-status").textContent = JSON.stringify(h, null, 2);
    }
    await refresh();
    const user = getUser();
    if (user.role === "writer") {
      document.getElementById("sb-stub-actions").classList.remove("sb-hidden");
    }
    document.getElementById("sb-refract-connect").addEventListener("click", async function () {
      const cable = document.getElementById("sb-cable-id").value;
      await api("/api/stubs/refract/connect", { method: "POST", body: { cable_id: cable } });
      await refresh();
    });
    document.getElementById("sb-humidity-pair").addEventListener("click", async function () {
      const sn = document.getElementById("sb-sensor-sn").value;
      await api("/api/stubs/humidity/pair", { method: "POST", body: { sensor_sn: sn } });
      await refresh();
    });
  }

  /** 页面入口由 body[data-sb-page] 决定 */
  document.addEventListener("DOMContentLoaded", function () {
    const page = document.body.getAttribute("data-sb-page");
    const map = {
      login: pageLogin,
      index: pageIndex,
      ponds: pagePonds,
      evaporate: pageEvaporate,
      seal: pageSeal,
      crystal: pageCrystal,
      mounds: pageMounds,
      ship: pageShip,
      stubs: pageStubs,
    };
    if (page && map[page]) {
      map[page]().catch(function (err) {
        console.error(err);
        if (page !== "login") {
          showAlert("sb-global-alert", err.message || "加载失败", true);
        }
      });
    }
  });

  window.SaltbrineUI = {
    api: api,
    getToken: getToken,
    requireAuth: requireAuth,
    mountTopbar: mountTopbar,
    showAlert: showAlert,
    renderTable: renderTable,
  };
})();