#!/usr/bin/env python3
"""Build the SCP Theme Reader site from the SCP Data API dump.

Usage: python tools/build.py --data scp-api/docs/data/scp --out site --cache .cache
"""
import argparse, collections, concurrent.futures as F, datetime, glob, hashlib, html, io, json, os, re, shutil, threading, time, urllib.error, urllib.request
import lxml.html as LH
from PIL import Image, ImageFile, ImageOps, ImageSequence

ImageFile.LOAD_TRUNCATED_IMAGES = True

ap = argparse.ArgumentParser()
ap.add_argument('--data', required=True, help='path to scp-api docs/data/scp')
ap.add_argument('--out', default='site')
ap.add_argument('--cache', default='.cache', help='image cache kept between runs')
ap.add_argument('--web', default=os.path.join(os.path.dirname(__file__), '..', 'web'))
ap.add_argument('--no-download', action='store_true', help='use cached images only')
ap.add_argument('--limit', type=int, default=0, help='only the N top-rated readable articles (testing)')
ap.add_argument('--max-minutes', type=float, default=60, help='stop fetching new images after this long; the rest are fetched on later runs')
ap.add_argument('--workers', type=int, default=4, help='parallel image downloads (keep low to avoid rate limits)')
A = ap.parse_args()
D = A.data.rstrip('/') + '/'
OUT = A.out.rstrip('/') + '/'
C = A.cache.rstrip('/') + '/'
UA = 'SCPThemeReader/1.0 (personal reader; https://github.com; image cache)'
HEADERS = {'User-Agent': UA, 'Accept': 'image/*,*/*;q=0.8'}

THEMES_PATH = os.path.join(os.path.dirname(__file__), 'themes.json')
with open(THEMES_PATH, encoding='utf-8') as f:
    THEMES = json.load(f)

CLASSES = [('apollyon', 'Apollyon'), ('thaumiel', 'Thaumiel'), ('neutralized', 'Neutralized'), ('explained', 'Explained'),
           ('keter', 'Keter'), ('euclid', 'Euclid'), ('safe', 'Safe'), ('esoteric-class', 'Esoteric')]
NOT_HERE = {'scp-231'}   # read on the wiki only
KEEP = set('p h1 h2 h3 h4 h5 h6 ul ol li blockquote table tr td th tbody thead strong em b i u s del sup sub br hr code pre tt details summary a'.split())
BAD = re.compile(r'licensebox|page-rate-widget|creditRate|credit-rate|footer-wikiwalk|footnotes-footer-x|rate-box|info-container|u-credit|authorlink|collapsible-block-unfolded-link|collapsible-block-folded|page-info|anchorlist|earthworm|anom-bar|acs-hybrid-text-bar|acs-bar')

def log(*a): print(time.strftime('%H:%M:%S'), *a, flush=True)
def esc(s): return html.escape(s or '', quote=False)
def src(u):
    u = (u or '').strip()
    if u.startswith('//'): u = 'https:' + u
    elif u.startswith('/'): u = 'https://scp-wiki.wikidot.com' + u
    return u if u.startswith('http') else ''
def uhash(u): return hashlib.sha1(u.encode()).hexdigest()[:14]
def safe_year(s):
    try: return int((s or '')[:4])
    except ValueError: return 0
def safe_slug(s): return bool(s) and '/' not in s and '\\' not in s and '..' not in s

# ---------- ACS (Anomaly Classification System) extractor
def _acs_val(s):
    s = re.sub(r'\s+', ' ', (s or '')).strip()
    if not s or '{$' in s or s.lower() in ('none', 'n/a', 'none.', '-', '—'): return ''
    return s[:40]

