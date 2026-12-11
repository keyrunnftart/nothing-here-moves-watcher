# Cosmic Emergence (Manifold, 1/1 reserve auction + Bidder's Editions) .. cloud bid watcher (keybot), launch Thu 10 Dec 2026
# no laptop needed during the auction: the editions are built afterwards from the same on-chain bids (walkie_manifoldagent/editions).
#   - reads Manifold marketplace BidEvent logs of our listing (CE_LISTING) from a saved block cursor (a dead run loses nothing)
#   - X reply under KeyRun's launch post (CE_PARENT) + ntfy ping: first bid, new bidder (= new edition), raise, late bid,
#     1 h left, sold, collected (1/1 token leaves the marketplace escrow for the winner)
#   - one edition per wallet (a wallet's first bid), same rule as the bridge and make_editions.cjs
#   - idle until CE_LISTING + CE_PARENT + CE_START_BLOCK are set (repo variables)
# stdlib only. env: X_* keys, NTFY_TOPIC, CE_PARENT, CE_LISTING, CE_START_BLOCK, RUN_MIN, DRY=1
import os, sys, json, time, subprocess, urllib.request
import sr_bids as V1
try:
    import truststore; truststore.inject_into_ssl()
except ImportError:
    pass

MARKET = '0x3a3548e060be10c2614d0a4cb0c03cc9093fd799'
T_BID = '0xd12be072db02c5c389af56d30a7ef86f64b7b60048f3875c6d00fc240d2d92b6'      # BidEvent(uint40 indexed listingId, referrer, bidder, amount)
T_XFER = '0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef'
ONE = '0x50caada9f0a88b9c00bf63ac250bb3cb4b78147b'                                   # Cosmic Emergence 1/1 contract, token 1
ME = '0xd614f79b1b01d42bed92eb05b58f973be9a3dd3d'
LINK = 'https://manifold.xyz/@keyrun/contract/132045040/1'
LEN, EXT = 86400, 600                                                                 # 24 h from the first bid, late bids add 10 min
V1.RPCS[:] = ['https://gateway.tenderly.co/public/mainnet', 'https://rpc.mevblocker.io', 'https://ethereum-rpc.publicnode.com']
SIGN = V1.SIGN
DRY = os.environ.get('DRY') == '1'
NTFY = os.environ.get('NTFY_TOPIC', '').strip()
LISTING = os.environ.get('CE_LISTING', '').strip()
PARENT = os.environ.get('CE_PARENT', '').strip()
STATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ce_state.json')
rpc, who, eth = V1.rpc, V1.who, V1.eth

# ---------------- texts (KeyRun voice: Proper Case, "..") ----------------
def t_first(w, a): return (f"First bid on Cosmic Emergence 🌌\n{who(w)} bid {eth(a)} ETH .. the cosmos turned to their wallet colour, "
                           f"and its peak is theirs as Bidder's Edition #1.\nThe 24h clock is running.\n{LINK}\nw/ @manifoldxyz\n{SIGN}")
def t_new(w, a, n): return f"A new colour in the cosmos 🌌\n{who(w)} bid {eth(a)} ETH .. Bidder's Edition #{n} is theirs.\n{LINK}\n{SIGN}"
def t_raise(w, a): return f"{who(w)} raised to {eth(a)} ETH on Cosmic Emergence .. the cosmos answers again.\n{SIGN}"
def t_late(w, a, m): return f"A late bid on Cosmic Emergence .. {eth(a)} ETH by {who(w)}.\nThe clock moved back, {m} min left.\n{SIGN}"
def t_hour(s): return f"Cosmic Emergence .. 1 hour left.\nCurrent bid {eth(s['amount'])} ETH by {who(s['wallet'])}, {len(s['editions'])} colours in the cosmos.\n{LINK}\n{SIGN}"
def t_sold(s): n = len(s['editions']); return (f"Cosmic Emergence is sold for {eth(s['amount'])} ETH to {who(s['wallet'])} 🙏\n"
                                               f"{n} bidder{'s' if n != 1 else ''} .. {n} Bidder's Edition{'s' if n != 1 else ''} on the way.\nw/ @manifoldxyz\n{SIGN}")
def t_coll(w): return f"Cosmic Emergence is now collected by {who(w)} 🤍\nThe cosmos is home.\n{SIGN}"

def load():
    if os.path.exists(STATE):
        with open(STATE) as f: return json.load(f)
    return {'last': int(os.environ.get('CE_START_BLOCK') or 0) - 1, 'n': 0, 'amount': 0, 'wallet': None, 'end': None,
            'editions': [], 'last_by_wallet': {}, 'hour': False, 'sold': False, 'collected': False, 'done': [], 'queue': []}
def save(st):
    with open(STATE, 'w') as f: json.dump(st, f, indent=1)
    if os.environ.get('GITHUB_ACTIONS') == 'true' and not DRY:
        subprocess.run('git add ce_state.json && (git diff --cached --quiet || (git -c user.name=ce-watcher -c user.email=41898282+github-actions[bot]@users.noreply.github.com commit -qm ce-state && (git pull -q --rebase || git rebase --abort) && git push -q))', shell=True)

def emit(st, key, text, title, x=True):
    if key in st['done']: return
    st['done'].append(key)
    st['queue'].append({'key': key, 'text': text, 'title': title, 'x': None if x else 'skip', 'ntfy': not NTFY})

