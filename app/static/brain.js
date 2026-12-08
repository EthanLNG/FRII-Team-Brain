// FRII Brain: small touches for the website. Everything works without this file too.

// Copy buttons: <button data-copy="#id"> copies the text of that element.
document.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-copy]");
  if (!button) return;
  const source = document.querySelector(button.dataset.copy);
  if (!source) return;
  const text = source.value !== undefined ? source.value : source.innerText;
  try {
    await navigator.clipboard.writeText(text.trim());
  } catch {
    const range = document.createRange();
    range.selectNodeContents(source);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    document.execCommand("copy");
  }
  const label = button.querySelector(".label");
  if (label) {
    const before = label.textContent;
    label.textContent = "Copied";
    button.classList.add("copied");
    setTimeout(() => { label.textContent = before; button.classList.remove("copied"); }, 1800);
  }
});

// Menu button on small screens.
const menuButton = document.querySelector(".menu-button");
const setMenu = (open) => {
  document.body.classList.toggle("menu-open", open);
  if (menuButton) menuButton.setAttribute("aria-expanded", String(open));
};
document.addEventListener("click", (event) => {
  if (event.target.closest(".menu-button")) {
    setMenu(!document.body.classList.contains("menu-open"));
  } else if (document.body.classList.contains("menu-open") && !event.target.closest(".sidebar")) {
    setMenu(false);
  }
});

// The meeting upload box: show the chosen file and accept drops.
for (const zone of document.querySelectorAll(".dropzone")) {
  const input = zone.querySelector("input[type=file]");
  const name = zone.querySelector(".filename");
  const show = () => { if (input.files.length && name) name.textContent = input.files[0].name; };
  input.addEventListener("change", show);
  zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("over"); });
  zone.addEventListener("dragleave", () => zone.classList.remove("over"));
  zone.addEventListener("drop", (e) => {
    e.preventDefault();
    zone.classList.remove("over");
    if (e.dataTransfer.files.length) { input.files = e.dataTransfer.files; show(); }
  });
}

// "/" jumps to the search box. Escape closes the menu.
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && document.body.classList.contains("menu-open")) { setMenu(false); return; }
  if (event.key !== "/" || event.target.closest("input, textarea, select, [contenteditable]")) return;
  const box = document.querySelector(".bigsearch input, .searchbar input");
  if (box) { event.preventDefault(); box.focus(); box.select(); }
});

// ---- Safe helpers for optimistic UI and error toasts -------------------------------------------

