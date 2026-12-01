"use strict";
let token = "";
const el = id => document.getElementById(id);
const number = value => Number.isSafeInteger(value) && value >= 0 ? value : 0;
async function load() {
  el("error").textContent = "";
  el("login-error").textContent = "";
  try {
    const response = await fetch("/api/metrics", { headers: { Authorization: `Bearer ${token}` }, cache: "no-store", credentials: "omit" });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.error || (response.status === 401 ? "Khóa quản trị không đúng." : "Không thể tải số liệu. Hãy thử lại."));
    }
    const data = await response.json();
    const daily = Array.isArray(data.daily) ? data.daily : [];
    const today = new Date().toISOString().slice(0, 10);
    const current = daily.find(row => row.day === today) || {};
    for (const field of ["visits", "transcribe", "minutes", "report"]) el(field).textContent = number(current[field]).toLocaleString("vi-VN");
    for (const [id, field] of [["active", "activeSessions"], ["running", "running"], ["queued", "queued"]]) el(id).textContent = number(data[field]).toLocaleString("vi-VN");
    const rows = el("rows"); rows.replaceChildren();
    for (const day of daily) {
      const row = document.createElement("tr");
      for (const value of [day.day, ...["visits", "transcribe", "minutes", "report", "completed", "failed"].map(field => number(day[field]).toLocaleString("vi-VN"))]) {
        const cell = document.createElement("td"); cell.textContent = String(value); row.append(cell);
      }
      rows.append(row);
    }
    const chart = el("chart"); chart.replaceChildren();
    const recent = daily.slice(0, 7).reverse();
    const max = Math.max(1, ...recent.map(row => number(row.visits)));
    for (const day of recent) {
      const item = document.createElement("div"); item.className = "bar-row";
      const label = document.createElement("span"); label.textContent = day.day.slice(5);
      const track = document.createElement("progress"); track.className = "bar-track"; track.max = max; track.value = number(day.visits);
      const count = document.createElement("strong"); count.textContent = number(day.visits).toLocaleString("vi-VN");
      item.append(label, track, count); chart.append(item);
    }
    el("empty").hidden = daily.length > 0;
    el("updated").textContent = `Cập nhật ${new Date().toLocaleTimeString("vi-VN")}`;
    el("login").hidden = true; el("dashboard").hidden = false; el("refresh").hidden = false; el("lock").hidden = false;
  } catch (error) {
    (el("dashboard").hidden ? el("login-error") : el("error")).textContent = error.message || "Không thể kết nối máy chủ.";
  }
}
el("login-form").addEventListener("submit", event => { event.preventDefault(); token = el("token").value; el("token").value = ""; void load(); });
el("refresh").addEventListener("click", () => void load());
el("lock").addEventListener("click", () => { token = ""; el("dashboard").hidden = true; el("login").hidden = false; el("refresh").hidden = true; el("lock").hidden = true; el("token").focus(); });