def extract_acs(pc):
    nodes = pc.xpath('.//*[contains(@class,"anom-bar-container") or contains(@class,"anom-bar") or contains(@class,"acs-hybrid-text-bar")]')
    if not nodes: return None
    ab = nodes[0]
    cls = ab.get('class') or ''
    txt = re.sub(r'\s+', ' ', ab.text_content()).strip()

    def pick(xp, rx):
        el = ab.xpath(xp)
        if el:
            v = _acs_val(el[0].text_content())
            if v: return v
        m = re.search(rx, txt, re.I)
        return _acs_val(m.group(1)) if m else ''

    lvl = 0
    m = re.search(r'\bclear-([1-6])\b', cls) or re.search(r'Level\s*([1-6])\b', txt, re.I)
    if m: lvl = int(m.group(1))

    con = pick('.//*[contains(@class,"contain-class")]//*[contains(@class,"class-text")]',
               r'Containment\s+Class\s*:\s*([A-Za-z0-9][A-Za-z0-9 -]{0,28}?)(?=\s+(?:Secondary|Disruption|Risk|Clearance|Item|link\s+to)|$)')
    sec = pick('.//*[contains(@class,"second-class")]//*[contains(@class,"class-text")]',
               r'Secondary\s+Class\s*:\s*([A-Za-z0-9][A-Za-z0-9 -]{0,28}?)(?=\s+(?:Disruption|Risk|Clearance|Item|link\s+to)|$)')
    dis = pick('.//*[contains(@class,"disrupt-class")]//*[contains(@class,"class-text")]',
               r'Disruption\s+Class\s*:\s*([A-Za-z0-9][A-Za-z0-9 -]{0,28}?)(?=\s+(?:Risk|Clearance|Item|link\s+to)|$)')
    rsk = pick('.//*[contains(@class,"risk-class")]//*[contains(@class,"class-text")]',
               r'Risk\s+Class\s*:\s*([A-Za-z0-9][A-Za-z0-9 -]{0,28}?)(?=\s+(?:Clearance|Item|link\s+to)|$)')

    if not any((lvl, con, sec, dis, rsk)): return None
    return [lvl, con, sec, dis, rsk]

# ---------- nicknames from the series hub pages
with open(D + 'hubs/index.json', encoding='utf-8') as f:
    hubs = json.load(f)
nick = {}
for k, v in hubs.items():
    if k.startswith('scp-series') or k in ('joke-scps', 'scp-ex', 'archived-scps'):
        for li in LH.fromstring(v['raw_content']).iter('li'):
            a = li.find('.//a')
            if a is None: continue
            t = re.sub(r'\s+', ' ', li.text_content()).strip(); m = re.match(r'\S+\s*[-–—]\s*(.+)', t)
            if m: nick.setdefault(a.get('href', '').strip('/').lower(), re.sub(r' - The Original$', '', m.group(1).strip()))

# ---------- article cleaning
def ser(e, out):
    if not isinstance(e.tag, str): return
    c = (e.get('class') or '') + ' ' + (e.get('id') or ''); t = e.tag
    if 'scp-image-block' in c or t == 'img':
        imgs = [e] if t == 'img' else e.xpath('.//img')
        cp = ' '.join(x.text_content() for x in e.xpath('.//*[contains(@class,"scp-image-caption")]')).strip() if t != 'img' else ''
        for im in imgs:
            u = src(im.get('src'))
            if not u or re.search(r'twemoji|avatar|common--|/emoji', u + (im.get('class') or '')): continue
            al = (im.get('alt') or '').strip(); cap = cp or ('' if re.search(r'\.\w{3,4}$', al) else al)
            out.append(f'<figure data-k="image" data-src="{html.escape(u)}"><figcaption>{esc(cap)}</figcaption></figure>')
        return
    if t in ('audio', 'video'):
        u = next((x for x in (src(y.get('src')) for y in [e] + e.xpath('.//source')) if x), '')
        out.append(f'<figure data-k="{t}" data-src="{html.escape(u)}"><figcaption></figcaption></figure>'); return
    if t == 'iframe':
        u = src(e.get('src'))
        if 'youtube' in u or 'youtu.be' in u:
            out.append(f'<figure data-k="video" data-src="{html.escape(u.replace("/embed/", "/watch?v="))}"><figcaption></figcaption></figure>')
        elif 'styleFrame' not in u and 'local--code' not in u:
            out.append('<figure data-k="embed" data-src=""><figcaption></figcaption></figure>')
        return
    if t in ('script', 'style', 'svg', 'input', 'button', 'form', 'noscript') or BAD.search(c): return
    if re.search(r'display:\s*none', e.get('style') or '') and 'collapsible-block-unfolded' not in c: return
    if 'yui-nav' in c.split(): return
    tag = t if t in KEEP else None; att = ''
    if t == 'a':
        hr = e.get('href') or ''
        if hr.startswith('/') and len(hr) > 1: att = ' href="https://scp-wiki.wikidot.com' + html.escape(hr) + '"'
        elif hr.startswith('http'): att = ' href="' + html.escape(hr) + '"'
        else: tag = None
    if 'collapsible-block' in c.split():
        f = e.xpath('.//a[contains(@class,"collapsible-block-link")]')
        out.append('<details><summary>' + esc((f[0].text_content() if f else 'Show').strip()) + '</summary>')
        body = e.xpath('.//div[contains(@class,"collapsible-block-content")]')
        if body:
            out.append(esc(body[0].text))
            for ch in body[0]: ser(ch, out); out.append(esc(ch.tail))
        out.append('</details>'); return
    if t == 'span' and 'bold' in (e.get('style') or ''): tag = 'strong'
    if t == 'div' and not any(isinstance(x.tag, str) and x.tag in ('p', 'div', 'table', 'ul', 'ol', 'blockquote') for x in e) and (e.text or '').strip(): tag = 'p'
    for k in ('colspan', 'rowspan'):
        if t in ('td', 'th') and (e.get(k) or '').isdigit(): att += f' {k}="{e.get(k)}"'
    if tag: out.append(f'<{tag}{att}>')
    if tag not in ('br', 'hr'):
        out.append(esc(e.text))
        for ch in e: ser(ch, out); out.append(esc(ch.tail))
        if tag: out.append(f'</{tag}>')

