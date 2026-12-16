/* The status poll: the connection, the position, the progress and the console log. */
(() => {
  const PI = (window.PI = window.PI || {});
  const $ = (id) => document.getElementById(id);

  // [start of the grbl state, text colour, dot colour]
  const TONES = [
    ["Idle", "text-emerald", "bg-emerald"],
    ["Run", "text-accent-hover", "bg-accent-hover"],
    ["Jog", "text-accent-hover", "bg-accent-hover"],
    ["Hold", "text-orange", "bg-orange"],
    ["Door", "text-orange", "bg-orange"],
    ["Alarm", "text-danger", "bg-danger"],
    ["Disconnected", "text-danger", "bg-danger"],
  ];
  const toneOf = (state) => TONES.find(([name]) => state.startsWith(name)) || ["", "text-ink", "bg-dim"];

  let lastLog = null;

  function showChip(text, textTone, dotTone) {
    $("conn-text").textContent = text;
    $("conn-text").className = `truncate ${textTone}`;
    $("conn-dot").className = `size-2 shrink-0 rounded-full ${dotTone}`;
  }

  function showLog(lines) {
    const text = lines.join("\n");
    if (text === lastLog) return;
    lastLog = text;
    const el = $("log");
    const atBottom = el.scrollTop + el.clientHeight >= el.scrollHeight - 24;
    el.replaceChildren(
      ...lines.map((line) => {
        const div = document.createElement("div");
        let tone = "text-ink";
        if (/error|alarm|emergency|lost|failed/i.test(line)) tone = "text-danger";
        else if (/\[WARN\]|pause/i.test(line)) tone = "text-orange";
        else if (/TX:/.test(line)) tone = "text-dim";
        div.className = `whitespace-pre-wrap break-words ${tone}`;
        div.textContent = line;
        return div;
      })
    );
    if (atBottom) el.scrollTop = el.scrollHeight;
  }

  function show(d) {
    const [, textTone, dotTone] = toneOf(d.state);
    if (d.connected) showChip(`${d.state} - ${d.port}`, textTone, dotTone);
    else showChip("Pico not connected", "text-danger", "bg-danger");

    $("sb-port").textContent = d.port || "none";
    $("sb-state").textContent = d.state;
    $("sb-state").className = textTone;
    $("sb-pos").textContent = `X${d.wpos[0].toFixed(3)} Y${d.wpos[1].toFixed(3)}`;
    $("sb-file").textContent = d.streaming && d.file ? d.file : d.selected || "none";
    $("sb-lines").textContent = `${d.sent}/${d.total}`;

    const pct = d.total > 0 ? (d.sent / d.total) * 100 : 0;
    $("progress-fill").style.width = `${pct}%`;
    $("progress-text").textContent = `Progress: ${pct.toFixed(1)}%${d.streaming ? ` (${d.sent}/${d.total})` : ""}`;
    $("progress").setAttribute("aria-valuenow", pct.toFixed(0));

    PI.viewport.setPen(d.wpos[0], d.wpos[1]);
    showLog(d.logs);
    PI.files.sync(d.selected);
  }

  PI.status = {
    last: null,

    start() {
      const poll = async () => {
        try {
          const d = await PI.request("/status", { method: "GET" });
          this.last = d;
          show(d);
        } catch (_) {
          this.last = null;
          showChip("Server offline", "text-danger", "bg-danger");
        } finally {
          setTimeout(poll, document.hidden ? 3000 : 500);
        }
      };
      poll();
    },

    logText() {
      return this.last ? this.last.logs.join("\n") : "";
    },
  };
})();