const escapeHtml = (s) => String(s ?? "")
  .replace(/&/g, "&amp;")
  .replace(/</g, "&lt;")
  .replace(/>/g, "&gt;")
  .replace(/"/g, "&quot;")
  .replace(/'/g, "&#39;");

const formatTextHtml = (s) => {
  const clean = String(s ?? "").replace(/\r\n?/g, "\n").trim();
  if (!clean) return "";
  return clean
    .split(/\n{2,}/)
    .map((para) => `<p>${escapeHtml(para).replace(/\n/g, "<br>")}</p>`)
    .join("");
};

const initialsOf = (name) => {
  const parts = String(name || "").replace(/\(/g, " ").split(/\s+/).filter((p) => p && /\p{L}/u.test(p[0]));
  if (!parts.length) return "?";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
};

const colorIndexOf = (name) => {
  let h = 0;
  const str = String(name || "");
  for (let i = 0; i < str.length; i++) h = ((h * 31) + str.charCodeAt(i)) >>> 0;
  return h % 8;
};

const me = () => {
  const tag = document.getElementById("me");
  if (tag) {
    try {
      const parsed = JSON.parse(tag.textContent);
      if (parsed && typeof parsed === "object") return parsed;
    } catch {}
  }
  const foot = document.querySelector(".sidebar-foot");
  if (!foot) return null;
  const name = foot.querySelector(".who strong")?.textContent?.trim() || "";
  if (!name) return null;
  const href = foot.querySelector(".who a")?.getAttribute("href") || "";
  const slug = href.split("/").filter(Boolean).pop() || "";
  const av = foot.querySelector(".avatar");
  const avCls = av ? [...av.classList].find((c) => /^av-\d+$/.test(c)) || `av-${colorIndexOf(name)}` : `av-${colorIndexOf(name)}`;
  const initials = av?.textContent?.trim() || initialsOf(name);
  return {
    name,
    first: name.split(/\s+/)[0] || name,
    slug,
    admin: false,
    mentor: false,
    restricted_mentor: false,
    avatar: { cls: avCls, initials },
  };
};

const renderAvatar = (userOrName, size = "sm") => {
  const isObj = userOrName && typeof userOrName === "object";
  const name = isObj ? (userOrName.name || "You") : String(userOrName || "You");
  let cls = `av-${colorIndexOf(name)}`;
  let init = initialsOf(name);
  const av = isObj ? userOrName.avatar : null;
  if (av && typeof av === "object") {
    if (typeof av.cls === "string" && /^av-\d+$/.test(av.cls)) cls = av.cls;
    if (typeof av.initials === "string" && av.initials) init = av.initials;
  } else if (typeof av === "string") {
    const clsMatch = av.match(/\b(av-\d+)\b/);
    if (clsMatch) cls = clsMatch[1];
    const textMatch = av.replace(/<[^>]+>/g, "").trim();
    if (textMatch && textMatch.length <= 3) init = textMatch;
  } else {
    const footAv = document.querySelector(".sidebar-foot .avatar");
    const footName = document.querySelector(".sidebar-foot .who strong")?.textContent?.trim();
    if (footAv && footName && footName === name) {
      const found = [...footAv.classList].find((c) => /^av-\d+$/.test(c));
      if (found) cls = found;
      if (footAv.textContent.trim()) init = footAv.textContent.trim();
    }
  }
  const safeSize = size === "lg" || size === "md" || size === "sm" ? size : "sm";
  return `<span class="avatar ${cls} ${safeSize}" title="${escapeHtml(name)}">${escapeHtml(init)}</span>`;
};

const MINI_ICONS = {
  check: '<path d="M20 6 9 17l-5-5"/>',
  circle: '<circle cx="12" cy="12" r="9"/>',
  message: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
  pencil: '<path d="M21.17 6.81a1 1 0 0 0-3.99-3.99L3.84 16.17a2 2 0 0 0-.5.83l-1.32 4.35a.5.5 0 0 0 .62.62l4.35-1.32a2 2 0 0 0 .83-.5z"/><path d="m15 5 4 4"/>',
  "check-circle": '<path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><path d="m22 4-10 10.01-3-3"/>',
  calendar: '<rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>',
  users: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/>',
  star: '<polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/>',
  "star-filled": '<polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2" fill="currentColor"/>',
};
const iconSvg = (name, size = 14) =>
  `<svg class="icon" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${MINI_ICONS[name] || ""}</svg>`;

const setButtonLabel = (btn, text) => {
  if (!btn) return;
  const label = btn.querySelector(".label");
  if (label) { label.textContent = text; return; }
  const icon = btn.querySelector(":scope > svg.icon");
  if (icon) {
    btn.replaceChildren(icon, document.createTextNode(text));
  } else {
    btn.textContent = text;
  }
};

const cssEscape = (v) => (window.CSS && typeof CSS.escape === "function" ? CSS.escape(String(v)) : String(v).replace(/["\\]/g, "\\$&"));

let toastStack = null;
const hostToastStack = () => {
  if (!toastStack) {
    toastStack = document.createElement("div");
    toastStack.className = "toast-stack";
    toastStack.setAttribute("aria-live", "assertive");
    toastStack.setAttribute("aria-atomic", "true");
  }
  const openDialogs = [...document.querySelectorAll("dialog[open]")];
  const host = openDialogs.length ? openDialogs[openDialogs.length - 1] : document.body;
  if (toastStack.parentElement !== host) host.appendChild(toastStack);
  return toastStack;
};
const rescueToastStack = () => {
  if (!toastStack || !toastStack.childElementCount) return;
  const openDialogs = [...document.querySelectorAll("dialog[open]")];
  const host = openDialogs.length ? openDialogs[openDialogs.length - 1] : document.body;
  if (toastStack.parentElement !== host) host.appendChild(toastStack);
};
const showToast = (msg, kind = "error") => {
  const stack = hostToastStack();
  const toast = document.createElement("div");
  toast.className = `toast ${kind}`;
  toast.setAttribute("role", "alert");
  const body = document.createElement("span");
  body.className = "toast-msg";
  body.textContent = msg;
  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "toast-close";
  closeBtn.setAttribute("aria-label", "Dismiss");
  closeBtn.textContent = "×";
  let timer = 0;
  const dismiss = () => { clearTimeout(timer); toast.remove(); };
  closeBtn.addEventListener("click", dismiss);
  toast.append(body, closeBtn);
  stack.appendChild(toast);
  timer = setTimeout(dismiss, 5500);
};

const STATUS_NAMES = { todo: "To do", doing: "In progress", done: "Done", canceled: "Canceled" };

// ---- The parts of a page that a comment form can update in place ---------------------------------
// setUpPage runs on load and again each time a comment form brings back a fresh copy of the page.

// The table of contents marks the section you're reading.
let tocObserver = null;
const setUpToc = () => {
  if (tocObserver) tocObserver.disconnect();
  const tocLinks = [...document.querySelectorAll(".toc li a")];
  if (!tocLinks.length || !("IntersectionObserver" in window)) return;
  const byId = new Map(tocLinks.map((a) => [decodeURIComponent(a.hash.slice(1)), a]));
  const headings = [...byId.keys()].map((id) => document.getElementById(id)).filter(Boolean);
  const visible = new Set();
  const mark = () => {
    let current = headings.find((h) => visible.has(h));
    if (!current) current = headings.filter((h) => h.getBoundingClientRect().top < 120).pop();
    for (const a of tocLinks) a.classList.toggle("current", Boolean(current) && byId.get(current.id) === a);
  };
  tocObserver = new IntersectionObserver((entries) => {
    for (const e of entries) (e.isIntersecting ? visible.add(e.target) : visible.delete(e.target));
    mark();
  }, { rootMargin: "-80px 0px -60% 0px" });
  headings.forEach((h) => tocObserver.observe(h));
};

// The page's markdown, back from what the reader edited on the page: bold, italics, links and code.
const LIST_MARK = /^(\s*(?:[-*+]|\d+[.)])\s+)/;
const HEADING_MARK = /^(#{1,6}\s+)/;
const plainSpaces = (text) => text.replace(/ /g, " ").replace(/\r\n?/g, "\n");
const around = (inner, mark) => {
  const m = inner.match(/^(\s*)([\s\S]*?)(\s*)$/);
  return m[2] ? `${m[1]}${mark}${m[2]}${mark}${m[3]}` : inner;
};
const toMarkdown = (node) => {
  let out = "";
  for (const n of node.childNodes) {
    if (n.nodeType === Node.TEXT_NODE) { out += n.nodeValue; continue; }
    if (n.nodeType !== Node.ELEMENT_NODE || n.matches(".threads, .composer, .b-alt, .comment-add, ul, ol, form")) continue;
    const inner = toMarkdown(n);
    switch (n.tagName) {
      case "STRONG": case "B": out += around(inner, "**"); break;
      case "EM": case "I": out += around(inner, "*"); break;
      case "S": case "DEL": out += around(inner, "~~"); break;
      case "CODE": out += n.textContent ? "`" + n.textContent + "`" : ""; break;
      case "A": out += inner.trim() ? `[${inner}](${n.getAttribute("href") || ""})` : ""; break;
      // A line break the page already had is "\" + the newline after it in markdown. One typed while
      // editing is a plain newline here; editedMarkdown decides what it means (see there).
      case "BR": out += n.nextSibling && n.nextSibling.nodeType === Node.TEXT_NODE && n.nextSibling.nodeValue.startsWith("\n") ? "\\" : "\n"; break;
      case "IMG": out += `![${n.getAttribute("alt") || ""}](${n.getAttribute("src") || ""})`; break;
      case "DIV": case "P": out += (out && !out.endsWith("\n") ? "\n" : "") + inner; break;
      default: out += inner;
    }
  }
  return out;
};
// The markdown prefix of a passage: a list marker or a heading's hashes. The rest is what you edit.
const prefixOf = (tagName, text) => {
  const m = tagName === "LI" || tagName === "DIV" ? text.match(LIST_MARK) : /^H/.test(tagName) ? text.match(HEADING_MARK) : null;
  return m ? m[1] : "";
};
// True when editing this element on the page gives back exactly this markdown, so nothing changes by accident.
const faithful = (zone, text, prefix) => plainSpaces(toMarkdown(zone)).trim() === plainSpaces(text.slice(prefix.length)).trim();
// What was edited, as markdown. Enter made a blank line (a new paragraph) or a new "- " line (a new
// bullet); Shift+Enter made a single line break, which markdown keeps as a backslash at the line's end.
const editedMarkdown = (zone, prefix) => {
  let body = plainSpaces(toMarkdown(zone)).replace(/[ \t]+\n/g, "\n").replace(/\n{3,}/g, "\n\n").trim().replace(/\\+$/, "").trim();
  body = body.replace(/([^\n\\])\n(?!\n|\s*(?:[-*+]|\d+[.)])\s)/g, "$1\\\n");
  return body ? prefix + body : "";
};
const sameWords = (a, b) => a.replace(/\s+/g, " ").trim() === b.replace(/\s+/g, " ").trim();

// Edit a passage where it stands. A frame shows what you are editing; the text itself looks as it did.
// kind is "p" (a paragraph), "li" (a list item) or "h" (a heading). Enter starts a new paragraph, or a
// new bullet in a list item; Shift+Enter breaks the line within the same paragraph or bullet.
const enterKey = (event) => {
  if (event.key !== "Enter" || event.isComposing) return;
  event.preventDefault();
  const zone = event.currentTarget;
  const kind = zone.dataset.editKind;
  let text = "\n\n";
  if (kind === "li") text = event.shiftKey ? "\n" : `\n${zone.dataset.bullet || "- "}`;
  else if (kind === "p" && event.shiftKey) text = "\n";
  document.execCommand("insertText", false, text);
};
const makeEditable = (zone, kind, prefix = "") => {
  // Line breaks inside a paragraph's markdown show as spaces on the page, so they are spaces while editing.
  const walker = document.createTreeWalker(zone, NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    if (!n.nodeValue.includes("\n")) continue;
    const afterBreak = n.previousSibling && n.previousSibling.nodeName === "BR";
    n.nodeValue = (afterBreak ? n.nodeValue.replace(/^\n/, "") : n.nodeValue).replace(/\n/g, " ");
  }
  zone.contentEditable = "plaintext-only";
  if (zone.contentEditable !== "plaintext-only") zone.contentEditable = "true";
  zone.classList.add("editing");
  zone.dataset.editKind = kind;
  if (kind === "li") zone.dataset.bullet = prefix.trimStart() || "- ";
  zone.addEventListener("keydown", enterKey);
  zone.focus();
  const range = document.createRange();
  range.selectNodeContents(zone);
  range.collapse(false);
  const selection = window.getSelection();
  selection.removeAllRanges();
  selection.addRange(range);
};
const endEditable = (zone) => {
  zone.removeAttribute("contenteditable");
  zone.classList.remove("editing");
  zone.removeEventListener("keydown", enterKey);
  delete zone.dataset.editKind;
  delete zone.dataset.bullet;
};
const editKind = (tagName) => (tagName === "P" ? "p" : /^H/.test(tagName) ? "h" : "li");

// What you see of a passage: itself, or the version of it the page shows now (marked or changed).
const shownOf = (block) => {
  if (block.offsetParent !== null || block.tagName === "LI") return block;
  return [...document.querySelectorAll(`.b-alt[data-for="${block.dataset.block}"]`)].find((el) => el.offsetParent !== null) || block;
};

// Two or more open comments on one passage stack up, the latest on top (see thread_list). A stack opens
// while its passage is highlighted, the others sliding out from under the top card, and stacks again
// when you let go of the passage. stackKey says which passage a stack is on: on a page, the passage it
// follows; beside an interactive page, its group's.
const stackKey = (list) => list.closest(".rail-group")?.dataset.key || anchorOf(list)?.dataset.block || null;
const unfold = (list) => {
  if (!list.classList.contains("folded")) return;
  list.classList.remove("folded", "refolding");
  list.querySelector(":scope > .stack-more")?.setAttribute("aria-expanded", "true");
  if (calm()) return;
  [...list.querySelectorAll(":scope > .thread ~ .thread, :scope > .t-closed")].forEach((el, i) => el.style.setProperty("--i", String(i)));
  list.classList.add("unfolding");
  clearTimeout(list._stackTimer);
  list._stackTimer = setTimeout(() => list.classList.remove("unfolding"), 700);
};
const refold = (list) => {
  if (list.classList.contains("folded") || list.classList.contains("refolding")) return;
  list.querySelector(":scope > .stack-more")?.setAttribute("aria-expanded", "false");
  list.classList.remove("unfolding");
  clearTimeout(list._stackTimer);
  const done = () => { list.classList.remove("refolding"); list.classList.add("folded"); if (window.friiRailRelayout) window.friiRailRelayout(); relayout(); };
  if (calm()) { done(); return; }
  list.classList.add("refolding");
  list._stackTimer = setTimeout(done, 180);
};
const setStacks = (key) => {
  for (const list of document.querySelectorAll(".threads.t-stack")) {
    if (key && stackKey(list) === key) unfold(list);
    else refold(list);
  }
  if (window.friiRailRelayout) window.friiRailRelayout();
  relayout();
};

// Clicking a note highlights the passage it is about, and brings it into view if it isn't.
let focused = null;
const unfocus = () => {
  if (!focused) return;
  focused.el.classList.remove("focused", "focused-edit");
  focused.card?.classList.remove("active");
  focused = null;
};
const clearFocus = () => {
  const had = Boolean(focused);
  unfocus();
  if (had || document.querySelector(".sheet .threads.t-stack:not(.folded)")) setStacks(null);
};
const focusPassage = (key, card) => {
  const block = document.querySelector(`[data-block="${key}"]`);
  if (!block) return false;
  unfocus();
  setStacks(key);
  const shown = shownOf(block);
  shown.classList.add("focused");
  if (card && card.classList.contains("suggestion")) shown.classList.add("focused-edit");
  if (card) card.classList.add("active");
  focused = { el: shown, card, key };
  const box = shown.getBoundingClientRect();
  if (box.top < 70 || box.bottom > window.innerHeight - 20) shown.scrollIntoView({ behavior: "smooth", block: "center" });
  return true;
};

// Hide comments, in the top bar next to Full screen: hides every comment and edit note on the page.
// The choice is remembered on this computer. The button shows only on pages that have comments.
const getCommentsToggle = () => document.querySelector(".comments-toggle");
let commentsHidden = false;
try { commentsHidden = localStorage.getItem("frii-hide-comments") === "1"; } catch {}
const applyCommentsHidden = () => {
  const any = Boolean(document.querySelector(".threads"));
  document.body.classList.toggle("hide-comments", commentsHidden && any);
  const commentsToggle = getCommentsToggle();
  if (!commentsToggle) return;
  commentsToggle.hidden = !any;
  commentsToggle.setAttribute("aria-pressed", String(commentsHidden));
  commentsToggle.querySelector(".label").textContent = commentsHidden ? "Show comments" : "Hide comments";
};
const syncCommentsToggle = () => { applyCommentsHidden(); relayout(); };
// The switch, animated: the comments fade out (or in), and the page slides to its new place instead of
// jumping there.
let switching = 0;
const switchComments = async (hiding) => {
  const sheet = document.querySelector(".sheet");
  const run = ++switching;
  document.body.classList.remove("comments-leaving", "comments-arriving");
  if (!sheet || calm()) { syncCommentsToggle(); return; }
  if (hiding) {
    document.body.classList.add("comments-leaving");
    await new Promise((r) => setTimeout(r, 180));
    if (run !== switching) return;
  }
  const before = sheet.getBoundingClientRect().left;
  applyCommentsHidden();
  layoutSide();
  const after = sheet.getBoundingClientRect().left;
  document.body.classList.remove("comments-leaving");
  if (Math.abs(before - after) > 1) {
    sheet.animate([{ transform: `translateX(${before - after}px)` }, { transform: "none" }], { duration: 420, easing: "cubic-bezier(.22, .8, .24, 1)" });
  }
  if (!hiding) {
    document.body.classList.add("comments-arriving");
    setTimeout(() => { if (run === switching) document.body.classList.remove("comments-arriving"); }, 560);
  }
};
document.addEventListener("click", (event) => {
  if (!event.target.closest(".comments-toggle")) return;
  commentsHidden = !commentsHidden;
  try { localStorage.setItem("frii-hide-comments", commentsHidden ? "1" : "0"); } catch {}
  if (commentsHidden) closePeek();
  switchComments(commentsHidden);
});

// Comments on passages. Point at a paragraph and a speech bubble shows in the margin beside it; press it
// and a small form opens under the paragraph, to comment or to suggest a change. A change is made by
// editing the paragraph right where it stands. Without this file the comments still show and every
// button on them still works.
const setUpComments = () => {
  const composerTemplate = document.getElementById("comment-composer");
  const commentButton = document.querySelector(".comment-add");
  if (composerTemplate && commentButton) setUpComposer(composerTemplate, commentButton);

  syncCommentsToggle();
};

const setUpComposer = (composerTemplate, commentButton) => {
  const sheet = commentButton.closest(".sheet");
  const sourcesTag = document.getElementById("block-sources");
  const sources = sourcesTag ? JSON.parse(sourcesTag.textContent) : {};
  // The passage under the pointer. A marked or changed version of a passage stands for the passage.
  const blockOf = (node) => {
    if (!node || !node.closest || node.closest(".threads, .composer")) return null;
    const alt = node.closest(".b-alt[data-for]");
    if (alt && !alt.parentElement.closest("li[data-block]")) return document.querySelector(`[data-block="${alt.dataset.for}"]`);
    return node.closest("[data-commentable] [data-block]");
  };
  let pointed = null;
  let openForm = null;
  let editing = null;
  // While a change is being suggested the bubble turns purple and stays beside that passage; pressing
  // it again goes back to the words being changed.
  let suggesting = null;
  let backToSuggestion = null;

  // Just right of the passage, level with its middle; on a long passage it stays near the top.
  const placeButton = (block) => {
    const box = shownOf(block).getBoundingClientRect();
    const at = sheet.getBoundingClientRect();
    const size = commentButton.offsetWidth || 46;
    commentButton.style.top = `${Math.max(0, box.top - at.top + Math.max(0, Math.min((box.height - size) / 2, 56)))}px`;
    commentButton.style.left = `${Math.min(box.right - at.left + 12, sheet.clientWidth - size - 4)}px`;
  };
  const point = (block) => {
    if (suggesting || pointed === block) return;
    if (pointed) pointed.classList.remove("pointed");
    pointed = block;
    if (!block) { commentButton.classList.remove("show"); return; }
    block.classList.add("pointed");
    placeButton(block);
    commentButton.classList.add("show");
  };
  const BUTTON_LABEL = commentButton.getAttribute("aria-label");
  const markSuggesting = (block) => {
    suggesting = null;
    if (block) {
      point(block);
      suggesting = block;
      placeButton(block);
      commentButton.classList.add("show");
    }
    commentButton.classList.toggle("suggesting", Boolean(block));
    const label = block ? "Suggesting a change to this passage" : BUTTON_LABEL;
    commentButton.setAttribute("aria-label", label);
    commentButton.title = label;
  };
  commentButton.hidden = false;
  sheet.addEventListener("mouseover", (event) => {
    if (event.target.closest(".comment-add")) return;
    const block = blockOf(event.target);
    if (block) point(block);
  });
  sheet.addEventListener("mouseleave", () => point(null));
  // Keyboard: the bubble follows focus, for instance a link inside the passage.
  sheet.addEventListener("focusin", (event) => { const block = blockOf(event.target); if (block) point(block); });

  // The part of a passage you edit: the passage itself, or a list item's own words without its sublist.
  const editZone = (block) => {
    if (block.tagName !== "LI") return block;
    const orig = block.querySelector(":scope > .b-orig");
    if (orig) return orig;
    const existing = block.querySelector(":scope > .edit-zone");
    if (existing) return existing;
    const zone = document.createElement("span");
    zone.className = "edit-zone";
    const stop = (n) => n.nodeType === Node.ELEMENT_NODE && n.matches("ul, ol, p, div, blockquote, table, pre, form");
    while (block.firstChild && !stop(block.firstChild)) zone.appendChild(block.firstChild);
    block.insertBefore(zone, block.firstChild);
    return zone.textContent.trim() ? zone : null;
  };

  // Make the passage editable where it stands. False when it can't be done faithfully (a table, a
  // quote, a list item with a sublist, unusual markdown): then the form offers a text box instead.
  const startEditing = (block) => {
    const source = sources[block.dataset.block];
    if (!source || !source.exact || !/^(P|LI|H[1-6])$/.test(block.tagName)) return false;
    const prefix = prefixOf(block.tagName, source.text);
    const zone = editZone(block);
    if (!zone || !faithful(zone, source.text, prefix)) return false;
    block.classList.add("editing-block");
    editing = { block, zone, before: zone.innerHTML, prefix };
    makeEditable(zone, editKind(block.tagName), prefix);
    return true;
  };
  const stopEditing = (keep) => {
    if (!editing) return null;
    const snapshot = { ...editing };
    const { block, zone, before } = snapshot;
    endEditable(zone);
    if (!keep) zone.innerHTML = before;
    block.classList.remove("editing-block");
    editing = null;
    return snapshot;
  };

  const close = () => {
    if (!openForm) return;
    markSuggesting(null);
    backToSuggestion = null;
    stopEditing(false);
    document.querySelector("[data-block].commenting")?.classList.remove("commenting");
    openForm.remove();
    openForm = null;
  };

  const detachComposer = (form) => {
    markSuggesting(null);
    backToSuggestion = null;
    document.querySelector("[data-block].commenting")?.classList.remove("commenting");
    form.remove();
    if (openForm === form) openForm = null;
    relayout();
  };

  const open = (block, preset = null) => {
    close();
    const form = composerTemplate.content.firstElementChild.cloneNode(true);
    const key = block.dataset.block;
    const source = sources[key] || {};
    form.querySelector("[name=block]").value = key;
    const text = form.querySelector("textarea[name=text]");
    const newBox = form.querySelector(".composer-new");
    const newText = form.querySelector("textarea[name=new_text]");
    const inPlaceNote = form.querySelector(".composer-inplace");
    const error = form.querySelector(".composer-error");
    const label = form.querySelector(".composer-text-label");
    const submit = form.querySelector("button[type=submit]");
    const kinds = form.querySelector(".composer-kind");
    newText.value = source.text || "";
    // A passage that appears twice in the page can't be changed from here, only commented on.
    if (kinds && !source.exact) kinds.remove();
    let kind = "comment";
    const setKind = (next) => {
      kind = next;
      error.hidden = true;
      label.textContent = label.dataset[kind];
      submit.querySelector(".label").textContent = submit.dataset[kind];
      text.required = kind === "comment";
      if (kind === "suggestion") {
        const inPlace = startEditing(block);
        inPlaceNote.hidden = !inPlace;
        newBox.hidden = inPlace;
        if (!inPlace) newText.focus();
        markSuggesting(block);
        backToSuggestion = () => (editing ? editing.zone.focus() : newText.focus());
      } else {
        markSuggesting(null);
        backToSuggestion = null;
        stopEditing(false);
        inPlaceNote.hidden = true;
        newBox.hidden = true;
        text.focus();
      }
    };
    form.querySelectorAll("input[name=kind][type=radio]").forEach((input) => input.addEventListener("change", () => setKind(input.value)));
    form.querySelector("[data-cancel]").addEventListener("click", close);
    form.addEventListener("keydown", (event) => { if (event.key === "Escape") close(); });
    form.addEventListener("submit", (event) => {
      form._editSnapshot = null;
      if (kind !== "suggestion") return;
      const proposed = editing ? editedMarkdown(editing.zone, editing.prefix) : newText.value.trim();
      if (sameWords(proposed, source.text || "")) {
        event.preventDefault();
        error.textContent = editing ? "Change the text above first." : "Change the text first.";
        error.hidden = false;
        return;
      }
      newText.value = proposed;
      if (editing) form._editSnapshot = stopEditing(true);
    });
    form._detachComposer = () => detachComposer(form);
    form._reopenComposer = (saved, errMsg) => {
      const targetBlock = block.isConnected ? block : document.querySelector(`[data-block="${cssEscape(key)}"]`);
      if (!targetBlock) return;
      open(targetBlock, { ...saved, error: errMsg });
    };
    // The form goes under the passage, after its other versions and its comments. A list item keeps it inside.
    if (block.tagName === "LI") {
      block.appendChild(form);
    } else {
      let last = block;
      while (last.nextElementSibling && last.nextElementSibling.matches(".b-alt, .threads")) last = last.nextElementSibling;
      last.after(form);
    }
    block.classList.add("commenting");
    openForm = form;
    const initKind = preset?.kind === "suggestion" && form.querySelector('input[name=kind][value="suggestion"]') ? "suggestion" : "comment";
    const radio = form.querySelector(`input[name=kind][value="${initKind}"]`);
    if (radio) radio.checked = true;
    setKind(initKind);
    if (preset) {
      if (typeof preset.text === "string") text.value = preset.text;
      if (initKind === "suggestion" && typeof preset.new_text === "string") {
        newText.value = preset.new_text;
        if (editing) {
          stopEditing(false);
          inPlaceNote.hidden = true;
          newBox.hidden = false;
        }
      }
      if (preset.error) {
        error.textContent = preset.error;
        error.hidden = false;
      }
    }
    relayout();
  };
  commentButton.addEventListener("click", () => {
    if (suggesting) { backToSuggestion?.(); return; }
    if (pointed) open(pointed);
  });
};

// An edit note's switch shows its passage as it is, with the change marked, or as it would read.
const showPassage = (key, view) => {
  const block = document.querySelector(`[data-block="${key}"]`);
  if (!block) return;
  block.dataset.show = view;
  for (const b of document.querySelectorAll(`.t-show button[data-for="${key}"]`)) {
    b.classList.toggle("on", b.dataset.show === view);
    b.setAttribute("aria-pressed", String(b.dataset.show === view));
  }
  relayout();
};
document.addEventListener("click", (event) => {
  const more = event.target.closest(".sheet .stack-more");
  if (more) {
    const key = stackKey(more.parentElement);
    if (key) focusPassage(key, null);
    return;
  }
  const button = event.target.closest(".t-show button[data-show]");
  if (button) {
    showPassage(button.dataset.for, button.dataset.show);
    focusPassage(button.dataset.for, button.closest(".thread"));
    return;
  }
  // Clicking a note, anywhere but its buttons and links, highlights its passage. On the comments page,
  // clicking a note opens it in its page. In an open stack, a click on any spot that isn't a button,
  // link or form stacks it again (and lets go of the passage).
  const card = event.target.closest(".thread[data-goto], .thread[data-href]");
  const openStack = event.target.closest(".sheet .threads.t-stack:not(.folded)");
  if (!card) {
    if (openStack && event.target.closest("a, button, summary, form, input, textarea, select, label")) return;
    if (openStack && peek && peek.list === openStack) { closePeek(); return; }
    if (!event.target.closest("dialog, .composer, [contenteditable]")) clearFocus();
    return;
  }
  if (event.target.closest("a, button, summary, form, input, textarea, details[open], dialog")) return;
  if (window.getSelection && String(window.getSelection()).trim()) return;  // selecting text, not clicking
  if (openStack) {
    if (peek && peek.list === openStack) closePeek();
    else clearFocus();
    return;
  }
  if (card.dataset.goto) focusPassage(card.dataset.goto, card);
  else if (card.dataset.href) location.href = card.dataset.href;
});
// Escape lets go of a highlighted passage first (stacking its comments again); only the next Escape
// leaves full screen.
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || event.target.closest("form, dialog") || !focused || peek) return;  // a marker's panel closes itself
  event.stopImmediatePropagation();
  clearFocus();
}, true);

// Revising an edit shown in the text: the suggested version opens for editing right in the page.
document.addEventListener("toggle", (event) => {
  const details = event.target;
  if (!details.matches || !details.matches(".t-revise[data-for]")) return;
  if (details.open) startRevise(details);
  else stopRevise(details, false);
}, true);
const startRevise = (details) => {
  const key = details.dataset.for;
  const zone = document.querySelector(`.b-applied[data-for="${key}"]`);
  const area = details.querySelector("textarea[name=new_text]");
  if (!zone || zone.classList.contains("b-removed") || !area) return;
  const prefix = prefixOf(zone.tagName === "DIV" ? "LI" : zone.tagName, area.value);
  if (!faithful(zone, area.value, prefix)) return;  // the text box stays
  const block = document.querySelector(`[data-block="${key}"]`);
  details._revise = { zone, prefix, before: zone.innerHTML, view: block.dataset.show, key };
  area.hidden = true;
  details.querySelector(".t-revise-inplace").hidden = false;
  showPassage(key, "applied");
  makeEditable(zone, editKind(zone.tagName), prefix);
  focusPassage(key, details.closest(".thread"));
};
const stopRevise = (details, keep) => {
  const state = details._revise;
  if (!state) return;
  endEditable(state.zone);
  if (!keep) {
    state.zone.innerHTML = state.before;
    showPassage(state.key, state.view);
  }
  details.querySelector("textarea[name=new_text]").hidden = false;
  details.querySelector(".t-revise-inplace").hidden = true;
  details._revise = null;
};
document.addEventListener("click", (event) => {
  const cancel = event.target.closest(".t-revise-cancel");
  if (cancel) cancel.closest("details").open = false;
});
// Your own comment or reply: Edit opens its text in its place, with the caret at the end; Cancel puts
// the text back as it was. Remove asks once ("Keep it" closes the question).
document.addEventListener("toggle", (event) => {
  const box = event.target;
  if (!box.matches || !box.matches(".t-own > details") || !box.open) return;
  for (const other of box.parentElement.querySelectorAll(":scope > details[open]")) if (other !== box) other.open = false;
  const area = box.querySelector("textarea");
  if (area) {
    area.focus({ preventScroll: true });
    area.setSelectionRange(area.value.length, area.value.length);
  }
  box.scrollIntoView({ block: "nearest" });  // in the pop-up it may open below what shows
}, true);
document.addEventListener("click", (event) => {
  const cancel = event.target.closest(".t-own-cancel");
  if (!cancel) return;
  const box = cancel.closest("details");
  const area = box.querySelector("textarea");
  if (area) area.value = area.defaultValue;
  box.open = false;
});
// Before a revision is sent, the edited text goes into the form.
document.addEventListener("submit", (event) => {
  const details = event.target.closest(".t-revise");
  const state = details && details._revise;
  if (!state) return;
  details.querySelector("textarea[name=new_text]").value = editedMarkdown(state.zone, state.prefix);
}, true);

// Conversations: "2 replies" opens the whole conversation in a pop-up over the page, with a box to
// reply. Done (or Escape, or a click outside) closes it and you're back where you were reading.
const convoDialog = document.createElement("dialog");
convoDialog.className = "convo-dialog";
convoDialog.setAttribute("aria-label", "Conversation");
let convoHome = null;
// Its own text size, just outside its top right corner: − / 100% / +, or the keys −, + and 0 while it's
// open (outside the reply box). Bigger makes the whole pop-up and its text bigger; remembered on this computer.
const CONVO_ZOOMS = [0.8, 0.9, 1, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.8, 2];
const CONVO_ZOOM_KEY = "frii-reply-size";
let convoZoomAt = CONVO_ZOOMS.indexOf(1);
const convoZoom = document.getElementById("convo-zoom")?.content.firstElementChild.cloneNode(true) || null;
const setConvoZoom = (index, remember = true) => {
  convoZoomAt = Math.max(0, Math.min(CONVO_ZOOMS.length - 1, index));
  const z = CONVO_ZOOMS[convoZoomAt];
  convoDialog.style.setProperty("--convo-zoom", String(z));
  if (convoZoom) {
    convoZoom.querySelector(".zoom-level").textContent = `${Math.round(z * 100)}%`;
    convoZoom.querySelector('[data-czoom="-1"]').disabled = convoZoomAt === 0;
    convoZoom.querySelector('[data-czoom="1"]').disabled = convoZoomAt === CONVO_ZOOMS.length - 1;
  }
  if (remember) try { localStorage.setItem(CONVO_ZOOM_KEY, String(z)); } catch {}
};
if (convoZoom) {
  convoDialog.appendChild(convoZoom);
  let saved = 1;
  try { saved = Number(localStorage.getItem(CONVO_ZOOM_KEY)) || 1; } catch {}
  setConvoZoom(CONVO_ZOOMS.includes(saved) ? CONVO_ZOOMS.indexOf(saved) : CONVO_ZOOMS.indexOf(1), false);
  // The pop-up stays in the middle of the screen and grows on every side, so the buttons move from
  // under your pointer. A click where a size button was, a moment after it, does the same again,
  // whatever is under the pointer now: another size button, or the dark outside that would close it.
  // At the edges of the screen the pop-up stops growing and its text goes on growing inside it.
  const stepConvo = (by) => setConvoZoom(by === 0 ? CONVO_ZOOMS.indexOf(1) : convoZoomAt + by);
  let lastStep = null;
  convoDialog.addEventListener("click", (event) => {
    const button = event.target.closest?.("[data-czoom]");
    const spot = lastStep?.spot;
    const again = spot && performance.now() - lastStep.at < 1500 && button !== lastStep.button
      && event.clientX >= spot.left - 6 && event.clientX <= spot.right + 6 && event.clientY >= spot.top - 6 && event.clientY <= spot.bottom + 6;
    if (again) {
      event.preventDefault();
      event.stopImmediatePropagation();
      lastStep.at = performance.now();
      stepConvo(lastStep.by);
    } else if (button && !button.disabled && convoZoom.contains(button)) {
      lastStep = { button, by: Number(button.dataset.czoom), spot: button.getBoundingClientRect(), at: performance.now() };
      stepConvo(lastStep.by);
    }
  }, true);
  convoDialog.addEventListener("close", () => { lastStep = null; });
  convoDialog.addEventListener("keydown", (event) => {
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    if (event.target.closest("input, textarea, select, [contenteditable]:not([contenteditable=false])")) return;
    const by = { "+": 1, "=": 1, "-": -1, "−": -1, "0": 0 }[event.key];
    if (by === undefined) return;
    event.preventDefault();
    event.stopPropagation();  // not the page's own text size behind it
    stepConvo(by);
  });
}
const openConversation = (details, focusReply) => {
  if (!convoDialog.isConnected) document.body.appendChild(convoDialog);
  if (convoDialog.open) convoDialog.close();
  const body = details.querySelector(":scope > .convo");
  if (!body || typeof convoDialog.showModal !== "function") { details.open = true; return; }
  convoHome = details;
  convoDialog.appendChild(body);
  convoDialog.showModal();
  const list = body.querySelector(".convo-scroll");
  list.scrollTop = list.scrollHeight;
  if (focusReply) body.querySelector(".convo-reply textarea")?.focus();
  else body.querySelector(".convo-done")?.focus();
};
convoDialog.addEventListener("close", () => {
  const body = convoDialog.querySelector(".convo");
  if (body && convoHome && convoHome.isConnected) convoHome.appendChild(body);
  else if (body) body.remove();
  convoHome = null;
  rescueToastStack();
});
convoDialog.addEventListener("click", (event) => {
  if (event.target === convoDialog || event.target.closest(".convo-done")) convoDialog.close();
});
document.addEventListener("click", (event) => {
  const summary = event.target.closest(".t-convo > summary");
  if (!summary) return;
  event.preventDefault();
  const details = summary.parentElement;
  const replies = details.querySelectorAll(".t-event").length > 1;
  openConversation(details, !replies);
});

// Full screen: comments and edits sit in a column beside the text, each next to its passage. Notes
// that would overlap are pushed down, in page order.
let layoutFrame = 0;
const anchorOf = (list) => {
  if (list.parentElement.matches("li[data-block]")) return list.parentElement;
  let el = list.previousElementSibling;
  while (el && el.matches(".b-alt")) el = el.previousElementSibling;
  return el && el.matches("[data-block]") ? el : null;
};
// From 120% up (the size it starts at), and whenever the column no longer fits beside the text, the page
// stands in the middle and the comments wait in small markers in the margin to the right of the text,
// each beside its passage; a marker opens its passage's comments in full.
// Below 120% the comment column takes the room the screen has. It aims for about a third of the width (360px to
// 720px); the page keeps its width (900px at 100%) when there is room for both, and otherwise gives up to
// a fifth of it. Room left over goes to the column first, up to 720px, and only then to the margins.
// With no room for the column even so, the comments wait in markers.
const FIT = { minCol: 360, maxCol: 720, share: 0.34, gap: 26, edge: 8, minShare: 0.8, markersFrom: 1.2 };
const fitColumn = (reader, z) => {
  if (z >= FIT.markersFrom - 0.001) return null;
  const room = reader.clientWidth - FIT.gap - FIT.edge;
  const want = 900 * z;
  const aim = Math.min(FIT.maxCol, Math.max(FIT.minCol, room * FIT.share));
  if (room - want >= aim) return { sheet: want, col: Math.min(FIT.maxCol, room - want) };
  if (room - aim >= want * FIT.minShare) return { sheet: room - aim, col: aim };
  if (room - want * FIT.minShare >= FIT.minCol) return { sheet: want * FIT.minShare, col: room - want * FIT.minShare };
  return null;
};
// A marker opens its passage's comments right under the passage, in the flow of the page and at the
// page's size; the text below moves down. Every button on them works as usual.
let peek = null;
const closePeek = () => {
  if (!peek) return;
  const { list, key } = peek;
  list.classList.remove("peeking");
  list.querySelector(":scope > .peek-head")?.remove();
  document.querySelector(`.peek-mark[data-key="${key}"]`)?.classList.remove("on");
  peek = null;
  clearFocus();
  relayout();
};
const openPeek = (mark) => {
  const key = mark.dataset.key;
  if (peek && peek.key === key) { closePeek(); return; }
  closePeek();
  const sheet = mark.closest(".sheet");
  const list = [...sheet.querySelectorAll(".threads")].find((l) => anchorOf(l)?.dataset.block === key);
  if (!list) return;
  const head = document.createElement("div");
  head.className = "peek-head";
  head.innerHTML = '<strong>Comments on this passage</strong><button type="button" class="btn ghost small peek-close" aria-label="Close" title="Close (Esc)">✕</button>';
  list.prepend(head);
  list.classList.add("peeking");
  peek = { key, list };
  mark.classList.add("on");
  focusPassage(key, null);
  relayout();
  const box = list.getBoundingClientRect();
  if (box.bottom > window.innerHeight - 20) list.scrollIntoView({ behavior: calm() ? "auto" : "smooth", block: "nearest" });
  head.querySelector(".peek-close").focus({ preventScroll: true });
};
document.addEventListener("click", (event) => {
  const mark = event.target.closest(".peek-mark");
  if (mark) { event.preventDefault(); openPeek(mark); return; }
  if (event.target.closest(".peek-close")) closePeek();
});
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || !peek || event.target.closest("dialog, form")) return;
  event.stopImmediatePropagation();
  closePeek();
}, true);
const readZoom = () => Number(getComputedStyle(document.body).getPropertyValue("--read-zoom")) || 1;
const placeMarkers = (sheet, lists) => {
  const old = new Map([...sheet.querySelectorAll(".peek-mark")].map((m) => [m.dataset.key, m]));
  const base = sheet.getBoundingClientRect().top;
  const icon = document.querySelector(".comment-add svg");
  let last = -Infinity;
  for (const list of lists) {
    const open = Number(list.dataset.open || 0);
    const anchor = anchorOf(list);
    if (!open || !anchor) continue;
    const key = anchor.dataset.block;
    let mark = old.get(key);
    old.delete(key);
    if (!mark) {
      mark = document.createElement("button");
      mark.type = "button";
      mark.className = "peek-mark";
      mark.dataset.key = key;
      if (icon) mark.appendChild(icon.cloneNode(true));
      mark.appendChild(document.createElement("span"));
      sheet.appendChild(mark);
    }
    mark.classList.toggle("has-edit", Boolean(list.querySelector(":scope > .thread.suggestion")));
    mark.classList.toggle("on", Boolean(peek && peek.key === key));
    mark.title = `${open} comment${open === 1 ? "" : "s"} on this passage`;
    mark.setAttribute("aria-label", mark.title);
    mark.querySelector("span").textContent = String(open);
    const top = Math.max(shownOf(anchor).getBoundingClientRect().top - base - 6, last + 56);
    mark.style.top = `${top}px`;
    last = top;
  }
  for (const stale of old.values()) stale.remove();
};
const layoutSide = () => {
  const sheet = document.querySelector(".sheet");
  if (!sheet) return;
  const lists = [...sheet.querySelectorAll(".threads")];
  const reading = document.body.classList.contains("reading-mode");
  const z = readZoom();
  const reader = sheet.closest(".reader");
  const wide = reading && window.innerWidth >= 1180 && Boolean(reader);
  const showing = lists.length > 0 && !document.body.classList.contains("hide-comments");
  const fit = wide && showing ? fitColumn(reader, z) : null;
  const markers = wide && showing && !fit;
  document.body.classList.toggle("read-markers", markers);
  document.body.classList.toggle("read-fit", Boolean(fit));
  // With no comments on the page, it stands alone in the middle, as with the comments hidden.
  document.body.classList.toggle("read-alone", reading && lists.length === 0);
  if (fit) {
    document.body.style.setProperty("--fit-sheet", `${Math.floor(fit.sheet)}px`);
    document.body.style.setProperty("--fit-col", `${Math.floor(fit.col)}px`);
  }
  if (markers) { sheet.style.minHeight = ""; placeMarkers(sheet, lists); return; }
  for (const old of sheet.querySelectorAll(".peek-mark")) old.remove();
  if (peek) closePeek();
  const side = reading && lists.length > 0 && getComputedStyle(lists[0]).position === "absolute";
  sheet.style.minHeight = "";
  if (!side) { for (const list of lists) list.style.top = ""; return; }
  const base = sheet.getBoundingClientRect().top;
  let bottom = -Infinity;
  for (const list of lists) {
    const anchor = anchorOf(list);
    const want = anchor ? shownOf(anchor).getBoundingClientRect().top - base : bottom + 14;
    const top = Math.max(want, bottom + 14);
    list.style.top = `${top}px`;
    bottom = top + list.offsetHeight;
  }
  if (bottom + 40 > sheet.offsetHeight) sheet.style.minHeight = `${bottom + 40}px`;
};
const relayout = () => {
  cancelAnimationFrame(layoutFrame);
  layoutFrame = requestAnimationFrame(layoutSide);
};
let sideObserver = null;
const watchLayout = () => {
  if (sideObserver) sideObserver.disconnect();
  if (!("ResizeObserver" in window)) return;
  sideObserver = new ResizeObserver(relayout);
  for (const el of document.querySelectorAll(".sheet .prose, .sheet .lead, .sheet .threads")) sideObserver.observe(el);
};
window.addEventListener("resize", relayout);
document.addEventListener("toggle", relayout, true);
if (document.fonts) document.fonts.ready.then(relayout);

