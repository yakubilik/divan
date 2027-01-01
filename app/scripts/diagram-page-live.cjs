/** The diagram page (`src/mermaid-page.ts`) against a real browser engine:
 *  the bundled mermaid draws a flowchart, a sequence, a pie and an
 *  xychart-beta bar chart in both themes and says each one's size; a text that
 *  is not a diagram says `error` and leaves no drawing behind (no red "syntax
 *  error" picture). Each is drawn in a frame laid out as the app lays out the
 *  WebView (340 px wide, the height from the size the page says), and a drawing
 *  wider than that, the diagram of `fixtures/wide-sequence.mmd` among them,
 *  must be in it from edge to edge with nothing cut off; the same one on the
 *  full-screen page must be at its own size.
 *
 *  Needs a Chromium: Playwright's headless shell under ~/Library/Caches/
 *  ms-playwright, or one named in CHROME. Not in `npm test` for that reason —
 *  `test-diagram.cjs` holds the rest without a browser.
 *
 *  Run: node scripts/diagram-page-live.cjs [--shots <dir>]
 */
const { execFileSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { transform } = require('sucrase');

require.extensions['.ts'] = (mod, filename) => mod._compile(transform(fs.readFileSync(filename, 'utf8'),
  { transforms: ['typescript', 'imports'], filePath: filename }).code, filename);
const { mermaidPage } = require(path.join(__dirname, '..', 'src', 'mermaid-page.ts'));
const { fitDiagram } = require(path.join(__dirname, '..', 'src', 'mermaid.ts'));
const { dark, light } = require(path.join(__dirname, '..', 'src', 'tokens.ts'));

function chrome() {
  if (process.env.CHROME) return process.env.CHROME;
  const base = path.join(os.homedir(), 'Library/Caches/ms-playwright');
  const dirs = fs.existsSync(base) ? fs.readdirSync(base).filter((d) => d.startsWith('chromium_headless_shell-')).sort().reverse() : [];
  for (const d of dirs) {
    for (const sub of fs.readdirSync(path.join(base, d))) {
      const bin = path.join(base, d, sub, 'chrome-headless-shell');
      if (fs.existsSync(bin)) return bin;
    }
  }
  throw new Error('no Chromium found: set CHROME');
}

const CASES = {
  flowchart: 'flowchart TD\n  A[Phone] -->|tailnet| B(Daemon)\n  B --> C{Agent}\n  C -->|yes| D[Answer]\n  C -->|no| E[Retry]\n  click A href "https://example.com"',
  sequence: 'sequenceDiagram\n  Phone->>Daemon: chat.send\n  Daemon->>Agent: prompt\n  Agent-->>Daemon: answer\n  Daemon-->>Phone: event',
  pie: 'pie title Where the time went\n  "Build" : 42\n  "Tests" : 30\n  "Review" : 18',
  xychart: 'xychart-beta\n  title "Tickets per day"\n  x-axis [Mon, Tue, Wed, Thu, Fri]\n  y-axis "Tickets" 0 --> 12\n  bar [5, 8, 3, 11, 7]',
  wide: fs.readFileSync(path.join(__dirname, 'fixtures', 'wide-sequence.mmd'), 'utf8'),
  full: fs.readFileSync(path.join(__dirname, 'fixtures', 'wide-sequence.mmd'), 'utf8'),
  invalid: 'flowchart TD\n  A -->> -- B[[',
};

const shotsAt = process.argv.indexOf('--shots');
const shots = shotsAt > 0 ? process.argv[shotsAt + 1] : null;
const bin = chrome();
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'diagram-live-'));
const WIDTH = 340;   // the bubble's inner width on an iPhone-size screen
const failures = [];

/** The page in a frame `WIDTH` wide: a browser window does not go that narrow.
 *  What the page said, and what was in the frame once it had the height the app
 *  gives it, land in the title, where --dump-dom shows them. */