def flush(st):
    for m in st['queue']:
        if not m['ntfy']:
            if DRY: print('[dry] ntfy:', m['title']); m['ntfy'] = True
            else:
                try:
                    urllib.request.urlopen(urllib.request.Request(f'https://ntfy.sh/{NTFY}', data=m['text'].replace('\n' + SIGN, '').encode(), method='POST',
                        headers={'Title': m['title'].encode('ascii', 'ignore').decode(), 'Click': LINK, 'Tags': 'milky_way', 'Priority': 'high', **V1.UA}), timeout=20)
                    m['ntfy'] = True
                except Exception as e: print('ntfy failed (retry next poll):', str(e)[:120])
        if m['x'] is None:
            if DRY or not all(V1.XK.values()): print('[dry] x reply:\n' + m['text'] + '\n'); m['x'] = 'dry'
            elif PARENT:
                try:
                    r = V1._x('POST', 'https://api.x.com/2/tweets', json.dumps({'text': m['text'], 'reply': {'in_reply_to_tweet_id': PARENT}}).encode())
                    m['x'] = r['data']['id']; print('[x] posted', m['x'], '|', m['text'].replace('\n', ' / '))
                except Exception as e: print('x post failed (retry next poll):', str(e)[:200])
    st['queue'] = [m for m in st['queue'] if not (m['ntfy'] and m['x'])]

def logs(frm, to, **flt):
    out = []
    for a in range(frm, to + 1, 2000):
        out += rpc('eth_getLogs', [{**flt, 'fromBlock': hex(a), 'toBlock': hex(min(to, a + 1999))}])
    return sorted(out, key=lambda l: (int(l['blockNumber'], 16), int(l['logIndex'], 16)))

def poll(st):
    head = int(rpc('eth_blockNumber', []), 16) - 2                                    # 2 confirmations
    if head <= st['last']: return
    lt = '0x' + int(LISTING).to_bytes(32, 'big').hex()
    for l in logs(st['last'] + 1, head, address=MARKET, topics=[T_BID, lt]):
        d = l['data'][2:]; w = ('0x' + d[64 + 24:128]).lower(); a = int(d[128:192], 16) / 1e18
        key = l['transactionHash'] + ':' + str(int(l['logIndex'], 16)); t = V1.block_time(int(l['blockNumber'], 16))
        if key in st['done']: continue
        st['n'] += 1; st['amount'], st['wallet'] = a, w
        new = w not in [e['wallet'] for e in st['editions']]
        if new: st['editions'].append({'n': len(st['editions']) + 1, 'wallet': w, 'amount': round(a, 4), 'ts': t, 'key': key})
        st['last_by_wallet'][w] = a
        if st['n'] == 1:
            st['end'] = t + LEN
            emit(st, key, t_first(w, a), f'Cosmic Emergence: first bid {eth(a)} ETH')
        elif st['end'] and t > st['end'] - EXT:
            st['end'] = t + EXT; st['hour'] = True
            emit(st, key, t_late(w, a, max(1, round((st['end'] - time.time()) / 60))), f'Cosmic Emergence: late bid {eth(a)} ETH')
        elif new:
            emit(st, key, t_new(w, a, len(st['editions'])), f"Cosmic Emergence: {eth(a)} ETH, edition #{len(st['editions'])}")
        else:
            emit(st, key, t_raise(w, a), f'Cosmic Emergence: raise {eth(a)} ETH')
    # collected = token 1 leaves the marketplace escrow for a wallet other than KeyRun (listing = KeyRun -> escrow, cancel = escrow -> KeyRun)
    for l in logs(st['last'] + 1, head, address=ONE, topics=[T_XFER, '0x' + MARKET[2:].rjust(64, '0')]):
        w = '0x' + l['topics'][2][-40:]
        if int(l['topics'][3], 16) == 1 and w.lower() != ME.lower() and not st['collected']:
            st['collected'] = True
            emit(st, 'collected', t_coll(w), f'Cosmic Emergence collected by {who(w)}')
    st['last'] = head
    now = time.time()
    if st['end'] and not st['sold'] and not st['hour'] and st['end'] - 3600 <= now < st['end']:
        st['hour'] = True; emit(st, 'hour', t_hour(st), 'Cosmic Emergence: 1 hour left')
    if st['end'] and not st['sold'] and now >= st['end'] + 30:
        st['sold'] = True; emit(st, 'sold', t_sold(st), f"Cosmic Emergence SOLD {eth(st['amount'])} ETH, {len(st['editions'])} editions")
    flush(st)
    save(st)

def finished(st): return st['collected'] and st['sold'] and not st['queue']

if __name__ == '__main__':
    if not (LISTING and os.environ.get('CE_START_BLOCK')): print('CE_LISTING / CE_START_BLOCK not set'); sys.exit()
    st = load()
    if '--once' in sys.argv:
        poll(st); print(json.dumps({k: st[k] for k in ('last', 'n', 'amount', 'wallet', 'end', 'editions', 'sold', 'collected')}, indent=1)); sys.exit()
    stop = time.time() + 60 * float(os.environ.get('RUN_MIN', 340))
    while time.time() < stop and not finished(st):
        try: poll(st)
        except Exception as e: print('poll failed:', str(e)[:200])
        time.sleep(20)
    print('finished' if finished(st) else 'run window over')
    with open(os.environ.get('GITHUB_OUTPUT', os.devnull), 'a') as f: f.write(f'finished={str(finished(st)).lower()}\n')
