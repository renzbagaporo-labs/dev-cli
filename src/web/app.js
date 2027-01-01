const $ = id => document.getElementById(id);
const ROOT = new URL('{{root}}', location.href).href;  // Where dev is served from: / or a reverse proxy's folder.
const NONCE = document.currentScript.nonce;
$('brand').href = $('back').href = ROOT;  // Whole, as the address they would be relative to changes.
const IMG = /\.(png|jpe?g|gif|webp|bmp|svg)$/i, SVG = /\.svg$/i, TABLE = /\.(csv|tsv)$/i, MD = /\.(md|markdown)$/i,
  HTML = /\.html?$/i, PDF = /\.pdf$/i, VIDEO = /\.(mp4|webm|mov)$/i, AUDIO = /\.(mp3|wav|ogg|m4a)$/i,
  TEXT = /\.(txt|log|json|jsonl|diff|patch|py|sh|bash|zsh|ya?ml|toml|ini|cfg|conf|c|h|cc|cpp|hpp|js|ts|rs|go|java|xml|rst|cmake|s|csv|tsv|md|markdown|html?|svg)$/i;
const TEXT_MAX = 5 * 1024 * 1024;  // Above it a file's text is not fetched, for a preview or a copy.
const THUMB_MAX = 3 * 1024 * 1024;  // A larger image is not fetched for its card.
const secure = window.isSecureContext && !!navigator.clipboard;  // Not over plain HTTP, except on the machine itself.
// The libraries from the CDN, which nothing waits for but what they draw, and that not for long.
const libraries = Promise.race([new Promise(done => addEventListener('DOMContentLoaded', done)), new Promise(done => setTimeout(done, 5000))]);
const el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };
const mark = (e, attrs) => { for (const [k, v] of Object.entries(attrs)) if (v !== false && v != null) e.setAttribute(k, v); return e; };
const ICONS = {
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
  moon: '<path d="M20 14.5A8.5 8.5 0 0 1 9.5 4 8.5 8.5 0 1 0 20 14.5z"/>',
  x: '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
  side: '<rect width="18" height="16" x="3" y="4" rx="2"/><path d="M9 4v16"/>',
  hide: '<path d="m11 17-5-5 5-5"/><path d="m18 17-5-5 5-5"/>',
  upload: '<path d="M12 16V4M7 9l5-5 5 5M4 16v4h16v-4"/>',
  download: '<path d="M12 4v12M7 11l5 5 5-5M4 16v4h16v-4"/>',
  copy: '<rect width="12" height="12" x="9" y="9" rx="2"/><path d="M5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1"/>',
  image: '<rect width="18" height="16" x="3" y="4" rx="2"/><circle cx="8.5" cy="9.5" r="1.5"/><path d="m21 16-5-5L6 20"/>',
  tab: '<path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',
  clip: '<path d="m20 11-8.5 8.5a5 5 0 0 1-7-7L13 4a3.3 3.3 0 0 1 4.7 4.7l-8.5 8.5a1.7 1.7 0 0 1-2.4-2.4L14.5 7"/>',
  code: '<path d="m8 7-5 5 5 5M16 7l5 5-5 5"/>',
  text: '<path d="M4 6h16M4 12h16M4 18h10"/>',
  back: '<path d="m15 18-6-6 6-6"/>',
  next: '<path d="m9 18 6-6-6-6"/>',
  home: '<path d="M4 11l8-7 8 7M6 9.5V20h12V9.5"/>',
  files: '<path d="M4 20V5a1 1 0 0 1 1-1h5l2 3h7a1 1 0 0 1 1 1v12z"/>',
  fit: '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
  search: '<circle cx="11" cy="11" r="6.5"/><path d="m16 16 4.5 4.5"/>',
  blank: '',
  terminal: '<path d="m5 7 5 5-5 5M13 17h6"/>',
};
const svg = n => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[n]}</svg>`;
const icon = n => el('span', { className: 'ic', innerHTML: svg(n) });
// The agents' logos, from @lobehub/icons-static-svg 1.107.0 (https://github.com/lobehub/lobe-icons): claude, openai,
// antigravity, cursor, opencode and grok. MIT License, Copyright (c) 2023 LobeHub: permission is granted, free of
// charge, to any person obtaining a copy to use, copy, modify, merge, publish, distribute, sublicense and/or sell it,
// provided this notice stays in all copies; it is provided "as is", without warranty of any kind. The marks are their
// owners', here to name their agents.
const LOGOS = {
  claude: '<path d="M4.709 15.955l4.72-2.647.08-.23-.08-.128H9.2l-.79-.048-2.698-.073-2.339-.097-2.266-.122-.571-.121L0 11.784l.055-.352.48-.321.686.06 1.52.103 2.278.158 1.652.097 2.449.255h.389l.055-.157-.134-.098-.103-.097-2.358-1.596-2.552-1.688-1.336-.972-.724-.491-.364-.462-.158-1.008.656-.722.881.06.225.061.893.686 1.908 1.476 2.491 1.833.365.304.145-.103.019-.073-.164-.274-1.355-2.446-1.446-2.49-.644-1.032-.17-.619a2.97 2.97 0 01-.104-.729L6.283.134 6.696 0l.996.134.42.364.62 1.414 1.002 2.229 1.555 3.03.456.898.243.832.091.255h.158V9.01l.128-1.706.237-2.095.23-2.695.08-.76.376-.91.747-.492.584.28.48.685-.067.444-.286 1.851-.559 2.903-.364 1.942h.212l.243-.242.985-1.306 1.652-2.064.73-.82.85-.904.547-.431h1.033l.76 1.129-.34 1.166-1.064 1.347-.881 1.142-1.264 1.7-.79 1.36.073.11.188-.02 2.856-.606 1.543-.28 1.841-.315.833.388.091.395-.328.807-1.969.486-2.309.462-3.439.813-.042.03.049.061 1.549.146.662.036h1.622l3.02.225.79.522.474.638-.079.485-1.215.62-1.64-.389-3.829-.91-1.312-.329h-.182v.11l1.093 1.068 2.006 1.81 2.509 2.33.127.578-.322.455-.34-.049-2.205-1.657-.851-.747-1.926-1.62h-.128v.17l.444.649 2.345 3.521.122 1.08-.17.353-.608.213-.668-.122-1.374-1.925-1.415-2.167-1.143-1.943-.14.08-.674 7.254-.316.37-.729.28-.607-.461-.322-.747.322-1.476.389-1.924.315-1.53.286-1.9.17-.632-.012-.042-.14.018-1.434 1.967-2.18 2.945-1.726 1.845-.414.164-.717-.37.067-.662.401-.589 2.388-3.036 1.44-1.882.93-1.086-.006-.158h-.055L4.132 18.56l-1.13.146-.487-.456.061-.746.231-.243 1.908-1.312-.006.006z"/>',
  codex: '<path d="M9.205 8.658v-2.26c0-.19.072-.333.238-.428l4.543-2.616c.619-.357 1.356-.523 2.117-.523 2.854 0 4.662 2.212 4.662 4.566 0 .167 0 .357-.024.547l-4.71-2.759a.797.797 0 00-.856 0l-5.97 3.473zm10.609 8.8V12.06c0-.333-.143-.57-.429-.737l-5.97-3.473 1.95-1.118a.433.433 0 01.476 0l4.543 2.617c1.309.76 2.189 2.378 2.189 3.948 0 1.808-1.07 3.473-2.76 4.163zM7.802 12.703l-1.95-1.142c-.167-.095-.239-.238-.239-.428V5.899c0-2.545 1.95-4.472 4.591-4.472 1 0 1.927.333 2.712.928L8.23 5.067c-.285.166-.428.404-.428.737v6.898zM12 15.128l-2.795-1.57v-3.33L12 8.658l2.795 1.57v3.33L12 15.128zm1.796 7.23c-1 0-1.927-.332-2.712-.927l4.686-2.712c.285-.166.428-.404.428-.737v-6.898l1.974 1.142c.167.095.238.238.238.428v5.233c0 2.545-1.974 4.472-4.614 4.472zm-5.637-5.303l-4.544-2.617c-1.308-.761-2.188-2.378-2.188-3.948A4.482 4.482 0 014.21 6.327v5.423c0 .333.143.571.428.738l5.947 3.449-1.95 1.118a.432.432 0 01-.476 0zm-.262 3.9c-2.688 0-4.662-2.021-4.662-4.519 0-.19.024-.38.047-.57l4.686 2.71c.286.167.571.167.856 0l5.97-3.448v2.26c0 .19-.07.333-.237.428l-4.543 2.616c-.619.357-1.356.523-2.117.523zm5.899 2.83a5.947 5.947 0 005.827-4.756C22.287 18.339 24 15.84 24 13.296c0-1.665-.713-3.282-1.998-4.448.119-.5.19-.999.19-1.498 0-3.401-2.759-5.947-5.946-5.947-.642 0-1.26.095-1.88.31A5.962 5.962 0 0010.205 0a5.947 5.947 0 00-5.827 4.757C1.713 5.447 0 7.945 0 10.49c0 1.666.713 3.283 1.998 4.448-.119.5-.19 1-.19 1.499 0 3.401 2.759 5.946 5.946 5.946.642 0 1.26-.095 1.88-.309a5.96 5.96 0 004.162 1.713z"/>',
  agy: '<path d="M21.751 22.607c1.34 1.005 3.35.335 1.508-1.508C17.73 15.74 18.904 1 12.037 1 5.17 1 6.342 15.74.815 21.1c-2.01 2.009.167 2.511 1.507 1.506 5.192-3.517 4.857-9.714 9.715-9.714 4.857 0 4.522 6.197 9.714 9.715z"/>',
  cursor: '<path d="M22.106 5.68L12.5.135a.998.998 0 00-.998 0L1.893 5.68a.84.84 0 00-.419.726v11.186c0 .3.16.577.42.727l9.607 5.547a.999.999 0 00.998 0l9.608-5.547a.84.84 0 00.42-.727V6.407a.84.84 0 00-.42-.726zm-.603 1.176L12.228 22.92c-.063.108-.228.064-.228-.061V12.34a.59.59 0 00-.295-.51l-9.11-5.26c-.107-.062-.063-.228.062-.228h18.55c.264 0 .428.286.296.514z"/>',
  opencode: '<path d="M16 6H8v12h8V6zm4 16H4V2h16v20z"/>',
  grok: '<path d="M9.27 15.29l7.978-5.897c.391-.29.95-.177 1.137.272.98 2.369.542 5.215-1.41 7.169-1.951 1.954-4.667 2.382-7.149 1.406l-2.711 1.257c3.889 2.661 8.611 2.003 11.562-.953 2.341-2.344 3.066-5.539 2.388-8.42l.006.007c-.983-4.232.242-5.924 2.75-9.383.06-.082.12-.164.179-.248l-3.301 3.305v-.01L9.267 15.292M7.623 16.723c-2.792-2.67-2.31-6.801.071-9.184 1.761-1.763 4.647-2.483 7.166-1.425l2.705-1.25a7.808 7.808 0 00-1.829-1A8.975 8.975 0 005.984 5.83c-2.533 2.536-3.33 6.436-1.962 9.764 1.022 2.487-.653 4.246-2.34 6.022-.599.63-1.199 1.259-1.682 1.925l7.62-6.815"/>',
};
document.querySelectorAll('[data-icon]').forEach(e => { e.prepend(icon(e.dataset.icon)); });
function toast(text) { $('toast').textContent = text; $('toast').hidden = false; clearTimeout(toast.timer); toast.timer = setTimeout(() => { $('toast').hidden = true; }, 2600); }
function size(n) { for (const u of ['B', 'KB', 'MB', 'GB']) { if (n < 1024 || u === 'GB') return (u === 'B' ? n : n.toFixed(1)) + ' ' + u; n /= 1024; } }

const keep = store => (key, value) => { try { return value === undefined ? store().getItem(key) : store().setItem(key, value); } catch { return null; } };
// What a window shows is its own, so that several can each stay on a worktree: its address, and this, a reload keeps.
const inWindow = keep(() => sessionStorage);
// Light or dark, the one choice all windows share: as the system has it until the button says otherwise.
const systemDark = matchMedia('(prefers-color-scheme: dark)'), stored = keep(() => localStorage);
function paintTheme() {
  const dark = (stored('theme') || (systemDark.matches ? 'dark' : 'light')) === 'dark';
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
  $('theme').replaceChildren(icon(dark ? 'sun' : 'moon'));
  $('theme').title = dark ? 'Use light colours' : 'Use dark colours';
  $('theme').setAttribute('aria-label', $('theme').title);
  // The two highlight.js sheets follow the theme rather than the system.
  document.querySelectorAll('link[rel=stylesheet]').forEach(l => { l.media = l.href.includes('dark') === dark ? 'all' : 'not all'; });
}
$('theme').onclick = () => { stored('theme', document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'); paintTheme(); recolourMermaid(); };
systemDark.onchange = () => { paintTheme(); recolourMermaid(); }; paintTheme();

function copyText(text, done = 'Copied') {
  if (secure) { navigator.clipboard.writeText(text).then(() => toast(done), () => copySelected(text, done)); return; }
  copySelected(text, done);
}
// Off HTTPS the clipboard API is missing; selected text and execCommand still copy.
function copySelected(text, done) {
  const had = document.activeElement, ta = mark(el('textarea', { value: text, readOnly: true }), { 'aria-hidden': 'true' });
  ta.style.cssText = 'position:fixed;top:0;left:0;opacity:0;font-size:16px';
  document.body.append(ta); ta.select(); ta.setSelectionRange(0, text.length);
  let copied = false;
  try { copied = document.execCommand('copy'); } catch { /* Then it failed. */ }
  ta.remove(); had?.focus?.();
  if (copied) toast(done);
  else if (text.length < 2000) prompt('Not copied: the browser refused. Copy it from here:', text);
  else toast('Not copied: the browser refused');
}
function copyImage(url) {
  // ClipboardItem takes a promise, so write() runs within the click, as Safari needs.
  const png = fetch(url).then(r => r.blob()).then(b => b.type === 'image/png' ? b : toPng(b));
  navigator.clipboard.write([new ClipboardItem({ 'image/png': png })]).then(() => toast('Image copied'), e => toast('Not copied: ' + e));
}
function toPng(blob) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => { const c = el('canvas', { width: img.naturalWidth || 1024, height: img.naturalHeight || 1024 });
      c.getContext('2d').drawImage(img, 0, 0, c.width, c.height); c.toBlob(resolve, 'image/png'); };
    img.onerror = reject; img.src = URL.createObjectURL(blob);
  });
}
function parseDelimited(text, sep, limit) {
  const rows = []; let row = [], field = '', quoted = false;
  for (let i = 0; i < text.length && rows.length < limit; i++) {
    const c = text[i];
    if (quoted) { if (c !== '"') field += c; else if (text[i + 1] === '"') { field += '"'; i++; } else quoted = false; }
    else if (c === '"' && field === '') quoted = true;
    else if (c === sep) { row.push(field); field = ''; }
    else if (c === '\n' || c === '\r') { if (c === '\r' && text[i + 1] === '\n') i++; row.push(field); rows.push(row); row = []; field = ''; }
    else field += c;
  }
  if ((field !== '' || row.length) && rows.length < limit) { row.push(field); rows.push(row); }
  return rows;
}
const LINES = 200;
const LANG = { py: 'python', sh: 'bash', bash: 'bash', zsh: 'bash', yml: 'yaml', yaml: 'yaml', toml: 'ini', ini: 'ini', cfg: 'ini', conf: 'ini',
  c: 'c', h: 'c', cc: 'cpp', cpp: 'cpp', hpp: 'cpp', js: 'javascript', ts: 'typescript', rs: 'rust', go: 'go', java: 'java', json: 'json', jsonl: 'json',
  diff: 'diff', patch: 'diff', html: 'xml', htm: 'xml', xml: 'xml', cmake: 'cmake', md: 'markdown', markdown: 'markdown' };
// The first LINES lines, highlighted when the extension names a language highlight.js knows, with a button for the rest.
function codeView(t, f) {
  const lang = LANG[f.split('.').pop().toLowerCase()], lines = t.replace(/\n$/, '').split('\n'), pre = el('pre');
  const fill = s => { const c = el('code');
    if (window.hljs && lang && hljs.getLanguage(lang)) { c.className = 'hljs'; c.innerHTML = hljs.highlight(s, { language: lang, ignoreIllegals: true }).value; }
    else c.textContent = s;
    pre.replaceChildren(c); };
  fill(lines.slice(0, LINES).join('\n'));
  if (lines.length <= LINES) return [pre];
  const more = el('button', { className: 'more', textContent: `Show all ${lines.length} lines`, onclick: () => { fill(t); more.remove(); } });
  return [pre, more];
}
// Shared markdown must not restyle or overlay the page, nor take the ids of its items; nor lead it elsewhere, as an
// image map and a link in an SVG or MathML would, which get no target below.
const PURIFY = { FORBID_TAGS: ['style', 'map', 'area', 'svg', 'math'], FORBID_ATTR: ['style', 'srcset', 'poster'], SANITIZE_NAMED_PROPS: true };
let mermaidReady, mermaidQueue = Promise.resolve();
function renderMermaid(root) {
  const blocks = [...root.querySelectorAll('pre > code.language-mermaid')];
  if (!blocks.length) return;
  // The one-file build, with integrity like the scripts above, loaded at the first diagram.
  mermaidReady ||= new Promise((resolve, reject) => document.head.append(el('script', { nonce: NONCE,
    src: 'https://cdnjs.cloudflare.com/ajax/libs/mermaid/12.3.0/mermaid.min.js', crossOrigin: 'anonymous', referrerPolicy: 'no-referrer',
    integrity: 'sha512-CaEn6DWYJ1MM0mFAT9nvJzd3z5gPsXTM7wzprb8wx615WzTnTSrGrbKkZUqe1s24lpW27X4HlIrSFvQm/ykqZA==',
    onload: resolve, onerror: () => reject(new Error('could not load it from cdnjs')) }))).then(() => {
    // In the page's colours as they are when a diagram is drawn.
    const mermaid = window.mermaid, dark = { background: '#101821', primaryColor: '#1a3638', primaryTextColor: '#e8edf3', lineColor: '#63d2c3', tertiaryColor: '#22303d' };
    mermaid.recolour = () => { const d = document.documentElement.dataset.theme === 'dark';
      mermaid.initialize({ startOnLoad: false, securityLevel: 'sandbox', theme: d ? 'dark' : 'default', themeVariables: d ? dark : {} }); };
    return mermaid;
  });
  // Mermaid uses document-wide ids and temporary elements; render one diagram at a time.
  mermaidQueue = mermaidQueue.then(async () => {
    const mermaid = await mermaidReady;
    mermaid.recolour();
    for (const code of blocks) {
      const source = code.textContent, pre = code.parentElement;
      if (!await mermaid.parse(source, { suppressErrors: true })) continue;
      const diagram = el('div', { className: 'mermaid', textContent: source, source });
      pre.replaceWith(diagram);
      try { await mermaid.run({ nodes: [diagram] }); confine([diagram]); }
      catch (err) { diagram.replaceWith(pre); toast('Could not render a Mermaid diagram: ' + err.message); }
    }
  }).catch(err => toast('No Mermaid diagrams: ' + err.message));
}
// Mermaid lets a link in a diagram lead the whole page elsewhere on a click. A frame gets its sandbox as it is put in
// the page, so a copy that may only open a new tab takes its place.
function confine(diagrams) {
  for (const f of diagrams.flatMap(d => [...d.querySelectorAll('iframe')])) { const g = f.cloneNode(); g.setAttribute('sandbox', 'allow-popups'); f.replaceWith(g); }
}
// Draws those on the page again, once the button has changed the colours.
function recolourMermaid() {
  mermaidQueue = mermaidQueue.then(async () => {
    const diagrams = [...document.querySelectorAll('.md .mermaid')].filter(d => d.source);
    if (!diagrams.length) return;
    const mermaid = await mermaidReady;
    mermaid.recolour();
    for (const d of diagrams) { d.removeAttribute('data-processed'); d.textContent = d.source; }
    await mermaid.run({ nodes: diagrams });
    confine(diagrams);
  }).catch(err => toast('Could not redraw a Mermaid diagram: ' + err.message));
}


// Where we are: ROOT is the tree, ROOT<repo>/ or ROOT<repo>/<name>/ a worktree's files, and #<file> after it that file.
const decoded = text => { try { return decodeURIComponent(text); } catch { return text; } };  // As it is when it is no encoding, as /%/.
const here = () => { const path = location.href.split(/[?#]/)[0]; return path.startsWith(ROOT) ? decoded(path.slice(ROOT.length)).replace(/\/$/, '') : ''; };
const wanted = () => decoded(location.hash.slice(1));
const urlOf = name => ROOT + name.split('/').map(encodeURIComponent).join('/') + '/';
// #/terminal, or #/terminal/<window>.<pane>, is the worktree's terminal: no file's name has a slash.
const atTerm = () => /^\/terminal(?:\/(\d+\.\d+))?$/.exec(wanted());
const termUrl = (name, pane) => urlOf(name) + '#/terminal' + (pane ? '/' + pane : '');
const canTerm = w => !!(w?.open && state?.terminal);
const fileUrl = (name, file) => urlOf(name) + 'files/' + encodeURIComponent(file);
let state = null, log = [], logOf = null, shown = '', lit = '';

// One file to the next takes no step in the history, so Back from any of them is where the first was opened from.
function go(url) {
  if (url === location.href) return;
  const [path, file] = url.split('#'), stay = path === location.href.split('#')[0] && file;
  if (stay && $('reader')) history.replaceState({}, '', url);
  else history.pushState({}, '', url);
  route();
}
// Links work as links, for a new tab or a copy; a plain click stays in the page.
document.addEventListener('click', ev => {
  const a = ev.target.closest('a[href]');
  if (!a || ev.defaultPrevented || ev.button || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey || a.target || a.hasAttribute('download')) return;
  if (!a.href.startsWith(ROOT) || a.closest('.md')) return;
  if (a.closest('#tree')) $('search').value = '';  // Found.
  ev.preventDefault(); go(ev.target.closest('[data-at]')?.dataset.at || a.href);
});
addEventListener('popstate', route);

// A window that starts at a worktree's address, as from a link dev web share prints, shows it alone; one that starts at
// the root has the sidebar. The buttons change that for this window, and the root always has it.
let alone = (inWindow('side') || (here() ? 'hidden' : 'shown')) === 'hidden';
const paintSide = () => { inWindow('side', alone ? 'hidden' : 'shown'); document.body.classList.toggle('alone', alone && !!here()); };
$('show-side').onclick = () => { alone = false; paintSide(); $('hide-side').focus(); };
$('hide-side').onclick = () => { alone = true; paintSide(); $('show-side').focus(); };
paintSide();

const KIND = { claude: 'Claude', codex: 'Codex', agy: 'Antigravity', opencode: 'opencode', cursor: 'Cursor', grok: 'Grok' };
const kindName = k => KIND[k] || k;
const all = () => state ? state.repos.flatMap(r => r.worktrees) : [];
const current = () => all().find(w => w.name === here());
// The logo says which agent it is, so it carries the name for a screen reader and as its tooltip.
function logo(kind) {
  const e = LOGOS[kind] ? el('span', { className: 'ic', innerHTML: `<svg viewBox="0 0 24 24" fill="currentColor" fill-rule="evenodd" aria-hidden="true">${LOGOS[kind]}</svg>` }) : icon('terminal');
  e.classList.add('logo');
  return mark(e, { role: 'img', 'aria-label': kindName(kind), title: kindName(kind) });
}
// What an agent is called: its name without the repository and kind, which stand beside it, as the server makes it short; one
// outside herdr-core, which has no name, by its terminal's title, else its kind. As {text, sep, num}: num, a number told
// apart by, stays in sight where the text is cut short. A name may end in one; a kind or a title has one when several here
// have the same.
const parted = name => { const [, text, num] = /^(.*?)(?:-(\d{1,9}))?$/s.exec(name); return { text, sep: num ? '-' : '', num: num || '' }; };
const plain = text => ({ text, sep: '', num: '' });
const whole = n => n.text + n.sep + n.num;
function agentNames(w) {
  return w.agents.map(a => {
    if (a.name) return parted(a.short);
    const alike = w.agents.filter(b => !b.name && b.kind === a.kind && b.title.toLowerCase() === a.title.toLowerCase());
    const num = alike.length < 2 ? '' : String(alike.indexOf(a) + 1);
    return { text: a.title || kindName(a.kind), sep: num && ' ', num };
  });
}
// A tooltip: what its session is about, then its whole name, and more.
const tipOf = (...said) => said.filter((x, i) => x && said.indexOf(x) === i).join(', ');
const named = (n, tip) => el('span', { className: 'named' }, el('span', { className: 'cut', textContent: n.text, title: tip }), ...(n.num ? [el('span', { className: 'num' + (n.sep === '-' ? ' dash' : ''), textContent: n.num, title: tip })] : []));
const agentTip = (a, n) => tipOf(a.title || !a.name && whole(n), a.name, kindName(a.kind), a.pane && 'tmux pane ' + a.pane, a.by?.name && 'started by ' + a.by.name);
// Copies the agent's name, which one outside herdr-core has not. In the sidebar it is inside a link.
function copyName(a) {
  if (!a.name) return [];
  const said = 'Copy name: ' + a.name, press = ev => { ev.preventDefault(); ev.stopPropagation(); copyText(a.name, 'Name copied'); };
  return [mark(el('button', { type: 'button', className: 'copy-name', onclick: press }, icon('copy')), { title: said, 'aria-label': said, 'data-key': 'name ' + a.ref })];
}
const waits = a => a.state === 'blocked' || a.state === 'not begun';
const stateWord = s => waits({ state: s }) ? el('span', { className: 'pill', textContent: s }) : el('span', { className: 'word', textContent: s });

let folded = new Set(JSON.parse(inWindow('folded') || '[]')), treeKey = '';
// Closed worktrees stay folded away until asked for: unfolded holds the repositories showing theirs, and '' once the
// repositories with nothing open show. Going to a closed worktree unfolds where it is, once: it can be folded again.
let unfolded = new Set(JSON.parse(inWindow('unfolded') || '[]'));
const isLive = w => w.open || w.agents.length > 0;
$('search').oninput = () => { if (state) renderTree(); };
$('search').onkeydown = ev => {
  if (ev.isComposing) return;
  if (ev.key === 'Enter') $('tree').querySelector('.wt')?.click();
  else if (ev.key === 'Escape') { $('search').value = ''; $('search').blur(); renderTree(); }
};
document.addEventListener('keydown', ev => {
  if (ev.key !== '/' || ev.metaKey || ev.ctrlKey || ev.altKey || $('snippet').open || ev.target.closest?.('input, textarea') || !$('search').checkVisibility()) return;
  ev.preventDefault(); $('search').select();
});
// Whether a text has every word of the one sought, in any order and case; null when no word is sought.
function search(sought) {
  const words = sought.toLowerCase().split(/\s+/).filter(Boolean);
  return words.length ? text => { const low = text.toLowerCase(); return words.every(word => low.includes(word)); } : null;
}
let revealed = '';
function reveal(at) {
  const r = state.repos.find(r => r.worktrees.some(w => w.name === at)), shut = r && !isLive(r.worktrees.find(w => w.name === at));
  if (shut && revealed !== at) { unfolded.add(r.worktrees.some(isLive) ? r.name : ''); inWindow('unfolded', JSON.stringify([...unfolded])); }
  revealed = shut ? at : '';
}
function renderTree() {
  const at = here(); reveal(at);
  const key = JSON.stringify([state.repos, at, !!atTerm(), $('search').value, [...folded], [...unfolded]]);
  if (key === treeKey) return;
  treeKey = key;
  const focus = $('tree').contains(document.activeElement) && document.activeElement.dataset.key;
  const live = state.repos.filter(r => r.worktrees.some(isLive)), rest = state.repos.filter(r => !live.includes(r));
  const fits = search($('search').value);
  if (fits) {
    // What matches, closed or folded away as it may be: every word is in the repository's name or the worktree's.
    const found = state.repos.map(r => [r, r.worktrees.filter(w => fits(`${r.name} ${w.label} ${w.name}`))]).filter(([, rows]) => rows.length);
    $('tree').replaceChildren(...(found.length ? found.map(([r, rows]) => el('div', {}, el('div', { className: 'repo' }, el('span', { className: 'cut', textContent: r.name, title: r.name })), ...rows.map(row)))
      : [mark(el('p', { className: 'none mut', textContent: 'No worktree matches' }), { role: 'status' })]));
  } else $('tree').replaceChildren(...live.map(r => repo(r, r.worktrees.filter(isLive), r.worktrees.filter(w => !isLive(w)))),
    ...(rest.length ? [el('div', {}, more('', rest.flatMap(r => r.worktrees).length, live.length ? ' in other repositories' : '')),
      ...(unfolded.has('') ? rest.map(r => repo(r, r.worktrees, [])) : [])] : []));
  if (focus) $('tree').querySelector(`[data-key="${CSS.escape(focus)}"]`)?.focus();
  function more(name, count, where = '') {
    const open = unfolded.has(name);
    return mark(el('button', { className: 'more', type: 'button', onclick: () => {
      open ? unfolded.delete(name) : unfolded.add(name); inWindow('unfolded', JSON.stringify([...unfolded])); renderTree(); } },
      icon('next'), el('span', { textContent: count + ' closed' + where })),
      { 'aria-expanded': String(open), 'data-key': 'closed ' + name, 'aria-label': `${count} closed ${name ? 'in ' + name : 'in repositories with nothing open'}` });
  }
  function repo(r, rows, closed) {
    const open = !folded.has(r.name), agents = r.worktrees.flatMap(w => w.agents),
      stuck = ['blocked', 'not begun'].map(s => [agents.filter(a => a.state === s).length, s]).filter(([n]) => n).map(one => one.join(' ')).join(', ');
    const head = mark(el('button', { className: 'repo', type: 'button', onclick: () => {
      folded.has(r.name) ? folded.delete(r.name) : folded.add(r.name); inWindow('folded', JSON.stringify([...folded])); renderTree(); } },
      icon('next'), el('span', { className: 'grow cut', textContent: r.name, title: r.name }),
      ...(open ? [] : [stuck ? el('span', { className: 'pill', textContent: stuck }) : el('span', { className: 'n', textContent: rows.length })])),
      { 'aria-expanded': String(open), 'data-key': 'repo ' + r.name });
    return el('div', {}, head, ...(open ? [...rows.map(row),
      ...(closed.length ? [more(r.name, closed.length), ...(unfolded.has(r.name) ? closed.map(row) : [])] : [])] : []));
  }
  function row(w) {
    const to = a => canTerm(w) && a.pane ? { 'data-at': termUrl(w.name, a.pane) } : {};  // An agent leads to its place in the terminal.
    const names = agentNames(w), many = names.length > 1, house = icon(w.main ? 'home' : 'blank');
    if (w.main) mark(house, { role: 'img', 'aria-label': 'Main checkout', title: 'Main checkout' });
    // One agent goes on the worktree's own row, with what it is about below; several get a row each.
    const said = !w.open ? [el('span', { className: 'word', textContent: 'closed' })] : names.length !== 1 ? []
      : [mark(el('span', { className: 'said' }, logo(w.agents[0].kind), stateWord(w.agents[0].state)), to(w.agents[0]))];
    return mark(el('a', { className: 'wt' + (w.open ? '' : ' shut'), href: atTerm() && canTerm(w) ? termUrl(w.name, w.agents.length === 1 ? w.agents[0].pane : '') : urlOf(w.name) },
      el('span', { className: 'top' }, house, el('span', { className: 'name grow cut', textContent: w.label, title: w.label }), ...said),
      ...(many ? w.agents.map((a, i) => mark(el('span', { className: 'agent' }, logo(a.kind), named(names[i], agentTip(a, names[i])), stateWord(a.state), ...copyName(a)), to(a)))
        : w.agents.filter(a => a.title || a.name).map(a => mark(el('span', { className: 'agent one' }, named(names[0], agentTip(a, names[0])), ...copyName(a)), to(a))))),
      { 'aria-current': w.name === at && 'page', 'data-key': w.name });
  }
}

const date = e => new Date(e.time.replace(/([+-]\d\d)(\d\d)$/, '$1:$2'));
const clock = d => d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
const midnight = d => new Date(d.getFullYear(), d.getMonth(), d.getDate());
function dayLabel(d) {
  const now = new Date(), days = Math.round((midnight(now) - midnight(d)) / 864e5);
  return days === 0 ? 'Today' : days === 1 ? 'Yesterday'
    : d.toLocaleDateString([], { weekday: 'short', month: 'short', day: 'numeric', year: d.getFullYear() === now.getFullYear() ? undefined : 'numeric' });
}
const when = e => { const d = date(e); return isNaN(d) ? e.time : dayLabel(d) + ' ' + clock(d); };
// The name it was shared by, which the log has; else the file's without the time dev puts first.
const nameOf = e => typeof e.name === 'string' && e.name || e.file.replace(/^\d{8}-\d{6}-/, '');
const extOf = name => (/\.([^.]+)$/.exec(name)?.[1] || 'file').toUpperCase().slice(0, 6);

// What the log says as a whole, worked out once when it is loaded rather than for each card: the entries of each name,
// the sets, and each agent's sessions, in the order they first sent something.
let copies = new Map(), groups = [], sessions = new Map();
const senderKey = e => [...(e.agent ? [e.agent] : [e.from, e.session || '', e.pane || '']), e.to || e.to_name].join('\t');
function digest() {
  copies = new Map(); groups = sets(); sessions = new Map();
  const of = (map, key) => map.get(key) || map.set(key, []).get(key);
  for (const e of log) {
    of(copies, nameOf(e)).push(e);
    const known = e.from !== 'me' && !(e.agent && e.by) && !e.title && of(sessions, e.from), id = e.session || e.pane || '';
    if (known && !known.includes(id)) known.push(id);
  }
}
const copiesOf = e => copies.get(nameOf(e)) || [e];

// Who sent it: {kind, name, as agentNames has it, tip, also}, the title in the tip being that of the session it came from,
// and also what else the search finds it by. An agent dev started by the name it has now, or had last. Any other by its session's title when it has one, or, for an entry that tells no session, by the agent now in its pane.
// Else the agent's kind, and a letter when several unnamed sessions of the kind have sent files: which of the agents
// running here it was, if any, is not known, and the numbers in the sidebar would say it is.
function sender(e) {
  if (e.from === 'me') return { name: plain('you') };
  const w = current(), kind = e.from, names = w ? agentNames(w) : [];
  const by = test => w ? w.agents.findIndex(a => a.kind === kind && test(a)) : -1;
  const now = e.agent && w?.agents.find(a => a.id === e.agent);
  if (now?.name || e.agent && e.by) return called(kind, now?.short || e.by_short, e.title || now?.title || e.by_title, now?.name || e.by);
  const own = by(a => a.session && a.session === e.session);
  const running = i => ({ kind, name: names[i], tip: agentTip(w.agents[i], names[i]), also: [w.agents[i].title, w.agents[i].name] });
  if (own >= 0) return running(own);
  if (e.title) return { kind, name: plain(e.title), tip: e.title };
  const at = e.pane && !e.session ? by(a => a.pane === e.pane) : -1, of = sessions.get(kind) || [], n = of.indexOf(e.session || e.pane || '');
  if (at >= 0) return running(at);
  const name = kindName(kind) + (of.length > 1 ? ', session ' + (n < 26 ? String.fromCharCode(65 + n) : n + 1) : '');
  return { kind, name: plain(name), tip: tipOf(name, e.session && 'session ' + e.session, e.pane && 'tmux pane ' + e.pane) };
}
const called = (kind, short, title, name) => ({ kind, name: parted(short), tip: tipOf(title, name), also: [title, name] });
// The one agent a file is for, sent with dev agent tell, by the name it has now or had last, as sender has it; null for most.
function receiver(e) {
  const to = e.to && current()?.agents.find(a => a.id === e.to), name = to?.name || e.to_name;
  return name ? called(to?.kind || e.to_kind, to?.short || e.to_short, to?.title || e.to_title, name) : null;
}
// The logo and name; the name alone for you.
const who = s => [...(s.kind ? [logo(s.kind)] : []), named(s.name, s.tip || whole(s.name))];
const from = e => { const to = receiver(e); return mark(el('span', { className: 'from' }, ...who(sender(e)), ...(to ? [el('span', { className: 'mut', textContent: 'for' }), ...who(to)] : [])), { 'data-from': e.file }); };
// The senders on the page by what they are called now, with nothing around them drawn again.
let painted = [];
function paintSenders() {
  if (painted[0] === state && painted[1] === log) return;
  painted = [state, log];
  for (const was of document.querySelectorAll('[data-from]')) {
    const e = log.find(e => e.file === was.dataset.from), is = e && from(e);
    if (is && !is.isEqualNode(was)) was.replaceWith(is);
  }
}
// Files one sender shared within three minutes of each other make a set, whatever others shared meanwhile. The set with
// the newest file first, its files in the order shared.
function sets() {
  const found = new Set(), latest = new Map();
  for (const e of log) {
    const key = senderKey(e), at = date(e), last = latest.get(key);
    const near = last && Math.abs(at - last.at) < 180e3 && midnight(at).getTime() === midnight(last.at).getTime();
    const set = near ? last.set : [];
    set.push(e); latest.set(key, { set, at });
    found.delete(set); found.add(set);  // Last, as it has the newest file.
  }
  return [...found].reverse();
}

// Images are fetched as their cards come into view, two at a time: a browser opens six connections to a host, and on a
// slow link the others are for the next poll and what you send.
const inView = new IntersectionObserver(seen => { for (const x of seen) { x.isIntersecting ? due.add(x.target) : due.delete(x.target); } fetchThumbs(); }, { root: $('view'), rootMargin: '100px' });
const due = new Set(), fetching = new Set();
function fetchThumbs() {
  for (const img of due) {
    if (fetching.size >= 2) return;
    due.delete(img); inView.unobserve(img); fetching.add(img);
    img.onload = img.onerror = () => { fetching.delete(img); fetchThumbs(); };
    img.src = img.dataset.src;
  }
}
function dropThumbs() { inView.disconnect(); due.clear(); for (const img of fetching) { img.onload = img.onerror = null; img.removeAttribute('src'); } fetching.clear(); }

function card(e) {
  const f = e.file, name = here(), same = copiesOf(e), newest = same.at(-1) === e, thumb = el('span', { className: 'thumb' });
  if (IMG.test(f) && e.size <= THUMB_MAX && !e.gone) { const img = mark(el('img', { alt: '', decoding: 'async' }), { 'data-src': fileUrl(name, f) }); inView.observe(img); thumb.append(img); }
  else thumb.append(el('b', { textContent: extOf(nameOf(e)) }));
  if (e.gone) thumb.append(el('span', { className: 'pill', textContent: 'deleted' }));
  else if (same.length > 1) thumb.append(el('span', { className: 'pill' + (newest ? ' plain' : ''), textContent: newest ? 'latest of ' + same.length : 'newer exists' }));
  return mark(el('a', { className: 'card' + (f === lit ? ' lit' : ''), href: urlOf(name) + '#' + encodeURIComponent(f) }, thumb,
    el('span', { className: 'cap' }, el('span', { className: 'top' }, el('strong', { className: 'grow cut', textContent: nameOf(e), title: f }), el('span', { className: 'mut', textContent: size(e.size) })),
      ...(e.note ? [el('span', { className: 'note', textContent: e.note })] : []))), { 'data-file': f });
}
function empty(title, text, ...rest) { return el('div', { className: 'void' }, el('h2', { textContent: title }), el('p', { textContent: text }), ...rest); }

function feed(open) {
  if (!log.length) return open ? empty('Nothing shared yet', 'Files from you and the agents appear here. To send one, use the upload arrow at the top, or paste or drop it.') : empty('Nothing shared', '');
  return el('div', { id: 'feed' }, ...groups.map(set => el('section', { className: 'set' },
    el('h2', {}, el('span', { textContent: when(set[0]) }), el('span', { className: 'mut count' }), from(set[0])),
    el('div', { className: 'grid' }, ...set.map(card)))));
}
// The search in the files of one worktree, which going to another ends. A file fits by its name, its note, who sent it and
// whom it is for, each agent by its kind, its short and whole name and its session's title. What a card says of files with the same name
// holds of all of them, also of those that do not fit.
let siftOf = '', sifting = false, texts = [];
const fitting = () => {
  const fits = search($('sought').value);
  if (!fits) return log;
  if (texts[0] !== state || texts[1] !== log) texts = [state, log, log.map(e => [nameOf(e), e.note, ...[sender(e), receiver(e)].flatMap(s => s ? [whole(s.name), s.kind && kindName(s.kind), ...(s.also || [])] : [])].join('\n'))];
  return log.filter((e, i) => fits(texts[2][i]));
};
// Shows of the cards there are those that fit: nothing is drawn or fetched again for a letter typed.
function sift() {
  const feed = $('feed'), listing = !!feed, open = listing && sifting;
  document.body.classList.toggle('listing', listing);
  $('open-sift').hidden = !listing; mark($('open-sift'), { 'aria-expanded': String(open) }); $('sift').hidden = !open;
  if (!feed) return;
  const found = fitting().map(e => e.file), key = JSON.stringify([open, log.length, found]);
  if (feed.sifted === key) return;
  feed.sifted = key;
  const shows = new Set(found);
  for (const set of feed.querySelectorAll('.set')) {
    const cards = [...set.querySelectorAll('.card')], all = cards.length;
    for (const card of cards) card.hidden = !shows.has(card.dataset.file);
    const some = cards.filter(card => !card.hidden).length;
    set.hidden = !some;
    set.querySelector('.count').textContent = `${some < all ? some + ' of ' : ''}${all} file${all > 1 ? 's' : ''} from`;
  }
  $('matches').textContent = search($('sought').value) ? `${found.length} of ${log.length}` : '';
  feed.querySelector('.none')?.remove();
  if (!found.length) feed.append(el('p', { className: 'none mut', textContent: 'No file matches' }));
}
function openSift(open) {
  const inside = $('sift').contains(document.activeElement), had = $('sought').value.trim();
  sifting = open; siftOf = here();
  if (!open) $('sought').value = '';
  if (had) $('view').scrollTop = 0;
  route();
  if (open) $('sought').focus(); else if (inside) $('open-sift').focus();
}
$('open-sift').onclick = () => openSift($('sift').hidden);
$('shut-sift').onclick = () => openSift(false);
$('sought').oninput = () => { $('view').scrollTop = 0; route(); };
$('sought').onkeydown = ev => {
  if (ev.isComposing) return;
  const first = ev.key === 'Enter' && $('sought').value.trim() && $('feed')?.querySelector('.card:not([hidden])');
  if (first) { first.focus(); first.click(); }
  else if (ev.key === 'Escape') { ev.stopPropagation(); openSift(false); }
};

// Straight to the list, not a step back: the steps may be an HTML file's own, made by the links in it.
function closeReader() { history.replaceState({}, '', urlOf(here())); route(); }
function reader(e) {
  const f = e.file, name = here(), url = fileUrl(name, f), link = x => urlOf(name) + '#' + encodeURIComponent(x.file), same = copiesOf(e), called = nameOf(e);
  const set = groups.find(s => s.includes(e)), at = set.indexOf(e), stage = el('div', { id: 'stage' }), tools = el('div', { className: 'tools' }), acts = el('div', { className: 'group' });
  const labelled = (e, label) => mark(e, { 'aria-label': label, title: label });
  const button = (label, ic, fn, cls = '') => { const b = labelled(el('button', { type: 'button', className: 'btn square ' + cls, onclick: fn }, icon(ic)), label); acts.append(b); return b; };
  tools.append(labelled(el('button', { type: 'button', id: 'close-file', className: 'btn quiet square', onclick: closeReader }, icon('x')), 'Close'), el('strong', { className: 'cut', textContent: called, title: f }), acts);
  if (!e.gone) button('Copy path', 'copy', () => copyText('.dev/share/' + f, 'Path copied'), 'primary');
  const doc = (...kids) => el('div', { className: 'doc' }, ...kids), show = node => stage.replaceChildren(node);
  // A page's script runs in an origin of its own: no cookie, no page, no network but the CDNs the server's CSP allows.
  const frame = () => el('iframe', HTML.test(f) ? { sandbox: 'allow-scripts', src: url, title: called } : { src: url, title: called });
  let text = null, other = null;  // The button from what a file shows to its source; there from the start, so that none moves.
  const flip = (a, b) => { let first = true; other.onclick = () => { first = !first; show(first ? a : b()); labelled(other, first ? 'Source' : 'Rendered'); mark(other, { 'aria-pressed': String(!first) }); }; other.disabled = false; show(a); };
  if (e.gone) show(empty('Deleted', `${called} is no longer in .dev/share.`));
  else if (IMG.test(f)) {
    const img = el('img', { src: url, alt: called, title: 'Actual size', onclick: () => { img.title = img.classList.toggle('actual') ? 'Fit' : 'Actual size'; } });
    if (SVG.test(f)) img.classList.add('svg');
    show(img);
    if (secure && window.ClipboardItem) button('Copy image', 'image', () => copyImage(url));  // Off HTTPS the clipboard takes no image.
  } else if (VIDEO.test(f)) show(el('video', { src: url, controls: true, preload: 'metadata' }));
  else if (AUDIO.test(f)) show(el('audio', { src: url, controls: true, preload: 'metadata' }));
  else if (PDF.test(f) || HTML.test(f)) show(frame());
  else if (TEXT.test(f) && e.size < TEXT_MAX) show(empty('Loading', called));
  else show(empty(extOf(called) + ', ' + size(e.size), TEXT.test(f) ? 'Too large to show here. Download it, or copy its path.' : 'No preview for this type. Download it, or copy its path.'));
  if (TEXT.test(f) && !SVG.test(f) && e.size < TEXT_MAX && !e.gone) {
    const copy = button('Copy text', 'text', () => copyText(text, 'Text copied'));  // Loaded up front, so a copy runs within the click.
    copy.disabled = true;
    if (HTML.test(f) || MD.test(f)) { other = button('Source', 'code'); other.disabled = true; }
    Promise.all([fetch(url).then(r => r.ok ? r.text() : Promise.reject(new Error(r.status + ' ' + r.statusText))), libraries]).then(([t]) => {
      text = t; copy.disabled = false;
      const source = () => doc(...codeView(t, f));
      if (HTML.test(f)) flip(stage.firstChild, source);
      else if (TABLE.test(f)) {
        const table = el('table'), sep = /\.tsv$/i.test(f) ? '\t' : ',', fill = limit => { const rows = parseDelimited(t, sep, limit);
          table.replaceChildren(...rows.map((r, i) => el('tr', {}, ...r.map(c => el(i ? 'td' : 'th', { textContent: c }))))); return rows.length; };
        const more = el('button', { type: 'button', className: 'more', textContent: 'Show all rows', onclick: () => { fill(Infinity); more.remove(); } });
        show(doc(table, ...(fill(LINES + 1) > LINES ? [more] : [])));
      } else if (MD.test(f) && window.marked && window.DOMPurify) {
        // The page loads nothing from other sites for a file, which would tell them it was opened: a link stands there.
        // Put in while the document is still one the browser fetches nothing for.
        const { body } = new DOMParser().parseFromString(DOMPurify.sanitize(marked.parse(t), PURIFY), 'text/html');
        body.querySelectorAll('img[src]').forEach(i => { if (/^(https?:)?\/\//i.test(i.getAttribute('src').trim())) i.replaceWith(el('a', { href: i.src, textContent: i.alt || i.src })); });
        const rendered = el('div', { className: 'md' }, ...body.childNodes);
        if (window.hljs) rendered.querySelectorAll('pre code[class^="language-"]').forEach(c => { if (hljs.getLanguage(c.className.slice(9))) hljs.highlightElement(c); });
        rendered.querySelectorAll('a[href]').forEach(a => { a.target = '_blank'; a.rel = 'noopener noreferrer'; });
        flip(doc(rendered), source);
        renderMermaid(rendered);
      } else show(source());
    }).catch(err => { if (!HTML.test(f)) show(empty('Could not load it', err.message)); });
  }
  if (!e.gone) acts.append(labelled(el('a', { className: 'btn square', href: url, download: f }, icon('download')), 'Download'),
    labelled(el('a', { className: 'btn square', href: url, target: '_blank', rel: 'noopener' }, icon('tab')), 'Open in a new tab'));
  const step = (label, ic, x) => labelled(el('a', { className: 'btn square', href: link(x) }, icon(ic)), label);
  const about = el('div', { className: 'about' }, el('div', { className: 'note' }, ...(e.note ? [e.note, '\n'] : []), el('span', { className: 'mut by' }, from(e), el('span', { textContent: `${when(e)}, ${size(e.size)}` }))),
    ...(same.length > 1 ? [el('div', { className: 'group' }, el('span', { className: 'mut', textContent: 'Same name' }), mark(el('div', { className: 'copies' }, ...same.map((x, i) =>
      mark(el('a', { href: link(x), textContent: i + 1, title: when(x) }), { 'aria-current': x === e && 'true', 'aria-label': `File ${i + 1} of ${same.length}, ${when(x)}` }))), { role: 'group', 'aria-label': 'Files with the same name' }))] : []),
    ...(set.length > 1 ? [el('div', { className: 'group' }, step('Previous in this set', 'back', set[(at || set.length) - 1]), el('span', { className: 'mut', textContent: `${at + 1} of ${set.length}` }), step('Next in this set', 'next', set[(at + 1) % set.length]))] : []));
  const newer = same.at(-1) === e ? [] : [el('div', { className: 'band' }, 'A newer file has this name. ', el('a', { href: link(same.at(-1)), textContent: 'Show newest' }))];
  return el('div', { id: 'reader' }, tools, ...newer, stage, about);
}

function route() {
  if (!state) return;
  const name = here(), w = current();
  if (name && w && logOf !== name) { load(name); }
  if (name && name !== siftOf) { siftOf = name; $('sought').value = ''; sifting = false; }
  document.body.classList.toggle('at-tree', !name); paintSide();
  renderTree(); renderHead(name, w); renderView(name, w); sift();
}
const narrow = matchMedia('(max-width: 700px)');
function renderHead(name, w) {
  document.title = w ? `${w.name} · dev-cli` : name ? `${name} (gone) · dev-cli` : 'dev-cli';
  $('title').textContent = w ? w.label : name;
  const names = w ? agentNames(w) : [];
  const leads = a => canTerm(w) && a.pane && !narrow.matches;  // On a phone these are too small to tap; the list's rows are not.
  const focus = $('about').contains(document.activeElement) && document.activeElement.dataset.key;
  $('about').className = 'mut' + (names.length > 2 ? ' many' : '') + (names.length > 4 ? ' lots' : '');
  $('about').replaceChildren(...(!w ? [] : [el('span', { textContent: w.repo + (w.main ? ', main checkout' : '') + (!w.open ? ', closed' : names.length ? '' : ', no agent') }),
    ...(w.open ? w.agents : []).map((a, i) => el('span', { className: 'who' }, mark(el(leads(a) ? 'a' : 'span', { className: 'is', ...(leads(a) ? { href: termUrl(w.name, a.pane) } : {}) }, logo(a.kind), named(names[i], agentTip(a, names[i])), stateWord(a.state), ...(a.by?.name ? [el('span', { className: 'word', textContent: 'started by ' + a.by.name })] : [])), { title: agentTip(a, names[i]) + ', ' + a.state }), ...copyName(a)))]));
  if (focus) $('about').querySelector(`[data-key="${CSS.escape(focus)}"]`)?.focus();
  $('shut').hidden = !w || w.open;
  $('open-tray').hidden = !w?.open; paintOther();
  $('views').hidden = !canTerm(w);
  if (canTerm(w)) {
    $('to-term').href = termUrl(name); $('to-files').href = urlOf(name);
    mark($(atTerm() ? 'to-term' : 'to-files'), { 'aria-current': 'true' }); $(atTerm() ? 'to-files' : 'to-term').removeAttribute('aria-current');
  }
}
// Draws what the address names, unless that is what is there. New files wait behind a button while you read further down.
function renderView(name, w) {
  if (atTerm() && canTerm(w)) {
    if (terminal?.name !== name) { terminal?.close(); dropThumbs(); $('view').replaceChildren(); $('view').classList.add('term'); terminal = openTerminal(name, atTerm()[1]); shown = ''; }
    else if (atTerm()[1]) terminal.go(atTerm()[1]);
    return;
  }
  if (terminal) { terminal.close(); terminal = null; $('view').classList.remove('term'); }
  const file = atTerm() ? '' : wanted(), e = w && logOf === name && log.find(x => x.file === file), view = $('view');
  // A file not in the list may be newer than the list: it counts as gone once a list asked for since lacks it too.
  const lacking = !!w && !!file && logOf === name && !e, gone = lacking && looked === file;
  if (lacking && !gone) load(name);
  // An open file is drawn again only when a copy of it arrives, so neither its scroll nor a page's state is lost.
  const key = JSON.stringify(!name ? ['none'] : !w ? ['missing', name] : logOf !== name ? ['loading', name] : e ? ['file', name, file, copiesOf(e).length, !!e.gone] : ['feed', name, log.length, w.open, gone, log.filter(e => e.gone).length]);
  if (logOf === name) paintSenders();
  if (key === shown) return;
  const was = shown && JSON.parse(shown), same = was && was[0] === 'feed' && key.startsWith('["feed"') && was[1] === name && was[4] === gone;
  // Further down a search shows new files at once, with what is in sight held where it is.
  const top = $('view').getBoundingClientRect().top, held = same && view.scrollTop > 40 && search($('sought').value)
    && [...view.querySelectorAll('.card')].find(card => card.getBoundingClientRect().bottom > top), at = held && held.getBoundingClientRect().top;
  if (same && view.scrollTop > 40 && !held) {
    if (log.length > was[2] && !$('fresh')) $('feed').prepend(el('button', { id: 'fresh', type: 'button', className: 'btn primary', textContent: 'Show new files', onclick: () => { view.scrollTop = 0; route(); } }));
    return;
  }
  if (was && was[0] === 'file' && key.startsWith('["feed"')) lit = was[2];
  else if (!same) lit = file && !e ? file : '';
  // What is drawn again takes the focus with it: to the same file, the list's or the open one's.
  const had = view.contains(document.activeElement) && document.activeElement, on = had && (had.dataset.file || (was && was[0] === 'file' && !e && was[2]) || 'reader');
  shown = key;
  dropThumbs();
  view.replaceChildren(!name ? empty('Select a worktree', '') : !w ? empty('Worktree not found', `No worktree named ${name} is listed on this machine.`, el('a', { className: 'btn', href: ROOT, textContent: 'All worktrees' }))
    : logOf !== name ? empty('Loading', '') : e ? reader(e) : feed(w.open));
  if (gone) view.prepend(mark(el('div', { className: 'band', textContent: 'File not found.' }), { role: 'status' }));
  if (!same) view.scrollTop = 0;
  sift();
  if (held) view.scrollTop += (view.querySelector(`[data-file="${CSS.escape(held.dataset.file)}"]`)?.getBoundingClientRect().top ?? at) - at;
  if (on) (view.querySelector(`[data-file="${CSS.escape(on)}"]`) || $('close-file') || view).focus({ preventScroll: true });
  if (lit && !held) view.querySelector(`[data-file="${CSS.escape(lit)}"]`)?.scrollIntoView({ block: 'center' });
}

// The JSON at url. Unchanged since the last time, dev answers with a few headers alone; the page keeps the tag for that
// itself, as browsers do not for an HTTP/1.0 answer.
const had = new Map();
async function ask(url) {
  const old = had.get(url), r = await fetch(url, { cache: 'no-store', headers: old ? { 'If-None-Match': old.tag } : {}, signal: AbortSignal.timeout(20000) });
  if (r.status === 304) return old.value;
  if (r.status === 401 && $('tray').hidden) setTimeout(() => location.reload(), Math.max(0, 3000 - performance.now()));  // Which asks for the password, unless files wait to be sent.
  if (!r.ok) throw new Error(r.status);
  const value = await r.json();
  had.set(url, { tag: r.headers.get('ETag') || '', value });
  return value;
}
let loading = '', raw = null, looked = '';  // The file the address named when the list was last asked for.
async function load(name) {
  if (loading === name) return;
  loading = name;
  const file = wanted();
  try {
    const got = await ask(urlOf(name) + 'log');
    if (here() !== name || got === raw && logOf === name && looked === file) return;
    raw = got;
    log = got.filter(e => typeof e?.file === 'string' && typeof e.time === 'string').map(e => ({ ...e, size: Number(e.size) || 0, from: String(e.from || 'me'), ...Object.fromEntries(['agent', 'by', 'by_short', 'by_title', 'to', 'to_name', 'to_short', 'to_kind', 'to_title'].map(k => [k, typeof e[k] === 'string' ? e[k] : ''])), note: typeof e.note === 'string' ? e.note : '' }));
    digest(); logOf = name; looked = file; route();
  } catch { /* The next poll asks again. */ } finally { if (loading === name) loading = ''; }
}
const warn = text => document.querySelectorAll('.lost').forEach(e => { e.hidden = !text; if (text) e.textContent = text; });
let missed = 0;  // Polls in a row without an answer: one alone, as when a laptop wakes, is not worth a word.
async function poll() {
  try {
    const got = await ask(ROOT + 'state');
    got.repos.forEach(x => x.worktrees.forEach(w => { w.repo = x.name; }));
    state = got; missed = 0; warn(got.unsure && `The agents are as last seen: ${got.unsure}.`);
  } catch { if (++missed >= 2 || !state) warn('Offline. This page updates when the server answers again.'); return; }
  const w = current();
  if (w && logOf === w.name) load(w.name);  // Also without a new file, as those who sent the others may have got a new name.
  route();
}
// Each request is short, as a browser opens six connections to a host for all its windows; a window out of sight asks nothing.
(async function loop() { try { if (!document.hidden) await poll(); } finally { setTimeout(loop, 2000); } })();
document.addEventListener('visibilitychange', () => { if (!document.hidden) poll(); });
addEventListener('online', poll);
document.addEventListener('keydown', ev => {
  const step = label => $('reader').querySelector(`.about > .group > [aria-label="${label}"]`)?.click();  // Not one in the file shown.
  if (!$('reader') || $('snippet').open || ev.metaKey || ev.ctrlKey || ev.altKey || /^(INPUT|TEXTAREA|VIDEO|AUDIO)$/.test(document.activeElement?.tagName)) return;
  if (ev.key === 'Escape') closeReader();
  else if (ev.key === 'ArrowLeft') step('Previous in this set');
  else if (ev.key === 'ArrowRight') step('Next in this set');
});

// The terminal: xterm.js on a WebSocket to a tmux client in dev, which its class Terminal describes.
let terminal = null, xtermReady;
const XTERM = 'https://cdn.jsdelivr.net/npm/@xterm/';
function loadXterm() {
  const add = (tag, attrs) => new Promise((resolve, reject) => document.head.append(mark(Object.assign(el(tag), { onload: resolve, onerror: () => reject(new Error('jsdelivr did not answer')) }),
    { nonce: NONCE, crossorigin: 'anonymous', referrerpolicy: 'no-referrer', ...attrs })));
  xtermReady ||= Promise.all([
    add('link', { rel: 'stylesheet', href: XTERM + 'xterm@6.0.0/css/xterm.css', integrity: 'sha384-n2n7twoohnW+d3myBKaUgl7DSiwidw6MkQy9oesGzkPpMjejKRR3XlnD+5yCdtBD' }),
    add('script', { src: XTERM + 'xterm@6.0.0/lib/xterm.js', integrity: 'sha384-f/1U6Z9wM4D71a5eRXEZnyOTMOvjqxr2XLwh+Go1OvIl3L3tOcvUrzudnhbECwl4' }),
    add('script', { src: XTERM + 'addon-unicode11@0.9.0/lib/addon-unicode11.js', integrity: 'sha384-s7G1tpQVHxwemnFdH7ZEOPEAMxRSbFGsvrhaHpxYuMssFdike2DQuIBzg43+p5/3' }),
  ]).catch(err => { xtermReady = null; throw err; });
  return xtermReady;
}
const touch = matchMedia('(pointer: coarse)');
function openTerminal(name, pane) {
  const screen = el('div', { id: 'screen' }), keys = mark(el('div', { id: 'keys' }), { role: 'toolbar', 'aria-label': 'Keys' }), say = mark(el('div', { className: 'say', hidden: true }), { role: 'status' });
  const box = el('div', { id: 'term' }, screen, keys, say), encoder = new TextEncoder();
  let term, socket, closed = false, ctrl = null, tries = 0, heard = 0, timer, size = '', fit = inWindow('fit') === 'yes', about = null;
  $('view').append(box);
  const tell = (text, label, fn) => { say.hidden = !text; say.replaceChildren(text || '', ...(label ? [el('button', { type: 'button', textContent: label, onclick: fn })] : [])); };
  const live = () => socket?.readyState === 1;
  const send = value => { if (live()) socket.send(typeof value === 'string' ? encoder.encode(value) : JSON.stringify(value)); };
  function type(data) {
    if (ctrl?.on) {
      ctrl.set(false);
      if (/^[a-z@[\\\]^_ ]$/i.test(data)) data = String.fromCharCode(data.toUpperCase().charCodeAt(0) & 31);
    }
    send(data);
  }
  // As many whole characters as there is room for, from the size xterm gives one.
  function measure() {
    const grid = screen.querySelector('.xterm-screen');
    if (!grid?.clientWidth || !screen.clientWidth) return;
    const columns = Math.max(2, Math.floor(screen.clientWidth / (grid.clientWidth / term.cols))), rows = Math.max(2, Math.floor(screen.clientHeight / (grid.clientHeight / term.rows)));
    if (columns !== term.cols || rows !== term.rows) term.resize(columns, rows);
    if (size !== columns + 'x' + rows) { size = columns + 'x' + rows; send({ size: [columns, rows] }); }
  }
  function connect() {
    clearTimeout(timer);
    if (closed) return;
    const mine = socket = new WebSocket(urlOf(name).replace(/^http/, 'ws') + 'terminal?' + new URLSearchParams({ size, at: pane || '' }));
    let ended = false;
    mine.binaryType = 'arraybuffer';
    mine.onopen = () => { heard = Date.now(); term.reset(); if (fit) send({ fit }); };
    mine.onmessage = ev => {
      heard = Date.now(); tries = 0; tell('');
      if (typeof ev.data !== 'string') { term.write(new Uint8Array(ev.data)); return; }
      const got = JSON.parse(ev.data);
      if (got.ended) ended = true;
      if (got.window) { about = got; paintFit(); }
    };
    mine.onclose = () => {
      if (closed || mine !== socket) return;
      if (ended) { tell('The terminal ended.', 'Open again', connect); return; }
      tell(tries ? 'No connection. Trying again.' : 'Reconnecting');
      timer = setTimeout(() => { if (!document.hidden) connect(); }, Math.min(8000, 500 * 2 ** tries++));
    };
  }
  // A socket whose network went, as when a phone sleeps, can seem open for minutes: ask for an answer.
  function check() {
    if (closed || document.hidden || !term) return;
    if (!live()) { if (socket?.readyState !== 0 && !say.querySelector('button')) connect(); return; }
    const asked = Date.now(), old = socket;
    send({ ping: 1 });
    setTimeout(() => { if (heard < asked && old === socket && !closed) { tell('Reconnecting'); old.onclose = null; old.close(); connect(); } }, 5000);
  }
  const every = setInterval(check, 20000);
  document.addEventListener('visibilitychange', check);
  function paintFit() {
    // Another terminal is on this window, so it keeps the size it has there; this button takes it for this one.
    const other = about?.shared && (fit || about.window.join('x') !== size);
    $('fit').hidden = !other;
    mark($('fit'), { 'aria-pressed': String(fit), title: fit ? 'Give the size back to the other terminal' : 'Fit the window to this screen; another terminal is on it', 'aria-label': 'Fit to this screen' });
  }
  $('fit').onclick = () => { fit = !fit; inWindow('fit', fit ? 'yes' : ''); send({ fit }); paintFit(); if (!touch.matches) term.focus(); };
  // The keys a phone's keyboard lacks. They leave the focus, and with it the keyboard, where it is.
  const arrow = c => () => send((term.modes.applicationCursorKeysMode ? '\x1bO' : '\x1b[') + c);
  const key = (label, name, fn) => { const b = mark(el('button', { type: 'button', textContent: label, onclick: () => term && fn() }), { 'aria-label': name, title: name }); b.onpointerdown = b.onmousedown = ev => ev.preventDefault(); keys.append(b); return b; };
  key('esc', 'Escape', () => send('\x1b')); key('tab', 'Tab', () => send('\t')); key('\u21e7tab', 'Shift Tab', () => send('\x1b[Z'));
  const ctrlKey = key('ctrl', 'Control, for the next key', () => ctrl.set(!ctrl.on));
  ctrl = { on: false, set(on) { ctrl.on = on; ctrlKey.setAttribute('aria-pressed', String(on)); } }; ctrl.set(false);
  key('\u2190', 'Left', arrow('D')); key('\u2193', 'Down', arrow('B')); key('\u2191', 'Up', arrow('A')); key('\u2192', 'Right', arrow('C'));
  // A finger scrolls as a wheel does, which tmux has on in this session.
  let finger = null;
  screen.addEventListener('touchstart', ev => { finger = ev.touches.length === 1 ? { y: ev.touches[0].clientY, moved: false } : null; }, { passive: true });
  screen.addEventListener('touchmove', ev => {
    if (!finger || !term) return;
    const { clientX, clientY } = ev.touches[0], lines = Math.trunc((finger.y - clientY) / 18);
    if (!lines) return;
    finger.y -= lines * 18; finger.moved = true;
    for (let i = 0; i < Math.abs(lines); i++) screen.querySelector('.xterm-screen').dispatchEvent(new WheelEvent('wheel', { deltaY: Math.sign(lines), deltaMode: 1, clientX, clientY, bubbles: true, cancelable: true }));
  }, { passive: true });
  screen.addEventListener('touchend', ev => { if (finger?.moved) ev.preventDefault(); });
  // Text pasted is typed, by xterm; an image or a file goes to the worktree's shared files and its path is typed.
  screen.addEventListener('paste', ev => {
    const files = [...ev.clipboardData.files], text = ev.clipboardData.getData('text/plain');
    if (!isFiles(files, text)) return;
    ev.preventDefault(); ev.stopImmediatePropagation(); it.share(files);
  }, true);
  const observer = new ResizeObserver(() => { if (term) measure(); });
  // An open keyboard covers a phone's page rather than shrink it.
  const visual = window.visualViewport, squeeze = () => { document.body.style.height = touch.matches && visual.height < innerHeight - 60 ? visual.height + 'px' : ''; scrollTo(0, 0); };
  visual?.addEventListener('resize', squeeze);
  const it = {
    name,
    go(to) { if (to !== pane) { pane = to; send({ at: to }); if (term && !touch.matches) term.focus(); } },
    paste(text) { term?.paste(text); term?.focus(); },
    async share(files) {
      for (const [i, file] of files.entries()) {
        toast('Sending ' + file.name);
        try {
          const sent = await upload(name, file);
          if (closed || !live()) { toast('Sent ' + file.name); continue; }
          term.paste('.dev/share/' + sent.file + ' '); toast('Sent, path typed');
        } catch (err) {  // In the tray it can be sent again.
          if (here() !== name || (pending.length && dest !== name) || !openTray()) { toast('Not sent: ' + file.name); return; }
          addFiles(files.slice(i));
          $('failed').textContent = 'Not sent: ' + err.message; $('failed').hidden = false; renderPending();
          return;
        }
      }
    },
    close() {
      closed = true; clearTimeout(timer); clearInterval(every); observer.disconnect(); document.removeEventListener('visibilitychange', check); visual?.removeEventListener('resize', squeeze);
      document.body.style.height = ''; $('fit').hidden = $('copied').hidden = true; socket?.close(); term?.dispose(); box.remove();
    },
  };
  tell('Loading the terminal');
  (async function start() {
    try { await loadXterm(); } catch (err) { if (!closed) tell('Could not load the terminal: ' + err.message, 'Try again', () => { tell('Loading the terminal'); start(); }); return; }
    if (closed) return;
    term = new Terminal({
      allowProposedApi: true, cursorBlink: true, scrollback: 0, fontSize: touch.matches ? 12 : 13, macOptionClickForcesSelection: true,
      fontFamily: '"JetBrainsMono Nerd Font Mono", "JetBrainsMono Nerd Font", "JetBrainsMono NF", "MesloLGS NF", "FiraCode Nerd Font", "Hack Nerd Font", "Symbols Nerd Font Mono", ui-monospace, "SF Mono", Menlo, Consolas, "DejaVu Sans Mono", monospace',
      theme: { background: '#101311', foreground: '#e6eae6', cursor: '#8fcf9f', cursorAccent: '#101311', selectionBackground: '#4a5a50', black: '#1f2321', red: '#ee8a8a', green: '#8fcf9f', yellow: '#e5c07b', blue: '#7fb2e8', magenta: '#cf9fe0', cyan: '#7fcfcf', white: '#ccd3cd',
        brightBlack: '#7d877f', brightRed: '#f7a8a8', brightGreen: '#abe3b8', brightYellow: '#f0d59a', brightBlue: '#a3cbf5', brightMagenta: '#e0bdec', brightCyan: '#a5e3e3', brightWhite: '#ffffff' },
    });
    term.loadAddon(new Unicode11Addon.Unicode11Addon()); term.unicode.activeVersion = '11';
    term.open(screen);
    term.onData(type); term.onBinary(data => live() && socket.send(Uint8Array.from(data, c => c.charCodeAt(0))));
    // What tmux or a program copies. Off HTTPS a browser takes it only within a click, so a button waits for one.
    term.parser.registerOscHandler(52, data => {
      let text = '';
      try { text = new TextDecoder().decode(Uint8Array.from(atob(data.split(';')[1] || ''), c => c.charCodeAt(0))); } catch { return true; }
      if (!text) return true;
      const ask = () => { $('copied').hidden = false; $('copied').onclick = () => { copyText(text); $('copied').hidden = true; if (!touch.matches) term.focus(); }; toast('Use the copy button above.'); };
      if (secure) navigator.clipboard.writeText(text).then(() => toast('Copied'), ask); else ask();
      return true;
    });
    measure(); observer.observe(screen); connect();
    if (!touch.matches) term.focus();  // On a phone that would bring the keyboard up over what you came to read.
  })();
  return it;
}
// Whether a paste is of files: with one, macOS gives its name as text, and a spreadsheet's cells come with a picture of them.
const isFiles = (files, text) => files.length > 0 && (!text.trim() || files.some(f => text.includes(f.name)));

// Sending. The tray keeps the worktree it was opened on until what is in it is sent or removed.
const pending = [], pasted = new WeakSet(), thumbs = new WeakMap();
const ids = new WeakMap();  // Each file's name for its sending, by which dev knows one sent again.
const STALL = 30000;  // Without another byte gone for so long, as after a change of network, a sending has failed.
const ANSWER = 120000;  // For the answer: what the browser counts as sent may still be on its way.
let dest = '', uploading = null, sending = false;
function openTray() {
  if (!current()?.open && !pending.length) return false;
  if (!pending.length) dest = here();
  $('dest').textContent = 'Send to ' + dest; $('tray').hidden = false; renderPending();
  return true;
}
// Files wait for another worktree than the open one on view: what is pasted or dropped here would go there with them.
const elsewhere = () => pending.length > 0 && dest !== here() && !!current()?.open;
function paintOther() { $('other').hidden = !elsewhere(); $('other').textContent = $('other').hidden ? '' : `Send or remove files queued for ${dest} first.`; }
function take(files) { elsewhere() ? openTray() : addFiles(files); }
function addFiles(files) { if (!files.length || !openTray()) return; pending.push(...files); renderPending(); $('note').focus(); }
function renderPending() {
  const at = [...$('pending').children].findIndex(row => row.contains(document.activeElement));  // Whose row has the focus.
  paintOther();
  $('pending').replaceChildren(...!pending.length ? [el('p', { className: 'mut', textContent: 'Add a file or text snippet to send.' })] : pending.map(f => {
    if (f.type.startsWith('image/') && !thumbs.has(f)) thumbs.set(f, URL.createObjectURL(f));
    const label = pasted.has(f) ? el('button', { type: 'button', className: 'edit cut', title: 'Edit', textContent: f.name, onclick: () => edit(f) }) : el('div', { className: 'cut', textContent: f.name });
    const row = el('div', { className: 'item' }, thumbs.has(f) ? el('img', { src: thumbs.get(f), alt: '' }) : el('span', { className: 'ext', textContent: extOf(f.name) }),
      el('div', { className: 'grow' }, label, el('div', { className: 'mut amount', textContent: size(f.size) }), el('div', { className: 'meter', hidden: true }, el('i'))),
      mark(el('button', { type: 'button', className: 'btn quiet square', onclick: () => drop(f) }, icon('x')), { 'aria-label': 'Remove ' + f.name, title: 'Remove' }));
    return row;
  }));
  if (at >= 0) ($('pending').querySelectorAll('.square')[Math.min(at, pending.length - 1)] || $('attach')).focus();
  $('send').disabled = sending || !pending.length;
  $('send').textContent = sending ? 'Sending' : $('failed').hidden ? 'Send' : 'Retry';
  progress();
}
function drop(f) {
  const i = pending.indexOf(f);
  if (i >= 0) pending.splice(i, 1);
  if (uploading?.file === f) uploading.xhr.abort();
  if (!pending.length) $('failed').hidden = true;
  renderPending();
}
function progress() {
  const row = uploading && $('pending').children[pending.indexOf(uploading.file)];
  if (!row) return;
  const { file, sent } = uploading, pct = file.size ? Math.floor(100 * sent / file.size) : 100;
  row.querySelector('.meter').hidden = false; row.querySelector('.meter i').style.width = pct + '%';
  row.querySelector('.amount').textContent = pct < 100 ? `${pct}% of ${size(file.size)}` : 'Finishing';
}
// Sends a file to the worktree to: its entry in the log, or null when began's request was aborted. began gets {file, xhr,
// sent} as the sending goes on.
async function upload(to, file, note = '', began = () => {}) {
  const arrived = async () => (await ask(urlOf(to) + 'log')).find(e => e.upload === ids.get(file));
  if (!ids.has(file)) ids.set(file, [...crypto.getRandomValues(new Uint8Array(12))].map(b => b.toString(16).padStart(2, '0')).join(''));
  else {  // Sent before: it may be there by now.
    const there = await arrived().catch(() => { throw new Error('no connection to the server'); });
    if (there) return there;
  }
  try { return await post(to, file, note, began); }
  catch (err) {  // The answer alone may have been lost.
    const there = err.refused ? null : await arrived().catch(() => null);
    if (there) return there;
    throw err;
  }
}
// XMLHttpRequest, as fetch reports no upload progress.
function post(to, file, note, began) {
  let stall, lost = 'connection lost';
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest(), at = { file, xhr, sent: 0 };
    const alive = () => { clearTimeout(stall); stall = setTimeout(() => { xhr.onabort = xhr.onerror; lost = 'the server stopped answering'; xhr.abort(); }, at.sent < file.size ? STALL : ANSWER); };
    xhr.upload.onprogress = ev => { at.sent = ev.loaded; alive(); began(at); };
    xhr.onload = () => xhr.status === 200 ? resolve(JSON.parse(xhr.responseText)) : reject(Object.assign(new Error(xhr.responseText || xhr.status), { refused: true }));
    xhr.onerror = () => reject(new Error(lost));
    xhr.onabort = () => resolve(null);
    xhr.open('POST', urlOf(to) + 'upload?' + new URLSearchParams({ name: file.name, note, id: ids.get(file) }));
    xhr.send(file); alive(); began(at);
  }).finally(() => clearTimeout(stall));
}
async function send() {
  if (sending || !pending.length) return;
  sending = true; $('failed').hidden = true; renderPending();
  let sent = 0;
  try {
    // Each file leaves the tray once it is there, so a retry sends only the rest.
    while (pending.length) { 
      const f = pending[0], there = await upload(dest, f, $('note').value, at => { uploading = at; progress(); });
      uploading = null;
      if (there) { sent++; drop(f); }
    }
    if (sent) { $('note').value = ''; $('tray').hidden = true; toast(sent > 1 ? sent + ' files sent' : 'Sent'); }
  } catch (err) { $('failed').textContent = 'Not sent: ' + err.message; $('failed').hidden = false; }
  sending = false; uploading = null; renderPending();
  if (here() === dest) load(dest);
}
$('open-tray').onclick = () => { if ($('tray').hidden) openTray(); else $('tray').hidden = true; };
$('shut-tray').onclick = () => { $('tray').hidden = true; };
$('send').onclick = send;
$('note').onkeydown = ev => { if (ev.key === 'Enter' && (ev.metaKey || ev.ctrlKey)) { ev.preventDefault(); send(); } };
$('attach').onclick = () => $('picker').click();
$('picker').onchange = ev => { addFiles([...ev.target.files]); ev.target.value = ''; };

// Spreadsheet cells arrive as tab-separated lines; JSON parses; anything else is markdown.
function guess(text) {
  const t = text.trim();
  if (/\t/.test(t) && /\n/.test(t)) return 'tsv';
  if (/^[\[{]/.test(t)) { try { JSON.parse(t); return 'json'; } catch {} }
  return 'md';
}
// Pasted or dropped text is attached as a file; its name in the tray opens it in this editor, and the button an empty one.
let editing = null;
const drafts = new Map();  // What was typed and not attached, [name, text] by the file edited, null for a new one: kept when the editor is closed.
function attachText(text) { const f = new File([text], 'snippet.' + guess(text), { type: 'text/plain' }); pasted.add(f); take([f]); }
async function edit(f) { const [name, text] = drafts.get(f) || (f ? [f.name, await f.text()] : ['', '']); editing = f; $('sname').value = name; $('sbody').value = text; $('ssave').textContent = f ? 'Save' : 'Attach'; paintSave(); $('snippet').showModal(); $('sbody').focus(); }
function paintSave() { $('ssave').disabled = !editing && !$('sbody').value.trim(); }
$('sbody').oninput = paintSave;
function save() {
  const i = editing ? pending.indexOf(editing) : -1, name = $('sname').value.trim() || 'snippet', text = $('sbody').value;
  if (!editing && !text.trim()) return;
  const f = new File([text], /\.\w{1,8}$/.test(name) ? name : name + '.' + guess(text), { type: 'text/plain' });
  pasted.add(f); $('sname').value = $('sbody').value = ''; $('snippet').close();
  if (i >= 0) { pending[i] = f; renderPending(); } else addFiles([f]);
}
$('snip').onclick = () => edit(null);
$('snippet').onclose = () => { if ($('sbody').value.trim()) drafts.set(editing, [$('sname').value, $('sbody').value]); else drafts.delete(editing); };
$('scancel').onclick = () => $('snippet').close();
$('ssave').onclick = save;
$('snippet').onkeydown = ev => { if (ev.key === 'Enter' && (ev.metaKey || ev.ctrlKey)) { ev.preventDefault(); save(); } };

const canSend = () => !$('snippet').open && (current()?.open || pending.length);
document.addEventListener('paste', ev => {
  if (!canSend()) return;
  const files = [...ev.clipboardData.files], text = ev.clipboardData.getData('text');
  if (terminal && !ev.target.closest?.('input, textarea')) { ev.preventDefault(); isFiles(files, text) ? terminal.share(files) : terminal.paste(text); return; }
  if (!files.length && (!text.trim() || ev.target.closest?.('input, textarea'))) return;  // Text pasted into the note is the note's.
  ev.preventDefault(); files.length ? take(files) : attachText(text);
});
// A text selection dragged from this page becomes a snippet like any dropped text; an image or a link dragged from it does not.
let inside = false;
document.addEventListener('dragstart', ev => { inside = ev.target.nodeType !== Node.TEXT_NODE; });
document.addEventListener('dragend', () => { inside = false; });
document.addEventListener('dragover', ev => { if (inside) return; ev.preventDefault(); if (canSend()) document.body.classList.add('drag'); });
document.addEventListener('dragleave', ev => { if (!ev.relatedTarget) document.body.classList.remove('drag'); });
document.addEventListener('drop', ev => {
  if (inside) return;
  ev.preventDefault(); document.body.classList.remove('drag');
  if (!canSend()) return;
  if (ev.dataTransfer.files.length) return terminal && $('tray').hidden ? terminal.share([...ev.dataTransfer.files]) : take([...ev.dataTransfer.files]);
  const text = ev.dataTransfer.getData('text/plain');
  if (text.trim()) terminal && $('tray').hidden ? terminal.paste(text) : attachText(text);
});
