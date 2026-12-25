/* Calls to the server and the messages (toasts). */
(() => {
  const PI = (window.PI = window.PI || {});

  PI.toast = (message, kind = "info") => {
    const tones = {
      error: "border-danger text-danger",
      ok: "border-emerald text-emerald",
      info: "border-accent text-ink",
    };
    const el = document.createElement("div");
    el.className = `pointer-events-auto max-w-md rounded border bg-child px-3 py-2 text-sm shadow-lg ${tones[kind] || tones.info}`;
    el.textContent = message;
    document.getElementById("toasts").append(el);
    setTimeout(() => el.remove(), 4000);
  };

  // Send a request. Return the JSON answer. Throw an Error if the server says no.
  PI.request = async (url, { method = "POST", json, form } = {}) => {
    const options = { method };
    if (json !== undefined) {
      options.headers = { "Content-Type": "application/json" };
      options.body = JSON.stringify(json);
    }
    if (form) options.body = form;
    const res = await fetch(url, options);
    let data = {};
    try {
      data = await res.json();
    } catch (_) {
      /* The answer has no JSON. */
    }
    if (!res.ok) throw new Error(data.error || data.message || `${res.status} ${res.statusText}`);
    return data;
  };

  // These routes send data to the board (Pico or Arduino Nano).
  const NEEDS_PICO = new Set([
    "/cmd", "/start", "/trace", "/pause", "/resume",
    "/pen/up", "/pen/down", "/pen/change", "/pen/clean", "/release",
  ]);

  // The server answers 200 with "false" when it refuses. Show the reason.
  const REFUSED = {
    "/start": ["started", "Start refused: a job runs, or the board is not connected."],
    "/trace": ["traced", "Trace refused: a job runs, the board is not connected, or the file has no drawing lines."],
    "/pen/change": ["ok", "Pen change refused: the board is not connected."],
    "/pen/clean": ["ok", "Pen clean refused: a job runs, or the board is not connected."],
  };

  // Do an action of a button. Show a message if it fails.
  PI.action = async (url, json) => {
    const status = PI.status && PI.status.last;
    if (status && !status.connected) {
      if (NEEDS_PICO.has(url)) {
        PI.toast("The board is not connected.", "error");
        return null;
      }
      if (url === "/abort") PI.toast("The board is not connected. Abort is sent to the server only.", "info");
    }
    try {
      const data = await PI.request(url, { json });
      const refused = REFUSED[url];
      if (refused && data[refused[0]] === false) PI.toast(refused[1], "error");
      return data;
    } catch (err) {
      PI.toast(err.message, "error");
      return null;
    }
  };

  PI.cmd = (cmd) => PI.action("/cmd", { cmd });
})();
