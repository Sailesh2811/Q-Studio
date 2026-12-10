// An interactive Bloch sphere (SVG). Drag to rotate, or use the two sliders / arrow keys. Draws the Bloch vector of
// one qubit's reduced state: a length of 1 is a pure single-qubit state, shorter means the qubit is entangled with
// the rest (or mixed). Simulator-only: a device does not give you this vector for a single run.
(function () {
  const NS = "http://www.w3.org/2000/svg";
  const s = (tag, attrs, ...kids) => {
    const n = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs || {})) n.setAttribute(k, String(v));
    for (const kid of kids.flat()) if (kid != null) n.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    return n;
  };
  const R = 90, C = 110;

  function blochSphere(host) {
    let yaw = 0.6, pitch = 0.35, vec = { x: 0, y: 0, z: 1, label: "q0" };
    const svg = s("svg", { viewBox: "0 0 220 232", width: 280, role: "img", tabindex: 0, "aria-label": "Bloch sphere, drag or use arrow keys to rotate" });
    const info = document.createElement("div");
    info.className = "legend";
    const sl = (label, min, max, get, set) => {
      const i = document.createElement("input");
      Object.assign(i, { type: "range", min, max, step: 0.01, value: get() });
      i.setAttribute("aria-label", label);
      i.addEventListener("input", () => { set(parseFloat(i.value)); draw(); });
      const l = document.createElement("label");
      l.textContent = label;
      l.append(i);
      return l;
    };
    const sliders = document.createElement("div");
    sliders.className = "sliders";
    const yawIn = sl("rotate", -3.14, 3.14, () => yaw, (v) => (yaw = v));
    const pitchIn = sl("tilt", -1.57, 1.57, () => pitch, (v) => (pitch = v));
    sliders.append(yawIn, pitchIn);
    host.append(svg, sliders, info);

    // screen position and depth of a Bloch-space point (x, y, z)
    const proj = (x, y, z) => {
      const x1 = x * Math.cos(yaw) - y * Math.sin(yaw);
      const y1 = x * Math.sin(yaw) + y * Math.cos(yaw);
      return { sx: C + R * x1, sy: C - R * (y1 * Math.sin(pitch) + z * Math.cos(pitch)), d: y1 * Math.cos(pitch) - z * Math.sin(pitch) };
    };
    const circle = (fn, cls) => {
      // split a great circle into the visible (front) and hidden (back) halves
      let front = "", back = "";
      const N = 90;
      let prevD = null;
      for (let i = 0; i <= N; i++) {
        const p = fn((2 * Math.PI * i) / N);
        const q = proj(...p);
        const isFront = q.d <= 0;
        const cmd = (isFront ? front : back).length === 0 || prevD !== isFront ? "M" : "L";
        if (isFront) front += `${cmd}${q.sx.toFixed(1)},${q.sy.toFixed(1)}`; else back += `${cmd}${q.sx.toFixed(1)},${q.sy.toFixed(1)}`;
        prevD = isFront;
      }
      return [s("path", { d: back, class: "bloch-back " + cls, fill: "none" }), s("path", { d: front, class: "bloch-front " + cls, fill: "none" })];
    };
    function draw() {
      svg.textContent = "";
      svg.append(s("circle", { cx: C, cy: C, r: R, class: "bloch-ball" }));
      svg.append(...circle((t) => [Math.cos(t), Math.sin(t), 0], "eq"), ...circle((t) => [Math.cos(t), 0, Math.sin(t)], "mer"), ...circle((t) => [0, Math.cos(t), Math.sin(t)], "mer"));
      const axes = [["|0⟩", 0, 0, 1], ["|1⟩", 0, 0, -1], ["|+⟩", 1, 0, 0], ["|−⟩", -1, 0, 0], ["|+i⟩", 0, 1, 0], ["|−i⟩", 0, -1, 0]];
      for (const [name, x, y, z] of axes) {
        const p = proj(x, y, z), o = proj(0, 0, 0);
        svg.append(s("line", { x1: o.sx, y1: o.sy, x2: p.sx, y2: p.sy, class: "axis" + (p.d > 0 ? " bloch-back" : "") }));
        svg.append(s("text", { x: p.sx + (p.sx >= C ? 4 : -4), y: p.sy + (p.sy >= C ? 11 : -3), "text-anchor": p.sx >= C ? "start" : "end", class: p.d > 0 ? "bloch-back" : "" }, name));
      }
      const t = proj(vec.x, vec.y, vec.z), o = proj(0, 0, 0);
      const len = Math.hypot(vec.x, vec.y, vec.z);
      svg.append(s("line", { x1: o.sx, y1: o.sy, x2: t.sx, y2: t.sy, class: "bloch-vec" }));
      svg.append(s("circle", { cx: t.sx, cy: t.sy, r: 4.5, class: "bloch-tip" }));
      svg.append(s("text", { x: 110, y: 226, "text-anchor": "middle" }, `${vec.label}: simulator-only`));
      info.textContent = `x ${vec.x.toFixed(3)} · y ${vec.y.toFixed(3)} · z ${vec.z.toFixed(3)} · length ${len.toFixed(3)}${len < 0.999 ? " (< 1: entangled with the other qubits, or mixed)" : " (pure)"}`;
      yawIn.querySelector("input").value = yaw;
      pitchIn.querySelector("input").value = pitch;
    }
    let drag = null;
    svg.addEventListener("pointerdown", (e) => { drag = { x: e.clientX, y: e.clientY, yaw, pitch }; svg.setPointerCapture(e.pointerId); });
    svg.addEventListener("pointermove", (e) => {
      if (!drag) return;
      yaw = drag.yaw + (e.clientX - drag.x) / 60;
      pitch = Math.max(-1.57, Math.min(1.57, drag.pitch + (e.clientY - drag.y) / 60));
      draw();
    });
    svg.addEventListener("pointerup", () => (drag = null));
    svg.addEventListener("keydown", (e) => {
      const k = { ArrowLeft: [-0.1, 0], ArrowRight: [0.1, 0], ArrowUp: [0, 0.1], ArrowDown: [0, -0.1] }[e.key];
      if (!k) return;
      e.preventDefault();
      yaw += k[0];
      pitch = Math.max(-1.57, Math.min(1.57, pitch + k[1]));
      draw();
    });
    draw();
    return { set(v) { vec = v; draw(); } };
  }
  window.blochSphere = blochSphere;
})();
