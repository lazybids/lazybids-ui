// One dependency-free summary for HTMX and the React proof of concept.
class SessionOverview extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
  }

  connectedCallback() {
    if (this.hasAttribute("src")) this.start(this.getAttribute("src"));
  }

  disconnectedCallback() {
    this.job?.abort();
  }

  start(
    url,
    load = async (url, signal) => {
      const response = await fetch(url, { signal });
      if (!response.ok) throw Error();
      return response.json();
    },
  ) {
    this.url = url;
    this.load = load;
    this.show(0, 0);
  }

  async show(runIndex, offset) {
    const previous = this.shadowRoot.querySelector("input")?.value;
    this.job?.abort();
    const job = (this.job = new AbortController());
    const root = this.shadowRoot;
    root.textContent = "Reading preview…";
    try {
      const data = await this.load(this.url + "&offset=" + offset, job.signal);
      if (job.signal.aborted) return;
      this.render(data, runIndex, offset);
      if (previous !== undefined && this.lastRun === runIndex)
        this.seek(Number(previous));
      this.lastRun = runIndex;
    } catch {
      if (!job.signal.aborted) root.textContent = "Preview unavailable";
    }
  }

  seek(time) {
    const slider = this.shadowRoot.querySelector("input");
    if (!slider || time > Number(slider.max) || time < Number(slider.min))
      return false;
    if (time !== undefined) slider.value = time;
    slider.oninput();
    return true;
  }

  render(data, index, offset) {
    const root = this.shadowRoot;
    root.replaceChildren();
    if (!data.runs.length) return;
    const run = data.runs[index] ?? data.runs[0];
    if (!run.tracks.length && !run.bold.length && !run.events.length) {
      root.textContent =
        data.warnings.join(" · ") || "No timed data in this preview";
      if (data.runs.length === 1) return;
    }
    const annotations = run.annotations ?? [];
    const bold = run.bold[0];
    const end = Math.min(
      data.window,
      Math.max(
        1,
        ...run.tracks.map((t) => t.end),
        ...run.events.map((e) => e.start + e.duration),
        ...run.bold.map((b) => b.frames * b.tr),
      ),
    );
    const start = Math.min(
      0,
      ...run.tracks.map((t) => Math.max(-data.window, t.start)),
    );
    root.innerHTML = `
    <style>
    :host{display:block;min-width:0;margin:12px 0;font:14px/1.45 system-ui;color:#dfeafa}
    article{background:#102236;border:1px solid #26465a;border-radius:16px;padding:18px}
    header,footer,.row{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
    header{justify-content:space-between}strong{font-size:19px;color:white}
    select,button{color:#dfeafa;font:inherit;background:#20384e;border:1px solid #416079;border-radius:7px;max-width:100%;padding:5px 9px;cursor:pointer}
    small{color:#adc3d9;font-size:12px}output{color:#76e5cb;font-weight:600;font-variant-numeric:tabular-nums}
    .plot{position:relative;background:repeating-linear-gradient(90deg,#20384e 0 1px,transparent 1px 10%);cursor:crosshair;min-height:14px}
    .plot svg{display:block;width:100%;height:100%;overflow:hidden}
    .grid{margin:15px 0;display:grid;grid-template-columns:minmax(85px,21%) 1fr;gap:9px 12px;align-items:center}
    .label{word-break:break-word}input{width:100%;margin:0;accent-color:#69e3cb}
    .needle{position:absolute;background:white;top:0;bottom:0;width:2px;pointer-events:none}
    .legend{color:#ffcb86;margin:7px 0;overflow-wrap:anywhere}
    footer{margin-top:10px}button:disabled{opacity:.45;cursor:default}
    </style>
    <article>
      <header><strong>Session overview</strong><select aria-label="Recording"></select></header>
      <div class="legend"></div>
      <div class="grid"></div>
      <div class="row"><output></output><span class="active"></span></div>
      <details hidden><summary>Across the recording · sampled peak-to-peak</summary><small>Up to 16 short samples per EDF channel. Gaps between samples are unobserved.</small></details>
      <footer><small class="note"></small></footer>
    </article>`;
    const get = (s) => root.querySelector(s);
    data.runs.forEach((v, i) => get("select").add(new Option(v.name, i)));
    get("select").selectedIndex = index;
    get("select").onchange = (e) => this.show(Number(e.target.value), 0);
    const summary = [start.toFixed(1) + " – " + end.toFixed(1) + " s"];
    if (run.events.length)
      summary.push(run.events.length + " BIDS events shown");
    if (annotations.length)
      summary.push(annotations.length + " EDF+ annotations shown");
    if (bold) summary.push(bold.frames + " volumes · TR " + bold.tr + " s");
    if (run.channels)
      summary.push(
        "EDF " +
          (offset + 1) +
          "–" +
          Math.min(offset + 4, run.channels) +
          " of " +
          run.channels +
          " · " +
          Math.round(run.seconds) +
          " s recorded",
      );
    get(".legend").textContent = summary.join("   /   ");
    const grid = get(".grid");
    const scale = (t) => (t - start) / (end - start);
    const slider = document.createElement("input");
    slider.type = "range";
    slider.min = start;
    slider.max = Math.max(start, end - 0.000001);
    slider.step = "any";
    slider.value = 0;
    slider.setAttribute("aria-label", "Time in seconds");
    const add = (name, detail, markup, height) => {
      const label = document.createElement("div");
      label.className = "label";
      label.textContent = name;
      const small = document.createElement("small");
      small.textContent = detail;
      label.append(document.createElement("br"), small);
      const plot = document.createElement("div");
      plot.className = "plot";
      plot.style.height = height + "px";
      // Only numeric SVG coordinates and fixed palette values enter this markup.
      plot.innerHTML =
        '<svg viewBox="0 0 1000 100" preserveAspectRatio="none">' +
        markup +
        '</svg><div class="needle"></div>';
      plot.onclick = (e) => {
        slider.value =
          start +
          ((end - start) * (e.clientX - plot.getBoundingClientRect().left)) /
            plot.clientWidth;
        slider.oninput();
      };
      grid.append(label, plot);
    };
    function markers(name, events, colors) {
      if (!events.length) return;
      const labels = [...new Set(events.map((e) => e.label))];
      const shapes = events.map((e) => {
        const x = 1000 * scale(e.start);
        const color = colors[labels.indexOf(e.label) % colors.length];
        if (!e.duration)
          return `<line x1="${x}" x2="${x}" y2="100" stroke="${color}" vector-effect="non-scaling-stroke"/>`;
        return `<rect x="${x}" width="${(1000 * e.duration) / (end - start)}" height="95" fill="${color}"/>`;
      });
      add(name, "onset", shapes.join(""), 24);
    }
    markers("Events", run.events, ["#ffbf77"]);
    markers("EDF+", annotations, ["#80baff", "#ffbf77", "#eab3ff"]);
    if (bold)
      add(
        "BOLD",
        "frames",
        Array.from(
          { length: Math.min(240, bold.frames, Math.ceil(end / bold.tr)) },
          (_, i) =>
            `<rect x="${1000 * scale(i * bold.tr)}" width="${Math.max(1, (1000 * bold.tr) / (end - start) - 2)}" height="90" fill="#a896ff"/>`,
        ).join(""),
        18,
      );
    run.tracks.forEach((trace, i) => {
      const min = Math.min(...trace.low),
        max = Math.max(...trace.high);
      const y = (v) => (max === min ? 50 : 92 - (84 * (v - min)) / (max - min));
      let path = "";
      trace.low.forEach((lo, j) => {
        const x =
          1000 *
          scale(
            trace.start + (j * (trace.end - trace.start)) / trace.low.length,
          );
        path += (j ? "L" : "M") + x + "," + y(lo) + "V" + y(trace.high[j]);
      });
      if (trace.spread) {
        const details = get("details");
        details.hidden = false;
        const row = document.createElement("div");
        row.style.cssText = "display:flex;align-items:end;gap:3px;margin:6px 0";
        const key = document.createElement("span");
        key.textContent = trace.label;
        key.style.width = "22%";
        row.append(key);
        const peak = Math.max(...trace.spread) || 1;
        for (const value of trace.spread) {
          const bar = document.createElement("span");
          bar.style.cssText =
            "flex:1;background:#65dccc;height:" +
            (2 + (value * 28) / peak) +
            "px";
          bar.title = value + " " + trace.unit;
          row.append(bar);
        }
        details.append(row);
      }
      add(
        trace.label,
        Number(trace.rate.toFixed(2)) +
          " Hz · " +
          Number((max - min).toPrecision(3)) +
          " " +
          trace.unit +
          " pp",
        `<path d="${path}" fill="none" stroke="${["#61e4c4", "#80baff", "#eab3ff"][i % 3]}" stroke-width="1.5" vector-effect="non-scaling-stroke"/>`,
        54,
      );
    });
    grid.append(document.createTextNode("Time"), slider);
    slider.oninput = () => {
      const time = Number(slider.value);
      root
        .querySelectorAll(".needle")
        .forEach((n) => (n.style.left = scale(time) * 100 + "%"));
      get("output").textContent = time.toFixed(3) + " s";
      const active = [...run.events, ...annotations]
        .filter((e) =>
          e.duration
            ? time >= e.start && time < e.start + e.duration
            : time === e.start,
        )
        .map((e) => e.label);
      const frame = bold ? Math.floor(time / bold.tr) : -1;
      if (frame >= 0 && frame < bold.frames)
        active.unshift("Volume " + (frame + 1));
      get(".active").textContent = active.join(" · ");
      this.dispatchEvent(
        new CustomEvent("lb-time", {
          bubbles: true,
          detail: { time, volumes: run.bold },
        }),
      );
    };
    slider.oninput();
    get(".note").textContent = [
      "Preview · First 30 s at most · Peak-to-peak (pp) · Each row scaled separately",
      ...data.warnings,
    ].join(" · ");
    if (run.channels > 4) {
      for (const [label, next] of [
        ["Previous", offset - 4],
        ["Next", offset + 4],
      ]) {
        const button = document.createElement("button");
        button.textContent = label + " channels";
        button.disabled = next < 0 || next >= run.channels;
        button.onclick = () => this.show(index, next);
        get("footer").append(button);
      }
    }
  }
}
customElements.define("lb-overview", SessionOverview);
