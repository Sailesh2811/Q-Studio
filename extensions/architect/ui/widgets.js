// Drawing helpers shared by the views: a matrix heat map, a Bloch sphere and a probability chart.
// They draw what the service computed; they compute nothing but projections and phases for display.
(function () {
  const { svg, el } = A;
  const fx = (v, d = 3) => (Math.abs(v) < 5e-10 ? "0" : String(Math.round(v * 10 ** d) / 10 ** d));
  const cplx = (z) => (Math.abs(z[1]) < 5e-10 ? fx(z[0]) : Math.abs(z[0]) < 5e-10 ? `${fx(z[1])}i` : `${fx(z[0])}${z[1] < 0 ? "-" : "+"}${fx(Math.abs(z[1]))}i`);
  A.cplx = cplx;

  // A matrix of [re, im] pairs: opacity is the magnitude, the little line points along the phase (right = real positive).
  A.heat = (m, opts = {}) => {
    const n = m.length;
    const cell = opts.cell || (n <= 4 ? 40 : n <= 8 ? 30 : 22);
    const pad = 26;
    const s = svg("svg", { width: pad + n * cell + 4, height: pad + n * cell + 4, role: "img", "aria-label": opts.label || "matrix heat map" });
    const bits = Math.round(Math.log2(n));
    const name = (i) => i.toString(2).padStart(bits, "0");
    for (let i = 0; i < n; i++) {
      if (cell >= 22) {
        s.append(svg("text", { x: pad + i * cell + cell / 2, y: pad - 8, "text-anchor": "middle", class: "hlabel" }, name(i)));
        s.append(svg("text", { x: pad - 4, y: pad + i * cell + cell / 2 + 4, "text-anchor": "end", class: "hlabel" }, name(i)));
      }
    }
    for (let i = 0; i < n; i++) {
      for (let j = 0; j < n; j++) {
        const z = m[i][j];
        const mag = Math.hypot(z[0], z[1]);
        const x = pad + j * cell, y = pad + i * cell;
        const g = svg("g", {});
        g.append(svg("rect", { x, y, width: cell - 2, height: cell - 2, class: "hcell", rx: 3 }), svg("rect", { x, y, width: cell - 2, height: cell - 2, class: "hfill", rx: 3, opacity: Math.min(1, mag) }));
        if (mag > 1e-9) {
          const a = Math.atan2(z[1], z[0]);
          const cx = x + (cell - 2) / 2, cy = y + (cell - 2) / 2, r = (cell - 2) / 2 - 4;
          g.append(svg("line", { class: "hphase", x1: cx, y1: cy, x2: cx + r * Math.cos(a), y2: cy - r * Math.sin(a) }));
        }
        g.append(svg("title", {}, `[${name(i)}, ${name(j)}] = ${cplx(z)}  (magnitude ${fx(mag, 4)}, phase ${fx((Math.atan2(z[1], z[0]) * 180) / Math.PI, 1)}°)`));
        s.append(g);
      }
    }
    return s;
  };

  // A Bloch sphere drawn with a fixed view (rotated about the z axis and tilted), so x, y and z read as 3D.
  A.bloch = (v, title) => {
    const R = 52, cx = 70, cy = 66, yaw = -0.6, pitch = 0.35;
    const P = ([x, y, z]) => {
      const a = x * Math.cos(yaw) - y * Math.sin(yaw);
      const d = x * Math.sin(yaw) + y * Math.cos(yaw);
      return [cx + R * a, cy - R * (z * Math.cos(pitch) + d * Math.sin(pitch))];
    };
    const s = svg("svg", { width: 140, height: 150, role: "img", "aria-label": `${title}: x ${fx(v[0])}, y ${fx(v[1])}, z ${fx(v[2])}` });
    s.append(svg("circle", { cx, cy, r: R, class: "bshell" }));
    const ring = (f) => {
      const pts = [];
      for (let t = 0; t <= 64; t++) pts.push(P(f((2 * Math.PI * t) / 64)).join(","));
      return svg("polyline", { points: pts.join(" "), class: "bring", fill: "none" });
    };
    s.append(ring((t) => [Math.cos(t), Math.sin(t), 0]), ring((t) => [Math.cos(t), 0, Math.sin(t)]));
    for (const [lab, ax] of [["x", [1, 0, 0]], ["y", [0, 1, 0]], ["z", [0, 0, 1]]]) {
      const [x2, y2] = P(ax);
      s.append(svg("line", { x1: cx, y1: cy, x2, y2, class: "baxis" }), svg("text", { x: x2 + (x2 >= cx ? 4 : -10), y: y2 + 3, class: "hlabel" }, lab));
    }
    const [vx, vy] = P(v);
    s.append(svg("line", { x1: cx, y1: cy, x2: vx, y2: vy, class: "bvec" }), svg("circle", { cx: vx, cy: vy, r: 3.5, class: "bdot" }));
    s.append(svg("text", { x: cx, y: 144, "text-anchor": "middle", class: "hlabel" }, title));
    return s;
  };

  // Horizontal bars from a {label: probability} map.
  A.probs = (p, opts = {}) => {
    const items = Object.entries(p).sort((a, b) => (opts.byLabel ? (a[0] < b[0] ? -1 : 1) : b[1] - a[1])).slice(0, opts.limit || 32);
    const h = 18, w = 560, left = 90;
    const s = svg("svg", { viewBox: `0 0 ${w} ${items.length * h + 6}`, width: w, height: items.length * h + 6, role: "img", "aria-label": opts.label || "probabilities" });
    items.forEach(([k, v], i) => {
      const bw = v * (w - left - 90);
      s.append(svg("text", { x: left - 8, y: i * h + 13, "text-anchor": "end", class: "mono-t" }, k));
      s.append(svg("rect", { class: "bar", x: left, y: i * h + 3, width: Math.max(bw, v > 0 ? 1 : 0), height: h - 6, rx: 2 }));
      s.append(svg("text", { x: left + bw + 6, y: i * h + 13 }, fx(v, 4)));
    });
    return s;
  };

  A.kvTable = (rows) => el("dl", { class: "kv" }, rows.flatMap(([k, v]) => [el("dt", { text: k }), el("dd", {}, kit.fmt(v))]));
})();