// The Full screen button, in the top bar of every document: the page alone, without the menus. It
// stays on while you comment and edit; Escape or the button leaves it.
const getFullscreenButton = () => document.querySelector(".fullscreen-toggle");
const hasCover = () => document.body.classList.contains("has-cover");
const setReading = (on) => {
  const wasOn = document.body.classList.contains("reading-mode");
  document.body.classList.toggle("reading-mode", on);
  const fullscreenButton = getFullscreenButton();
  if (fullscreenButton) {
    fullscreenButton.setAttribute("aria-pressed", String(on));
    const label = fullscreenButton.querySelector(".label");
    if (label) {
      label.textContent = hasCover()
        ? (on ? "Close article" : "Open article")
        : (on ? "Exit full screen" : "Full screen");
    }
  }
  try { sessionStorage.setItem("frii-reading", on ? "1" : "0"); } catch {}
  // A main paper: opening the article starts at its top; closing it goes back to the cover.
  if (hasCover() && on !== wasOn && !location.hash) window.scrollTo(0, 0);
  relayout();
  // The interactive page's comment column measures itself again once it shows.
  if (on !== wasOn && document.body.classList.contains("has-frame")) window.dispatchEvent(new Event("resize"));
};
const toggleReading = async (on) => {
  setReading(on);
  try {
    if (on && document.documentElement.requestFullscreen && !document.fullscreenElement) await document.documentElement.requestFullscreen();
    else if (!on && document.fullscreenElement) await document.exitFullscreen();
  } catch {}
};
document.addEventListener("click", (event) => {
  if (event.target.closest("[data-open-article]")) { toggleReading(true); return; }
  if (event.target.closest(".fullscreen-toggle")) {
    toggleReading(!document.body.classList.contains("reading-mode"));
  }
});
document.addEventListener("fullscreenchange", () => {
  if (!document.fullscreenElement && getFullscreenButton()) setReading(false);
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && getFullscreenButton() && document.body.classList.contains("reading-mode") && !document.fullscreenElement && !event.target.closest("form, dialog")) {
    setReading(false);
  }
});
window.addEventListener("hashchange", () => {
  if (hasCover() && location.hash.length > 1 && !document.body.classList.contains("reading-mode")) setReading(true);
});

const initReadingMode = () => {
  if (getFullscreenButton()) {
    // Documents open in full-screen reading mode by default (unless a cover is shown or the user exited).
    let savedReading = null;
    try { savedReading = sessionStorage.getItem("frii-reading"); } catch {}
    const startReading = hasCover()
      ? (savedReading === "1" || location.hash.length > 1)
      : (savedReading !== "0");
    setReading(startReading);
  } else {
    document.body.classList.remove("reading-mode", "read-markers", "read-fit", "read-alone");
    try { sessionStorage.removeItem("frii-reading"); } catch {}
  }
};
initReadingMode();

// Text size in full screen: 120% to start, smaller and bigger in steps of 10%, from 70% to 200%, the
// page always in the middle. Remembered on this computer. Keys: + and - (or =), 0 for 120%.
const ZOOMS = [0.7, 0.8, 0.9, 1, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.8, 2];
const ZOOM_DEFAULT = 1.2;
const ZOOM_KEY = "frii-read-size";
const getZoomTools = () => document.querySelector(".zoom-tools");
let zoomAt = ZOOMS.indexOf(ZOOM_DEFAULT);
const setZoom = (index, remember = true) => {
  zoomAt = Math.max(0, Math.min(ZOOMS.length - 1, index));
  const z = ZOOMS[zoomAt];
  document.body.style.setProperty("--read-zoom", String(z));
  const zoomTools = getZoomTools();
  if (zoomTools) {
    zoomTools.querySelector(".zoom-level").textContent = `${Math.round(z * 100)}%`;
    zoomTools.querySelector('[data-zoom="-1"]').disabled = zoomAt === 0;
    zoomTools.querySelector('[data-zoom="1"]').disabled = zoomAt === ZOOMS.length - 1;
  }
  if (remember) try { localStorage.setItem(ZOOM_KEY, String(z)); } catch {}
  relayout();
};
const stepZoom = (by) => {
  // Keep the passage at the middle of the screen where it was.
  const middle = window.innerHeight / 2;
  const at = document.elementFromPoint(window.innerWidth / 2, middle)?.closest("[data-block], h1, h2, h3, p, li");
  const before = at ? at.getBoundingClientRect().top : null;
  setZoom(by === 0 ? ZOOMS.indexOf(ZOOM_DEFAULT) : zoomAt + by);
  if (at) requestAnimationFrame(() => requestAnimationFrame(() => window.scrollBy(0, at.getBoundingClientRect().top - before)));
};
const initZoom = () => {
  if (!getZoomTools()) return;
  let saved = ZOOM_DEFAULT;
  try { saved = Number(localStorage.getItem(ZOOM_KEY)) || ZOOM_DEFAULT; } catch {}
  setZoom(ZOOMS.includes(saved) ? ZOOMS.indexOf(saved) : ZOOMS.indexOf(ZOOM_DEFAULT), false);
};
initZoom();
document.addEventListener("click", (event) => {
  const button = event.target.closest(".zoom-tools [data-zoom]");
  if (button) stepZoom(Number(button.dataset.zoom));
});
document.addEventListener("keydown", (event) => {
  if (!getZoomTools() || !document.body.classList.contains("reading-mode") || event.metaKey || event.ctrlKey || event.altKey) return;
  if (event.target.closest("input, textarea, select, [contenteditable]:not([contenteditable=false]), dialog")) return;
  const by = { "+": 1, "=": 1, "-": -1, "\u2212": -1, "0": 0 }[event.key];
  if (by === undefined) return;
  event.preventDefault();
  stepZoom(by);
});

// Clicking any internal /page/... link enters true browser fullscreen (hiding browser tabs & chrome)
// using the click's user activation, and swaps the document in place so the browser stays fullscreen.
const openPageInTrueFullscreen = async (url) => {
  const reqFs = (document.documentElement.requestFullscreen && !document.fullscreenElement)
    ? document.documentElement.requestFullscreen().catch(() => {})
    : null;
  document.body.style.cursor = "progress";
  try {
    const response = await fetch(url.pathname + url.search, { credentials: "same-origin" });
    if (!response.ok) { window.location.href = url.href; return; }
    const finalUrl = new URL(response.url || url.href, window.location.href);
    if (finalUrl.origin !== window.location.origin || !finalUrl.pathname.startsWith("/page/")) {
      window.location.href = finalUrl.href;
      return;
    }
    const html = await response.text();
    const fresh = new DOMParser().parseFromString(html, "text/html");
    const main = fresh.querySelector("main.content");
    const here = document.querySelector("main.content");
    if (!main || !here || fresh.body.classList.contains("has-frame") || !fresh.querySelector(".fullscreen-toggle")) {
      window.location.href = finalUrl.href;
      return;
    }
    const freshActions = fresh.querySelector(".topbar .actions");
    const hereActions = document.querySelector(".topbar .actions");
    if (freshActions && hereActions) hereActions.replaceWith(document.importNode(freshActions, true));
    const freshNav = fresh.querySelector("aside.sidebar nav.nav");
    const hereNav = document.querySelector("aside.sidebar nav.nav");
    if (freshNav && hereNav) hereNav.replaceWith(document.importNode(freshNav, true));
    document.title = fresh.title || document.title;
    document.body.classList.toggle("has-cover", fresh.body.classList.contains("has-cover"));
    document.body.classList.toggle("has-frame", fresh.body.classList.contains("has-frame"));
    here.replaceWith(document.importNode(main, true));
    history.pushState({ spaPage: true }, "", finalUrl.pathname + finalUrl.search + url.hash);
    initZoom();
    setReading(!hasCover() || url.hash.length > 1);
    setUpPage();
    if (url.hash.length > 1) showTarget(false);
    else window.scrollTo(0, 0);
    if (reqFs) await reqFs;
  } catch {
    window.location.href = url.href;
  } finally {
    document.body.style.cursor = "";
  }
};
document.addEventListener("click", (event) => {
  if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const link = event.target.closest("a[href]");
  if (!link || link.target || link.hasAttribute("download")) return;
  let url;
  try { url = new URL(link.href, window.location.href); } catch { return; }
  if (url.origin !== window.location.origin) return;
  if (!url.pathname.startsWith("/page/")) return;
  if (url.pathname === window.location.pathname && url.search === window.location.search) return;
  event.preventDefault();
  openPageInTrueFullscreen(url);
});
window.addEventListener("popstate", () => {
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
  window.location.reload();
});

// Comment, task, outreach, reply, notification and settings forms save without leaving the page.
// Optimistic updates paint at 0ms and reconcile cleanly when the server responds, rolling back
// deterministically with a toast on error.

const showFormError = (form, text) => {
  if (!form || !form.isConnected) return;
  let box = form.querySelector(".composer-error, .form-error");
  if (!box) {
    box = document.createElement("p");
    box.className = "form-error";
    form.appendChild(box);
  }
  box.textContent = text;
  box.hidden = false;
};

let inFlightCount = 0;
const mutationSeq = new Map();
const nextSeq = (key) => {
  const s = (mutationSeq.get(key) || 0) + 1;
  mutationSeq.set(key, s);
  return s;
};
const isLatest = (key, seq) => !key || mutationSeq.get(key) === seq;

window.addEventListener("beforeunload", (event) => {
  if (inFlightCount > 0) {
    event.preventDefault();
    event.returnValue = "";
  }
});

// Keep the open conversation modal updated in place (zero close/reopen flicker).
const reconcileOpenConvo = (openConvoId, draft, hadReplyFocus, forceBottom = false) => {
  if (!openConvoId || !convoDialog.open) return null;
  const nextDetails = document.querySelector(`.t-convo[data-thread="${cssEscape(openConvoId)}"]`);
  const nextConvo = nextDetails?.querySelector(":scope > .convo");
  if (!nextDetails || !nextConvo) {
    convoDialog.close();
    return null;
  }
  const prevConvo = convoDialog.querySelector(":scope > .convo");
  const prevScroll = prevConvo?.querySelector(".convo-scroll");
  const wasNearBottom = !prevScroll || (prevScroll.scrollHeight - prevScroll.scrollTop - prevScroll.clientHeight < 60);
  const prevTop = prevScroll ? prevScroll.scrollTop : 0;
  if (prevConvo) prevConvo.replaceWith(nextConvo);
  else convoDialog.appendChild(nextConvo);
  convoHome = nextDetails;
  const nextArea = nextConvo.querySelector(".convo-reply textarea");
  if (nextArea && draft) nextArea.value = draft;
  const nextScroll = nextConvo.querySelector(".convo-scroll");
  if (nextScroll) {
    nextScroll.scrollTop = (forceBottom || wasNearBottom) ? nextScroll.scrollHeight : prevTop;
  }
  if (hadReplyFocus && nextArea) nextArea.focus({ preventScroll: true });
  return openConvoId;
};

const applyNav = (nav) => {
  if (!nav || typeof nav !== "object") return;
  const updateBadge = (href, val, title) => {
    if (typeof val !== "number") return;
    const item = document.querySelector(`.sidebar .nav-item[href="${href}"]`);
    if (!item) return;
    let badge = item.querySelector(".count");
    if (val > 0) {
      if (!badge) {
        badge = document.createElement("span");
        badge.className = "count";
        if (title) badge.title = title;
        item.appendChild(badge);
      }
      badge.textContent = String(val);
    } else if (badge) {
      badge.remove();
    }
  };
  updateBadge("/tasks", nav.my_tasks, "Open tasks for you");
  updateBadge("/meetings", nav.meetings);
  if (typeof nav.unread === "number" && window.friiBell) window.friiBell.setCount(nav.unread);
};

const parseFragmentEl = (html) => {
  const tpl = document.createElement("template");
  tpl.innerHTML = String(html || "").trim();
  return tpl.content.firstElementChild;
};

const adjustColumnCount = (col, delta) => {
  if (!col) return;
  const badge = col.querySelector(".column-head .count, .column-head .tag");
  if (!badge) return;
  const current = badge.dataset.count !== undefined ? Number(badge.dataset.count) : parseInt(badge.textContent, 10) || 0;
  const more = Number(badge.dataset.more || 0);
  const next = Math.max(0, current + delta);
  badge.dataset.count = String(next);
  badge.textContent = more > 0 ? `${next}+${more}` : String(next);
};

const syncColumnEmpty = (col) => {
  if (!col) return;
  const cardsWrap = col.querySelector(".column-cards");
  if (!cardsWrap) return;
  const live = cardsWrap.querySelectorAll(":scope > .task-card:not(.vanishing)").length;
  let empty = cardsWrap.querySelector(":scope > .column-empty");
  if (live > 0) {
    if (empty) empty.hidden = true;
  } else {
    if (!empty) {
      empty = document.createElement("p");
      empty.className = "column-empty";
      empty.textContent = col.dataset.status === "done"
        ? "Done tasks land here."
        : "Nothing here. Drag a card in, or add a task.";
      cardsWrap.prepend(empty);
    }
    empty.hidden = false;
  }
};

const updateConvoSummaryCount = (details, delta) => {
  const summary = details?.querySelector(":scope > summary");
  if (!summary) return null;
  const snap = {
    html: summary.innerHTML,
    hadReplies: summary.classList.contains("has-replies"),
    count: summary.dataset.replyCount,
  };
  const prev = summary.dataset.replyCount !== undefined
    ? Number(summary.dataset.replyCount)
    : (() => {
      const m = summary.textContent.match(/(\d+)/);
      return m ? Number(m[1]) : 0;
    })();
  const next = Math.max(0, prev + delta);
  summary.dataset.replyCount = String(next);
  summary.classList.toggle("has-replies", next > 0);
  setButtonLabel(summary, next > 0 ? `${next} ${next === 1 ? "reply" : "replies"}` : "Reply");
  return () => {
    summary.innerHTML = snap.html;
    summary.classList.toggle("has-replies", snap.hadReplies);
    if (snap.count !== undefined) summary.dataset.replyCount = snap.count;
    else delete summary.dataset.replyCount;
  };
};

