/* KhataMind guide: "Munim ji", a walking narrator who explains the page.
   He walks to each part, stands on top of it, points at it and explains it in plain words.
   Usage: KMGuide.init({ steps:[{ sel, title, text, action:{label, run}, before }], sections:{ id: stepIndex }, intro }) */
(function () {
  "use strict";
  const REDUCED = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const wait = (ms) => new Promise(r => setTimeout(r, REDUCED ? Math.min(ms, 30) : ms));

  const CSS = `
  .kmg-man{position:fixed;z-index:62;width:var(--kmg-w);height:var(--kmg-h);left:0;top:0;cursor:pointer;
    transition:left 1.25s cubic-bezier(.45,.05,.4,1),top 1.25s cubic-bezier(.45,.05,.4,1);filter:drop-shadow(0 10px 14px #0005)}
  .kmg-man.snap{transition:none}
  .kmg-man svg{width:100%;height:100%;overflow:visible;transition:transform .25s}
  .kmg-man.face-left svg{transform:scaleX(-1)}
  .kmg-man .bob{animation:kmg-breathe 3.2s ease-in-out infinite;transform-origin:60px 180px}
  .kmg-man.walking .bob{animation:kmg-bob .32s ease-in-out infinite alternate}
  .kmg-man.walking .legL{animation:kmg-leg .32s ease-in-out infinite alternate}
  .kmg-man.walking .legR{animation:kmg-leg .32s ease-in-out infinite alternate-reverse}
  .kmg-man .legL{transform-origin:52px 128px}.kmg-man .legR{transform-origin:68px 128px}
  .kmg-man .armR{transform-origin:82px 88px;transition:transform .5s cubic-bezier(.3,1.4,.5,1)}
  .kmg-man .armL{transform-origin:38px 88px}
  .kmg-man.walking .armL{animation:kmg-swing .32s ease-in-out infinite alternate}
  .kmg-man.walking .armR{animation:kmg-swing .32s ease-in-out infinite alternate-reverse}
  .kmg-man.pointing .armR{transform:rotate(-78deg)}
  .kmg-man.pointing.talking .armR{animation:kmg-gesture 1.4s ease-in-out infinite}
  .kmg-man.waving .armR{animation:kmg-wave .6s ease-in-out infinite alternate}
  .kmg-man .eye{animation:kmg-blink 4.6s infinite;transform-box:fill-box;transform-origin:center}
  .kmg-man.talking .mouth{animation:kmg-talk .16s ease-in-out infinite alternate;transform-box:fill-box;transform-origin:center}
  .kmg-man .head{transform-origin:60px 70px;transition:transform .4s}
  .kmg-man.talking .head{animation:kmg-nod 2.4s ease-in-out infinite}
  @keyframes kmg-breathe{50%{transform:translateY(-1.5px)}}
  @keyframes kmg-bob{from{transform:translateY(0)}to{transform:translateY(-4px)}}
  @keyframes kmg-leg{from{transform:rotate(-20deg)}to{transform:rotate(20deg)}}
  @keyframes kmg-swing{from{transform:rotate(-16deg)}to{transform:rotate(16deg)}}
  @keyframes kmg-gesture{0%,100%{transform:rotate(-78deg)}50%{transform:rotate(-66deg)}}
  @keyframes kmg-wave{from{transform:rotate(-150deg)}to{transform:rotate(-115deg)}}
  @keyframes kmg-blink{0%,93%,100%{transform:scaleY(1)}95%{transform:scaleY(.1)}}
  @keyframes kmg-talk{from{transform:scaleY(.6)}to{transform:scaleY(2.4)}}
  @keyframes kmg-nod{0%,100%{transform:rotate(0)}30%{transform:rotate(-3deg)}70%{transform:rotate(2deg)}}
  /* catching the eye: hops, a pulsing ring at his feet, and a callout over his head */
  .kmg-man.hop{animation:kmg-hop 1.5s cubic-bezier(.3,.7,.4,1)}
  @keyframes kmg-hop{0%,100%{translate:0 0;scale:1}6%{translate:0 0;scale:1.08 .9}16%{translate:0 -46px;scale:.95 1.06}28%{translate:0 0;scale:1.08 .9}
    34%{translate:0 0;scale:1}44%{translate:0 -28px;scale:.97 1.04}56%{translate:0 0;scale:1.05 .94}62%{translate:0 0;scale:1}70%{translate:0 -12px}80%{translate:0 0}}
  .kmg-man:before{content:"";position:absolute;left:50%;bottom:-2px;width:86%;height:22px;translate:-50% 0;border-radius:50%;border:2.5px solid #e9a417;opacity:0;pointer-events:none}
  .kmg-man.attn:before,.kmg-man.ring:before{animation:kmg-ring 1.6s ease-out infinite}
  @keyframes kmg-ring{0%{opacity:.95;scale:.5}100%{opacity:0;scale:1.7}}
  .kmg-call{position:absolute;right:4px;bottom:calc(100% + 6px);white-space:nowrap;background:#e9a417;color:#1b1608;font:600 13.5px/1 Jost,system-ui,sans-serif;
    padding:9px 13px;border-radius:999px;box-shadow:0 10px 22px -8px #000a,0 0 0 3px #fffaf0;opacity:0;transform:translateY(6px) scale(.9);transform-origin:right bottom;transition:opacity .3s,transform .3s cubic-bezier(.3,1.5,.5,1);pointer-events:none}
  .kmg-call:after{content:"";position:absolute;right:26px;top:100%;border:7px solid transparent;border-top-color:#e9a417}
  .kmg-man.attn .kmg-call{opacity:1;transform:none;pointer-events:auto;animation:kmg-callpulse 2.4s ease-in-out infinite 1s}
  @keyframes kmg-callpulse{0%,100%{box-shadow:0 10px 22px -8px #000a,0 0 0 3px #fffaf0}50%{box-shadow:0 10px 22px -8px #000a,0 0 0 3px #fffaf0,0 0 0 9px #e9a41755}}
  @media (prefers-reduced-motion:reduce){.kmg-man.hop{animation:none}.kmg-man.attn:before,.kmg-man.ring:before{animation:none}.kmg-man.attn .kmg-call{animation:none}}
  .kmg-bubble{position:fixed;z-index:63;width:min(370px,calc(100vw - 24px));background:#fffaf0;color:#1e2a4f;border:1.5px solid #e9b949;border-radius:18px;
    padding:14px 16px 14px;box-shadow:0 24px 50px -18px #0009;font:15px/1.5 Jost,system-ui,sans-serif;transition:opacity .25s,transform .25s;opacity:0;transform:translateY(6px);pointer-events:none}
  .kmg-bubble.on{opacity:1;transform:none;pointer-events:auto}
  .kmg-bubble .hd{display:flex;align-items:center;gap:8px;font:600 11px "IBM Plex Mono",monospace;letter-spacing:.08em;text-transform:uppercase;color:#9a5b00;margin-bottom:4px}
  .kmg-bubble .hd .sp{margin-left:auto;display:flex;gap:4px}
  .kmg-bubble .hd button{border:0;background:#1e2a4f0d;border-radius:8px;width:28px;height:26px;cursor:pointer;font-size:13px;color:#1e2a4f}
  .kmg-bubble .hd button[aria-pressed=true]{background:#1e2a4f;color:#fff}
  .kmg-bubble h5{margin:2px 0 4px;font:700 18px/1.25 "Playfair Display",Georgia,serif}
  .kmg-bubble p{margin:0;min-height:3em;color:#2c365c}
  .kmg-bubble .bt{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px;align-items:center}
  .kmg-bubble .bt button{border:0;cursor:pointer;font:600 14px Jost,sans-serif;padding:8px 14px;border-radius:999px}
  .kmg-bubble .bt .nx{background:#1e2a4f;color:#fbf3df;margin-left:auto}
  .kmg-bubble .bt .bk{background:transparent;border:1.5px solid #1e2a4f33;color:#1e2a4f}
  .kmg-bubble .bt .ac{background:linear-gradient(180deg,#f3cf6e,#e2a92e);color:#1b1608;box-shadow:0 6px 16px -8px #e9a417}
  .kmg-bubble .bt .ac:disabled{opacity:.6;cursor:default}
  .kmg-bubble .dots{display:flex;gap:3px;margin-top:10px}
  .kmg-bubble .dots i{flex:1;height:3px;border-radius:2px;background:#1e2a4f1a}
  .kmg-bubble .dots i.on{background:#e9a417}
  .kmg-bubble:after{content:"";position:absolute;top:40px;width:14px;height:14px;background:#fffaf0;border:1.5px solid #e9b949;transform:rotate(45deg)}
  .kmg-bubble.tail-left:after{left:-8.5px;border-right:0;border-top:0}
  .kmg-bubble.tail-right:after{right:-8.5px;border-left:0;border-bottom:0}
  .kmg-bubble.sheet:after,.kmg-bubble.notail:after{display:none}
  .kmg-spot{position:fixed;z-index:61;border-radius:18px;pointer-events:none;box-shadow:0 0 0 3px #e9b949,0 0 0 200vmax rgba(10,14,32,.42);
    transition:left .55s,top .55s,width .55s,height .55s,opacity .3s;opacity:0}
  .kmg-spot.on{opacity:1}
  .kmg-ask{display:inline-flex;align-items:center;gap:7px;margin-left:14px;border:1px dashed currentColor;background:transparent;color:inherit;opacity:.85;
    border-radius:999px;padding:3px 11px 3px 4px;cursor:pointer;font:500 12.5px Jost,sans-serif;letter-spacing:0;text-transform:none;vertical-align:middle}
  .kmg-ask:hover{opacity:1}
  .kmg-ask b{width:20px;height:20px;border-radius:50%;display:grid;place-items:center;background:#1e2a4f;color:#e9b949;font:700 11px "Playfair Display",serif}
  @media (prefers-reduced-motion:reduce){.kmg-man,.kmg-spot,.kmg-bubble{transition:none}}
  `;

  /* An original illustration: a kindly old munim (shop accountant) in a navy Nehru jacket, with his red bahi-khata. */
  const SVG = `<svg viewBox="0 0 120 190" aria-hidden="true">
    <ellipse cx="60" cy="186" rx="26" ry="4" fill="#0003"/>
    <g class="bob">
      <g class="legL"><rect x="46" y="124" width="12" height="54" rx="5" fill="#f4ecda" stroke="#cdbf9e"/><ellipse cx="50" cy="180" rx="10" ry="4.5" fill="#6b3e1f"/></g>
      <g class="legR"><rect x="62" y="124" width="12" height="54" rx="5" fill="#efe5cf" stroke="#cdbf9e"/><ellipse cx="70" cy="180" rx="10" ry="4.5" fill="#6b3e1f"/></g>
      <path d="M37 82 Q60 72 83 82 L89 138 Q60 145 31 138 Z" fill="#fbf3df" stroke="#d8cbad"/>
      <path d="M39 82 Q48 77 56 77 L57 134 Q46 134 34 131 Z" fill="#1e2a4f"/>
      <path d="M81 82 Q72 77 64 77 L63 134 Q74 134 86 131 Z" fill="#1e2a4f"/>
      <circle cx="54" cy="92" r="1.8" fill="#e9b949"/><circle cx="54" cy="104" r="1.8" fill="#e9b949"/><circle cx="54" cy="116" r="1.8" fill="#e9b949"/>
      <path d="M70 96 h8" stroke="#e9b949" stroke-width="1.4"/>
      <g class="armL"><rect x="31" y="84" width="12" height="40" rx="6" fill="#1e2a4f"/><circle cx="37" cy="126" r="5.5" fill="#c68a5e"/>
        <g transform="rotate(-8 30 118)"><rect x="18" y="106" width="22" height="28" rx="2.5" fill="#a3262a" stroke="#7a1a1d"/><rect x="18" y="112" width="22" height="3" fill="#e9b949"/><rect x="18" y="126" width="22" height="2" fill="#e9b949"/><text x="29" y="123" font-size="7" text-anchor="middle" fill="#f6d98a" font-family="serif">₹</text></g></g>
      <g class="armR"><rect x="77" y="84" width="12" height="40" rx="6" fill="#1e2a4f"/><circle cx="83" cy="126" r="5.5" fill="#c68a5e"/><rect x="81.5" y="128" width="3" height="8" rx="1.5" fill="#c68a5e"/></g>
      <rect x="54" y="66" width="12" height="12" rx="3" fill="#b97d52"/>
      <path d="M52 76 h16 v5 h-16z" fill="#1e2a4f"/>
      <g class="head">
        <ellipse cx="40.5" cy="52" rx="3.5" ry="5" fill="#b97d52"/><ellipse cx="79.5" cy="52" rx="3.5" ry="5" fill="#b97d52"/>
        <circle cx="60" cy="50" r="20" fill="#c68a5e"/>
        <path d="M40.5 47 Q41 29 60 28.5 Q79 29 79.5 47 Q76 38 68 36 Q60 41 52 36 Q44 38 40.5 47Z" fill="#9a9aa2"/>
        <path d="M77 41 L87 29" stroke="#e9a417" stroke-width="2.6" stroke-linecap="round"/><path d="M87 29 l1.6 -2" stroke="#1e2a4f" stroke-width="2.6" stroke-linecap="round"/>
        <path d="M48 43 q4 -2 8 0 M64 43 q4 -2 8 0" stroke="#7d7d85" stroke-width="1.6" fill="none" stroke-linecap="round"/>
        <circle cx="52" cy="50" r="6.2" fill="#ffffff30" stroke="#b8860b" stroke-width="1.4"/><circle cx="68" cy="50" r="6.2" fill="#ffffff30" stroke="#b8860b" stroke-width="1.4"/>
        <path d="M58.2 50 h3.6" stroke="#b8860b" stroke-width="1.4"/>
        <circle class="eye" cx="52" cy="50.5" r="1.9" fill="#2a1a10"/><circle class="eye" cx="68" cy="50.5" r="1.9" fill="#2a1a10"/>
        <path d="M60 52 q-2 4 0 5" stroke="#a06a42" stroke-width="1.2" fill="none"/>
        <path d="M49 60 Q60 54.5 71 60 Q66 62.5 60 60.5 Q54 62.5 49 60Z" fill="#7b7b83"/>
        <ellipse class="mouth" cx="60" cy="64" rx="3.2" ry="1.1" fill="#5a2a1a"/>
        <circle cx="47" cy="58" r="2.4" fill="#e08a6a" opacity=".35"/><circle cx="73" cy="58" r="2.4" fill="#e08a6a" opacity=".35"/>
      </g>
    </g></svg>`;

  let G = null;

  function el(tag, cls, html) { const e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e }
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, c => ({ "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;" })[c]);

  class Guide {
    constructor(cfg) {
      this.cfg = cfg; this.steps = cfg.steps; this.i = -1; this.mode = "rest"; this.voice = localStorage.getItem("kmg_voice") === "1"; this.typing = 0; this.goRun = 0;
      const st = el("style"); st.textContent = CSS; document.head.append(st);
      this.man = el("div", "kmg-man snap", SVG); this.man.append(el("div", "kmg-call", "Namaste! Need a guide? 👋")); this.man.setAttribute("role", "button"); this.man.tabIndex = 0;
      this.man.setAttribute("aria-label", "Munim ji, your guide. Click for a tour.");
      this.bubble = el("div", "kmg-bubble"); this.bubble.setAttribute("role", "dialog"); this.bubble.setAttribute("aria-label", "Guide");
      this.spot = el("div", "kmg-spot");
      document.body.append(this.spot, this.man, this.bubble);
      this.man.onclick = () => this.mode === "tour" ? this.say() : this.offer(true);
      this.man.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); this.man.onclick() } };
      addEventListener("resize", () => this.reflow());
      addEventListener("scroll", () => { if (this.mode === "tour" && !this.moving) this.reflow() }, { passive:true });
      addEventListener("keydown", (e) => {
        if (this.mode !== "tour" || /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) return;
        if (e.key === "Escape") this.stop(); else if (e.key === "ArrowRight") this.next(); else if (e.key === "ArrowLeft") this.back();
      });
      setInterval(() => {                                       // the page can re-lay itself out under him (new chat lines, charts loading)
        if (this.mode !== "tour" || this.moving || !this.cur) return;
        const r = this.cur.isConnected ? this.cur.getBoundingClientRect() : null, k = r && [r.left, r.top, r.width, r.height].map(Math.round).join();
        if (k !== this.lastRect) { this.lastRect = k; this.place(false) }
      }, 300);
      this.sizes();
      this.mode = "rest"; this.setMan(innerWidth + 30, innerHeight - this.H - 6, false);   // start just off screen…
      setTimeout(() => { this.rest(true); setTimeout(() => this.attention(), 1350) }, 500);    // …walk in, then jump and call out
      this.nudges = 0;
      this.nudgeT = setInterval(() => {                         // until someone opens him, a small hop every 25 s (at most 8 times)
        if (this.mode === "rest" && !this.bubble.classList.contains("on") && !sessionStorage.getItem("kmg_opened") && this.nudges++ < 8) this.attention();
      }, 25000);
      this.addAskButtons();
      if (!sessionStorage.getItem("kmg_seen")) setTimeout(() => this.offer(false), 3300);
    }
    sizes() {
      this.narrow = innerWidth < 720;
      this.W = this.narrow ? 64 : 104; this.H = this.narrow ? 101 : 165;
      document.documentElement.style.setProperty("--kmg-w", this.W + "px"); document.documentElement.style.setProperty("--kmg-h", this.H + "px");
    }
    addAskButtons() {
      for (const [id, idx] of Object.entries(this.cfg.sections || {})) {
        const sec = document.getElementById(id); const k = sec && sec.querySelector(".kicker, .grp-ask");
        if (!k) continue;
        const b = el("button", "kmg-ask", "<b>मु</b>Explain this part"); b.type = "button";
        b.onclick = () => this.start(idx); k.after(b);
      }
    }
    setMan(x, y, walk) {
      const m = this.man; const prev = this.pos || { x, y };
      m.classList.toggle("snap", !walk);
      if (walk && Math.abs(prev.x - x) + Math.abs(prev.y - y) > 8) {
        m.classList.toggle("face-left", x < prev.x); m.classList.add("walking"); m.classList.remove("pointing");
        this.moving = true; clearTimeout(this.walkT);
        this.walkT = setTimeout(() => { m.classList.remove("walking"); this.moving = false }, REDUCED ? 0 : 1250);
      }
      m.style.left = x + "px"; m.style.top = y + "px"; this.pos = { x, y };
    }
    rest(walk=true) {
      this.mode = "rest"; this.spot.classList.remove("on");
      this.man.classList.remove("pointing", "talking");
      this.setMan(innerWidth - this.W - 14, innerHeight - this.H - 6, walk);
      setTimeout(() => this.man.classList.add("face-left"), walk ? 1300 : 0);
    }
    attention() {
      if (this.mode === "tour") return;
      const m = this.man; m.classList.remove("hop"); void m.offsetWidth; m.classList.add("hop", "waving");
      if (!sessionStorage.getItem("kmg_opened")) m.classList.add("attn");
      setTimeout(() => { m.classList.remove("hop"); if (this.mode !== "offer") m.classList.remove("waving") }, 1600);
    }
    offer(byClick) {
      if (this.mode === "tour") return;
      if (byClick) { sessionStorage.setItem("kmg_opened", "1"); this.man.classList.remove("attn", "ring") } else { this.attention(); this.man.classList.remove("attn"); this.man.classList.add("ring") }
      this.mode = "offer"; sessionStorage.setItem("kmg_seen", "1");
      this.man.classList.add("waving", "face-left");
      const b = this.bubble; b.className = "kmg-bubble tail-right" + (this.narrow ? " sheet" : "");
      b.innerHTML = `<div class="hd">Munim ji · your guide<span class="sp"><button class="x" aria-label="Close">✕</button></span></div>
        <h5>${esc(this.cfg.intro.title)}</h5><p>${esc(this.cfg.intro.text)}</p>
        <div class="bt"><button class="ac go">Show me around</button>${this.cfg.sectionAt ? '<button class="bk here">Explain what I\'m looking at</button>' : ""}</div>`;
      this.placeBubbleRest();
      b.querySelector(".go").onclick = () => this.start(0);
      const h = b.querySelector(".here"); if (h) h.onclick = () => this.start(this.cfg.sectionAt());
      b.querySelector(".x").onclick = () => this.close();
      requestAnimationFrame(() => b.classList.add("on"));
      this.talk(this.cfg.intro.text);
      setTimeout(() => this.man.classList.remove("waving"), 2600);
    }
    close() { this.bubble.classList.remove("on"); this.man.classList.remove("waving", "talking", "ring"); if (!sessionStorage.getItem("kmg_opened")) this.man.classList.add("attn"); speechSynthesis && speechSynthesis.cancel(); this.mode = "rest" }
    placeBubbleRest() {
      const b = this.bubble;
      if (this.narrow) { b.style.left = "12px"; b.style.top = "auto"; b.style.bottom = (this.H + 14) + "px"; return }
      b.style.bottom = "auto";
      const w = b.offsetWidth || 370, h = b.offsetHeight || 200;
      b.style.left = Math.max(12, innerWidth - this.W - 22 - w) + "px"; b.style.top = Math.max(80, innerHeight - h - 40) + "px";
    }
    async start(i) {
      sessionStorage.setItem("kmg_opened", "1"); this.man.classList.remove("attn", "ring");
      this.mode = "tour"; sessionStorage.setItem("kmg_seen", "1"); this.man.classList.remove("waving"); document.body.classList.add("kmg-touring");
      await this.go(i || 0);
    }
    stop() {
      speechSynthesis && speechSynthesis.cancel(); this.typing++;
      this.bubble.classList.remove("on"); this.rest(true); document.body.classList.remove("kmg-touring");
    }
    say() { const s = this.steps[this.i]; if (s) this.talk(typeof s.text === "function" ? s.text() : s.text) }
    next() { if (this.i < this.steps.length - 1) this.go(this.i + 1); else this.stop() }
    back() { if (this.i > 0) this.go(this.i - 1) }
    target(step) { const t = typeof step.sel === "function" ? step.sel() : document.querySelector(step.sel); return t }
    async go(i) {
      const run = ++this.goRun; this.i = i; const step = this.steps[i];
      this.bubble.classList.remove("on"); this.typing++; speechSynthesis && speechSynthesis.cancel(); this.man.classList.remove("talking", "pointing");
      if (step.before) { try { await step.before() } catch (e) {} }
      let t = this.target(step);
      for (let k = 0; !t && k < 20; k++) { await wait(150); t = this.target(step) }
      if (run !== this.goRun) return;
      if (!t) { this.spot.classList.remove("on"); this.render(step); this.placeBubbleRest(); return }
      const off = this.narrow ? 150 : Math.min(330, innerHeight * .4);
      for (let k = 0; k < 3; k++) {                             // content above may still be loading, so check where it landed
        const want = Math.max(0, Math.min(t.getBoundingClientRect().top + scrollY - off, document.documentElement.scrollHeight - innerHeight));
        if (k && Math.abs(want - scrollY) < 30) break;
        scrollTo({ top:want, behavior:REDUCED || k ? "auto" : "smooth" });
        await this.settle(); await wait(k ? 60 : 120);
        if (run !== this.goRun) return;
      }
      if (run !== this.goRun) return;
      this.cur = t; this.place(true);
      await wait(this.moving ? 1250 : 200);
      if (run !== this.goRun) return;
      this.man.classList.add("pointing");
      this.render(step); this.place(false);
    }
    settle() { return new Promise(res => { let last = -1, same = 0, n = 0; const f = () => { n++; if (Math.abs(scrollY - last) < 1) same++; else same = 0; last = scrollY; if (same > 4 || n > 90) res(); else requestAnimationFrame(f) }; requestAnimationFrame(f) }) }
    reflow() { this.sizes(); if (this.mode === "tour" && this.cur) this.place(false); else if (this.mode !== "tour") { this.setMan(innerWidth - this.W - 14, innerHeight - this.H - 6, false); if (this.bubble.classList.contains("on")) this.placeBubbleRest() } }
    place(walk) {
      if (this.cur && !this.cur.isConnected) this.cur = this.target(this.steps[this.i]);   // the page re-drew the thing he points at
      const t = this.cur; if (!t) return;
      const r = t.getBoundingClientRect(), W = this.W, H = this.H, pad = 8;
      this.spot.style.left = (r.left - pad) + "px"; this.spot.style.top = (r.top - pad) + "px";
      this.spot.style.width = (r.width + pad * 2) + "px"; this.spot.style.height = (r.height + pad * 2) + "px"; this.spot.classList.add("on");
      const step = this.steps[this.i], b = this.bubble;
      const bw = b.offsetWidth || 370, bh = b.offsetHeight || 220, need = W + bw + 28;
      const roomR = innerWidth - r.right - 10, roomL = r.left - 10;
      // A narrow target with free space beside it: he stands next to it, so neither he nor the bubble covers it.
      if (!this.narrow && r.width < innerWidth * .62 && (roomR >= need || roomL >= need)) {
        const onR = step.side === "left" ? roomL < need : roomR >= need;
        const x = onR ? r.right + 6 : r.left - W - 6;
        const y = Math.max(74, Math.min(innerHeight - H - 6, Math.max(r.top, 74) + 4));
        this.setMan(x, y, walk);
        b.className = b.className.replace(/ ?sheet/, ""); b.style.bottom = "auto";
        b.style.left = (onR ? x + W + 8 : x - bw - 8) + "px"; b.style.top = Math.max(74, Math.min(innerHeight - bh - 10, y - 6)) + "px";
        b.classList.toggle("tail-left", onR); b.classList.toggle("tail-right", !onR);
        if (!walk) this.man.classList.toggle("face-left", onR);
        return;
      }
      const side = step.side || (this.i % 2 ? "right" : "left");
      let x = side === "right" ? r.right - W - 4 : r.left + 4;
      x = Math.max(6, Math.min(innerWidth - W - 6, x));
      let y = r.top - H + 10;                                   // standing on the top edge of the thing he explains
      y = Math.max(this.narrow ? 70 : 74, Math.min(innerHeight - H - (this.narrow ? 190 : 6), y));
      this.setMan(x, y, walk);
      if (this.narrow) { b.className = "kmg-bubble sheet on"; b.style.left = "12px"; b.style.top = "auto"; b.style.bottom = "12px"; this.man.classList.toggle("face-left", x > innerWidth / 2); return }
      b.style.bottom = "auto";
      const right = x + W + bw + 16 < innerWidth;
      const bx = right ? x + W + 8 : x - bw - 8;
      let by = r.top - bh - 4;                                  // above the target when it fits, so the bubble hides none of it
      if (by < 74) by = Math.max(74, Math.min(innerHeight - bh - 10, y - 6));
      b.style.left = Math.max(8, bx) + "px"; b.style.top = by + "px";
      b.classList.toggle("tail-left", right); b.classList.toggle("tail-right", !right);
      if (!walk) this.man.classList.toggle("face-left", !right);
    }
    render(step) {
      const b = this.bubble, n = this.steps.length, i = this.i;
      const text = typeof step.text === "function" ? step.text() : step.text;
      b.className = "kmg-bubble" + (this.narrow ? " sheet" : "");
      b.innerHTML = `<div class="hd">Munim ji · ${i + 1} of ${n}<span class="sp"><button class="vo" aria-pressed="${this.voice}" title="Read aloud" aria-label="Read aloud">🔊</button><button class="x" title="End the tour (Esc)" aria-label="End the tour">✕</button></span></div>
        <h5>${esc(step.title)}</h5><p aria-live="polite"></p>
        <div class="bt">${step.action && (!step.action.when || step.action.when()) ? `<button class="ac">${esc(step.action.label)}</button>` : ""}${i ? '<button class="bk">Back</button>' : ""}<button class="nx">${i === n - 1 ? "Finish" : "Next →"}</button></div>
        <div class="dots">${this.steps.map((_, k) => `<i class="${k <= i ? "on" : ""}"></i>`).join("")}</div>`;
      b.querySelector(".nx").onclick = () => this.next();
      const bk = b.querySelector(".bk"); if (bk) bk.onclick = () => this.back();
      b.querySelector(".x").onclick = () => this.stop();
      b.querySelector(".vo").onclick = (e) => { this.voice = !this.voice; localStorage.setItem("kmg_voice", this.voice ? "1" : "0"); e.currentTarget.setAttribute("aria-pressed", this.voice); if (this.voice) this.speak(text); else speechSynthesis.cancel() };
      const ac = b.querySelector(".ac");
      if (ac) ac.onclick = async () => { ac.disabled = true; ac.textContent = "Working…"; try { await step.action.run() } catch (e) {} if (step.action.then === "stay") { this.go(this.i) } else this.next() };
      requestAnimationFrame(() => b.classList.add("on"));
      this.talk(text, b.querySelector("p"));
    }
    async talk(text, p) {
      const id = ++this.typing; p = p || this.bubble.querySelector("p");
      this.man.classList.add("talking");
      if (this.voice) this.speak(text);
      if (REDUCED || !p) { if (p) p.textContent = text }
      else { p.textContent = ""; for (let k = 0; k < text.length; k += 2) { if (id !== this.typing) return; p.textContent = text.slice(0, k + 2); await new Promise(r => setTimeout(r, 16)) } p.textContent = text }
      if (id !== this.typing) return;
      if (!this.voice || !speechSynthesis.speaking) this.man.classList.remove("talking");
      if (this.mode === "tour" && !this.narrow) this.place(false);
    }
    speak(text) {
      if (!("speechSynthesis" in window)) return;
      speechSynthesis.cancel();
      const u = new SpeechSynthesisUtterance(text.replace(/₹/g, "rupees ").replace(/×/g, " by ")); u.rate = 1; u.pitch = .9;
      const v = speechSynthesis.getVoices(); u.voice = v.find(x => x.lang === "en-IN") || v.find(x => /^en/.test(x.lang)) || null; u.lang = (u.voice && u.voice.lang) || "en-IN";
      u.onstart = () => this.man.classList.add("talking"); u.onend = () => this.man.classList.remove("talking");
      speechSynthesis.speak(u);
    }
  }
  window.KMGuide = { init(cfg) { G = new Guide(cfg); return G }, get() { return G } };
})();