function host(html, full) {
  const json = (v) => JSON.stringify(v).replace(/<\//g, '<\\/');
  return `<!doctype html><meta charset="utf-8"><title></title><body style="margin:0">
<iframe id="f" style="display:block;border:0;width:${WIDTH}px;height:180px"></iframe><script>
var f=document.getElementById('f'),fitDiagram=${fitDiagram.toString()};
window.said=function(raw){
  var msg=JSON.parse(raw);
  if(msg.t==='size')f.style.height=(${full}?700:fitDiagram(msg,${WIDTH}).h)+'px';
  setTimeout(function(){
    var doc=f.contentDocument,d=doc.getElementById('d'),svg=d.querySelector('svg'),drawn=null;
    if(svg){var r=svg.getBoundingClientRect(),b=svg.getBBox(),m=svg.getScreenCTM();
      drawn={svg:r.width,left:Math.min(r.left,b.x*m.a+m.e),top:Math.min(r.top,b.y*m.d+m.f),
        right:Math.max(r.right,(b.x+b.width)*m.a+m.e),bottom:Math.max(r.bottom,(b.y+b.height)*m.d+m.f)};}
    document.title=JSON.stringify({msg:msg,drawn:drawn,w:doc.documentElement.clientWidth,h:f.clientHeight,
      scroll:doc.documentElement.scrollWidth,link:/href="https?:/.test(d.innerHTML),text:doc.body.innerText.slice(0,2000)});
  },200);
};
f.srcdoc=${json(html)};
</script>`;
}

try {
  for (const [name, code] of Object.entries(CASES)) {
    for (const scheme of ['dark', 'light']) {
      const bg = (scheme === 'dark' ? dark : light).card;
      const html = host(mermaidPage({ code, dark: scheme === 'dark', background: bg, full: name === 'full' })
        .replace('<div id="d"></div>', '<div id="d"></div><script>window.ReactNativeWebView={postMessage:function(m){parent.said(m);}};</script>'), name === 'full');
      const file = path.join(tmp, `${name}-${scheme}.html`);
      fs.writeFileSync(file, html);
      const args = ['--headless', '--use-mock-keychain', '--disable-gpu', '--no-sandbox', `--user-data-dir=${path.join(tmp, 'profile')}`,
                    '--virtual-time-budget=10000', `--window-size=${WIDTH},700`];
      let saw = null;
      // Virtual time in the headless shell now and then ends before the
      // page's last frame; a page that has said nothing is asked again.
      for (let i = 0; i < 3 && !saw; i++) {
        const dom = execFileSync(bin, [...args, '--dump-dom', `file://${file}`], { encoding: 'utf8', maxBuffer: 64 << 20, stdio: ['ignore', 'pipe', 'ignore'] });
        const t = dom.match(/<title>([^<]+)<\/title>/);
        saw = t ? JSON.parse(t[1].replace(/&nbsp;/g, ' ').replace(/&quot;/g, '"').replace(/&gt;/g, '>').replace(/&lt;/g, '<').replace(/&amp;/g, '&')) : null;
      }
      const { msg, drawn } = saw ?? {};
      let ok;
      if (name === 'invalid') {
        ok = msg && msg.t === 'error' && !drawn && !/Syntax error/i.test(saw.text);
      } else {
        ok = msg && msg.t === 'size' && msg.w > 0 && msg.h > 0 && drawn && !saw.link && saw.w === WIDTH;
        // Its own size, 10 px of padding on each side of it.
        if (ok && name === 'full') ok = msg.w > 2 * WIDTH && Math.abs(drawn.svg - (msg.w - 20)) <= 1 && saw.scroll === msg.w;
        // All of it inside the frame, and as wide as the frame lets it be.
        else if (ok) {
          ok = drawn.left >= 0 && drawn.top >= 0 && drawn.right <= WIDTH && drawn.bottom <= saw.h && saw.scroll <= WIDTH
            && Math.abs(drawn.svg - (msg.w - 20) * Math.min(1, WIDTH / msg.w)) <= 1;
        }
        if (ok && name === 'wide') ok = msg.w > 2 * WIDTH && ['Centrifugo', 'Postgres', 'slow mode'].every((t) => saw.text.includes(t));
      }
      console.log(`${ok ? 'ok  ' : 'FAIL'} ${name} (${scheme}): says ${JSON.stringify(msg).slice(0, 100)}`
        + (drawn ? `, drawn ${Math.round(drawn.left)}..${Math.round(drawn.right)} of ${saw.w}, ${Math.round(drawn.top)}..${Math.round(drawn.bottom)} of ${saw.h}` : ''));
      if (!ok) failures.push(`${name}-${scheme}`);
      if (shots && name !== 'invalid') {
        fs.mkdirSync(shots, { recursive: true });
        execFileSync(bin, [...args, `--screenshot=${path.join(shots, `page-${name}-${scheme}.png`)}`, `file://${file}`], { stdio: 'ignore' });
      }
    }
  }
} finally {
  fs.rmSync(tmp, { recursive: true, force: true });
}
console.log(failures.length ? `\nFAILED: ${failures.join(', ')}` : '\nall diagram pages drew as they should');
process.exit(failures.length ? 1 : 0);
