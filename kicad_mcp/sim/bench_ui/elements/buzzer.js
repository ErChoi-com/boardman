/* element {"kind":"buzzer","title":"Buzzer","group":"Displays","about":"Shows the tone it is driven with, and plays it when you turn its sound on.",
 "size":[4,3],"least":[3,2],
 "bind":{"drive":{"way":"out","takes":["number","level"],"label":"Drive"},"tone":{"way":"out","takes":["number"],"optional":true,"label":"Frequency"}},
 "props":{"own":{"type":"number","default":2700,"label":"Tone of a buzzer with its own, Hz"}},
 "fits":{"buzzer":10}} */
Bench.element("buzzer", {
  draw(body, me) {
    const { h, s, figure } = Bench, w = me.wire("drive"), tone = me.wire("tone");
    const waves = s("g", { fill: "none", stroke: "var(--hot)", "stroke-width": 3, "stroke-linecap": "round", opacity: 0 }, s("path", { d: "M64 36a20 20 0 0 1 0 28M74 28a32 32 0 0 1 0 44" }));
    const text = h("div", { class: "num", style: "font-weight:600" });
    let sound = null, gain = null, osc = null;
    const loud = h("button", { text: "Sound off", "aria-pressed": false, style: "border:0;border-radius:4px;background:var(--well);min-height:30px;padding:0 10px", onclick() {
      if (sound) { sound.close(); sound = null; loud.textContent = "Sound off"; loud.setAttribute("aria-pressed", false); return; }
      sound = new AudioContext(); gain = sound.createGain(); gain.gain.value = 0; osc = sound.createOscillator(); osc.type = "square"; osc.connect(gain).connect(sound.destination); osc.start();
      loud.textContent = "Sound on"; loud.setAttribute("aria-pressed", true); show();
    } });
    body.style.cssText = "align-items:center;gap:8px";
    body.append(s("svg", { viewBox: "10 14 80 72", style: "width:42%;height:100%" }, s("circle", { cx: 40, cy: 50, r: 26, fill: "#1d2224" }), s("circle", { cx: 40, cy: 50, r: 6, fill: "#6f7a78" }), waves), h("div", { style: "display:flex;flex-direction:column;gap:6px;align-items:flex-start" }, text, loud));
    function show() {
      const v = +me.last(w.to) || 0, f = tone ? me.last(tone.to) : null, hz = f > 0 ? f : me.props.own, on = v > 0 && me.running() && (f == null || f > 0 && v < (w.is.max || 1));
      waves.setAttribute("opacity", on ? 1 : 0); text.textContent = on ? figure(hz, "Hz") : "silent";
      if (sound) { osc.frequency.setTargetAtTime(Math.min(hz, 18000), sound.currentTime, .005); gain.gain.setTargetAtTime(on ? .06 : 0, sound.currentTime, .01); }
    }
    return { show, gone() { sound?.close(); } };
  },
});
