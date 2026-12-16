/* The 2D bed view: grid, toolpath of the selected file and the live pen position. */
(() => {
  const PI = (window.PI = window.PI || {});

  const BED = { w: 420, h: 297 };
  // The same colours as the desktop app (Midnight Slate).
  const COLOR = {
    paper: "#1c1f26",
    grid: "rgba(43, 51, 64, 0.85)",
    travel: "rgba(242, 166, 51, 0.30)",
    draw: "#3db8d1",
    bounds: "rgba(242, 166, 46, 0.80)",
    pen: "#59d97a",
  };

  const view = {
    segments: [],
    bounds: null,
    pen: [0, 0],
    options: { grid: true, travels: true, bounds: true },
  };

  let canvas = null;
  let ctx = null;
  let layer = null; // The bed without the pen. It is drawn again only when the data changes.
  let scale = 1; // Pixels of the canvas for 1 mm
  let dpr = 1;

  const px = (x) => x * scale;
  const py = (y) => (BED.h - y) * scale;

  function drawLayer() {
    layer.width = canvas.width;
    layer.height = canvas.height;
    const c = layer.getContext("2d");
    c.fillStyle = COLOR.paper;
    c.fillRect(0, 0, layer.width, layer.height);

    if (view.options.grid) {
      c.strokeStyle = COLOR.grid;
      c.lineWidth = dpr;
      c.beginPath();
      for (let x = 50; x < BED.w; x += 50) {
        c.moveTo(Math.round(px(x)) + 0.5, 0);
        c.lineTo(Math.round(px(x)) + 0.5, layer.height);
      }
      for (let y = 50; y < BED.h; y += 50) {
        c.moveTo(0, Math.round(py(y)) + 0.5);
        c.lineTo(layer.width, Math.round(py(y)) + 0.5);
      }
      c.stroke();
    }

    c.lineCap = "round";
    const stroke = (isDraw, style, width) => {
      c.strokeStyle = style;
      c.lineWidth = width;
      c.beginPath();
      for (const s of view.segments) {
        if (!!s[4] !== isDraw) continue;
        c.moveTo(px(s[0]), py(s[1]));
        c.lineTo(px(s[2]), py(s[3]));
      }
      c.stroke();
    };
    if (view.options.travels) stroke(false, COLOR.travel, Math.max(dpr, scale * 0.2));
    stroke(true, COLOR.draw, Math.max(1.25 * dpr, scale * 0.4));

    if (view.options.bounds && view.bounds) {
      const b = view.bounds;
      c.strokeStyle = COLOR.bounds;
      c.lineWidth = dpr;
      c.setLineDash([6 * dpr, 4 * dpr]);
      c.strokeRect(px(b.min_x), py(b.max_y), px(b.max_x - b.min_x), px(b.max_y - b.min_y));
      c.setLineDash([]);
    }
  }

  function draw() {
    if (!ctx) return;
    ctx.drawImage(layer, 0, 0);
    // The live pen: a cross with a ring
    const x = px(view.pen[0]);
    const y = py(view.pen[1]);
    const r = 7 * dpr;
    ctx.strokeStyle = COLOR.pen;
    ctx.lineWidth = 1.5 * dpr;
    ctx.beginPath();
    ctx.moveTo(x - r, y);
    ctx.lineTo(x + r, y);
    ctx.moveTo(x, y - r);
    ctx.lineTo(x, y + r);
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(x, y, r * 0.55, 0, Math.PI * 2);
    ctx.stroke();
  }

  // Make the canvas as large as possible in its box. The shape of the bed stays the same.
  function fit() {
    const box = canvas.parentElement;
    const maxW = box.clientWidth;
    const maxH = box.clientHeight;
    if (!maxW || !maxH) return;
    const cssScale = Math.min(maxW / BED.w, maxH / BED.h);
    dpr = window.devicePixelRatio || 1;
    canvas.style.width = `${BED.w * cssScale}px`;
    canvas.style.height = `${BED.h * cssScale}px`;
    canvas.width = Math.round(BED.w * cssScale * dpr);
    canvas.height = Math.round(BED.h * cssScale * dpr);
    scale = canvas.width / BED.w;
    drawLayer();
    draw();
  }

  PI.viewport = {
    init() {
      canvas = document.getElementById("bed");
      ctx = canvas.getContext("2d");
      layer = document.createElement("canvas");
      new ResizeObserver(fit).observe(canvas.parentElement);
      fit();
    },
    setPreview(segments, bounds) {
      view.segments = segments || [];
      view.bounds = bounds || null;
      const label = document.getElementById("bounds-label");
      label.textContent = bounds
        ? `X ${bounds.min_x}..${bounds.max_x}  Y ${bounds.min_y}..${bounds.max_y} mm`
        : "";
      drawLayer();
      draw();
    },
    setPen(x, y) {
      if (view.pen[0] === x && view.pen[1] === y) return;
      view.pen = [x, y];
      draw();
    },
    setOption(name, value) {
      view.options[name] = value;
      drawLayer();
      draw();
    },
  };
})();