const applyFragments = async (fragments, location, opts = {}) => {
  if (!fragments || typeof fragments !== "object") return false;
  const keys = Object.keys(fragments);
  if (!keys.length) return false;

  const openConvoId = convoDialog.open ? convoHome?.dataset.thread : null;
  const convoDraft = openConvoId ? (convoDialog.querySelector(".convo-reply textarea")?.value || "") : "";
  const convoHadFocus = Boolean(openConvoId && document.activeElement?.matches?.(".convo-reply textarea"));
  let applied = false;
  let commentsTouched = false;

  if (fragments.selectors && typeof fragments.selectors === "object") {
    for (const [sel, html] of Object.entries(fragments.selectors)) {
      const target = document.querySelector(sel);
      const next = parseFragmentEl(html);
      if (target && next) {
        target.replaceWith(next);
        applied = true;
      }
    }
  }

  if (fragments.thread) {
    const spec = typeof fragments.thread === "string" ? { html: fragments.thread } : fragments.thread;
    const next = parseFragmentEl(spec.html);
    if (next) {
      const tid = spec.id || next.dataset.threadId || next.id.replace(/^t-/, "");
      const existing = tid ? document.getElementById(`t-${tid}`) : null;
      const pending = opts.pendingNode && opts.pendingNode.isConnected ? opts.pendingNode : null;
      if (existing) {
        existing.replaceWith(next);
        applied = true;
        commentsTouched = true;
      } else if (pending) {
        pending.replaceWith(next);
        applied = true;
        commentsTouched = true;
      }
    }
  }

  if (fragments.threads) {
    const entries = typeof fragments.threads === "object" && fragments.threads.block
      ? [[fragments.threads.block, fragments.threads.html]]
      : Object.entries(fragments.threads);
    for (const [blockKey, html] of entries) {
      const next = parseFragmentEl(html);
      const railGroup = document.querySelector(`.frame-rail .rail-group[data-key="${cssEscape(blockKey)}"]`);
      if (railGroup) {
        const oldList = railGroup.querySelector(":scope > .threads");
        if (next) {
          if (oldList) oldList.replaceWith(next);
          else railGroup.appendChild(next);
        } else if (oldList) {
          oldList.remove();
        }
        applied = true;
        commentsTouched = true;
        continue;
      }
      const block = document.querySelector(`[data-block="${cssEscape(blockKey)}"]`);
      if (block) {
        let existingList = null;
        if (block.tagName === "LI") {
          existingList = block.querySelector(":scope > .threads");
        } else {
          let sib = block.nextElementSibling;
          while (sib && sib.matches(".b-alt")) sib = sib.nextElementSibling;
          if (sib && sib.matches(".threads")) existingList = sib;
        }
        if (next) {
          if (existingList) existingList.replaceWith(next);
          else if (block.tagName === "LI") block.appendChild(next);
          else {
            let last = block;
            while (last.nextElementSibling && last.nextElementSibling.matches(".b-alt")) last = last.nextElementSibling;
            last.after(next);
          }
        } else if (existingList) {
          existingList.remove();
        }
        applied = true;
        commentsTouched = true;
      }
    }
  }

  if (fragments.replies) {
    const next = parseFragmentEl(fragments.replies);
    const current = document.querySelector("dialog[open] section.replies") || document.getElementById("replies");
    if (next && current) {
      current.replaceWith(next);
      applied = true;
    }
  }

  if (fragments.task_sheet) {
    const next = parseFragmentEl(fragments.task_sheet);
    if (next) {
      if (taskDialog.open) {
        taskDialog.replaceChildren(next);
        applied = true;
      } else {
        const sheet = document.querySelector("main.content .task-sheet");
        if (sheet) {
          sheet.replaceWith(next);
          applied = true;
        }
      }
    }
  }

  if (fragments.task_board) {
    const tb = fragments.task_board;
    if (typeof tb === "string") {
      const next = parseFragmentEl(tb);
      const board = document.querySelector(".board");
      if (next && board) {
        board.replaceWith(next);
        applied = true;
      }
    } else if (typeof tb === "object") {
      if (tb.board) {
        const next = parseFragmentEl(tb.board);
        const board = document.querySelector(".board");
        if (next && board) { board.replaceWith(next); applied = true; }
      }
      if (tb.card_id && tb.html !== undefined) {
        const card = document.getElementById(`k-${tb.card_id}`);
        const nextCard = tb.html ? parseFragmentEl(tb.html) : null;
        const targetCol = tb.status ? document.querySelector(`.column[data-status="${cssEscape(tb.status)}"]`) : null;
        if (nextCard && targetCol) {
          const oldCol = card?.closest(".column");
          if (card && oldCol && oldCol !== targetCol) {
            card.remove();
            adjustColumnCount(oldCol, -1);
            syncColumnEmpty(oldCol);
            targetCol.querySelector(".column-cards")?.prepend(nextCard);
            adjustColumnCount(targetCol, 1);
            syncColumnEmpty(targetCol);
          } else if (card) {
            card.replaceWith(nextCard);
          } else {
            targetCol.querySelector(".column-cards")?.prepend(nextCard);
            adjustColumnCount(targetCol, 1);
            syncColumnEmpty(targetCol);
          }
          applied = true;
        } else if (!nextCard && card) {
          const oldCol = card.closest(".column");
          card.remove();
          if (oldCol) { adjustColumnCount(oldCol, -1); syncColumnEmpty(oldCol); }
          applied = true;
        }
      }
      if (tb.canceled !== undefined) {
        const existing = document.querySelector(".canceled-tasks");
        const next = tb.canceled ? parseFragmentEl(tb.canceled) : null;
        if (existing && next) existing.replaceWith(next);
        else if (existing && !next) existing.remove();
        else if (!existing && next) document.querySelector(".board")?.after(next);
        applied = true;
      }
      if (typeof tb.mine_open === "number") {
        const mineTab = document.querySelector('.filter-tabs a[href="/tasks?who=mine"]');
        if (mineTab) {
          let c = mineTab.querySelector(".count");
          if (tb.mine_open > 0) {
            if (!c) { c = document.createElement("span"); c.className = "count"; mineTab.append(" ", c); }
            c.textContent = String(tb.mine_open);
          } else if (c) {
            c.remove();
          }
        }
      }
    }
  }

  if (fragments.connections_row && typeof fragments.connections_row === "object") {
    const row = document.getElementById(`c-${fragments.connections_row.id}`);
    const next = parseFragmentEl(fragments.connections_row.html);
    if (row && next) { row.replaceWith(next); applied = true; }
  }
  if (fragments.connections_table) {
    const next = parseFragmentEl(fragments.connections_table);
    const wrap = document.querySelector(".table-paper");
    if (next && wrap) { wrap.replaceWith(next); applied = true; }
  }
  if (fragments.connections_stats) {
    const next = parseFragmentEl(fragments.connections_stats);
    const strip = document.querySelector(".stat-strip");
    if (next && strip) { strip.replaceWith(next); applied = true; }
  }
  if (fragments.person_about) {
    const next = parseFragmentEl(fragments.person_about);
    const box = document.querySelector(".about-box");
    if (next && box) { box.replaceWith(next); applied = true; }
  }
  if (fragments.bell_panel) {
    const bp = document.querySelector(".bell-panel");
    const page = document.querySelector(".bell-page");
    if (bp) bp.innerHTML = fragments.bell_panel;
    if (page) page.innerHTML = fragments.bell_panel;
    applied = true;
  }
  if (typeof fragments.bell_unread === "number" && window.friiBell) {
    window.friiBell.setCount(fragments.bell_unread);
    applied = true;
  }
  if (fragments.settings) {
    const next = parseFragmentEl(fragments.settings);
    const stack = document.querySelector(".settings-stack");
    if (next && stack) { stack.replaceWith(next); applied = true; }
  }

  if (!applied) return false;

  if (openConvoId) reconcileOpenConvo(openConvoId, convoDraft, convoHadFocus, Boolean(opts.replied));
  if (commentsTouched) {
    syncCommentsToggle();
    watchLayout();
    relayout();
    if (window.friiRail) await window.friiRail.refresh();
  }
  if (opts.showAboutSaved) {
    const pill = document.querySelector(".about-form .inline-saved");
    if (pill) {
      pill.textContent = "Saved";
      pill.classList.remove("saving");
      pill.hidden = false;
    }
  }
  if (location && !opts.skipHistory) {
    try {
      const u = new URL(location, window.location.href);
      if (u.pathname === window.location.pathname) history.replaceState(null, "", u.href);
    } catch {}
  }
  return true;
};

const swapPageFromHtml = async (location, html, opts = {}) => {
  const keepTask = Boolean(opts.keepTask);
  const url = new URL(location, window.location.href);
  const fresh = html ? new DOMParser().parseFromString(html, "text/html") : null;
  const main = fresh && fresh.querySelector("main.content");
  const here = document.querySelector("main.content");
  if (!main || !here) { window.location.href = url.href; return; }

  const openConvoId = convoDialog.open ? convoHome?.dataset.thread : null;
  const convoDraft = openConvoId ? (convoDialog.querySelector(".convo-reply textarea")?.value || "") : "";
  const convoHadFocus = Boolean(openConvoId && document.activeElement?.matches?.(".convo-reply textarea"));

  // A page with an interactive reading page keeps its frame (moving it would reload it, and lose your
  // place): only what is around it is swapped, and open frame dialogs update in place.
  const frame = here.querySelector("iframe.reading-frame");
  const freshFrame = main.querySelector("iframe.reading-frame");
  if (frame && freshFrame && frame.getAttribute("src") === freshFrame.getAttribute("src")) {
    const openStack = document.querySelector(".frame-rail .threads.t-stack:not(.folded)");
    const stacked = openStack ? stackKey(openStack) : null;
    for (const part of [".frame-bar", ".frame-rail", "#block-sources", "#comment-composer"]) {
      const now = here.querySelector(part);
      const next = main.querySelector(part);
      if (now && next) now.replaceWith(document.importNode(next, true));
    }
    const openFrameDialog = here.querySelector(".frame-dialogs dialog[open]");
    if (openFrameDialog) {
      const freshMatch = main.querySelector(`.frame-dialogs dialog#${cssEscape(openFrameDialog.id)}`);
      const nowSection = openFrameDialog.querySelector(":scope > section");
      const nextSection = freshMatch?.querySelector(":scope > section");
      if (nowSection && nextSection) nowSection.replaceWith(document.importNode(nextSection, true));
    } else {
      const nowDialogs = here.querySelector(".frame-dialogs");
      const nextDialogs = main.querySelector(".frame-dialogs");
      if (nowDialogs && nextDialogs) nowDialogs.replaceWith(document.importNode(nextDialogs, true));
    }
    document.title = fresh.title;
    history.replaceState(null, "", url.href);
    applyCommentsHidden();
    for (const list of document.querySelectorAll(".frame-rail .threads.t-stack")) {
      if (stacked && stackKey(list) === stacked) {
        list.classList.remove("folded");
        list.querySelector(":scope > .stack-more")?.setAttribute("aria-expanded", "true");
      }
    }
    const keptConvoId = reconcileOpenConvo(openConvoId, convoDraft, convoHadFocus, Boolean(opts.replied));
    if (window.friiRail) await window.friiRail.refresh();
    showTarget(true, { keptConvoId });
    return;
  }

  if (!keepTask && taskDialog.open) taskDialog.close();
  const y = window.scrollY;
  const peeking = peek && peek.key;
  // A stack that was open stays open (and its passage highlighted), so you can work through it.
  const stacked = focused && document.querySelector(".sheet .threads.t-stack:not(.folded)") ? focused.key : null;
  closePeek();
  clearFocus();
  here.replaceChildren(...[...main.childNodes].map((n) => document.importNode(n, true)));
  const nav = fresh.querySelector(".sidebar .nav");
  const oldNav = document.querySelector(".sidebar .nav");
  if (nav && oldNav) oldNav.replaceWith(document.importNode(nav, true));
  document.title = fresh.title;
  history.replaceState(null, "", url.href);
  setUpPage();
  layoutSide();
  window.scrollTo(0, y);

  const keptConvoId = reconcileOpenConvo(openConvoId, convoDraft, convoHadFocus, Boolean(opts.replied));
  // A marker's panel that was open stays open, while its passage still has open comments.
  const mark = peeking && document.querySelector(`.peek-mark[data-key="${cssEscape(peeking)}"]`);
  if (mark) openPeek(mark);
  else if (stacked && [...document.querySelectorAll(".sheet .threads.t-stack")].some((l) => stackKey(l) === stacked)) {
    const list = [...document.querySelectorAll(".sheet .threads.t-stack")].find((l) => stackKey(l) === stacked);
    list.classList.remove("folded");
    list.querySelector(":scope > .stack-more")?.setAttribute("aria-expanded", "true");
    focusPassage(stacked, null);
  }
  if (opts.showAboutSaved) {
    const pill = document.querySelector(".about-form .inline-saved");
    if (pill) {
      pill.textContent = "Saved";
      pill.classList.remove("saving");
      pill.hidden = false;
    }
  }
  showTarget(true, { keptConvoId });
};

const swapPage = async (location, opts = false) => {
  const options = typeof opts === "boolean" ? { keepTask: opts } : (opts || {});
  const url = new URL(location, window.location.href);
  const response = await fetch(url.pathname + url.search, { credentials: "same-origin" });
  const html = response.ok ? await response.text() : null;
  await swapPageFromHtml(url.href, html, options);
};

const CLOSING = new Set(["resolve", "decline", "accept"]);
const calm = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const vanish = (card) => new Promise((done) => {
  if (!card) { done(); return; }
  if (calm()) { card.style.display = "none"; done(); return; }
  card.style.height = `${card.offsetHeight}px`;
  void card.offsetHeight;
  card.classList.add("vanishing");
  let finished = false;
  const end = () => { if (!finished) { finished = true; done(); } };
  card.addEventListener("transitionend", (e) => { if (e.target === card && e.propertyName === "height") end(); });
  setTimeout(end, 420);
});
const unvanish = (card) => {
  if (!card) return;
  card.classList.remove("vanishing");
  card.style.height = "";
  card.style.display = "";
};

// Shared optimistic move for a task card (used by quick Mark done, modal/page buttons, and drag-and-drop).
const moveTaskOptimistic = (tid, targetStatus) => {
  const card = document.getElementById(`k-${tid}`);
  const oldCol = card?.closest(".column") || null;
  const oldNext = card?.nextElementSibling || null;
  const oldClasses = card ? card.className : "";
  const targetCol = document.querySelector(`.column[data-status="${cssEscape(targetStatus)}"]`);
  const quickDoneForm = card?.querySelector('.task-quick form input[name="status"][value="done"]')?.closest("form") || null;
  const hadQuickHidden = quickDoneForm ? quickDoneForm.hidden : false;
  let vanishPromise = null;

  if (card && oldCol) {
    if (targetStatus === "canceled") {
      vanishPromise = vanish(card);
      adjustColumnCount(oldCol, -1);
      syncColumnEmpty(oldCol);
    } else if (targetCol && oldCol !== targetCol) {
      card.classList.remove("todo", "doing", "done", "canceled");
      card.classList.add(targetStatus);
      if (quickDoneForm) quickDoneForm.hidden = targetStatus === "done";
      targetCol.querySelector(".column-cards")?.prepend(card);
      adjustColumnCount(oldCol, -1);
      adjustColumnCount(targetCol, 1);
      syncColumnEmpty(oldCol);
      syncColumnEmpty(targetCol);
    }
  }

  const sheet = document.querySelector(`dialog.task-dialog .task-sheet[data-id="${cssEscape(tid)}"], main.content .task-sheet[data-id="${cssEscape(tid)}"]`);
  const statusTag = sheet?.querySelector(".status-tag") || null;
  const oldTagClass = statusTag ? statusTag.className : "";
  const oldTagText = statusTag ? statusTag.textContent : "";
  const moveButtons = sheet ? [...sheet.querySelectorAll(".task-move .move-btn")] : [];
  const oldBtnStates = moveButtons.map((b) => ({
    btn: b,
    on: b.classList.contains("on"),
    disabled: b.disabled,
    ariaCurrent: b.getAttribute("aria-current"),
  }));

  if (statusTag) {
    statusTag.className = `tag status-tag ${targetStatus}`;
    statusTag.textContent = STATUS_NAMES[targetStatus] || targetStatus;
  }
  if (moveButtons.length) {
    for (const b of moveButtons) {
      const match = b.value === targetStatus;
      b.classList.toggle("on", match);
      b.disabled = match;
      if (match) b.setAttribute("aria-current", "true");
      else b.removeAttribute("aria-current");
    }
  }

  return {
    vanishPromise,
    rollback: () => {
      if (card && oldCol) {
        if (targetStatus === "canceled") {
          unvanish(card);
          adjustColumnCount(oldCol, 1);
          syncColumnEmpty(oldCol);
        } else if (targetCol && oldCol !== targetCol) {
          card.className = oldClasses;
          if (quickDoneForm) quickDoneForm.hidden = hadQuickHidden;
          const wrap = oldCol.querySelector(".column-cards");
          if (wrap) {
            if (oldNext && oldNext.parentElement === wrap) wrap.insertBefore(card, oldNext);
            else wrap.appendChild(card);
          }
          adjustColumnCount(targetCol, -1);
          adjustColumnCount(oldCol, 1);
          syncColumnEmpty(targetCol);
          syncColumnEmpty(oldCol);
        }
      }
      if (statusTag) {
        statusTag.className = oldTagClass;
        statusTag.textContent = oldTagText;
      }
      for (const s of oldBtnStates) {
        s.btn.classList.toggle("on", s.on);
        s.btn.disabled = s.disabled;
        if (s.ariaCurrent !== null) s.btn.setAttribute("aria-current", s.ariaCurrent);
        else s.btn.removeAttribute("aria-current");
      }
    },
  };
};