def clean(raw):
    doc = LH.fromstring(raw)
    pc = doc.xpath('//*[@id="page-content"]'); pc = pc[0] if pc else doc
    acs = extract_acs(pc)
    who = re.search(r'"\s*by\s+(.{1,200}?),\s+from the\s+SCP Wiki', re.sub(r'\s+', ' ', doc.text_content()))
    out = []
    for ch in pc: ser(ch, out); out.append(esc(ch.tail))
    b = re.sub(r'\s+', ' ', ''.join(out))
    for _ in range(3): b = re.sub(r'<(p|strong|em|u|s|b|i|li|ul|ol|blockquote|sup|sub|h\d|a|details|tt)(?: [^>]*)?>\s*</\1>', '', b)
    b = re.sub(r'(<br>\s*){3,}', '<br><br>', b)
    words = len(html.unescape(re.sub(r'<[^>]+>', ' ', b)).split())
    credits = []
    for bq in doc.xpath('//*[contains(@class,"licensebox")]//blockquote'):
        for br in bq.iter('br'): br.tail = '\n' + (br.tail or '')
        fld = {}
        for ln in bq.text_content().split('\n'):
            m = re.match(r'\s*([A-Za-z ]{3,20}):\s*(.+)', ln)
            if m: fld.setdefault(m.group(1).strip().lower(), m.group(2).strip())
        if 'filename' not in fld: continue
        lk = next((x.get('href') for x in bq.iter('a') if (x.get('href') or '').startswith('http')), '')
        credits.append([fld.get('filename', '')[:120], fld.get('name', '')[:120], fld.get('author', '')[:160], fld.get('license', '')[:60], lk[:300]])
    return b, words, (who.group(1).strip() if who else ''), credits, acs

# ---------- load and clean every item
with open(D + 'items/index.json', encoding='utf-8') as f:
    idx = json.load(f)
arts = {}
for fn in sorted(glob.glob(D + 'items/content_*.json')):
    if fn.endswith('content_index.json') or 'archived' in fn: continue
    with open(fn, encoding='utf-8') as f:
        data = json.load(f)
    for k, v in data.items():
        if v.get('raw_content') and safe_slug(v.get('link', '')) and v['link'] not in arts:
            try: arts[v['link']] = clean(v['raw_content'])
            except Exception as e: log('skip', k, e)
log('cleaned', len(arts), 'with ACS', sum(1 for a in arts.values() if a[4]))

