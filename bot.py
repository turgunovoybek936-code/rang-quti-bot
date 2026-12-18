async function sendWd() {
  $("wdMsg").textContent = "";
  const h = { "Content-Type": "application/json", "X-Init-Data": getTg().initData };
  const r = await fetch("/api/withdraw", {
    method: "POST",
    headers: h,
    body: JSON.stringify({ card: $("cardInput").value })
  });
  const d = await r.json();
  if (r.ok) {
    state.balance = d.balance;
    $("cardInput").value = "";
    $("wdMsg").textContent = "So'rov yuborildi: " + fmt(d.amount);
    renderUI();
  } else {
    $("wdMsg").textContent = d.detail || "Xatolik";
  }
}
function copyRef() {
  if (navigator.clipboard) navigator.clipboard.writeText(state.ref_link);
  $("toast").textContent = "Havola nusxalandi!";
}
function shareRef() {
  const base = "https:" + "/" + "/" + "t" + "." + "me/share/url?url=";
  getTg().openTelegramLink(base + encodeURIComponent(state.ref_link));
}
async function loadState() {
  try {
    const r = await fetch("/api/state", { headers: { "X-Init-Data": getTg().initData } });
    if (r.ok) {
      const p = state.level;
      state = await r.json();
      renderUI();
      if (state.level !== p) startLevel(state.level);
    }
  } catch (e) {}
}
window.onTgReady = function () {
  const t = getTg();
  t.ready();
  t.expand();
  loadState();
};
let th = "light";
try { th = localStorage.getItem("rq_theme") || "light"; } catch (e) {}
applyTheme(th);
renderUI();
startLevel(1);
loadState();
