// Comments on an interactive reading page. The website adds this script to every page from web/ it serves.
// It does something only when the page sits in the website's frame. The website sends it the passages of
// the page's text (futures.md, say); it finds the paragraphs whose words come from one of them, shows the
// same speech bubble as the website's other pages when you point at one, and tells the website where
// those paragraphs are, so their comments can sit beside them. A click on the bubble only tells the
// website which passage it was: the comment form and every button on a comment are the website's own,
// so the reading page can't write anything itself.
(function () {
  "use strict";
  if (window.parent === window) return;
  var PARTS = "h1,h2,h3,h4,p,li,blockquote,td,th,dt,dd,figcaption";
  var ICON = '<svg viewBox="0 0 24 24" width="24" height="24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/><path d="M12 7v6M9 10h6"/></svg>';
  var passages = [];
  var firstOf = {};      // passage key -> its first paragraph on this page
  var pointed = null;
  var chosen = null;
  var chosenEl = null;   // the paragraph whose bubble was pressed
  var editing = null;    // { el, before } while a change is suggested right on the page
  var send = function (message) { window.parent.postMessage(message, "*"); };

  // The same colours as the website's speech bubble and highlights, in light and dark.
  var style = document.createElement("style");
  style.textContent =
    ":root{--frii-paper:#fffdf7;--frii-ink:#1e2742;--frii-edge:#1e2742;--frii-pencil:#f6c343;--frii-point:rgba(219,231,246,.45);" +
    "--frii-soft:rgba(253,241,199,.8);--frii-violet:#6b4fd0;--frii-glow:rgba(246,195,67,.2);--frii-violet-glow:rgba(107,79,208,.16)}" +
    "@media (prefers-color-scheme:dark){:root{--frii-paper:#1f2b26;--frii-ink:#ece9df;--frii-edge:#0a0f0d;--frii-pencil:#f2cf63;" +
    "--frii-point:rgba(236,233,223,.06);--frii-soft:rgba(57,51,31,.8);--frii-violet:#c4b4f6;--frii-glow:rgba(242,207,99,.2);--frii-violet-glow:rgba(196,180,246,.16)}}" +
    ".frii-bubble{all:unset;box-sizing:border-box;position:fixed;z-index:2147483000;display:grid;place-items:center;width:46px;height:46px;" +
    "cursor:pointer;color:#1e2742;background:var(--frii-pencil);border:2.5px solid var(--frii-edge);border-radius:50% 50% 50% 12%;" +
    "box-shadow:3px 3px 0 var(--frii-edge);opacity:0;pointer-events:none;transition:opacity .12s,transform .12s,box-shadow .12s}" +
    ".frii-bubble.show{opacity:1;pointer-events:auto}" +
    ".frii-bubble:hover,.frii-bubble:focus-visible{transform:translate(-1px,-1px) scale(1.06);box-shadow:4px 4px 0 var(--frii-edge)}" +
    ".frii-bubble.frii-suggesting{background:var(--frii-violet);color:var(--frii-paper)}" +
    "[data-frii-key]{transition:background-color .15s,box-shadow .15s;border-radius:6px}" +
    "[data-frii-key].frii-pointed{background-color:var(--frii-point);box-shadow:0 0 0 6px var(--frii-point)}" +
    "[data-frii-key].frii-has,[data-frii-key].frii-on{background-color:var(--frii-soft);box-shadow:0 0 0 6px var(--frii-soft)}" +
    "[data-frii-key].frii-on{background-color:var(--frii-glow);box-shadow:0 0 0 7px var(--frii-glow);outline:3px solid var(--frii-pencil);" +
    "outline-offset:7px;animation:frii-pop .55s cubic-bezier(.2,.8,.2,1)}" +
    "[data-frii-key].frii-on.frii-edit{background-color:var(--frii-violet-glow);box-shadow:0 0 0 7px var(--frii-violet-glow);outline-color:var(--frii-violet)}" +
    "@keyframes frii-pop{from{outline-offset:20px;outline-color:transparent}}" +
    "@media (prefers-reduced-motion:reduce){[data-frii-key].frii-on{animation:none}}" +
    "[data-frii-key].frii-editing{outline:2.5px solid var(--frii-violet);outline-offset:10px;background:transparent!important;" +
    "box-shadow:none!important;white-space:pre-wrap;caret-color:var(--frii-violet);cursor:text}" +
    "@media (hover:none){.frii-bubble{display:none}}";
  document.head.appendChild(style);

  var bubble = document.createElement("button");
  bubble.type = "button";
  bubble.className = "frii-bubble";
  bubble.title = "Comment on this passage";
  bubble.setAttribute("aria-label", "Comment on this passage");
  bubble.innerHTML = ICON;
  document.body.appendChild(bubble);

  function squash(text) { return (text || "").replace(/\s+/g, ""); }

  // The passage a paragraph comes from: the same words, or the shortest passage of a fitting kind that
  // holds them all (a table cell in its table, say, never in a list item that happens to share its words).
  var FITS = { TD: ["table"], TH: ["table"], DT: ["table"], DD: ["table"], LI: ["item", "paragraph"],
               H1: ["heading"], H2: ["heading"], H3: ["heading", "table"], H4: ["heading", "table"], BLOCKQUOTE: ["quote"] };
  function passageOf(words, tag) {
    var fits = FITS[tag];
    var best = null;
    for (var i = 0; i < passages.length; i++) {
      var p = passages[i];
      if (p.words === words) return p;
      if (fits && p.kind && fits.indexOf(p.kind) < 0) continue;
      if (p.words.indexOf(words) >= 0 && (!best || p.words.length < best.words.length)) best = p;
    }
    return best;
  }

  function mark() {
    var old = document.querySelectorAll("[data-frii-key]");
    for (var j = 0; j < old.length; j++) {
      old[j].removeAttribute("data-frii-key");
      old[j].classList.remove("frii-has", "frii-on", "frii-pointed");
    }
    firstOf = {};
    var parts = document.querySelectorAll(PARTS);
    for (var i = 0; i < parts.length; i++) {
      var el = parts[i];
      if (el.closest("[data-frii-key],script,style,button,nav,svg")) continue;
      var words = squash(el.textContent);
      if (words.length < 12) continue;
      var p = passageOf(words, el.tagName);
      if (!p) continue;
      el.setAttribute("data-frii-key", p.key);
      if (p.open) el.classList.add("frii-has");
      if (chosen === p.key) el.classList.add("frii-on");
      if (!firstOf[p.key]) firstOf[p.key] = el;
    }
    report(true);
  }

  // Where each passage's first paragraph is, in page coordinates, and how far the page has scrolled.
  // Positions go when they may have changed; while scrolling, only the scroll.
  var frame = 0;
  var full = false;
  function report(withPositions) {
    full = full || withPositions;
    if (frame) return;
    frame = requestAnimationFrame(function () {
      frame = 0;
      var message = { frii: "layout", scrollY: window.scrollY, height: document.documentElement.scrollHeight, viewport: window.innerHeight };
      if (full) {
        var tops = {};
        for (var key in firstOf) {
          var el = firstOf[key];
          if (el.getClientRects().length) tops[key] = Math.round(el.getBoundingClientRect().top + window.scrollY);
        }
        message.tops = tops;
        full = false;
      }
      send(message);
    });
  }
  window.addEventListener("scroll", function () { report(false); place(); }, { passive: true });
  window.addEventListener("resize", function () { report(true); place(); });
  if ("ResizeObserver" in window) new ResizeObserver(function () { report(true); }).observe(document.body);
  document.addEventListener("toggle", function () { report(true); }, true);

  // The bubble sits just right of the paragraph you point at, level with its middle (near the top of a
  // long one), as on the website's other pages.
  function place() {
    if (!pointed) return;
    var r = pointed.getBoundingClientRect();
    var size = 46;
    var left = Math.min(r.right + 12, document.documentElement.clientWidth - size - 4);
    var top = r.top + Math.max(0, Math.min((r.height - size) / 2, 56));
    bubble.style.left = Math.max(2, left) + "px";
    bubble.style.top = Math.max(4, Math.min(top, window.innerHeight - size - 4)) + "px";
  }
  function point(el) {
    if (pointed === el) return;
    if (pointed) pointed.classList.remove("frii-pointed");
    pointed = el;
    if (!el) { bubble.classList.remove("show"); return; }
    el.classList.add("frii-pointed");
    place();
    bubble.classList.add("show");
  }
  document.addEventListener("mouseover", function (event) {
    if (editing) return;
    if (event.target === bubble || bubble.contains(event.target)) return;
    var el = event.target.closest && event.target.closest("[data-frii-key]");
    if (el) point(el);
  });
  document.documentElement.addEventListener("mouseleave", function () { if (!editing) point(null); });

  function choose(key, edit) {
    chosen = key;
    var on = document.querySelectorAll(".frii-on");
    for (var i = 0; i < on.length; i++) on[i].classList.remove("frii-on", "frii-edit");
    if (!key) return;
    var all = document.querySelectorAll('[data-frii-key="' + key + '"]');
    for (var j = 0; j < all.length; j++) {
      all[j].classList.add("frii-on");
      if (edit) all[j].classList.add("frii-edit");
    }
  }
  function words(el) { return el.textContent.replace(/\s+/g, " ").trim().slice(0, 600); }

  bubble.addEventListener("click", function () {
    if (editing) { caretAtEnd(editing.el); return; }  // purple: back to the words being changed
    if (!pointed) return;
    var key = pointed.getAttribute("data-frii-key");
    stopEditing();
    chosenEl = pointed;
    choose(key);
    report(true);
    send({ frii: "comment", key: key, text: words(pointed) });
  });
  // Clicking a paragraph that has comments shows them.
  document.addEventListener("click", function (event) {
    if (event.target.closest && event.target.closest("a,button,input,select,textarea,label,summary")) return;
    if (editing && editing.el.contains(event.target)) return;
    var el = event.target.closest && event.target.closest("[data-frii-key].frii-has");
    if (!el) {
      // Clicking anywhere else lets go of the highlighted passage; the website decides (it keeps it while
      // you write a comment).
      if (chosen && !String(window.getSelection ? window.getSelection() : "").trim()) send({ frii: "release" });
      return;
    }
    var key = el.getAttribute("data-frii-key");
    choose(key);
    send({ frii: "show", key: key });
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && chosen && !editing) send({ frii: "release" });
  });

  // Suggesting a change right on the page. The website asks whether the paragraph can be edited where it
  // stands (one paragraph, list item or heading, with nothing but text and inline marks in it) and gets its
  // HTML to check that it turns back into the passage exactly. Then the paragraph becomes editable, and as
  // you type the website gets its new HTML, which it turns into the passage's new text. Saving is the
  // website's: the reading page only lets you type.
  function editable(el) {
    return el && /^(P|LI|H[1-6])$/.test(el.tagName) && !el.querySelector("p,div,ul,ol,table,blockquote,pre,figure,svg,img,input,button,select,textarea,iframe");
  }
  function paragraphFor(key) {
    return chosenEl && chosenEl.isConnected && chosenEl.getAttribute("data-frii-key") === key ? chosenEl : firstOf[key];
  }
  function enterKey(event) {
    if (event.key === "Escape") { send({ frii: "edit-cancel", key: editing.key }); return; }
    if (event.key !== "Enter" || event.isComposing) return;
    event.preventDefault();
    var tag = editing.el.tagName;
    if (/^H/.test(tag)) return;
    var text = tag === "LI" ? (event.shiftKey ? "\n" : "\n- ") : (event.shiftKey ? "\n" : "\n\n");
    document.execCommand("insertText", false, text);
  }
  var sending = 0;
  function sendEdit() {
    if (sending) return;
    sending = requestAnimationFrame(function () {
      sending = 0;
      if (editing) send({ frii: "edited", key: editing.key, html: editing.el.innerHTML });
    });
  }
  function startEditing(key) {
    var el = paragraphFor(key);
    if (!editable(el)) { send({ frii: "edit-no", key: key }); return; }
    stopEditing();
    editing = { key: key, el: el, before: el.innerHTML };
    el.classList.remove("frii-pointed");
    el.classList.add("frii-editing");
    el.contentEditable = "plaintext-only";
    if (el.contentEditable !== "plaintext-only") el.contentEditable = "true";
    el.addEventListener("keydown", enterKey);
    el.addEventListener("input", sendEdit);
    // The bubble turns purple and stays beside the paragraph being changed.
    if (pointed && pointed !== el) pointed.classList.remove("frii-pointed");
    pointed = el;
    place();
    bubble.title = "Suggesting a change to this passage";
    bubble.classList.add("show", "frii-suggesting");
    caretAtEnd(el);
    send({ frii: "editing", key: key, tag: el.tagName, html: el.innerHTML });
  }
  function caretAtEnd(el) {
    el.focus();
    var range = document.createRange();
    range.selectNodeContents(el);
    range.collapse(false);
    var selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
  }
  function stopEditing() {
    if (!editing) return;
    var el = editing.el;
    el.removeEventListener("keydown", enterKey);
    el.removeEventListener("input", sendEdit);
    el.removeAttribute("contenteditable");
    el.classList.remove("frii-editing");
    el.innerHTML = editing.before;
    editing = null;
    bubble.classList.remove("frii-suggesting");
    bubble.title = "Comment on this passage";
    point(null);
    report(true);
  }

  window.addEventListener("message", function (event) {
    var data = event.data;
    if (event.source !== window.parent || !data || typeof data !== "object") return;
    if (data.frii === "passages" && Array.isArray(data.passages)) {
      passages = data.passages.filter(function (p) { return p && typeof p.key === "string" && typeof p.words === "string" && p.words; });
      mark();
    } else if (data.frii === "goto" && typeof data.key === "string") {
      choose(data.key, data.edit === true);
      var el = firstOf[data.key];
      if (el) el.scrollIntoView({ behavior: "smooth", block: "center" });
    } else if (data.frii === "focus") {
      choose(typeof data.key === "string" ? data.key : null);
    } else if (data.frii === "scroll" && typeof data.dy === "number") {
      window.scrollBy(0, data.dy);
    } else if (data.frii === "edit" && typeof data.key === "string") {
      startEditing(data.key);
    } else if (data.frii === "edit-stop") {
      stopEditing();
    } else if (data.frii === "edit-focus" && editing) {
      caretAtEnd(editing.el);
    }
  });

  send({ frii: "ready" });
})();