rows = []
for v in idx.values():
    if v.get('series') == 'archived' or not safe_slug(v.get('link', '')): continue
    T = set(v.get('tags') or []); b = arts.get(v['link'], ('', 0, '', [], None))
    rows.append(dict(id=v['link'], scp=v['scp'], n=nick.get(v['link'].lower(), ''), c=next((n for t, n in CLASSES if t in T), 'Other'),
                     r=v.get('rating') or 0, y=safe_year(v.get('created_at')), w=b[1], t=[i for i, (_, _, tg) in enumerate(THEMES) if T & set(tg)],
                     g=sorted(x for x in T if not x.startswith('_') and x != 'scp'), by=b[2] or v.get('creator') or 'unknown',
                     x=1 if '_adult' in T else 0, im=len(v.get('images') or []), se='series-1' if v.get('series') == 'scp-001' else (v.get('series') or '')))
rows.sort(key=lambda r: -r['r'])
readable = [r for r in rows if not r['x'] and 'sexual' not in r['g'] and r['id'] not in NOT_HERE and r['w'] >= 20 and r['id'] in arts]
if A.limit: readable = readable[:A.limit]
RD = {r['id'] for r in readable}

# ---------- images: download new ones, shrink to webp, keep in the cache between runs
os.makedirs(C + 'webp', exist_ok=True)
MAPF = C + 'map.json'; FAILF = C + 'failed.json'
M = json.load(open(MAPF, encoding='utf-8')) if os.path.exists(MAPF) else {}
FAIL = json.load(open(FAILF, encoding='utf-8')) if os.path.exists(FAILF) else {}
want = sorted({html.unescape(u) for r in readable for u in re.findall(r'<figure data-k="image" data-src="([^"]+)"', arts[r['id']][0])})
now = time.time()
def retry_ok(u):
    f = FAIL.get(u)
    if not isinstance(f, list): return True          # never tried, or old format
    return now - f[0] > (7 * 86400 if f[1] == 'gone' else 6 * 3600)   # dead/broken links weekly, transient errors next run
todo = [u for u in want if u not in M and retry_ok(u)]
log('images wanted', len(want), 'cached', len(want) - len(todo), 'to fetch', 0 if A.no_download else len(todo))

GATE = threading.Lock(); PAUSE = [0.0]   # shared back-off when a site says "too many requests"
def fetch(u):
    v = u
    m = re.match(r'(https://upload\.wikimedia\.org/wikipedia/\w+)/thumb/(.+?)/[^/]+$', u)
    if m: v = f'{m.group(1)}/{m.group(2)}'
    why = 'error'
    for t in range(5):
        wait = PAUSE[0] - time.time()
        if wait > 0: time.sleep(wait)
        try:
            with urllib.request.urlopen(urllib.request.Request(v, headers=HEADERS), timeout=40) as r:
                return r.read(40_000_000), 'ok'
        except urllib.error.HTTPError as e:
            if e.code in (400, 403, 404, 410): return None, 'gone'
            why = f'http {e.code}'
            if e.code in (429, 503):
                ra = e.headers.get('Retry-After', '')
                d = float(ra) if ra.isdigit() else 10 * (t + 1)
                with GATE: PAUSE[0] = max(PAUSE[0], time.time() + min(d, 120))
            else: time.sleep(2 * (t + 1))
        except Exception as e:
            why = type(e).__name__; time.sleep(2 * (t + 1))
    return None, why

def shrink(data, h):
    head = data[:2000].lstrip().lower()
    if head.startswith(b'<svg') or b'<svg' in head:
        import cairosvg; data = cairosvg.svg2png(bytestring=data, output_width=720)
    im = Image.open(io.BytesIO(data))
    p = C + 'webp/' + h + '.webp'
    if getattr(im, 'is_animated', False) and len(data) < 1_500_000:
        fr = [ImageOps.contain(f.convert('RGBA'), (480, 900)) for f in ImageSequence.Iterator(im)][:80]
        fr[0].save(p, save_all=True, append_images=fr[1:], duration=im.info.get('duration', 100), loop=0, quality=60, method=4)
        return fr[0].size
    im = ImageOps.exif_transpose(im)
    if im.mode not in ('RGB', 'RGBA'): im = im.convert('RGBA' if 'transparency' in im.info or im.mode in ('LA', 'PA') else 'RGB')
    if im.width > 720 or im.height > 1400: im = ImageOps.contain(im, (720, 1400))
    im.save(p, quality=70, method=4); return im.size

def save_cache_state():
    with open(MAPF, 'w', encoding='utf-8') as f: json.dump(M, f)
    with open(FAILF, 'w', encoding='utf-8') as f: json.dump(FAIL, f)

