# atoms & pixels DROP II .. superrare auction watcher (keybot), tokens #4 Sunburst / #5 Mist / #6 Tide
# drop 1 lessons (sr_bids.py): the 6 h run chain died on a lost runner and never came back, so Vortex's relist + bid (18 Nov) were
# missed; auctions are listed from Dom's wallet at any time. so this one:
#   - reads every SR Bazaar event of the collection from the chain (NewAuction / AuctionBid / AuctionSettled), from a saved block
#     cursor, so a dead run loses nothing: the next run (cron every 10 min) catches up and posts what it missed
#   - posts each event once (event key = tx:logIndex) as a reply under keyrun's drop II launch post, and pings ntfy
#   - finds the launch post by itself (keyrun's first post after the thread time containing "Drop II"), or PARENT env
#   - a failed x post / ntfy ping stays queued and is retried on the next poll
# stdlib only. env: X_API_KEY / X_API_SECRET / X_ACCESS_TOKEN / X_ACCESS_SECRET, NTFY_TOPIC, PARENT (optional), RUN_MIN, DRY=1
#   python sr_bids2.py            run (loops until RUN_MIN or everything is settled)
#   python sr_bids2.py --once     one poll (with DRY=1: prints what it would post)
import os, sys, json, time, subprocess, urllib.request, urllib.error
from urllib.parse import quote
import sr_bids as V1                                     # x oauth + rpc helpers from drop 1
try:
    import truststore; truststore.inject_into_ssl()
except ImportError:
    pass

CONTRACT = V1.CONTRACT
NAMES = {4: 'Sunburst', 5: 'Mist', 6: 'Tide'}
BAZAAR = V1.BAZAAR
T_NEW = '0xdb89081d9a5399380ffbcc376a961ed023027fca462e08b3d23146e4c6ac62f2'     # NewAuction(contract, tokenId, creator; currency, start, minBid, length)
T_BID = V1.T_BID                                                                  # AuctionBid(contract, bidder, tokenId; currency, amount, started, newLength, prevBidder)
T_SET = '0xef4e2262a841641690bb931801dc0d1923e6b417cd217f91f8049d8aa9f5f086'     # AuctionSettled(contract, bidder, tokenId; seller, currency, amount)
PINNED = '2127276689302475212'                         # x.com/keyrunnftart/status/2127276689302475212
FROM_BLOCK = 26499374                                    # drop II mint block (26 Nov bake --from)
THREAD_AFTER = '2026-11-30T05:30:00Z'                    # the launch thread is scheduled 30 Nov 11:11 IST = 05:41 UTC
EXTEND = 900
V1.RPCS[:] = ['https://gateway.tenderly.co/public/mainnet', 'https://rpc.mevblocker.io', 'https://ethereum-rpc.publicnode.com']
SIGN = 'w/ @wildalps\n' + V1.SIGN                     # every reply tags Dom, signed as automated
DRY = os.environ.get('DRY') == '1'
NTFY = os.environ.get('NTFY_TOPIC', '').strip()
STATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'sr_state2.json')
SR = 'https://superrare.com/artwork/eth/0x720dfF241124793A7940429f4A2Ee35Cf027e0fc/'
rpc, who, eth = V1.rpc, V1.who, V1.eth
def word(d, i): return int(d[2 + 64 * i: 2 + 64 * (i + 1)], 16)

