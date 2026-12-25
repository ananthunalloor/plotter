/* Buttons, tabs and the start of the page. */
(() => {
  const PI = (window.PI = window.PI || {});

  const TAB_ON = ["bg-accent", "text-white"];
  const TAB_OFF = ["bg-child", "text-dim", "hover:bg-frame", "hover:text-ink"];
  const STEP_ON = ["bg-accent", "text-white", "hover:bg-accent-hover"];
  const STEP_OFF = ["bg-frame", "text-ink", "hover:bg-accent"];
  const JOG_FEED = 3000;

  let jogStep = 10;

  function swap(el, off, on, isOn) {
    el.classList.remove(...(isOn ? off : on));
    el.classList.add(...(isOn ? on : off));
  }

  function selectTab(key) {
    for (const tab of document.querySelectorAll("[data-tab]")) {
      const isOn = tab.dataset.tab === key;
      tab.setAttribute("aria-selected", String(isOn));
      swap(tab, TAB_OFF, TAB_ON, isOn);
    }
    for (const panel of document.querySelectorAll("[data-tab-panel]")) {
      panel.hidden = panel.dataset.tabPanel !== key;
    }
  }

  function selectStep(button) {
    jogStep = Number(button.dataset.step);
    for (const b of document.querySelectorAll("[data-step]")) swap(b, STEP_OFF, STEP_ON, b === button);
  }

  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
    // A page on plain http has no clipboard API. Use the old way.
    const area = document.createElement("textarea");
    area.value = text;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.append(area);
    area.select();
    const ok = document.execCommand("copy");
    area.remove();
    return ok ? Promise.resolve() : Promise.reject(new Error("copy failed"));
  }

  document.addEventListener("click", (event) => {
    const el = event.target.closest("[data-post],[data-cmd],[data-jog],[data-step],[data-tab]");
    if (!el) return;
    const d = el.dataset;
    if (d.post === "/start") {
      try {
        PI.action(d.post, PI.job.options());
      } catch (err) {
        PI.toast(err.message, "error");
      }
    } else if (d.post === "/release") {
      PI.action(d.post).then((data) => data && PI.toast(data.message, "ok"));
    } else if (d.post) {
      PI.action(d.post);
    } else if (d.cmd) {
      PI.cmd(d.cmd);
    } else if (d.jog) {
      const [dx, dy] = d.jog.split(",").map(Number);
      PI.cmd(`$J=G91 X${dx * jogStep} Y${dy * jogStep} F${JOG_FEED}`);
    } else if (d.step) {
      selectStep(el);
    } else if (d.tab) {
      selectTab(d.tab);
    }
  });

  document.getElementById("upload-btn").addEventListener("click", () => PI.files.upload());

  // The idle time before the motors release. The page shows minutes, the server takes seconds.
  document.getElementById("idle-release").addEventListener("change", async (event) => {
    const text = event.target.value.trim();
    const minutes = text === "" ? NaN : Number(text);
    if (!Number.isFinite(minutes) || minutes < 0) {
      PI.toast("Enter the idle time in minutes. 0 = never.", "error");
      return;
    }
    const data = await PI.action("/release/auto", { seconds: Math.round(minutes * 60) });
    if (data) {
      PI.toast(
        data.seconds ? `The motors release after ${minutes} min without a command.` : "Auto release is off.",
        "ok"
      );
    }
  });

  document.getElementById("cmd-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const input = document.getElementById("cmd-input");
    const cmd = input.value.trim();
    if (!cmd) return;
    PI.cmd(cmd);
    input.value = "";
  });

  document.getElementById("copy-log").addEventListener("click", () => {
    copyText(PI.status.logText()).then(
      () => PI.toast("Log copied.", "ok"),
      () => PI.toast("Could not copy the log.", "error")
    );
  });

  for (const name of ["grid", "travels", "bounds"]) {
    document.getElementById(`opt-${name}`).addEventListener("change", (event) => {
      PI.viewport.setOption(name, event.target.checked);
    });
  }

  PI.viewport.init();
  PI.files.init();
  PI.status.start();
})();
