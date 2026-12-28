class Volumes extends HTMLElement {
  views = new Map();

  connectedCallback() {
    this.parentView = this.closest("#main_view") || document;
    this.parentView.addEventListener("lb-time", this.syncTime);
    this.onclick = (e) => {
      if (e.target.matches("[data-open]")) this.open(e.target);
    };
    this.onchange = (e) => {
      if (e.target.matches("#multiplanar,#SyncToggle")) this.layout();
    };
  }

  disconnectedCallback() {
    this.parentView.removeEventListener("lb-time", this.syncTime);
    for (const view of this.views.values()) view.cleanup?.();
    this.views.clear();
  }

  syncTime = (event) => {
    this.clock = event.detail;
    for (const volume of this.clock.volumes) {
      const view = this.views.get(volume.name);
      if (!view) continue;
      const frame = Math.floor(this.clock.time / volume.tr);
      const canvas = document.getElementById(volume.name);
      const valid = frame >= 0 && frame < volume.frames;
      canvas.style.visibility = valid ? "visible" : "hidden";
      if (valid) {
        view.setFrame4D(view.volumes[0].id, frame);
        const card = canvas.closest("article");
        card.querySelector("[role=status]").textContent = "";
        card.querySelector("output").value = frame + 1;
        card.querySelector("[data-frame-slider]").value = frame;
      }
      canvas.dataset.frame = valid ? frame : "";
    }
  };

  layout() {
    const multi = this.querySelector("#multiplanar").checked;
    const sync = this.querySelector("#SyncToggle").checked;
    for (const [id, view] of this.views) {
      const others = sync
        ? [...this.views.values()].filter((v) => v !== view)
        : [];
      view.broadcastTo(others, { "2d": sync, "3d": sync });
      document.getElementById(id).parentElement.style.height = multi
        ? "480px"
        : "320px";
      view.setSliceType(
        multi ? view.sliceTypeMultiplanar : view.sliceTypeAxial,
      );
    }
  }

  async open(button) {
    const card = button.closest("article");
    const canvas = card.querySelector("canvas");
    const status = card.querySelector("[role=status]");
    button.disabled = true;
    button.nextElementSibling.hidden = false;
    try {
      const { Niivue } = await window.niivueLoaded;
      if (!this.isConnected) return;
      const view = new Niivue();
      view.opts.dragMode = view.dragModes.contrast;
      await view.attachTo(canvas.id);
      await view.loadVolumes([
        { url: canvas.dataset.volume, trustCalMinMax: true },
      ]);
      if (!this.isConnected) {
        view.cleanup();
        return;
      }
      this.views.set(canvas.id, view);
      this.layout();
      canvas.dataset.loaded = "true";
      button.hidden = true;
      const overview = this.parentView.querySelector("lb-overview");
      overview?.seek();
      const slider = card.querySelector("[data-frame-slider]");
      if (slider)
        slider.oninput = () => {
          const frame = Number(slider.value);
          const volume = this.clock?.volumes.find((v) => v.name === canvas.id);
          if (volume && overview?.seek(frame * volume.tr)) return;
          canvas.style.visibility = "visible";
          view.setFrame4D(view.volumes[0].id, frame);
          canvas.dataset.frame = frame;
          card.querySelector("output").value = frame + 1;
          status.textContent = "Frame outside the shared preview";
        };
      const layer = card.querySelector("[data-layer]");
      if (layer)
        this.layers(view, layer, card.querySelector("[data-opacity]"), status);
    } catch {
      status.textContent = "Volume unavailable";
      button.disabled = false;
    }
  }

  layers(view, select, opacity, status) {
    opacity.oninput = () => {
      if (view.volumes.length > 1)
        view.setOpacity(1, Number(opacity.value) / 100);
    };
    select.onchange = async () => {
      select.disabled = true;
      status.textContent = "";
      try {
        if (view.volumes.length > 1) view.removeVolumeByIndex(1);
        if (!select.value) return;
        const volume = await view.addVolumeFromUrl({
          url: select.value,
          name: select.selectedOptions[0].dataset.file,
          opacity: 0,
        });
        const labels = new Set();
        for (const value of volume.img) {
          labels.add(value);
          if (labels.size > 1024) throw Error();
        }
        const ids = [...labels].sort((a, b) => a - b);
        if (ids.some((i) => i < 0 || i > 65535 || !Number.isInteger(i)))
          throw Error();
        const palette = [
          [73, 226, 194],
          [255, 166, 66],
          [167, 139, 255],
          [240, 93, 131],
          [78, 171, 255],
        ];
        const colors = ids.map((i) => palette[(i + 4) % palette.length]);
        volume.setColormapLabel({
          I: ids,
          R: colors.map((c) => c[0]),
          G: colors.map((c) => c[1]),
          B: colors.map((c) => c[2]),
          A: ids.map((i) => (i ? 255 : 0)),
        });
        view.setInterpolation(true);
        view.updateGLVolume();
        opacity.oninput();
        status.textContent =
          ids.filter((i) => i !== 0).length + " labels · background 0";
      } catch {
        if (view.volumes.length > 1) view.removeVolumeByIndex(1);
        status.textContent = "Overlay unavailable";
        select.value = "";
      } finally {
        select.disabled = false;
      }
    };
  }
}
customElements.define("lb-volumes", Volumes);