// Apply 0ms optimistic DOM mutation for any intercepted form action.
// Returns { targetKey, rollback, onSuccess, waitBeforeReconcile, skipFormSaving, skipSwap, stripHash, pendingNode, replied, showAboutSaved }.
const applyOptimistic = (form, data, submitter) => {
  const action = form.getAttribute("action") || "";
  const step = String(data.get("action") || "");
  const user = me() || { name: "You", first: "You", slug: "" };

  // 1. New passage comment or suggestion (/comments/new)
  if (action === "/comments/new") {
    const blockKey = String(data.get("block") || "");
    const kind = String(data.get("kind") || "comment");
    const text = String(data.get("text") || "");
    const newText = String(data.get("new_text") || "");
    const snapshot = form._editSnapshot || null;
    const isRail = Boolean(form.closest(".frame-rail"));
    const railGroup = isRail ? form.closest(".rail-group") : null;
    const wasComposerOnly = Boolean(railGroup?.classList.contains("composer-only"));
    const reopen = form._reopenComposer;

    form._detachComposer?.();

    const card = document.createElement("article");
    card.className = `thread ${kind === "suggestion" ? "suggestion" : "comment"} open pending`;
    if (blockKey) card.dataset.goto = blockKey;
    const tagCls = kind === "suggestion" ? "violet" : "blue";
    const tagIcon = kind === "suggestion" ? "pencil" : "message";
    const tagText = kind === "suggestion" ? "Suggested edit" : "Comment";
    let diffHtml = "";
    if (kind === "suggestion") {
      const removal = !newText.trim();
      diffHtml = `<div class="t-diff-label">${removal ? "Remove this passage" : "The suggested change"}</div>`
        + (removal ? "" : `<div class="t-change" dir="auto">${formatTextHtml(newText)}</div>`);
    }
    card.innerHTML =
      `<header class="t-head">${renderAvatar(user, "sm")}<strong>${escapeHtml(user.name)}</strong>`
      + `<span class="tag ${tagCls}">${iconSvg(tagIcon, 13)}${tagText}</span>`
      + `<span class="pending-pill">Saving...</span><span class="when">just now</span></header>`
      + diffHtml
      + (text.trim() ? `<div class="prose t-text" dir="auto">${formatTextHtml(text)}</div>` : "");

    let createdWrap = null;
    let list = null;
    let prevOpen = null;
    let unfolded = false;

    if (railGroup) {
      railGroup.classList.remove("composer-only", "composing");
      list = railGroup.querySelector(":scope > .threads");
      if (!list) {
        list = document.createElement("div");
        list.className = "threads";
        list.dataset.open = "1";
        createdWrap = list;
        railGroup.appendChild(list);
      } else {
        prevOpen = list.dataset.open;
        list.dataset.open = String((Number(list.dataset.open || 0)) + 1);
      }
      list.prepend(card);
      if (window.friiRailRelayout) window.friiRailRelayout();
    } else if (blockKey) {
      const block = document.querySelector(`[data-block="${cssEscape(blockKey)}"]`);
      if (block) {
        if (block.tagName === "LI") {
          list = block.querySelector(":scope > .threads");
        } else {
          let sib = block.nextElementSibling;
          while (sib && sib.matches(".b-alt")) sib = sib.nextElementSibling;
          if (sib && sib.matches(".threads")) list = sib;
        }
        if (!list) {
          list = document.createElement("div");
          list.className = "threads";
          list.dataset.open = "1";
          createdWrap = list;
          if (block.tagName === "LI") block.appendChild(list);
          else {
            let last = block;
            while (last.nextElementSibling && last.nextElementSibling.matches(".b-alt")) last = last.nextElementSibling;
            last.after(list);
          }
        } else {
          prevOpen = list.dataset.open;
          list.dataset.open = String((Number(list.dataset.open || 0)) + 1);
          if (list.classList.contains("folded")) {
            list.classList.remove("folded");
            unfolded = true;
          }
        }
        list.prepend(card);
        syncCommentsToggle();
        relayout();
      }
    }

    return {
      targetKey: `block:${blockKey}`,
      skipFormSaving: true,
      pendingNode: card,
      rollback: (errMsg) => {
        card.remove();
        if (createdWrap) createdWrap.remove();
        else if (list) {
          if (prevOpen !== null) list.dataset.open = prevOpen;
          if (unfolded) list.classList.add("folded");
        }
        if (railGroup && wasComposerOnly && !railGroup.querySelector(".thread")) railGroup.remove();
        if (snapshot && snapshot.zone && snapshot.zone.isConnected) {
          snapshot.zone.innerHTML = snapshot.before;
        }
        if (typeof reopen === "function") reopen({ kind, text, new_text: newText }, errMsg);
        syncCommentsToggle();
        relayout();
        if (window.friiRailRelayout) window.friiRailRelayout();
        showToast(errMsg);
      },
    };
  }

  // 2-6. Comment actions (/comments/act)
  if (action === "/comments/act") {
    const tid = String(data.get("id") || "");
    const targetKey = `thread:${tid}`;

    // 2. Agree / Disagree
    if (step === "agree" || step === "disagree") {
      const agreeBtn = form.querySelector('button[name="action"][value="agree"]');
      const disagreeBtn = form.querySelector('button[name="action"][value="disagree"]');
      const threadCard = form.closest(".thread") || convoHome?.closest(".thread");
      const approvalsEl = threadCard?.querySelector(".t-approvals") || null;

      const snap = {
        agreeOn: Boolean(agreeBtn?.classList.contains("on")),
        agreeAria: agreeBtn?.getAttribute("aria-pressed"),
        disagreeOn: Boolean(disagreeBtn?.classList.contains("on")),
        disagreeNo: Boolean(disagreeBtn?.classList.contains("no")),
        disagreeAria: disagreeBtn?.getAttribute("aria-pressed"),
        approvalsHtml: approvalsEl?.innerHTML,
        approvalsData: approvalsEl?.dataset.approvals,
        approvalsDone: Boolean(approvalsEl?.classList.contains("done")),
      };

      const bumpApprovals = (delta) => {
        if (!approvalsEl || !delta) return;
        const m = approvalsEl.textContent.match(/(\d+)\s+of\s+(\d+)/);
        const cur = approvalsEl.dataset.approvals !== undefined ? Number(approvalsEl.dataset.approvals) : (m ? Number(m[1]) : 0);
        const need = approvalsEl.dataset.needed !== undefined ? Number(approvalsEl.dataset.needed) : (m ? Number(m[2]) : 3);
        const next = Math.max(0, cur + delta);
        approvalsEl.dataset.approvals = String(next);
        approvalsEl.classList.toggle("done", next >= need);
        const svg = approvalsEl.querySelector(":scope > svg.icon");
        if (svg) approvalsEl.replaceChildren(svg, document.createTextNode(`${next} of ${need} approvals`));
        else approvalsEl.textContent = `${next} of ${need} approvals`;
      };

      if (step === "agree" && agreeBtn) {
        const nowOn = !snap.agreeOn;
        agreeBtn.classList.toggle("on", nowOn);
        agreeBtn.setAttribute("aria-pressed", String(nowOn));
        if (nowOn && snap.disagreeOn && disagreeBtn) {
          disagreeBtn.classList.remove("on", "no");
          disagreeBtn.setAttribute("aria-pressed", "false");
        }
        bumpApprovals(nowOn ? 1 : -1);
      } else if (step === "disagree" && disagreeBtn) {
        const nowOn = !snap.disagreeOn;
        disagreeBtn.classList.toggle("on", nowOn);
        disagreeBtn.classList.toggle("no", nowOn);
        disagreeBtn.setAttribute("aria-pressed", String(nowOn));
        if (nowOn && snap.agreeOn && agreeBtn) {
          agreeBtn.classList.remove("on");
          agreeBtn.setAttribute("aria-pressed", "false");
          bumpApprovals(-1);
        }
      }

      return {
        targetKey,
        skipFormSaving: true,
        rollback: (errMsg) => {
          if (agreeBtn) {
            agreeBtn.classList.toggle("on", snap.agreeOn);
            if (snap.agreeAria !== null) agreeBtn.setAttribute("aria-pressed", snap.agreeAria);
          }
          if (disagreeBtn) {
            disagreeBtn.classList.toggle("on", snap.disagreeOn);
            disagreeBtn.classList.toggle("no", snap.disagreeNo);
            if (snap.disagreeAria !== null) disagreeBtn.setAttribute("aria-pressed", snap.disagreeAria);
          }
          if (approvalsEl && snap.approvalsHtml !== undefined) {
            approvalsEl.innerHTML = snap.approvalsHtml;
            approvalsEl.classList.toggle("done", snap.approvalsDone);
            if (snap.approvalsData !== undefined) approvalsEl.dataset.approvals = snap.approvalsData;
          }
          showToast(errMsg);
        },
      };
    }

    // 3. Reply in conversation
    if (step === "reply") {
      const textarea = form.querySelector("textarea[name=text]");
      const replyText = String(data.get("text") || "");
      const convo = form.closest(".convo");
      const eventsList = convo?.querySelector(".t-events");
      const scrollBox = convo?.querySelector(".convo-scroll");
      const details = form.closest(".t-convo") || convoHome;

      if (textarea) textarea.value = "";
      let li = null;
      if (eventsList) {
        li = document.createElement("li");
        li.className = "t-event t-reply pending";
        li.innerHTML =
          `${renderAvatar(user, "sm")}<div class="grow">`
          + `<div class="t-event-head"><strong>${escapeHtml(user.name)}</strong>`
          + `<span class="pending-pill">Saving...</span><span class="when">just now</span></div>`
          + `<div class="prose t-text" dir="auto">${formatTextHtml(replyText)}</div></div>`;
        eventsList.appendChild(li);
        if (scrollBox) scrollBox.scrollTop = scrollBox.scrollHeight;
        else li.scrollIntoView({ block: "nearest" });
      }
      const restoreSummary = updateConvoSummaryCount(details, 1);

      return {
        targetKey,
        skipFormSaving: true,
        replied: true,
        rollback: (errMsg) => {
          li?.remove();
          restoreSummary?.();
          if (textarea && textarea.isConnected) {
            textarea.value = replyText;
            textarea.focus();
          }
          showFormError(form, errMsg);
          showToast(errMsg);
        },
      };
    }

    // 4. Edit own comment or reply
    if (step === "edit") {
      const newText = String(data.get("text") || "");
      const isReply = Boolean(data.get("reply"));
      const editDetails = form.closest(".t-own-edit");
      const textarea = form.querySelector("textarea[name=text]");
      const targets = [];

      const collectTarget = (container, headSel, beforeSel) => {
        if (!container) return;
        const textEl = container.querySelector(":scope > .t-text");
        const head = container.querySelector(headSel);
        const existingEdited = head?.querySelector(".t-edited") || null;
        targets.push({
          container,
          head,
          beforeSel,
          hadText: Boolean(textEl),
          prevHtml: textEl ? textEl.innerHTML : "",
          addedTextEl: null,
          addedEditedEl: null,
          hadEdited: Boolean(existingEdited),
        });
      };

      if (isReply) {
        collectTarget(form.closest(".t-event")?.querySelector(":scope > .grow"), ":scope > .t-event-head", ":scope > .t-own");
      } else {
        const firstGrow = form.closest(".t-event.t-first")?.querySelector(":scope > .grow");
        if (firstGrow) collectTarget(firstGrow, ":scope > .t-event-head", ":scope > .t-own");
        const card = form.closest(".thread") || convoHome?.closest(".thread");
        if (card) collectTarget(card, ":scope > .t-head", ":scope > .t-own");
      }

      if (editDetails) editDetails.open = false;
      const prevDefaultValue = textarea ? textarea.defaultValue : null;
      if (textarea) textarea.defaultValue = newText;
      const html = formatTextHtml(newText);

      for (const t of targets) {
        let textEl = t.container.querySelector(":scope > .t-text");
        if (html) {
          if (!textEl) {
            textEl = document.createElement("div");
            textEl.className = "prose t-text";
            textEl.dir = "auto";
            const anchor = t.container.querySelector(t.beforeSel);
            if (anchor) anchor.before(textEl);
            else t.container.appendChild(textEl);
            t.addedTextEl = textEl;
          }
          textEl.innerHTML = html;
        } else if (textEl) {
          textEl.innerHTML = "";
        }
        if (t.head && !t.hadEdited) {
          const ed = document.createElement("span");
          ed.className = "t-edited";
          ed.textContent = "edited";
          const when = t.head.querySelector(".when");
          if (when) when.before(ed);
          else t.head.appendChild(ed);
          t.addedEditedEl = ed;
        }
      }

      return {
        targetKey,
        skipFormSaving: true,
        rollback: (errMsg) => {
          for (const t of targets) {
            if (t.addedTextEl) t.addedTextEl.remove();
            else {
              const textEl = t.container.querySelector(":scope > .t-text");
              if (textEl) textEl.innerHTML = t.prevHtml;
            }
            if (t.addedEditedEl) t.addedEditedEl.remove();
          }
          if (editDetails && editDetails.isConnected) editDetails.open = true;
          if (textarea && textarea.isConnected) {
            if (prevDefaultValue !== null) textarea.defaultValue = prevDefaultValue;
            textarea.value = newText;
          }
          showFormError(form, errMsg);
          showToast(errMsg);
        },
      };
    }

    // 5. Delete reply or top-level comment
    if (step === "delete") {
      if (data.get("reply")) {
        const li = form.closest(".t-event");
        const removeDetails = form.closest(".t-own-remove");
        const details = form.closest(".t-convo") || convoHome;
        if (removeDetails) removeDetails.open = false;
        const gone = vanish(li);
        const restoreSummary = updateConvoSummaryCount(details, -1);
        return {
          targetKey,
          skipFormSaving: true,
          waitBeforeReconcile: gone,
          rollback: (errMsg) => {
            unvanish(li);
            restoreSummary?.();
            showToast(errMsg);
          },
        };
      }
      const card = form.closest(".thread") || convoHome?.closest(".thread");
      const list = card?.closest(".threads");
      const prevOpen = list ? list.dataset.open : null;
      if (convoDialog.open) convoDialog.close();
      const gone = vanish(card);
      if (list && prevOpen !== null) list.dataset.open = String(Math.max(0, Number(prevOpen) - 1));
      return {
        targetKey,
        skipFormSaving: true,
        stripHash: true,
        waitBeforeReconcile: gone,
        rollback: (errMsg) => {
          unvanish(card);
          if (list && prevOpen !== null) list.dataset.open = prevOpen;
          showToast(errMsg);
        },
      };
    }

    // 6. Resolve / Decline / Accept / Reopen
    if (CLOSING.has(step)) {
      const card = form.closest(".thread") || convoHome?.closest(".thread");
      const list = card?.closest(".threads");
      const prevOpen = list ? list.dataset.open : null;
      const gotoKey = step === "accept" ? card?.dataset.goto : null;
      const block = gotoKey ? document.querySelector(`[data-block="${cssEscape(gotoKey)}"]`) : null;
      const prevShow = block ? block.dataset.show : null;

      if (convoDialog.open) convoDialog.close();
      const gone = vanish(card);
      if (list && prevOpen !== null) list.dataset.open = String(Math.max(0, Number(prevOpen) - 1));
      if (gotoKey && block) showPassage(gotoKey, "applied");

      return {
        targetKey,
        skipFormSaving: true,
        stripHash: true,
        waitBeforeReconcile: gone,
        rollback: (errMsg) => {
          unvanish(card);
          if (list && prevOpen !== null) list.dataset.open = prevOpen;
          if (gotoKey && block && prevShow) showPassage(gotoKey, prevShow);
          showToast(errMsg);
        },
      };
    }

    if (step === "reopen") {
      const card = form.closest(".thread");
      submitter?.classList.add("is-busy");
      card?.classList.add("pending");
      return {
        targetKey,
        skipFormSaving: true,
        rollback: (errMsg) => {
          submitter?.classList.remove("is-busy");
          card?.classList.remove("pending");
          showToast(errMsg);
        },
      };
    }
  }

  // 7. Page-level reply (/reply)
  if (action === "/reply") {
    const textarea = form.querySelector("textarea[name=text]");
    const replyText = String(data.get("text") || "");
    const section = form.closest("section.replies") || document.getElementById("replies");
    const listWrap = section?.querySelector(".replies-list") || null;
    const emptyNote = section?.querySelector(".replies-empty, :scope > p.muted") || null;
    const totalTag = section?.querySelector("[data-reply-total], .board-head .tag") || null;
    const prevTotal = totalTag ? totalTag.textContent : null;
    const wasEmptyVisible = emptyNote ? !emptyNote.hidden : false;

    if (textarea) textarea.value = "";
    if (emptyNote) emptyNote.hidden = true;
    if (totalTag) totalTag.textContent = String((parseInt(totalTag.textContent, 10) || 0) + 1);

    const card = document.createElement("article");
    card.className = "note-card pending";
    card.innerHTML =
      `<header>${renderAvatar(user, "md")}<strong>${escapeHtml(user.name)}</strong>`
      + `<span class="pending-pill">Saving...</span><span class="when">Today</span></header>`
      + `<div class="prose" dir="auto">${formatTextHtml(replyText)}</div>`;

    if (listWrap) listWrap.appendChild(card);
    else form.before(card);
    card.scrollIntoView({ behavior: calm() ? "auto" : "smooth", block: "nearest" });

    return {
      targetKey: "page-replies",
      skipFormSaving: true,
      pendingNode: card,
      rollback: (errMsg) => {
        card.remove();
        if (emptyNote && wasEmptyVisible) emptyNote.hidden = false;
        if (totalTag && prevTotal !== null) totalTag.textContent = prevTotal;
        if (textarea && textarea.isConnected) {
          textarea.value = replyText;
          textarea.focus();
        }
        showFormError(form, errMsg);
        showToast(errMsg);
      },
    };
  }

  // 8. New task (/tasks/new)
  if (action === "/tasks/new") {
    const title = String(data.get("title") || "").trim();
    const notes = String(data.get("notes") || "").trim();
    const due = String(data.get("due") || "").trim();
    const where = String(data.get("where") || "").trim();
    const forSlugs = data.getAll("for").map(String);
    const box = form.closest("details#new-task") || document.getElementById("new-task");

    if (box) box.open = false;
    form.reset();

    const todoCol = document.querySelector('.column[data-status="todo"]');
    const cardsWrap = todoCol?.querySelector(".column-cards");
    let card = null;
    if (todoCol && cardsWrap) {
      const everyone = forSlugs.includes("everyone");
      const assigned = forSlugs.filter((s) => s !== "everyone");
      const isMine = everyone || (user.slug && assigned.includes(user.slug));
      let peopleHtml = "";
      if (everyone) peopleHtml += `<span class="tag everyone-tag">${iconSvg("users", 13)}Everyone</span>`;
      for (const slug of assigned) {
        const found = team.find((m) => m.slug === slug);
        const pname = found ? found.name.replace(/\s*\(mentor\)$/, "") : slug;
        peopleHtml += `<span class="task-person" data-slug="${escapeHtml(slug)}" title="${escapeHtml(pname)}">${renderAvatar(pname, "sm")}</span>`;
      }
      if (!everyone && !assigned.length) peopleHtml = '<span class="muted small">Nobody yet</span>';
      const preview = notes.length > 140 ? `${notes.slice(0, 139).replace(/\s+\S*$/, "")}...` : notes;

      card = document.createElement("article");
      card.className = `task-card todo${isMine ? " mine" : ""} pending`;
      card.innerHTML =
        `<span class="task-title" dir="auto">${escapeHtml(title)}</span>`
        + (preview ? `<p class="task-notes" dir="auto">${escapeHtml(preview)}</p>` : "")
        + `<footer class="task-foot"><span class="task-people">${peopleHtml}</span>`
        + `<span class="task-meta">${due ? `<span class="due">${iconSvg("calendar", 13)}${escapeHtml(due)}</span>` : ""}`
        + `<span class="pending-pill">Saving...</span></span></footer>`;
      cardsWrap.prepend(card);
      adjustColumnCount(todoCol, 1);
      syncColumnEmpty(todoCol);
    }

    return {
      targetKey: "tasks-board",
      skipFormSaving: true,
      pendingNode: card,
      rollback: (errMsg) => {
        if (card) {
          card.remove();
          adjustColumnCount(todoCol, -1);
          syncColumnEmpty(todoCol);
        }
        if (box) box.open = true;
        const setVal = (name, val) => { const el = form.querySelector(`[name="${name}"]`); if (el) el.value = val; };
        setVal("title", title);
        setVal("notes", notes);
        setVal("due", due);
        setVal("where", where);
        form.querySelectorAll('input[name="for"]').forEach((cb) => { cb.checked = forSlugs.includes(cb.value); });
        showFormError(form, errMsg);
        showToast(errMsg);
      },
    };
  }

  // 9-12. Task actions (/tasks/act)
  if (action === "/tasks/act") {
    const tid = String(data.get("id") || "");
    const targetKey = `task:${tid}`;

    // 9. Mark my part done
    if (step === "part") {
      const card = document.getElementById(`k-${tid}`);
      const sheet = document.querySelector(`dialog.task-dialog .task-sheet[data-id="${cssEscape(tid)}"], main.content .task-sheet[data-id="${cssEscape(tid)}"]`);
      const cardBtn = card?.querySelector('.task-quick form input[name="action"][value="part"]')?.closest("form")?.querySelector("button") || null;
      const sheetBtn = sheet?.querySelector('.task-parts form input[name="action"][value="part"]')?.closest("form")?.querySelector("button") || null;
      const wasDone = cardBtn
        ? cardBtn.classList.contains("on") || cardBtn.getAttribute("aria-pressed") === "true"
        : Boolean(sheetBtn?.classList.contains("ghost"));
      const nowDone = !wasDone;
      const delta = nowDone ? 1 : -1;
      const rollbacks = [];

      if (cardBtn) {
        const prevHtml = cardBtn.innerHTML;
        const prevOn = cardBtn.classList.contains("on");
        const prevAria = cardBtn.getAttribute("aria-pressed");
        cardBtn.classList.toggle("on", nowDone);
        cardBtn.setAttribute("aria-pressed", String(nowDone));
        setButtonLabel(cardBtn, nowDone ? "My part's done" : "Mark my part done");
        rollbacks.push(() => {
          cardBtn.innerHTML = prevHtml;
          cardBtn.classList.toggle("on", prevOn);
          if (prevAria !== null) cardBtn.setAttribute("aria-pressed", prevAria);
        });
      }

      const progress = card?.querySelector(".task-progress");
      if (progress) {
        const barFill = progress.querySelector(".bar > span");
        const countEl = progress.querySelector(".small");
        const m = countEl?.textContent.match(/(\d+)\s*\/\s*(\d+)/);
        const curDone = progress.dataset.done !== undefined ? Number(progress.dataset.done) : (m ? Number(m[1]) : 0);
        const total = progress.dataset.total !== undefined ? Number(progress.dataset.total) : (m ? Number(m[2]) : 1);
        const nextDone = Math.max(0, Math.min(total, curDone + delta));
        const prevWidth = barFill ? barFill.style.width : "";
        const prevText = countEl ? countEl.textContent : "";
        const prevDataDone = progress.dataset.done;
        progress.dataset.done = String(nextDone);
        if (barFill) barFill.style.width = `${Math.round((100 * nextDone) / Math.max(1, total))}%`;
        if (countEl) countEl.textContent = `${nextDone}/${total}`;
        rollbacks.push(() => {
          if (prevDataDone !== undefined) progress.dataset.done = prevDataDone;
          if (barFill) barFill.style.width = prevWidth;
          if (countEl) countEl.textContent = prevText;
        });
      }

      if (card && user.slug) {
        const chip = card.querySelector(`.task-person[data-slug="${cssEscape(user.slug)}"]`);
        if (chip) {
          const prevHtml = chip.innerHTML;
          const prevDone = chip.classList.contains("done");
          chip.classList.toggle("done", nowDone);
          const existingTick = chip.querySelector(".tick");
          if (nowDone && !existingTick) {
            const tick = document.createElement("span");
            tick.className = "tick";
            tick.innerHTML = iconSvg("check", 10);
            chip.appendChild(tick);
          } else if (!nowDone && existingTick) {
            existingTick.remove();
          }
          rollbacks.push(() => { chip.innerHTML = prevHtml; chip.classList.toggle("done", prevDone); });
        }
      }

      if (sheetBtn) {
        const prevHtml = sheetBtn.innerHTML;
        const prevGhost = sheetBtn.classList.contains("ghost");
        sheetBtn.classList.toggle("ghost", nowDone);
        setButtonLabel(sheetBtn, nowDone ? "Take back my part" : "Mark my part done");
        rollbacks.push(() => { sheetBtn.innerHTML = prevHtml; sheetBtn.classList.toggle("ghost", prevGhost); });
      }
      const partsSection = sheet?.querySelector(".task-parts");
      if (partsSection) {
        const labelSpan = partsSection.querySelector(".task-section-label span");
        const prevLabel = labelSpan ? labelSpan.textContent : "";
        const curDone = partsSection.dataset.done !== undefined ? Number(partsSection.dataset.done) : (parseInt(prevLabel, 10) || 0);
        const total = partsSection.dataset.total !== undefined ? Number(partsSection.dataset.total) : partsSection.querySelectorAll(".parts li").length;
        const nextDone = Math.max(0, Math.min(total, curDone + delta));
        const prevData = partsSection.dataset.done;
        partsSection.dataset.done = String(nextDone);
        if (labelSpan) labelSpan.textContent = `${nextDone} of ${total} done`;
        rollbacks.push(() => {
          if (prevData !== undefined) partsSection.dataset.done = prevData;
          if (labelSpan) labelSpan.textContent = prevLabel;
        });
        if (user.slug) {
          const partLi = partsSection.querySelector(`.parts li[data-slug="${cssEscape(user.slug)}"]`);
          if (partLi) {
            const prevCls = partLi.className;
            const stateEl = partLi.querySelector(".part-state");
            const prevState = stateEl ? stateEl.innerHTML : "";
            partLi.classList.toggle("done", nowDone);
            if (stateEl) stateEl.innerHTML = nowDone ? `${iconSvg("check", 14)}Done` : "Not yet";
            rollbacks.push(() => { partLi.className = prevCls; if (stateEl) stateEl.innerHTML = prevState; });
          }
        }
      }

      return {
        targetKey,
        skipFormSaving: true,
        rollback: (errMsg) => { rollbacks.forEach((fn) => fn()); showToast(errMsg); },
      };
    }

    // 10. Move task
    if (step === "move") {
      const targetStatus = String(data.get("status") || "");
      const moved = moveTaskOptimistic(tid, targetStatus);
      return {
        targetKey,
        skipFormSaving: true,
        waitBeforeReconcile: moved.vanishPromise,
        rollback: (errMsg) => { moved.rollback(); showToast(errMsg); },
      };
    }

    // 11. Take task
    if (step === "take") {
      const card = document.getElementById(`k-${tid}`);
      const sheet = document.querySelector(`dialog.task-dialog .task-sheet[data-id="${cssEscape(tid)}"], main.content .task-sheet[data-id="${cssEscape(tid)}"]`);
      const rollbacks = [];
      const hideForm = (f) => {
        if (!f) return;
        const prev = f.hidden;
        f.hidden = true;
        rollbacks.push(() => { f.hidden = prev; });
      };
      hideForm(form);
      if (card) {
        const cardTake = card.querySelector('.task-quick form input[name="action"][value="take"]')?.closest("form");
        if (cardTake && cardTake !== form) hideForm(cardTake);
        const hadMine = card.classList.contains("mine");
        card.classList.add("mine");
        const people = card.querySelector(".task-people");
        const nobody = people?.querySelector(".muted");
        const hadNobody = nobody ? !nobody.hidden : false;
        if (nobody) nobody.hidden = true;
        let added = null;
        if (people && (!user.slug || !people.querySelector(`.task-person[data-slug="${cssEscape(user.slug)}"]`))) {
          added = document.createElement("span");
          added.className = "task-person";
          if (user.slug) added.dataset.slug = user.slug;
          added.title = user.name;
          added.innerHTML = renderAvatar(user, "sm");
          people.appendChild(added);
        }
        rollbacks.push(() => {
          card.classList.toggle("mine", hadMine);
          if (nobody && hadNobody) nobody.hidden = false;
          added?.remove();
        });
      }
      if (sheet) {
        const sheetTake = sheet.querySelector(".task-take");
        if (sheetTake && sheetTake !== form) hideForm(sheetTake);
      }
      return {
        targetKey,
        skipFormSaving: true,
        rollback: (errMsg) => { rollbacks.forEach((fn) => fn()); showToast(errMsg); },
      };
    }

    // 12a. Task comment
    if (step === "comment") {
      const textarea = form.querySelector("textarea[name=text]");
      const commentText = String(data.get("text") || "");
      const talk = form.closest(".task-talk");
      const list = talk?.querySelector(".t-events");
      const empty = list?.querySelector(".task-comments-empty, li.muted");
      const countEl = talk?.querySelector("[data-comment-count], .task-section-label span");
      const prevCount = countEl ? countEl.textContent : null;
      const wasEmpty = empty ? !empty.hidden : false;

      if (textarea) textarea.value = "";
      if (empty) empty.hidden = true;
      if (countEl) countEl.textContent = String((parseInt(countEl.textContent, 10) || 0) + 1);

      let li = null;
      if (list) {
        li = document.createElement("li");
        li.className = "t-event pending";
        li.innerHTML =
          `${renderAvatar(user, "sm")}<div class="grow">`
          + `<div class="t-event-head"><strong>${escapeHtml(user.name)}</strong>`
          + `<span class="pending-pill">Saving...</span><span class="when">just now</span></div>`
          + `<div class="prose t-text" dir="auto">${formatTextHtml(commentText)}</div></div>`;
        list.appendChild(li);
        li.scrollIntoView({ block: "nearest" });
      }

      const card = document.getElementById(`k-${tid}`);
      const cardCount = card?.querySelector(".task-count");
      const prevCardCount = cardCount ? cardCount.innerHTML : null;
      if (cardCount) {
        const cur = parseInt(cardCount.textContent, 10) || 0;
        const svg = cardCount.querySelector(":scope > svg.icon");
        if (svg) cardCount.replaceChildren(svg, document.createTextNode(String(cur + 1)));
      }

      return {
        targetKey,
        skipFormSaving: true,
        rollback: (errMsg) => {
          li?.remove();
          if (empty && wasEmpty) empty.hidden = false;
          if (countEl && prevCount !== null) countEl.textContent = prevCount;
          if (cardCount && prevCardCount !== null) cardCount.innerHTML = prevCardCount;
          if (textarea && textarea.isConnected) {
            textarea.value = commentText;
            textarea.focus();
          }
          showFormError(form, errMsg);
          showToast(errMsg);
        },
      };
    }

    // 12b. Task edit
    if (step === "edit") {
      const editDetails = form.closest(".task-edit-box");
      const sheet = form.closest(".task-sheet");
      const newTitle = String(data.get("title") || "").trim();
      const newNotes = String(data.get("notes") || "").trim();
      const heading = sheet?.querySelector(".task-heading");
      const prevTitle = heading ? heading.textContent : "";
      const notesBox = sheet?.querySelector(".task-notes-full");
      const notesEmpty = sheet?.querySelector(".task-notes-empty");
      const prevNotesHtml = notesBox ? notesBox.innerHTML : null;
      const hadNotesEmpty = Boolean(notesEmpty);
      let createdNotesEl = null;

      if (editDetails) editDetails.open = false;
      if (heading && newTitle) heading.textContent = newTitle;
      if (newNotes) {
        if (notesBox) {
          notesBox.innerHTML = formatTextHtml(newNotes);
        } else if (notesEmpty) {
          createdNotesEl = document.createElement("div");
          createdNotesEl.className = "prose task-notes-full";
          createdNotesEl.dir = "auto";
          createdNotesEl.innerHTML = formatTextHtml(newNotes);
          notesEmpty.hidden = true;
          notesEmpty.before(createdNotesEl);
        }
      } else if (notesBox) {
        notesBox.innerHTML = "";
      }

      const card = document.getElementById(`k-${tid}`);
      const cardTitle = card?.querySelector(".task-title");
      const prevCardTitle = cardTitle ? cardTitle.textContent : "";
      if (cardTitle && newTitle) cardTitle.textContent = newTitle;

      return {
        targetKey,
        skipFormSaving: true,
        rollback: (errMsg) => {
          if (heading) heading.textContent = prevTitle;
          if (createdNotesEl) {
            createdNotesEl.remove();
            if (notesEmpty && hadNotesEmpty) notesEmpty.hidden = false;
          } else if (notesBox && prevNotesHtml !== null) {
            notesBox.innerHTML = prevNotesHtml;
          }
          if (cardTitle) cardTitle.textContent = prevCardTitle;
          if (editDetails && editDetails.isConnected) editDetails.open = true;
          showFormError(form, errMsg);
          showToast(errMsg);
        },
      };
    }
  }

  // 13-14. Connections & Person actions (/connections/act)
  if (action === "/connections/act") {
    const cid = String(data.get("id") || "");

    // 13a. Contacted toggle
    if (step === "contacted") {
      const btn = form.querySelector(".contact-toggle") || submitter;
      const wasOn = Boolean(btn?.classList.contains("on") || btn?.getAttribute("aria-pressed") === "true");
      const nowOn = !wasOn;
      const prevHtml = btn ? btn.innerHTML : "";
      const prevTitle = btn ? btn.title : "";
      const labelOn = btn?.dataset.labelOn || "Contacted";
      const labelOff = btn?.dataset.labelOff || (btn?.textContent.includes("contacted yet") ? "Not contacted yet" : "Not yet");

      if (btn) {
        btn.classList.toggle("on", nowOn);
        btn.setAttribute("aria-pressed", String(nowOn));
        btn.title = nowOn ? "Mark as not contacted" : "Mark as contacted";
        btn.innerHTML = `${iconSvg(nowOn ? "check" : "circle", 14)}${escapeHtml(nowOn ? labelOn : labelOff)}`;
      }
      const statEl = document.querySelector('[data-stat="contacted"] strong');
      const prevStat = statEl ? statEl.textContent : null;
      if (statEl) statEl.textContent = String(Math.max(0, (parseInt(statEl.textContent, 10) || 0) + (nowOn ? 1 : -1)));
      const waitEl = document.querySelector("[data-waiting-count]");
      const prevWait = waitEl ? waitEl.textContent : null;
      if (waitEl) waitEl.textContent = String(Math.max(0, (parseInt(waitEl.textContent, 10) || 0) + (nowOn ? -1 : 1)));

      return {
        targetKey: `conn:${cid}`,
        skipFormSaving: true,
        preserveQuery: true,
        rollback: (errMsg) => {
          if (btn) {
            btn.classList.toggle("on", wasOn);
            btn.setAttribute("aria-pressed", String(wasOn));
            btn.title = prevTitle;
            btn.innerHTML = prevHtml;
          }
          if (statEl && prevStat !== null) statEl.textContent = prevStat;
          if (waitEl && prevWait !== null) waitEl.textContent = prevWait;
          showToast(errMsg);
        },
      };
    }

    // 13b. Introduction stage
    if (step === "intro") {
      const buttons = [...form.querySelectorAll(".intro-step")];
      const clicked = submitter?.closest?.(".intro-step") || buttons.find((b) => b.value === String(data.get("status") || ""));
      const snap = buttons.map((b) => ({
        btn: b,
        on: b.classList.contains("on"),
        disabled: b.disabled,
        ariaCurrent: b.getAttribute("aria-current"),
      }));
      if (clicked) {
        for (const b of buttons) {
          const match = b === clicked;
          b.classList.toggle("on", match);
          b.disabled = match;
          if (match) b.setAttribute("aria-current", "true");
          else b.removeAttribute("aria-current");
        }
      }
      return {
        targetKey: `intro:${cid}:${String(data.get("name") || "")}`,
        skipFormSaving: true,
        preserveQuery: form.dataset.preserveQuery === "1",
        rollback: (errMsg) => {
          for (const s of snap) {
            s.btn.classList.toggle("on", s.on);
            s.btn.disabled = s.disabled;
            if (s.ariaCurrent !== null) s.btn.setAttribute("aria-current", s.ariaCurrent);
            else s.btn.removeAttribute("aria-current");
          }
          showToast(errMsg);
        },
      };
    }

    // 14. Person about save
    if (step === "about") {
      const btn = submitter || form.querySelector("button[type=submit]");
      let pill = form.querySelector(".inline-saved");
      if (!pill) {
        pill = document.createElement("span");
        pill.className = "inline-saved";
        pill.setAttribute("aria-live", "polite");
        (form.querySelector(".about-actions") || form).appendChild(pill);
      }
      btn?.classList.add("is-busy");
      pill.textContent = "Saving...";
      pill.classList.add("saving");
      pill.hidden = false;

      return {
        targetKey: `about:${String(data.get("name") || "")}`,
        skipFormSaving: true,
        showAboutSaved: true,
        onSuccess: () => {
          btn?.classList.remove("is-busy");
          if (pill && pill.isConnected) {
            pill.textContent = "Saved";
            pill.classList.remove("saving");
            pill.hidden = false;
          }
        },
        rollback: (errMsg) => {
          btn?.classList.remove("is-busy");
          if (pill) pill.hidden = true;
          showFormError(form, errMsg);
          showToast(errMsg);
        },
      };
    }
  }

  // 15. Admin settings & visibility toggles
  if (action === "/settings/meeting-visibility" || action === "/settings/mentors/access") {
    const isVis = action === "/settings/meeting-visibility";
    const btn = submitter || form.querySelector(isVis ? ".vis-toggle, .vis-pill, button" : ".access-pill, button");
    const valInput = form.querySelector('input[name="visible"], input[name="full_access"], input[name="value"], input[name="shared"], input[name="access"]');
    const wasOn = Boolean(btn?.classList.contains("on") || btn?.getAttribute("aria-pressed") === "true");
    const nowOn = !wasOn;
    const prevHtml = btn ? btn.innerHTML : "";
    const prevBtnVal = btn && btn.name ? btn.value : null;
    const prevInputVal = valInput ? valInput.value : null;
    const prevFull = Boolean(btn?.classList.contains("full"));
    const prevMentors = Boolean(btn?.classList.contains("mentors"));

    const flipToken = (prev, nextBool) => {
      if (prev === "true" || prev === "false") return nextBool ? "false" : "true";
      if (prev === "full" || prev === "simplified") return nextBool ? "simplified" : "full";
      return nextBool ? "0" : "1";
    };

    if (btn) {
      btn.classList.toggle("on", nowOn);
      if (isVis) btn.classList.toggle("mentors", nowOn);
      else btn.classList.toggle("full", nowOn);
      btn.setAttribute("aria-pressed", String(nowOn));
      if (prevBtnVal !== null) btn.value = flipToken(prevBtnVal, nowOn);
      const labelOn = btn.dataset.labelOn || (isVis ? "Visible to mentors" : "Full access");
      const labelOff = btn.dataset.labelOff || (isVis ? "Team only" : "Simplified");
      setButtonLabel(btn, nowOn ? labelOn : labelOff);
    }
    if (valInput) {
      valInput.value = flipToken(prevInputVal, nowOn);
    }

    const keyId = String(data.get("path") || data.get("meeting") || data.get("slug") || data.get("id") || "item");
    return {
      targetKey: `${action}:${keyId}`,
      skipFormSaving: true,
      skipSwap: true,
      rollback: (errMsg) => {
        if (btn) {
          btn.classList.toggle("on", wasOn);
          if (isVis) btn.classList.toggle("mentors", prevMentors);
          else btn.classList.toggle("full", prevFull);
          btn.setAttribute("aria-pressed", String(wasOn));
          if (prevBtnVal !== null) btn.value = prevBtnVal;
          btn.innerHTML = prevHtml;
        }
        if (valInput && prevInputVal !== null) valInput.value = prevInputVal;
        showToast(errMsg);
      },
    };
  }

  if (action === "/settings/summary-mode") {
    const options = [...form.querySelectorAll(".mode-option")];
    const radios = [...form.querySelectorAll('input[type="radio"]')];
    const snapRadios = radios.map((r) => ({ el: r, checked: r.checked }));
    const snapOpts = options.map((o) => ({ el: o, on: o.classList.contains("on") }));
    const chosen = String(data.get("mode") || data.get("summary_mode") || "");
    for (const o of options) {
      const r = o.querySelector('input[type="radio"]');
      const match = r ? (chosen ? r.value === chosen : r.checked) : false;
      o.classList.toggle("on", match);
    }
    let pill = form.querySelector(".inline-saved");
    if (pill) {
      pill.textContent = "Saving...";
      pill.classList.add("saving");
      pill.hidden = false;
    }
    return {
      targetKey: "settings:summary-mode",
      skipFormSaving: true,
      skipSwap: true,
      onSuccess: () => {
        if (pill && pill.isConnected) {
          pill.textContent = "Saved";
          pill.classList.remove("saving");
          pill.hidden = false;
        }
      },
      rollback: (errMsg) => {
        for (const s of snapRadios) s.el.checked = s.checked;
        for (const s of snapOpts) s.el.classList.toggle("on", s.on);
        if (pill) pill.hidden = true;
        showToast(errMsg);
      },
    };
  }

  // 16. Notifications mark all read (/notifications/seen)
  if (action === "/notifications/seen") {
    const prevUnread = window.friiBell ? window.friiBell.getCount() : 0;
    const markedItems = [...document.querySelectorAll(".bell-item.new, .bell-item.unread")];
    const dots = [...document.querySelectorAll(".bell-dot")];
    const prevBtnHtml = submitter ? submitter.innerHTML : null;
    const inDropdown = Boolean(form.closest(".bell-panel"));

    if (window.friiBell) window.friiBell.setCount(0);
    for (const item of markedItems) item.classList.remove("new", "unread");
    for (const dot of dots) dot.hidden = true;
    if (submitter) {
      setButtonLabel(submitter, "All caught up");
      submitter.disabled = true;
    }

    return {
      targetKey: "notifications-seen",
      skipFormSaving: true,
      skipSwap: inDropdown,
      skipSwapIfNoLocation: true,
      rollback: (errMsg) => {
        if (window.friiBell) window.friiBell.setCount(prevUnread);
        for (const item of markedItems) item.classList.add("new");
        for (const dot of dots) dot.hidden = false;
        if (submitter && prevBtnHtml !== null) {
          submitter.innerHTML = prevBtnHtml;
          submitter.disabled = false;
        }
        showToast(errMsg);
      },
    };
  }

  // 17. Star or unstar a main paper (/papers/star)
  if (action === "/papers/star") {
    const path = String(data.get("path") || "");
    const btn = submitter || form.querySelector(".star-btn, button[type=submit], button");
    const card = form.closest(".paper-block");
    const grid = card?.closest(".papers-grid") || null;

    const wasStarred = btn
      ? (btn.classList.contains("on") || btn.getAttribute("aria-pressed") === "true")
      : Boolean(card?.classList.contains("is-starred"));
    const nowStarred = !wasStarred;

    const prevBtnHtml = btn ? btn.innerHTML : "";
    const prevBtnOn = Boolean(btn?.classList.contains("on"));
    const prevBtnAria = btn?.getAttribute("aria-pressed") ?? null;
    const prevBtnAriaLabel = btn?.getAttribute("aria-label") ?? null;
    const prevBtnTitle = btn ? btn.title : "";
    const prevCardStarred = Boolean(card?.classList.contains("is-starred"));
    const prevCardData = card ? card.dataset.starred : undefined;
    const prevGridOrder = grid ? [...grid.children] : null;
    const countEl = document.querySelector("[data-starred-count]");
    const prevCountText = countEl ? countEl.textContent : null;
    const prevCountHidden = countEl ? countEl.hidden : false;

    const updateStarButton = (starred) => {
      if (!btn) return;
      btn.classList.toggle("on", starred);
      btn.setAttribute("aria-pressed", String(starred));
      const paperTitle = (
        card?.dataset.title
        || card?.querySelector("h2, h3, .paper-block-title")?.textContent
        || document.getElementById("doc-title")?.textContent
        || ""
      ).trim();
      const ariaLabel = paperTitle
        ? (starred ? `Unstar ${paperTitle}` : `Star ${paperTitle}`)
        : (starred ? "Unstar paper" : "Star paper");
      btn.setAttribute("aria-label", ariaLabel);
      btn.title = starred ? "Unstar paper" : "Star paper to show first";
      if (!btn.querySelector(".star-on")) {
        const existingSvg = btn.querySelector("svg.icon");
        const size = existingSvg ? (Number(existingSvg.getAttribute("width")) || 18) : 18;
        if (existingSvg) {
          const nextSvg = parseFragmentEl(iconSvg(starred ? "star-filled" : "star", size));
          if (nextSvg) {
            for (const cls of existingSvg.classList) {
              if (cls !== "icon") nextSvg.classList.add(cls);
            }
            existingSvg.replaceWith(nextSvg);
          }
        }
      }
      const label = btn.querySelector(".star-label, .label");
      if (label) {
        const onText = btn.dataset.labelOn || "Starred";
        const offText = btn.dataset.labelOff || "Star";
        label.textContent = starred ? onText : offText;
      }
    };

    const sortGrid = () => {
      if (!grid) return;
      const blocks = [...grid.querySelectorAll(":scope > .paper-block")];
      if (blocks.length < 2) return;
      blocks.forEach((el, idx) => {
        if (el.dataset.initOrder === undefined) el.dataset.initOrder = String(idx);
      });
      const firstRects = calm()
        ? null
        : new Map(blocks.map((el) => [el, el.getBoundingClientRect()]));
      const tsOf = (el) => {
        if (el.dataset.ts !== undefined && el.dataset.ts !== "") {
          const n = Number(el.dataset.ts);
          if (Number.isFinite(n)) return n;
        }
        if (el.dataset.when) {
          const parsed = Date.parse(el.dataset.when);
          if (Number.isFinite(parsed)) return parsed / 1000;
        }
        return null;
      };
      const titleOfCard = (el) => (
        el.dataset.title
        || el.querySelector("h2, h3, .paper-block-title")?.textContent
        || ""
      ).trim().toLowerCase();
      const pathOfCard = (el) => (el.dataset.paperPath || el.dataset.path || "").toLowerCase();

      blocks.sort((a, b) => {
        const aStar = a.classList.contains("is-starred") ? 1 : 0;
        const bStar = b.classList.contains("is-starred") ? 1 : 0;
        if (aStar !== bStar) return bStar - aStar;
        const aTs = tsOf(a);
        const bTs = tsOf(b);
        if (aTs !== null && bTs !== null && Math.abs(bTs - aTs) > 1e-6) return bTs - aTs;
        const orderDiff = Number(a.dataset.initOrder || 0) - Number(b.dataset.initOrder || 0);
        if (orderDiff !== 0) return orderDiff;
        const titleDiff = titleOfCard(a).localeCompare(titleOfCard(b));
        if (titleDiff !== 0) return titleDiff;
        return pathOfCard(a).localeCompare(pathOfCard(b));
      });

      for (const el of blocks) grid.appendChild(el);

      if (firstRects && typeof Element.prototype.animate === "function") {
        for (const el of blocks) {
          const prev = firstRects.get(el);
          if (!prev) continue;
          const next = el.getBoundingClientRect();
          const dx = prev.left - next.left;
          const dy = prev.top - next.top;
          if (Math.abs(dx) > 1 || Math.abs(dy) > 1) {
            el.animate(
              [{ transform: `translate(${dx}px, ${dy}px)` }, { transform: "none" }],
              { duration: 240, easing: "cubic-bezier(.22, .8, .24, 1)" },
            );
          }
        }
      }
    };

    updateStarButton(nowStarred);
    if (card) {
      card.classList.toggle("is-starred", nowStarred);
      card.dataset.starred = nowStarred ? "1" : "0";
    }
    if (countEl) {
      const cur = parseInt(countEl.textContent, 10) || 0;
      const nextCount = Math.max(0, cur + (nowStarred ? 1 : -1));
      countEl.textContent = String(nextCount);
      if (countEl.dataset.hideWhenZero === "1") countEl.hidden = nextCount === 0;
    }
    sortGrid();

    return {
      targetKey: `paper-star:${path}`,
      skipFormSaving: true,
      skipSwap: true,
      rollback: (errMsg) => {
        if (btn) {
          btn.innerHTML = prevBtnHtml;
          btn.classList.toggle("on", prevBtnOn);
          if (prevBtnAria !== null) btn.setAttribute("aria-pressed", prevBtnAria);
          else btn.removeAttribute("aria-pressed");
          if (prevBtnAriaLabel !== null) btn.setAttribute("aria-label", prevBtnAriaLabel);
          else btn.removeAttribute("aria-label");
          btn.title = prevBtnTitle;
        }
        if (card) {
          card.classList.toggle("is-starred", prevCardStarred);
          if (prevCardData !== undefined) card.dataset.starred = prevCardData;
          else delete card.dataset.starred;
        }
        if (grid && prevGridOrder) {
          for (const el of prevGridOrder) {
            if (el.parentElement === grid) grid.appendChild(el);
          }
        }
        if (countEl && prevCountText !== null) {
          countEl.textContent = prevCountText;
          countEl.hidden = prevCountHidden;
        }
        showToast(errMsg);
      },
    };
  }

  return null;
};