# ---------------- texts (KeyRun voice, same style as the approved drop 1 texts) ----------------
def t_live(nm, a): return f'{nm} is LIVE on @SuperRare 🔴\nReserve {eth(a["min"])} ETH · 24h auction .. every bid becomes a light in the art.\n{SR}{a["tid"]}\n{SIGN}'
def t_first(nm, b): return f'{nm} just got its first light 🕯️\n{who(b["wallet"])} bid {eth(b["amount"])} ETH .. every bid becomes a light and stays in the art.\n{SIGN}'
def t_bid(nm, b, n): return f'{nm} has a new light .. {n} lights now.\n{who(b["wallet"])} bid {eth(b["amount"])} ETH.\n{SIGN}'
def t_late(nm, b, mins): return f'A late bid on {nm} .. {eth(b["amount"])} ETH by {who(b["wallet"])}.\nThe clock moved back, {mins} min left.\n{SIGN}'
def t_hour(nm, a): return f'{nm} .. 1 hour left.\nCurrent bid {eth(a["amount"])} ETH by {who(a["wallet"])}, {a["n"]} lights in the art.\n{SIGN}'
def t_sold(nm, a): return f'{nm} is sold for {eth(a["amount"])} ETH to {who(a["wallet"])} 🙏\n{a["n"]} lights stay in it forever .. every bidder is part of its creation.\n{SIGN}'
def t_coll(nm, s): return f'{nm} is now collected by {who(s["wallet"])} 🤍\nThe art and every light in it are home.\n{SIGN}'
def t_all(A): return (f'All three are home ✨\n' + ' · '.join(f'{NAMES[int(k)]} {eth(A[k]["amount"])}' for k in sorted(A)) + ' ETH\n'
                      f'Thank you to every bidder .. your lights live in the art now.\n{SIGN}')

# ---------------- state ----------------
def load():
    if os.path.exists(STATE):
        with open(STATE) as f: return json.load(f)
    return {'last': FROM_BLOCK - 1, 'auctions': {}, 'done': [], 'queue': [], 'parent': None, 'me': None, 'parent_try': 0, 'all_done': False}
def save(st):
    with open(STATE, 'w') as f: json.dump(st, f, indent=1)
    if os.environ.get('GITHUB_ACTIONS') == 'true' and not DRY:
        subprocess.run('git add sr_state2.json && (git diff --cached --quiet || (git -c user.name=sr-watcher -c user.email=41898282+github-actions[bot]@users.noreply.github.com commit -qm sr-state2 && git pull -q --rebase && git push -q))', shell=True)

# ---------------- outputs (queued, retried) ----------------
def emit(st, key, text, title, tid, x=True):
    """queue one message: ntfy always, an x reply unless x=False (ping-only events)"""
    if key in st['done']: return
    st['done'].append(key)
    st['queue'].append({'key': key, 'text': text, 'title': title, 'click': SR + str(tid), 'x': None if x else 'skip', 'ntfy': False})

def find_parent(st):
    if st['parent'] or os.environ.get('PARENT'): st['parent'] = st['parent'] or os.environ['PARENT'].strip(); return
    st['parent'] = PINNED; return                       # KeyRun's pinned Drop II thread (30 Nov 2026); replies only there
    if DRY or not all(V1.XK.values()) or time.time() < st['parent_try'] + 600: return
    st['parent_try'] = time.time()
    try:
        if not st['me']: st['me'] = V1._x('GET', 'https://api.x.com/2/users/me')['data']['id']
        url = (f'https://api.x.com/2/users/{st["me"]}/tweets?max_results=20&exclude=replies,retweets&tweet.fields=created_at'
               f'&start_time={THREAD_AFTER}')
        r = _x_get(url)
        tw = [t for t in r.get('data', []) if 'Drop II' in t['text'] or 'DROP II' in t['text'].upper()]
        if tw: st['parent'] = sorted(tw, key=lambda t: t['created_at'])[0]['id']; print('[x] launch post found:', st['parent'])
    except Exception as e:
        print('find parent failed:', str(e)[:200])

