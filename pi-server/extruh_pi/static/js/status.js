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

  // "12 min", "1 h 05 min"
  function duration(seconds) {
    const min = Math.max(1, Math.round(seconds / 60));
    return min < 60 ? `${min} min` : `${Math.floor(min / 60)} h ${String(min % 60).padStart(2, "0")} min`;
  }

  // The draw speed of the job that runs: "speed 80 %, max 3000 mm/min"
  function speedText(d) {
    return `speed ${d.speed} %` + (d.limit > 0 ? `, max ${d.limit} mm/min` : "");
  }

  // The clock time when the job ends. It uses the clock of this device, not the clock of
  // the Pi (a Pi Zero W has no real-time clock). A job that ends on another day gets a day.
  function finishTime(seconds, now = new Date()) {
    const end = new Date(now.getTime() + Math.max(0, seconds) * 1000);
    const clock = end.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    const days = Math.round((new Date(end).setHours(0, 0, 0, 0) - new Date(now).setHours(0, 0, 0, 0)) / 86400000);
    if (days <= 0) return clock;
    if (days === 1) return `tomorrow ${clock}`;
    return `${end.toLocaleDateString([], { weekday: "short" })} ${clock}`;
  }

  function showBanner(d) {
    const alarm = d.connected && d.state.startsWith("Alarm");
    $("banner").hidden = !alarm;
    if (alarm) {
      $("banner-text").textContent = d.alarm || "The machine is in Alarm. Click Home ($H), or Unlock ($X) if you must move it.";
    }
  }

  function show(d) {
    const [, textTone, dotTone] = toneOf(d.state);
    if (d.connected) showChip(`${d.state} - ${d.port}`, textTone, dotTone);
    else showChip("Board not connected", "text-danger", "bg-danger");

    $("sb-port").textContent = d.port ? d.port + (d.board ? " (" + d.board + ")" : "") : "none";
    $("sb-state").textContent = d.state;
    $("sb-state").className = textTone;
    $("sb-pos").textContent = `X${d.wpos[0].toFixed(3)} Y${d.wpos[1].toFixed(3)}`;
    $("sb-file").textContent = d.streaming && d.file ? d.file : d.selected || "none";
    $("sb-lines").textContent = `${d.sent}/${d.total}`;

    PI.job.setBusy(d.streaming);
    const pct = d.total > 0 ? (d.sent / d.total) * 100 : 0;
    $("progress-fill").style.width = `${pct}%`;
    let text = `Progress: ${pct.toFixed(1)}%${d.streaming ? ` (${d.sent}/${d.total})` : ""}`;
    if (d.streaming && (d.speed !== 100 || d.limit > 0)) text += ` - ${speedText(d)}`;
    if (d.streaming && d.paused) text = `Paused - ${text}`;
    else if (d.streaming && d.eta_s != null) text += ` - about ${duration(d.eta_s)} left, done at ${finishTime(d.eta_s)}`;
    $("progress-text").textContent = text;
    $("progress").setAttribute("aria-valuenow", pct.toFixed(0));

    showBanner(d);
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
