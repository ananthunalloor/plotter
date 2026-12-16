/* The list of G-code files: upload, select, delete and the preview of the selected file. */
(() => {
  const PI = (window.PI = window.PI || {});

  let selected = null; // The selected file on the server, as this page knows it
  let ready = false;

  const listEl = () => document.getElementById("file-list");

  function makeRow(file, isSelected) {
    const li = document.createElement("li");
    li.className = `flex items-center gap-1 rounded border pr-1 ${
      isSelected ? "border-accent bg-header" : "border-transparent hover:bg-frame"
    }`;

    const pick = document.createElement("button");
    pick.type = "button";
    pick.className = "flex min-w-0 flex-1 items-center gap-2 px-2 py-1.5 text-left";
    pick.setAttribute("aria-pressed", String(isSelected));
    pick.title = `Select ${file.name}`;
    pick.addEventListener("click", () => PI.files.select(file.name));

    const dot = document.createElement("span");
    dot.className = `size-2.5 shrink-0 rounded-full border ${
      isSelected ? "border-orange bg-orange" : "border-dim"
    }`;
    const name = document.createElement("span");
    name.className = "truncate font-mono text-xs";
    name.textContent = file.name;
    const size = document.createElement("span");
    size.className = "shrink-0 text-xs text-dim";
    size.textContent = `${file.size_kb} KB`;
    pick.append(dot, name, size);

    const del = document.createElement("button");
    del.type = "button";
    del.className = "shrink-0 rounded bg-frame px-2 py-1 text-xs text-dim hover:bg-danger hover:text-edge";
    del.textContent = "Del";
    del.title = `Delete ${file.name}`;
    del.addEventListener("click", () => PI.files.remove(file.name));

    li.append(pick, del);
    return li;
  }

  function render(files) {
    const list = listEl();
    list.replaceChildren();
    if (!files.length) {
      const li = document.createElement("li");
      li.className = "px-2 py-1.5 text-xs text-dim";
      li.textContent = "No G-code files yet.";
      list.append(li);
      return;
    }
    for (const file of files) list.append(makeRow(file, file.name === selected));
  }

  async function loadPreview(name) {
    if (!name) {
      PI.viewport.setPreview([], null);
      return;
    }
    try {
      const data = await PI.request(`/preview?filename=${encodeURIComponent(name)}`, { method: "GET" });
      PI.viewport.setPreview(data.segments, data.bounds);
    } catch (err) {
      PI.toast(`Preview failed: ${err.message}`, "error");
    }
  }

  PI.files = {
    async init() {
      await this.refresh();
      await loadPreview(selected);
      ready = true;
    },

    async refresh() {
      try {
        const data = await PI.request("/files", { method: "GET" });
        selected = data.selected;
        render(data.files);
      } catch (err) {
        PI.toast(`Could not read the file list: ${err.message}`, "error");
      }
    },

    async select(name) {
      try {
        await PI.request("/select", { json: { filename: name } });
      } catch (err) {
        PI.toast(err.message, "error");
        await this.refresh();
        return;
      }
      await this.refresh();
      await loadPreview(name);
    },

    async remove(name) {
      if (!window.confirm(`Delete ${name} from the Pi?`)) return;
      const wasSelected = name === selected;
      try {
        await PI.request("/delete", { json: { filename: name } });
      } catch (err) {
        PI.toast(err.message, "error");
      }
      await this.refresh();
      if (wasSelected) await loadPreview(selected);
    },

    async upload() {
      const input = document.getElementById("file-input");
      const file = input.files[0];
      if (!file) {
        PI.toast("Choose a .gcode file first.", "error");
        return;
      }
      const form = new FormData();
      form.append("file", file);
      try {
        const data = await PI.request("/upload", { form });
        input.value = "";
        PI.toast(data.message, "ok");
        await this.refresh();
        await loadPreview(data.filename);
      } catch (err) {
        PI.toast(`Upload failed: ${err.message}`, "error");
      }
    },

    // The status poll calls this. Another client (the desktop app) can change the selected file.
    async sync(serverSelected) {
      if (!ready || (serverSelected || null) === (selected || null)) return;
      await this.refresh();
      await loadPreview(selected);
    },
  };
})();