STOP = time.time() + A.max_minutes * 60
def job(u):
    if time.time() > STOP: return u, None, 'later'
    d, why = fetch(u)
    if d is None: return u, None, why
    try:
        h = uhash(u); w, hh = shrink(d, h); return u, [h, w, hh], 'ok'
    except Exception: return u, None, 'bad image'

if not A.no_download and todo:
    Image.MAX_IMAGE_PIXELS = 200_000_000
    why = collections.Counter()
    with F.ThreadPoolExecutor(A.workers) as ex:
        for i, (u, res, w) in enumerate(ex.map(job, todo)):
            why[w] += 1
            if res: M[u] = res; FAIL.pop(u, None)
            elif w != 'later': FAIL[u] = [now, 'gone' if w in ('gone', 'bad image') else 'retry']
            if i % 500 == 0:
                log('images', i, '/', len(todo), dict(why)); save_cache_state()
    save_cache_state()
    log('image results', dict(why), '- "later" ones are fetched on the next run')

# ---------- write the site
if os.path.exists(OUT): shutil.rmtree(OUT)
shutil.copytree(A.web, OUT)
os.makedirs(OUT + 'a'); os.makedirs(OUT + 'img')
used = set(); total = 0
for r in readable:
    b, _, _, cr, acs = arts[r['id']]
    def put(m):
        u = html.unescape(m.group(1)); mp = M.get(u)
        if not mp: return m.group(0)
        used.add(mp[0]); return f'{m.group(0)} data-img="{mp[0]}" data-w="{mp[1]}" data-h="{mp[2]}"'
    b = re.sub(r'<figure data-k="image" data-src="([^"]+)"', put, b)
    payload = [r['id'], b, cr, acs] if acs else ([r['id'], b, cr] if cr else [r['id'], b])
    j = json.dumps(payload, ensure_ascii=False, separators=(',', ':'))
    with open(OUT + 'a/' + r['id'] + '.json', 'w', encoding='utf-8') as f:
        f.write(j)
    total += len(j)
for h in used:
    s = C + 'webp/' + h + '.webp'
    if os.path.exists(s): shutil.copyfile(s, OUT + 'img/' + h + '.webp')
tags = [t for t, _ in collections.Counter(t for r in rows for t in r['g']).most_common()]; ti = {t: i for i, t in enumerate(tags)}
cat = [[r['id'], r['scp'], r['n'], r['c'], r['r'], r['y'], r['w'], r['t'], [ti[t] for t in r['g']], r['by'], r['x'], r['im'], 1 if r['id'] in RD else -1, r['se']] for r in rows]
with open(OUT + 'catalog.json', 'w', encoding='utf-8') as f:
    f.write('[\n' + ',\n'.join(json.dumps(x, ensure_ascii=False, separators=(',', ':')) for x in cat) + '\n]')
with open(OUT + 'tags.json', 'w', encoding='utf-8') as f:
    json.dump(tags, f)
built = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d')
hver = hashlib.sha1((built + str(len(cat)) + str(total)).encode())
for p in (OUT + 'index.html', OUT + 'sw.js', OUT + 'manifest.webmanifest', THEMES_PATH):
    with open(p, 'rb') as f:
        hver.update(f.read())
ver = hver.hexdigest()[:10]
with open(OUT + 'meta.json', 'w', encoding='utf-8') as f:
    json.dump({'built': built, 'entries': len(cat), 'readable': len(RD), 'images': len(used), 'version': ver}, f)
themes_js = json.dumps([[a, n] for a, n, _ in THEMES])
for fn in ('index.html', 'sw.js'):
    with open(OUT + fn, encoding='utf-8') as f:
        s = f.read()
    s = s.replace('__THEMES__', themes_js).replace('__VERSION__', ver).replace('__BUILT__', built)
    with open(OUT + fn, 'w', encoding='utf-8') as f:
        f.write(s)
open(OUT + '.nojekyll', 'w').close()
isz = sum(os.path.getsize(OUT + 'img/' + fn) for fn in os.listdir(OUT + 'img'))
log(f'site: {len(cat)} entries, {len(RD)} readable, text {total/1e6:.0f} MB, {len(used)} images {isz/1e6:.0f} MB, version {ver}')