def _x_get(url):
    """GET with query params: oauth 1.0a signs the base url + query params together"""
    import hmac, hashlib, base64, secrets as S
    from urllib.parse import urlsplit, parse_qsl
    u = urlsplit(url); base_url = f'{u.scheme}://{u.netloc}{u.path}'; q = dict(parse_qsl(u.query))
    enc = lambda x: quote(str(x), safe='~'); XK = V1.XK
    p = {'oauth_consumer_key': XK['X_API_KEY'], 'oauth_nonce': S.token_hex(16), 'oauth_signature_method': 'HMAC-SHA1',
         'oauth_timestamp': str(int(time.time())), 'oauth_token': XK['X_ACCESS_TOKEN'], 'oauth_version': '1.0'}
    allp = {**p, **q}
    base = '&'.join(['GET', enc(base_url), enc('&'.join(f'{enc(k)}={enc(v)}' for k, v in sorted(allp.items())))])
    key = enc(XK['X_API_SECRET']) + '&' + enc(XK['X_ACCESS_SECRET'])
    p['oauth_signature'] = base64.b64encode(hmac.new(key.encode(), base.encode(), hashlib.sha1).digest()).decode()
    h = {'Authorization': 'OAuth ' + ', '.join(f'{enc(k)}="{enc(v)}"' for k, v in sorted(p.items())), **V1.UA}
    try:
        return json.load(urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=60))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f'x {e.code}: {e.read()[:300]!r}')

def flush(st):
    for m in st['queue']:
        if not m['ntfy']:
            if DRY or not NTFY: print('[dry] ntfy:', m['title'], '|', m['text'].replace('\n', ' / ')); m['ntfy'] = True
            else:
                try:
                    body = m['text'].replace('\n' + SIGN, '').encode()
                    urllib.request.urlopen(urllib.request.Request(f'https://ntfy.sh/{NTFY}', data=body, method='POST',
                        headers={'Title': m['title'].encode('ascii', 'ignore').decode(), 'Click': m['click'], 'Tags': 'sparkles', 'Priority': 'high', **V1.UA}), timeout=20)   # high = sound + heads-up on the phone
                    m['ntfy'] = True
                except Exception as e: print('ntfy failed (retry next poll):', str(e)[:120])
        if m['x'] is None:
            if DRY or not all(V1.XK.values()): print('[dry] x reply:\n' + m['text'] + '\n'); m['x'] = 'dry'
            elif st['parent']:
                try:
                    r = V1._x('POST', 'https://api.x.com/2/tweets', json.dumps({'text': m['text'], 'reply': {'in_reply_to_tweet_id': st['parent']}}).encode())
                    m['x'] = r['data']['id']; print('[x] posted', m['x'], '|', m['text'].replace('\n', ' / '))
                except Exception as e: print('x post failed (retry next poll):', str(e)[:200])
    st['queue'] = [m for m in st['queue'] if not (m['ntfy'] and m['x'])]

# ---------------- chain ----------------
def events(frm, to):
    out = []
    for a in range(frm, to + 1, 2000):
        b = min(to, a + 1999)
        logs = rpc('eth_getLogs', [{'address': BAZAAR, 'fromBlock': hex(a), 'toBlock': hex(b),
                                     'topics': [[T_NEW, T_BID, T_SET], '0x' + CONTRACT[2:].rjust(64, '0')]}])
        for l in logs:
            t0 = l['topics'][0]
            tid = int(l['topics'][2 if t0 == T_NEW else 3], 16)
            if tid not in NAMES: continue
            e = {'kind': {T_NEW: 'new', T_BID: 'bid', T_SET: 'set'}[t0], 'tid': tid, 'bn': int(l['blockNumber'], 16),
                 'li': int(l['logIndex'], 16), 'key': l['transactionHash'] + ':' + str(int(l['logIndex'], 16)), 'd': l['data'], 'topics': l['topics']}
            out.append(e)
    return sorted(out, key=lambda x: (x['bn'], x['li']))

def go_live(st, a):
    a['live'] = True; nm = NAMES[a['tid']]
    emit(st, a['key'] + ':live', t_live(nm, a), f'{nm} is LIVE on SR', a['tid'])