const FETCH_ROUTE = /^\/(?:(?:comments|tasks|interviews|connections)\/(?:new|act)|papers\/star|reply|notifications\/seen|settings\/(?:summary-mode|meeting-visibility|mentors\/access))$/;

// Auto-submit summary mode radio changes when no explicit submit button is present (or data-autosubmit is set).
document.addEventListener("change", (event) => {
  const radio = event.target;
  if (!radio.matches || !radio.matches('form[action="/settings/summary-mode"] input[type="radio"]')) return;
  const form = radio.form;
  for (const opt of form.querySelectorAll(".mode-option")) {
    const r = opt.querySelector('input[type="radio"]');
    opt.classList.toggle("on", Boolean(r && r.checked));
  }
  if (form.dataset.autosubmit === "1" || !form.querySelector('button[type="submit"], button:not([type])')) {
    if (typeof form.requestSubmit === "function") form.requestSubmit();
  }
});

// Intercepted mutation forms (fetch + 0ms optimistic UI) and non-fetch POST busy states.
document.addEventListener("submit", async (event) => {
  const form = event.target;
  if (event.defaultPrevented || !form || form.tagName !== "FORM") return;
  const action = form.getAttribute("action") || "";
  const method = (form.getAttribute("method") || "get").toLowerCase();

  // Non-fetch POST forms (e.g. /meetings/new, /mentor-login, mentor add/rotate/revoke):
  // show busy spinner immediately and prevent double-submit.
  if (!FETCH_ROUTE.test(action) || !window.fetch) {
    if (method !== "post") return;
    if (form.dataset.submitting === "1") { event.preventDefault(); return; }
    form.dataset.submitting = "1";
    const btn = event.submitter || form.querySelector('button[type="submit"], button:not([type])');
    if (btn) {
      btn.classList.add("is-busy");
      const busyLabel = btn.dataset.busyLabel || form.dataset.busyLabel;
      if (busyLabel) {
        if (!btn.dataset.origLabel) btn.dataset.origLabel = btn.querySelector(".label")?.textContent || btn.textContent;
        setButtonLabel(btn, busyLabel);
      }
    }
    return;
  }

  event.preventDefault();
  const submitter = event.submitter || null;
  const data = new FormData(form);
  if (submitter && submitter.name) data.set(submitter.name, submitter.value);

  // Preserve current filter/sort query params on /connections forms.
  const wantsQuery = form.dataset.preserveQuery === "1" || (action.startsWith("/connections/") && window.location.pathname === "/connections");
  if (wantsQuery && window.location.search) {
    data.set("query", window.location.search.slice(1));
  }

  const opt = applyOptimistic(form, data, submitter) || {
    targetKey: `form:${action}:${String(data.get("id") || "")}`,
    rollback: null,
  };
  const seq = nextSeq(opt.targetKey);
  const pageSeq = nextSeq("page");
  const inTaskDialog = Boolean(form.closest("dialog.task-dialog"));

  if (!opt.skipFormSaving) {
    form.classList.add("saving");
    submitter?.classList.add("is-busy");
  }
  inFlightCount += 1;

  try {
    const response = await fetch(action, {
      method: "POST",
      body: data,
      headers: { "X-Frii-Fetch": "2" },
      credentials: "same-origin",
    });

    const contentType = response.headers.get("content-type") || "";
    const isJson = contentType.includes("application/json");

    if (!isJson) {
      // Fallback compatibility when an endpoint returns a 303 HTML redirect (e.g. before Wave 3 updates fetched()).
      if (!response.ok) {
        const errText = "That wasn't saved. Reload the page and try again.";
        if (opt.rollback) opt.rollback(errText);
        else { showFormError(form, errText); showToast(errText); }
        return;
      }
      const html = await response.text();
      if (opt.waitBeforeReconcile) await opt.waitBeforeReconcile;
      opt.onSuccess?.();
      if (opt.skipSwap) return;
      if (!isLatest("page", pageSeq)) return;
      if (inTaskDialog) {
        await Promise.all([refreshTask(), swapPage(window.location.href, { keepTask: true })]);
      } else {
        let dest = response.url || window.location.href;
        if (opt.stripHash) dest = dest.split("#")[0];
        if (wantsQuery && window.location.pathname === "/connections" && window.location.search) {
          const u = new URL(dest, window.location.href);
          if (u.pathname === "/connections" && !u.search) {
            u.search = window.location.search;
            await swapPage(u.href, { replied: opt.replied, showAboutSaved: opt.showAboutSaved });
            return;
          }
        }
        await swapPageFromHtml(dest, html, { replied: opt.replied, showAboutSaved: opt.showAboutSaved });
      }
      return;
    }

    const answer = await response.json().catch(() => ({}));
    const ok = response.ok && (Boolean(answer.location) || Boolean(answer.fragments) || answer.ok === true);
    if (!ok) {
      const errText = answer.error || "That wasn't saved. Reload the page and try again.";
      if (opt.rollback) opt.rollback(errText);
      else { showFormError(form, errText); showToast(errText); }
      return;
    }

    if (answer.nav) applyNav(answer.nav);
    if (opt.waitBeforeReconcile) await opt.waitBeforeReconcile;
    opt.onSuccess?.();

    if (opt.skipSwap) return;

    // Prefer surgical fragment patches from Wave 3 when available and still latest for this target.
    if (answer.fragments && isLatest(opt.targetKey, seq)) {
      const patched = await applyFragments(answer.fragments, answer.location, {
        pendingNode: opt.pendingNode,
        replied: opt.replied,
        showAboutSaved: opt.showAboutSaved,
      });
      if (patched) return;
    }

    if (!answer.location) {
      if (opt.skipSwapIfNoLocation) return;
      return;
    }

    if (!isLatest("page", pageSeq)) return;

    let dest = answer.location;
    if (opt.stripHash) dest = dest.split("#")[0];
    if (wantsQuery && window.location.pathname === "/connections" && window.location.search) {
      const u = new URL(dest, window.location.href);
      if (u.pathname === "/connections" && !u.search) {
        u.search = window.location.search;
        dest = u.href;
      }
    }

    if (inTaskDialog) {
      await Promise.all([refreshTask(), swapPage(window.location.href, { keepTask: true })]);
    } else {
      await swapPage(dest, { replied: opt.replied, showAboutSaved: opt.showAboutSaved });
    }
  } catch {
    const errText = "That wasn't saved: the brain didn't answer. Try again.";
    if (opt.rollback) opt.rollback(errText);
    else { showFormError(form, errText); showToast(errText); }
  } finally {
    inFlightCount = Math.max(0, inFlightCount - 1);
    if (!opt.skipFormSaving) {
      form.classList.remove("saving");
      submitter?.classList.remove("is-busy");
    }
  }
});

