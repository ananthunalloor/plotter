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
    ["Sleep", "text-orange", "bg-orange"],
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

  // Red: an alarm. Orange: a notice (the motors are released, the position is lost).
  const BANNER = "flex shrink-0 flex-wrap items-center gap-2 border-b bg-child px-3 py-1.5 text-sm";

  function showBanner(d) {
    const inAlarm = d.connected && d.state.startsWith("Alarm");
    const hint = motorHint(d);
    $("banner").hidden = !(inAlarm || hint);
    if (!(inAlarm || hint)) return;
    // An alarm with a reason (ALARM:n) wins over the hint.
    const alarm = inAlarm && (d.alarm || !hint);
    $("banner-text").textContent = alarm
      ? d.alarm || "The machine is in Alarm. Click Home ($H), or Unlock ($X) if you must move it."
      : hint;
    $("banner").className = `${BANNER} ${alarm ? "border-danger text-danger" : "border-orange text-orange"}`;
  }

  // The text of the banner when the motors are released or the position is lost.
  // It tells the person what to do next.
  function motorHint(d) {
    if (!d.connected) return "";
    // A Nano has no home switches. Its Home ($H) after a release takes the corner as X0 Y0.
    const nano = /^grbl \d/i.test(d.board || "");
    if (d.motors === "off") {
      return "The motors are released. You can move the carriage by hand. " +
        (nano
          ? "Put the head in the X0 Y0 corner, then click Home ($H). Or click Unlock ($X) if you did not move it."
          : "Before the next job, click Home ($H). Or click Unlock ($X), put the head at your zero point and click Set Origin.");
    }
    if (d.position_lost) {
      return "The position is lost. Click Home ($H), or Unlock ($X) and Set Origin, before the next job.";
    }
    return "";
  }

  function show(d) {
    const [, textTone, dotTone] = toneOf(d.state);
    if (d.connected) showChip(`${d.state} - ${d.port}`, textTone, dotTone);
    else showChip("Board not connected", "text-danger", "bg-danger");

    $("sb-port").textContent = d.port ? d.port + (d.board ? " (" + d.board + ")" : "") : "none";
    $("sb-state").textContent = d.state;
    $("sb-state").className = textTone;
    const released = d.connected && d.motors === "off";
    $("sb-motors").textContent = d.connected ? (released ? "released" : "locked") : "-";
    $("sb-motors").className = released ? "text-orange" : "text-ink";
    const idle = $("idle-release");
    if (document.activeElement !== idle) idle.value = String(d.idle_release_s / 60);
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