def poll(st):
    head = int(rpc('eth_blockNumber', []), 16)
    A = st['auctions']
    for e in events(st['last'] + 1, head):
        k = str(e['tid']); nm = NAMES[e['tid']]; t = V1.block_time(e['bn']); d = e['d']
        if e['kind'] == 'new':                                               # listing (re-listing starts a fresh auction)
            start, mn, ln = word(d, 1), word(d, 2) / 1e18, word(d, 3)
            A[k] = {'tid': e['tid'], 'min': mn, 'start': start, 'len': ln or 86400, 'end': (start + ln) if start else None,
                    'n': 0, 'amount': 0, 'wallet': None, 'live': False, 'hour': False, 'sold': False, 'settled': False, 'key': e['key']}
            if not start: go_live(st, A[k])                                  # reserve auction (no start time): live as soon as it is listed
        elif e['kind'] == 'bid':
            a = A.get(k)
            if a is None: continue
            b = {'wallet': '0x' + e['topics'][2][-40:], 'amount': word(d, 1) / 1e18}
            a['n'] += 1; a['amount'], a['wallet'] = b['amount'], b['wallet']
            if not a['live']: go_live(st, a)                                # catching up late: LIVE still goes out before the first bid
            if a['n'] == 1:
                if a['end'] is None: a['end'] = t + a['len']                 # reserve auction: the first bid starts the clock
                emit(st, e['key'], t_first(nm, b), f'{nm}: first bid {eth(b["amount"])} ETH', e['tid'])
            elif a['end'] and t > a['end'] - EXTEND:
                a['end'] = t + EXTEND; a['hour'] = True
                emit(st, e['key'], t_late(nm, b, max(1, round((a['end'] - time.time()) / 60))), f'{nm}: late bid {eth(b["amount"])} ETH', e['tid'])
            else:
                emit(st, e['key'], t_bid(nm, b, a['n']), f'{nm}: new bid {eth(b["amount"])} ETH', e['tid'])
        elif e['kind'] == 'set':
            a = A.get(k)
            s = {'wallet': '0x' + e['topics'][2][-40:], 'amount': word(d, 2) / 1e18}
            if a: a['settled'] = True
            if int(s['wallet'], 16) == 0:                                    # ended with no bid (drop 1 Vortex): ping only, Dom may relist
                emit(st, e['key'], f'{nm} closed without a bid .. it can be relisted.', f'{nm}: closed, no bid', e['tid'], x=False)
            else:
                if a and not a['sold']: a['sold'] = True; a['amount'], a['wallet'] = s['amount'], s['wallet']
                emit(st, e['key'], t_coll(nm, s), f'{nm}: collected by {who(s["wallet"])}', e['tid'])
    st['last'] = head
    now = time.time()
    for k, a in A.items():
        nm = NAMES[int(k)]
        if not a['live'] and a['start'] and now >= a['start']: go_live(st, a)
        if a['end'] and a['n'] and not a['sold'] and not a['hour'] and a['end'] - 3600 <= now < a['end']:
            a['hour'] = True; emit(st, a['key'] + ':hour', t_hour(nm, a), f'{nm}: 1 hour left', a['tid'])
        if a['end'] and a['n'] and not a['sold'] and now >= a['end'] + 30:
            a['sold'] = True; emit(st, a['key'] + ':sold', t_sold(nm, a), f'{nm}: SOLD {eth(a["amount"])} ETH', a['tid'])
    if not st['all_done'] and len(A) == 3 and all(a['sold'] and a['n'] for a in A.values()):
        st['all_done'] = True; emit(st, 'all', t_all(A), 'Atoms & Pixels Drop II: all three sold', 4)
    find_parent(st)
    flush(st)
    save(st)

def finished(st):
    A = st['auctions']
    return st['all_done'] and all(a['settled'] for a in A.values()) and not st['queue']

if __name__ == '__main__':
    st = load()
    if '--once' in sys.argv:
        poll(st); print(json.dumps({k: {x: v for x, v in a.items() if x != 'key'} for k, a in st['auctions'].items()}, indent=1)); sys.exit()
    stop = time.time() + 60 * float(os.environ.get('RUN_MIN', 345))
    while time.time() < stop and not finished(st):
        try: poll(st)
        except Exception as e: print('poll failed:', str(e)[:200])
        time.sleep(20)
    print('finished' if finished(st) else 'run window over')
    with open(os.environ.get('GITHUB_OUTPUT', os.devnull), 'a') as f: f.write(f'finished={str(finished(st)).lower()}\n')