// Reset non-fetch busy forms if restored from browser back/forward cache.
window.addEventListener("pageshow", (event) => {
  if (!event.persisted) return;
  for (const f of document.querySelectorAll('form[data-submitting="1"]')) {
    delete f.dataset.submitting;
    for (const btn of f.querySelectorAll(".is-busy")) {
      btn.classList.remove("is-busy");
      if (btn.dataset.origLabel) setButtonLabel(btn, btn.dataset.origLabel);
    }
  }
});

// A link to a comment: an edit or comment shown next to its passage highlights the passage, a closed
// one opens its folded box, and #r-<id> (after a reply) opens that conversation again. After a form
// updated the page, the page stays where you were and only makes sure the comment is in view.
const showTarget = (afterSave = false, opts = {}) => {
  const id = decodeURIComponent(location.hash.slice(1));
  if (id.startsWith("k-")) {  // a task card on the board
    const card = document.getElementById(id);
    if (card) {
      card.scrollIntoView({ block: "nearest" });
      card.classList.remove("flash");
      void card.offsetWidth;
      card.classList.add("flash");
    }
    return;
  }
  if (id.startsWith("r-")) {
    const tid = id.slice(2);
    if (opts.keptConvoId === tid) return;
    const details = document.querySelector(`.t-convo[data-thread="${cssEscape(tid)}"]`);
    if (details) {
      if (!afterSave) details.closest(".thread").scrollIntoView({ block: "center" });
      openConversation(details, true);
    }
    return;
  }
  const target = id && document.getElementById(id);
  if (!target) return;
  for (let box = target.closest("details"); box; box = box.parentElement.closest("details")) box.open = true;
  if (document.body.classList.contains("hide-comments") && target.closest(".threads")) document.querySelector(".comments-toggle")?.click();
  if (target.closest(".sheet .threads.folded") && target.dataset.goto) focusPassage(target.dataset.goto, target);
  if (afterSave) {
    const box = target.getBoundingClientRect();
    if (box.top < 60 || box.bottom > window.innerHeight) target.scrollIntoView({ block: "nearest" });
    return;
  }
  if (target.dataset.goto && focusPassage(target.dataset.goto, target)) return;
  target.scrollIntoView({ block: "center" });
};
window.addEventListener("hashchange", () => showTarget());

const setUpPage = () => {
  setUpToc();
  setUpComments();
  watchLayout();
  relayout();
};
setUpPage();
// ---- Tasks ---------------------------------------------------------------------------------------

// A task opens in a pop-up over the board: the same as its own page, which is where a link goes.
const taskDialog = document.createElement("dialog");
taskDialog.className = "task-dialog";
taskDialog.setAttribute("aria-label", "Task");
let taskUrl = null;
const loadTask = async (url) => {
  const response = await fetch(url, { credentials: "same-origin" });
  const page = response.ok ? new DOMParser().parseFromString(await response.text(), "text/html") : null;
  return page && page.querySelector(".task-sheet");
};
const openTask = async (url, cardEl = null) => {
  cardEl?.classList.add("is-loading");
  try {
    const sheet = await loadTask(url).catch(() => null);
    if (!sheet || typeof taskDialog.showModal !== "function") { window.location.href = url; return; }
    if (!taskDialog.isConnected) document.body.appendChild(taskDialog);
    taskUrl = url;
    taskDialog.replaceChildren(document.importNode(sheet, true));
    if (!taskDialog.open) taskDialog.showModal();
    taskDialog.querySelector(".task-close")?.focus();
  } finally {
    cardEl?.classList.remove("is-loading");
  }
};
const refreshTask = async () => {
  if (!taskUrl || !taskDialog.open) return;
  const sheet = await loadTask(taskUrl).catch(() => null);
  if (sheet) taskDialog.replaceChildren(document.importNode(sheet, true));
};
document.addEventListener("click", (event) => {
  const link = event.target.closest("a[data-task-open]");
  if (link && !event.metaKey && !event.ctrlKey && !event.shiftKey) {
    event.preventDefault();
    openTask(link.getAttribute("href"), link.closest(".task-card"));
    return;
  }
  // Clicking a card anywhere but its buttons opens it too.
  const card = event.target.closest(".task-card");
  if (card && !card.classList.contains("pending") && !event.target.closest("a, button, form, input, label")) {
    openTask(`/tasks/${card.dataset.id}`, card);
  }
});
taskDialog.addEventListener("click", (event) => {
  if (event.target === taskDialog || event.target.closest(".task-close")) taskDialog.close();
});
taskDialog.addEventListener("close", () => { taskUrl = null; rescueToastStack(); });

// Drag a card to another column to move the task.
let dragged = null;
document.addEventListener("dragstart", (event) => {
  const card = event.target.closest && event.target.closest(".task-card");
  if (!card || card.classList.contains("pending")) return;
  dragged = card;
  card.classList.add("dragging");
  event.dataTransfer.effectAllowed = "move";
  event.dataTransfer.setData("text/plain", card.dataset.id);
});
document.addEventListener("dragend", () => {
  dragged?.classList.remove("dragging");
  dragged = null;
  document.querySelectorAll(".column.drop").forEach((c) => c.classList.remove("drop"));
});
document.addEventListener("dragover", (event) => {
  const column = dragged && event.target.closest && event.target.closest(".column");
  if (!column) return;
  event.preventDefault();
  document.querySelectorAll(".column.drop").forEach((c) => c !== column && c.classList.remove("drop"));
  column.classList.add("drop");
});
document.addEventListener("drop", async (event) => {
  const column = dragged && event.target.closest && event.target.closest(".column");
  if (!column) return;
  event.preventDefault();
  const card = dragged;
  column.classList.remove("drop");
  const originalColumn = card.closest(".column");
  if (!originalColumn || originalColumn === column) return;
  const tid = card.dataset.id;
  const targetStatus = column.dataset.status;

  const moved = moveTaskOptimistic(tid, targetStatus);
  const seq = nextSeq(`task:${tid}`);
  const pageSeq = nextSeq("page");
  const data = new FormData();
  data.set("csrf", document.querySelector('meta[name="csrf-token"]').content);
  data.set("id", tid);
  data.set("action", "move");
  data.set("status", targetStatus);
  data.set("back", "board");

  inFlightCount += 1;
  try {
    const response = await fetch("/tasks/act", {
      method: "POST",
      body: data,
      headers: { "X-Frii-Fetch": "2" },
      credentials: "same-origin",
    });
    const contentType = response.headers.get("content-type") || "";
    if (!contentType.includes("application/json")) {
      if (!response.ok) {
        moved.rollback();
        showToast("Could not move task. Please try again.");
        return;
      }
      if (isLatest("page", pageSeq)) await swapPageFromHtml(window.location.href, await response.text());
      return;
    }
    const answer = await response.json().catch(() => ({}));
    if (!response.ok || (!answer.location && !answer.fragments && answer.ok !== true)) {
      moved.rollback();
      showToast(answer.error || "Could not move task. Please try again.");
      return;
    }
    if (answer.nav) applyNav(answer.nav);
    if (answer.fragments && isLatest(`task:${tid}`, seq)) {
      const patched = await applyFragments(answer.fragments, answer.location);
      if (patched) return;
    }
    if (isLatest("page", pageSeq)) await swapPage(window.location.href);
  } catch {
    moved.rollback();
    showToast("Could not move task: the brain didn't answer. Try again.");
  } finally {
    inFlightCount = Math.max(0, inFlightCount - 1);
  }
});

// New task: the button opens the form at the top of the board.
document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-new-task]");
  if (!button) return;
  const box = document.getElementById("new-task");
  if (!box) return;
  event.preventDefault();
  box.open = true;
  box.scrollIntoView({ block: "nearest" });
  box.querySelector("input[name=title]")?.focus();
});

// Interviews and connections: a button opens the add form; "Add another" adds a row of name and job title.
document.addEventListener("click", (event) => {
  const opener = event.target.closest("[data-open-form]");
  if (opener) {
    const box = document.getElementById(opener.dataset.openForm);
    if (!box) return;
    event.preventDefault();
    box.open = true;
    box.scrollIntoView({ block: "nearest" });
    box.querySelector("input[type=text], input[type=date]")?.focus();
    return;
  }
  const adder = event.target.closest("[data-add-row]");
  if (adder) {
    const rows = adder.closest(".person-rows");
    const last = rows && [...rows.querySelectorAll(".person-row")].pop();
    if (!last) return;
    const row = last.cloneNode(true);
    row.querySelectorAll("input").forEach((input) => { input.value = ""; input.required = false; });
    row.querySelectorAll("select").forEach((select) => { select.selectedIndex = 0; });
    last.after(row);
    row.querySelector("input")?.focus();
    const max = Number(rows.dataset.max || 0);
    if (max && rows.querySelectorAll(".person-row").length >= max) adder.hidden = true;
  }
});
// A remove button asks first.
document.addEventListener("submit", (event) => {
  const ask = event.submitter?.dataset.confirm;
  if (ask && !window.confirm(ask)) event.preventDefault();
}, true);

// ---- The bell ------------------------------------------------------------------------------------
// Preloads the bell dropdown on page load so clicking it opens at 0ms, then refreshes silently.
const bell = document.querySelector(".btn.bell");
if (bell && window.fetch) {
  const panel = document.querySelector(".bell-panel");
  const count = bell.querySelector(".bell-count");
  let unreadCount = 0;
  let preloaded = false;

  const showCount = (n) => {
    unreadCount = Math.max(0, Number(n) || 0);
    count.textContent = unreadCount > 9 ? "9+" : String(unreadCount);
    count.hidden = !unreadCount;
    bell.setAttribute("aria-label", unreadCount ? `Notifications, ${unreadCount} new` : "Notifications");
  };
  window.friiBell = { setCount: showCount, getCount: () => unreadCount };

  const load = async (fillPanel = true) => {
    const response = await fetch("/notifications/panel", { credentials: "same-origin" }).catch(() => null);
    if (!response || !response.ok) return null;
    const data = await response.json().catch(() => null);
    if (!data) return null;
    showCount(data.unread);
    if (fillPanel && typeof data.html === "string") {
      panel.innerHTML = data.html;
      preloaded = true;
    }
    return data;
  };
  const markSeen = () => {
    const prev = unreadCount;
    showCount(0);
    const data = new FormData();
    data.set("csrf", document.querySelector('meta[name="csrf-token"]').content);
    fetch("/notifications/seen", { method: "POST", body: data, headers: { "X-Frii-Fetch": "2" }, credentials: "same-origin" })
      .then((res) => { if (!res.ok) showCount(prev); })
      .catch(() => { showCount(prev); });
  };
  const close = () => { panel.hidden = true; bell.setAttribute("aria-expanded", "false"); };
  bell.addEventListener("click", async (event) => {
    event.preventDefault();
    if (!panel.hidden) { close(); return; }
    if (preloaded && panel.innerHTML.trim()) {
      // Open immediately at 0ms from preloaded panel, mark seen immediately, and refresh silently.
      panel.hidden = false;
      bell.setAttribute("aria-expanded", "true");
      if (unreadCount > 0) markSeen();
      load(true).then((fresh) => {
        if (fresh && fresh.unread > 0 && !panel.hidden) markSeen();
      });
      return;
    }
    panel.innerHTML = '<p class="bell-empty">Loading...</p>';
    panel.hidden = false;
    bell.setAttribute("aria-expanded", "true");
    const data = await load(true);
    if (!data) { close(); window.location.href = "/notifications"; return; }
    if (data.unread) markSeen();
  });
  document.addEventListener("click", (event) => { if (!panel.hidden && !event.target.closest(".bell-wrap")) close(); });
  document.addEventListener("keydown", (event) => { if (event.key === "Escape" && !panel.hidden) { close(); bell.focus(); } });
  load(true);
}

// ---- @mentions ------------------------------------------------------------------------------------
// Typing @ in a comment, reply or task offers the team's names; Enter, Tab or a click puts one in.
const teamTag = document.getElementById("team-list");
const team = teamTag ? JSON.parse(teamTag.textContent) : [];
const mentionMenu = document.createElement("ul");
mentionMenu.className = "mention-menu";
mentionMenu.setAttribute("role", "listbox");
mentionMenu.hidden = true;
let mentionState = null;
const mentionFields = "textarea[data-mentions], form[action^='/comments/'] textarea[name=text], form[action='/reply'] textarea, form[action^='/tasks/'] textarea";
const closeMentions = () => { mentionMenu.hidden = true; mentionState = null; };
const pickMention = (person) => {
  const { field, start } = mentionState;
  const caret = field.selectionStart;
  const insert = `@${person.first} `;
  field.setRangeText(insert, start, caret, "end");
  field.dispatchEvent(new Event("input", { bubbles: true }));
  closeMentions();
  field.focus();
};
const showMentions = (field, start, query) => {
  const matches = team.filter((p) => p.first.toLowerCase().startsWith(query) || p.name.toLowerCase().startsWith(query)).slice(0, 6);
  if (!matches.length) { closeMentions(); return; }
  if (!mentionMenu.isConnected) document.body.appendChild(mentionMenu);
  // Inside a pop-up, the menu goes in the pop-up so it shows above it.
  const host = field.closest("dialog") || document.body;
  if (mentionMenu.parentElement !== host) host.appendChild(mentionMenu);
  mentionState = { field, start, matches, index: 0 };
  mentionMenu.replaceChildren(...matches.map((p, i) => {
    const li = document.createElement("li");
    li.setAttribute("role", "option");
    li.className = i === 0 ? "on" : "";
    li.textContent = p.slug === "everyone" ? "@everyone · the whole team" : `@${p.first} · ${p.name}`;
    li.addEventListener("mousedown", (event) => { event.preventDefault(); pickMention(p); });
    return li;
  }));
  const box = field.getBoundingClientRect();
  const hostBox = host === document.body ? { left: -window.scrollX, top: -window.scrollY } : host.getBoundingClientRect();
  mentionMenu.style.left = `${box.left - hostBox.left}px`;
  mentionMenu.style.top = `${box.bottom - hostBox.top + 4}px`;
  mentionMenu.hidden = false;
};
document.addEventListener("input", (event) => {
  const field = event.target;
  if (!field.matches || !field.matches(mentionFields)) return;
  const before = field.value.slice(0, field.selectionStart);
  const m = before.match(/(^|[\s(])@([\w\u0590-\u05FF-]*)$/);
  if (!m) { closeMentions(); return; }
  showMentions(field, field.selectionStart - m[2].length - 1, m[2].toLowerCase());
});
document.addEventListener("keydown", (event) => {
  if (!mentionState || mentionMenu.hidden || event.target !== mentionState.field) return;
  const items = [...mentionMenu.children];
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault();
    mentionState.index = (mentionState.index + (event.key === "ArrowDown" ? 1 : items.length - 1)) % items.length;
    items.forEach((li, i) => li.classList.toggle("on", i === mentionState.index));
  } else if (event.key === "Enter" || event.key === "Tab") {
    event.preventDefault();
    pickMention(mentionState.matches[mentionState.index]);
  } else if (event.key === "Escape") {
    event.preventDefault();
    closeMentions();
  }
}, true);
document.addEventListener("focusout", (event) => { if (mentionState && event.target === mentionState.field) setTimeout(closeMentions, 150); });

if (location.hash.startsWith("#t-") || location.hash.startsWith("#r-") || location.hash.startsWith("#k-")) showTarget();

// ---- Comments beside an interactive reading page -------------------------------------------------
// A page such as Three futures opens on its interactive reading page, in a sandboxed frame. Its comments
// and edits are the website's own cards, in a column beside the frame, each next to its passage. The
// reading page tells this script where its paragraphs are and which passage you pressed the speech
// bubble on; the comment form opens beside it, the same form as on every page. On a narrow screen the
// column opens over the page instead.
(() => {
  const frameOf = () => document.querySelector("iframe.reading-frame[data-passages]");
  if (!frameOf()) return;
  const railOf = () => document.querySelector(".frame-rail");
  const wrap = document.querySelector(".frame-wrap");
  const state = { passages: [], keys: new Set(), tops: {}, scrollY: 0, height: 0, ready: false, composing: null };
  const post = (message) => { const f = frameOf(); if (f && f.contentWindow) f.contentWindow.postMessage(message, "*"); };
  const overlay = () => { const r = railOf(); return !r || getComputedStyle(r).position === "absolute"; };

  // What the reading page sent of an edited paragraph, as an element to read markdown back from. The
  // parsed document is inert: nothing in it runs or loads.
  const htmlZone = (html) => new DOMParser().parseFromString(`<!doctype html><body>${html}`, "text/html").body;
  const loadPassages = async () => {
    const f = frameOf();
    const response = await fetch(f.dataset.passages, { credentials: "same-origin" }).catch(() => null);
    const answer = response && response.ok ? await response.json().catch(() => null) : null;
    if (!answer || !Array.isArray(answer.passages)) return;
    state.passages = answer.passages;
    state.keys = new Set(answer.passages.map((p) => p.key));
  };
  const sendPassages = () => post({ frii: "passages", passages: state.passages.map((p) => ({ key: p.key, kind: p.kind, words: p.words, open: p.open })) });

  // Each passage's notes sit level with it; notes that would overlap are pushed down, in page order.
  // Notes on text the reading page doesn't show go under "More comments".
  const layout = () => {
    const rail = railOf();
    if (!rail) return;
    const track = rail.querySelector(".rail-track");
    const more = rail.querySelector(".rail-more");
    const moreList = more.querySelector(".rail-more-list");
    for (const g of [...moreList.querySelectorAll(":scope > .rail-group")]) track.appendChild(g);
    const synced = state.ready && !overlay();
    rail.classList.toggle("synced", synced);
    const groups = [...track.querySelectorAll(":scope > .rail-group")];
    const placed = [];
    for (const g of groups) {
      const top = state.tops[g.dataset.key];
      if (top === undefined) moreList.appendChild(g);
      else placed.push([top, g]);
    }
    placed.sort((a, b) => a[0] - b[0]);
    for (const [, g] of placed) track.appendChild(g);  // page order, also when stacked
    let bottom = -Infinity;
    for (const [want, g] of placed) {
      if (!synced) { g.style.top = ""; continue; }
      const top = Math.max(want - 6, bottom + 12);
      g.style.top = `${top}px`;
      bottom = top + g.offsetHeight;
    }
    track.style.height = synced ? `${Math.max(state.height, bottom + 80)}px` : "";
    const extra = moreList.querySelectorAll(".thread").length;
    more.hidden = extra === 0;
    more.querySelector(".rail-more-label").textContent = `${extra} more comment${extra === 1 ? "" : "s"}`;
    follow();
  };
  const follow = () => {
    const rail = railOf();
    if (!rail) return;
    rail.querySelector(".rail-track").style.transform = rail.classList.contains("synced") ? `translateY(${-state.scrollY}px)` : "";
  };
  let pending = 0;
  const relayoutRail = () => { cancelAnimationFrame(pending); pending = requestAnimationFrame(layout); };
  window.friiRailRelayout = relayoutRail;
  // Letting go of the highlighted passage, on the reading page or beside it, stacks its comments again.
  // While you write a comment or edit, the passage stays highlighted.
  const release = () => {
    if (document.querySelector(".frame-rail .composer") || state.onEdit) return false;
    const any = document.querySelector(".frame-rail .thread.active, .frame-rail .threads.t-stack:not(.folded)");
    if (!any) return false;
    for (const c of document.querySelectorAll(".frame-rail .thread.active")) c.classList.remove("active");
    post({ frii: "focus", key: null });
    setStacks(null);
    return true;
  };

  const openRail = () => { if (overlay()) wrap.classList.add("rail-open"); wrap.classList.remove("rail-closed"); relayoutRail(); };
  const groupFor = (key, create) => {
    const rail = railOf();
    let group = rail && [...rail.querySelectorAll(".rail-group")].find((g) => g.dataset.key === key);
    if (!group && create && rail) {
      group = document.createElement("section");
      group.className = "rail-group composer-only";
      group.dataset.key = key;
      rail.querySelector(".rail-track").appendChild(group);
    }
    return group;
  };

  // The comment form, the same as on every page. A change is suggested by editing the passage's text in
  // the box: the reading page can't be edited where it stands.
  const closeComposer = () => {
    const form = document.querySelector(".frame-rail .composer");
    if (!form) return;
    const group = form.closest(".rail-group");
    post({ frii: "edit-stop" });
    state.onEdit = null;
    form.remove();
    if (group && group.classList.contains("composer-only")) group.remove();
    else if (group) group.classList.remove("composing");
    state.composing = null;
    post({ frii: "focus", key: null });
    relayoutRail();
  };
  const openComposer = (key, quote, preset = null) => {
    closeComposer();
    const template = document.getElementById("comment-composer");
    if (!template || !railOf()) return;
    const sourcesTag = document.getElementById("block-sources");
    const source = (sourcesTag ? JSON.parse(sourcesTag.textContent) : {})[key] || {};
    const form = template.content.firstElementChild.cloneNode(true);
    form.querySelector("[name=block]").value = key;
    const said = document.createElement("div");
    said.className = "t-quote short composer-quote";
    said.dir = "auto";
    said.textContent = quote;
    form.querySelector(".composer-kind, .composer-error").before(said);
    const inPlaceNote = form.querySelector(".composer-inplace");
    inPlaceNote.querySelector("span").textContent = "Edit the passage right on the page, where it is outlined. Delete all of it to suggest removing it.";
    const text = form.querySelector("textarea[name=text]");
    const newBox = form.querySelector(".composer-new");
    const newText = form.querySelector("textarea[name=new_text]");
    const error = form.querySelector(".composer-error");
    const label = form.querySelector(".composer-text-label");
    const submit = form.querySelector("button[type=submit]");
    const kinds = form.querySelector(".composer-kind");
    newText.value = source.text || "";
    if (kinds && !source.exact) kinds.remove();
    let kind = "comment";
    // A change is made right on the reading page when its paragraph turns back into exactly this passage;
    // otherwise (a table, a card, unusual marks) in the box under "How it should read".
    let inPlace = null;  // { prefix, html } while editing on the page
    let waiting = 0;
    const useBox = () => {
      clearTimeout(waiting);
      inPlace = null;
      inPlaceNote.hidden = true;
      newBox.hidden = false;
      newText.focus({ preventScroll: true });
      relayoutRail();
    };
    state.onEdit = (data) => {
      if (kind !== "suggestion" || data.key !== key) return;
      if (data.frii === "edit-no") { useBox(); return; }
      if (data.frii === "edit-cancel") { closeComposer(); return; }
      if (typeof data.html !== "string") return;
      if (data.frii === "editing") {
        clearTimeout(waiting);
        const prefix = prefixOf(String(data.tag || ""), source.text || "");
        if (!source.text || !faithful(htmlZone(data.html), source.text, prefix)) { post({ frii: "edit-stop" }); useBox(); return; }
        inPlace = { prefix, html: data.html };
        newBox.hidden = true;
        inPlaceNote.hidden = false;
        relayoutRail();
        // The typing cursor goes into the paragraph on the page.
        frameOf().focus();
        post({ frii: "edit-focus" });
      } else if (data.frii === "edited" && inPlace) {
        inPlace.html = data.html;
      }
    };
    const setKind = (next) => {
      kind = next;
      error.hidden = true;
      label.textContent = label.dataset[kind];
      submit.querySelector(".label").textContent = submit.dataset[kind];
      text.required = kind === "comment";
      if (kind === "suggestion") {
        newBox.hidden = true;
        inPlaceNote.hidden = true;
        post({ frii: "edit", key });
        waiting = setTimeout(useBox, 800);  // no answer from the page: use the box
      } else {
        clearTimeout(waiting);
        if (inPlace) post({ frii: "edit-stop" });
        inPlace = null;
        newBox.hidden = true;
        inPlaceNote.hidden = true;
        text.focus({ preventScroll: true });
      }
      relayoutRail();
    };
    form.querySelectorAll("input[name=kind][type=radio]").forEach((input) => input.addEventListener("change", () => setKind(input.value)));
    form.querySelector("[data-cancel]").addEventListener("click", closeComposer);
    form.addEventListener("keydown", (event) => { if (event.key === "Escape") closeComposer(); });
    form.addEventListener("submit", (event) => {
      if (kind !== "suggestion") return;
      const proposed = inPlace ? editedMarkdown(htmlZone(inPlace.html), inPlace.prefix) : newText.value.trim();
      if (sameWords(proposed, source.text || "")) {
        event.preventDefault();
        error.textContent = inPlace ? "Change the text on the page first." : "Change the text first.";
        error.hidden = false;
        return;
      }
      newText.value = proposed;
    });
    form._detachComposer = () => {
      clearTimeout(waiting);
      post({ frii: "edit-stop" });
      state.onEdit = null;
      form.remove();
      state.composing = null;
      post({ frii: "focus", key: null });
    };
    form._reopenComposer = (saved, errMsg) => {
      openComposer(key, quote, { ...saved, error: errMsg });
    };
    const group = groupFor(key, true);
    group.classList.add("composing");
    group.appendChild(form);
    state.composing = key;
    openRail();
    layout();
    const initKind = preset?.kind === "suggestion" && form.querySelector('input[name=kind][value="suggestion"]') ? "suggestion" : "comment";
    const radio = form.querySelector(`input[name=kind][value="${initKind}"]`);
    if (radio) radio.checked = true;
    setKind(initKind);
    if (preset) {
      if (typeof preset.text === "string") text.value = preset.text;
      if (initKind === "suggestion" && typeof preset.new_text === "string") {
        clearTimeout(waiting);
        post({ frii: "edit-stop" });
        inPlace = null;
        inPlaceNote.hidden = true;
        newBox.hidden = false;
        newText.value = preset.new_text;
      }
      if (preset.error) {
        error.textContent = preset.error;
        error.hidden = false;
      }
      relayoutRail();
    }
    if (overlay()) { group.scrollIntoView({ block: "nearest" }); return; }
    // The form opens level with its passage; if that leaves part of it below the column, the reading page
    // scrolls up just enough to show all of it.
    const below = form.getBoundingClientRect().bottom - railOf().getBoundingClientRect().bottom + 16;
    if (below > 0) post({ frii: "scroll", dy: below });
  };

  const showGroup = (key) => {
    const group = groupFor(key, false);
    if (!group) return;
    openRail();
    for (const card of document.querySelectorAll(".frame-rail .thread.active")) card.classList.remove("active");
    for (const card of group.querySelectorAll(".threads > .thread")) card.classList.add("active");
    setStacks(key);
    if (overlay() || group.closest(".rail-more")) {
      const details = group.closest("details");
      if (details) details.open = true;
      group.scrollIntoView({ block: "nearest" });
    }
  };

  window.addEventListener("message", async (event) => {
    const f = frameOf();
    const data = event.data;
    if (!f || event.source !== f.contentWindow || !data || typeof data !== "object") return;
    if (data.frii === "ready") {
      if (!state.passages.length) await loadPassages();
      sendPassages();
    } else if (data.frii === "layout") {
      state.scrollY = Number(data.scrollY) || 0;
      state.height = Number(data.height) || 0;
      if (data.tops && typeof data.tops === "object") {
        const tops = {};
        for (const [key, top] of Object.entries(data.tops)) if (state.keys.has(key) && Number.isFinite(top)) tops[key] = top;
        state.tops = tops;
        if (!state.ready) { state.ready = true; goToHash(); }
        layout();
      } else {
        follow();
      }
    } else if (["editing", "edited", "edit-no", "edit-cancel"].includes(data.frii)) {
      if (state.onEdit) state.onEdit(data);
    } else if ((data.frii === "comment" || data.frii === "show") && state.keys.has(data.key)) {
      if (data.frii === "comment") openComposer(data.key, String(data.text || "").slice(0, 600));
      else showGroup(data.key);
    } else if (data.frii === "release") {
      release();
    }
  });

  // A note's passage: clicking a note scrolls the reading page to it and highlights it.
  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-open-dialog]");
    if (button) { document.getElementById(button.dataset.openDialog)?.showModal(); return; }
    if (event.target.closest("[data-close-dialog]")) { event.target.closest("dialog").close(); return; }
    if (event.target.closest(".rail-toggle")) {
      if (overlay()) wrap.classList.toggle("rail-open");
      else wrap.classList.toggle("rail-closed");
      relayoutRail();
      return;
    }
    // The edge of a stack: highlight its passage, which opens the stack.
    const more = event.target.closest(".frame-rail .stack-more");
    if (more) {
      const key = more.closest(".rail-group")?.dataset.key;
      if (!key) return;
      for (const c of document.querySelectorAll(".frame-rail .thread.active")) c.classList.remove("active");
      post({ frii: "focus", key });  // the passage is right beside it: light it up where it is
      setStacks(key);
      return;
    }
    const card = event.target.closest(".frame-rail .thread");
    const openStack = event.target.closest(".frame-rail .threads.t-stack:not(.folded)");
    if (!card) {
      if (openStack && !event.target.closest("a, button, summary, form, input, textarea, select, label")) release();
      else if (!event.target.closest(".frame-rail, dialog, .composer")) release();
      return;
    }
    if (event.target.closest("a, button, summary, form, input, textarea, details[open] > :not(summary)")) return;
    if (openStack) {
      if (!String(window.getSelection ? window.getSelection() : "").trim()) release();
      return;
    }
    const group = card.closest(".rail-group");
    const key = (group && group.dataset.key) || card.dataset.goto;
    if (!key) return;
    for (const c of document.querySelectorAll(".frame-rail .thread.active")) c.classList.remove("active");
    card.classList.add("active");
    post({ frii: "goto", key, edit: card.classList.contains("suggestion") });
    setStacks(key);
  });
  // Escape lets go first; only the next one leaves full screen.
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !event.target.closest("form, dialog, [contenteditable]") && release()) event.stopImmediatePropagation();
  }, true);
  document.addEventListener("wheel", (event) => {
    if (!event.target.closest || !event.target.closest(".frame-rail.synced") || event.target.closest(".rail-foot, .composer")) return;
    event.preventDefault();
    post({ frii: "scroll", dy: event.deltaY });
  }, { passive: false });
  // The column moves only with the reading page.
  document.addEventListener("scroll", (event) => {
    if (event.target.matches && event.target.matches(".frame-rail.synced")) event.target.scrollTop = 0;
  }, true);
  window.addEventListener("resize", relayoutRail);
  document.addEventListener("toggle", (event) => { if (event.target.closest && event.target.closest(".frame-rail")) relayoutRail(); }, true);
  if ("ResizeObserver" in window) {
    const watch = new ResizeObserver(relayoutRail);
    const observe = () => { const r = railOf(); if (r) for (const el of r.querySelectorAll(".thread")) watch.observe(el); };
    observe();
    window.friiRailObserve = observe;
  }

  // A link to a comment (#t-...) shows its passage; #replies and #evolution open those.
  const goToHash = () => {
    const id = decodeURIComponent(location.hash.slice(1));
    if (id === "replies") { document.getElementById("frame-replies")?.showModal(); return; }
    if (id === "evolution") { document.getElementById("frame-history")?.showModal(); return; }
    const card = id.startsWith("t-") && document.getElementById(id);
    const group = card && card.closest(".rail-group");
    if (!group) return;
    card.classList.add("active");
    if (group.closest(".rail-more")) showGroup(group.dataset.key);
    else { post({ frii: "goto", key: group.dataset.key, edit: card.classList.contains("suggestion") }); setStacks(group.dataset.key); }
  };
  if (location.hash === "#replies" || location.hash === "#evolution") goToHash();

  window.friiRail = {
    refresh: async () => {
      if (!document.querySelector(".frame-rail .composer")) { post({ frii: "edit-stop" }); state.onEdit = null; }
      await loadPassages();
      sendPassages();
      if (window.friiRailObserve) window.friiRailObserve();
      layout();
    },
  };
})();
