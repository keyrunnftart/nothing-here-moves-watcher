# Dreamer's Hut (guest collab w/ Vertigo + Dom) .. Transient edition mint watcher (keybot)
# contract "The V Collabs" 0x5f96…06b9 token 1, 30 editions @ 0.0269 ETH, limit 3 per wallet, public sale 7 Dec 2026 17:00 UTC.
#   - reads every TransferSingle / TransferBatch mint (from 0x0) of token 1 from a saved block cursor (a dead run loses nothing)
#   - one X reply per buy tx (1-3 editions in one tx = one reply) under KeyRun's launch post (VT_PARENT), tagging Vertigo + Dom
#   - a burst (more than 3 buys in one poll) is grouped into one reply so the thread doesn't spam
#   - sold out (30/30) gets its own reply; mints to the team wallets are counted but not posted
#   - with no VT_PARENT yet, X replies stay queued and go out once it is set (ntfy, if on, goes out at once)
# stdlib only. env: X_* keys, VT_PARENT, NTFY_TOPIC (optional, off in the workflow: nft-scout already pings token #1), RUN_MIN, DRY=1
import os, sys, json, time, subprocess, urllib.request
import sr_bids as V1
try:
    import truststore; truststore.inject_into_ssl()
except ImportError:
    pass

CONTRACT = '0x5f96c72581b4df6967356e8f9e9a48ab1ef606b9'
TOKEN = 1
CAP = 30
FROM_BLOCK = 26577882                                    # 7 Dec 2026 ~11:00 UTC; only the token creation (0 -> 0, amount 0) before this
TS = '0xc3d58168c5ae7397731d063d5bbf3d657854427343f4c083240f7aacaa2d0f62'   # TransferSingle(op, from, to; id, value)
TB = '0x4a39dc06d4c0dbc64b70af90fd698a233a518aa5d07e595d983b8c0526c8f7fb'   # TransferBatch(op, from, to; ids[], values[])
TEAM = {'0x904a819e486d4af2653eec8e424599335e2f190e', '0x1423d7ba74817a2617fa3e69b609a54e4daf6f79',
        '0xd614f79b1b01d42bed92eb05b58f973be9a3dd3d', '0xa00b4c48a8cac0e73ca347439e60f6d2ee9af903'}
MINT = 'https://www.transient.xyz/mint/dreamers-hut'
V1.RPCS[:] = ['https://gateway.tenderly.co/public/mainnet', 'https://rpc.mevblocker.io', 'https://ethereum-rpc.publicnode.com']
SIGN = 'w/ @0x_vertigo @wildalps\n' + V1.SIGN
DRY = os.environ.get('DRY') == '1'
NTFY = os.environ.get('NTFY_TOPIC', '').strip()
STATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'vt_state.json')
rpc, who = V1.rpc, V1.who
def ed(n): return f'{n} edition' + ('s' if n != 1 else '')

# ---------------- texts (KeyRun voice: Proper Case, "..") ----------------
def t_buy(w, n, tot): return f"{who(w)} collected {ed(n)} of Dreamer's Hut 🎈\n{tot}/{CAP} gone .. every collector adds a balloon to the sky.\n{MINT}\n{SIGN}"
def t_burst(buys, tot):
    names = ', '.join(f'{who(w)} ({n})' for w, n in buys[:6]) + (' and more' if len(buys) > 6 else '')
    return f"{len(buys)} new collectors on Dreamer's Hut 🎈\n{names}\n{tot}/{CAP} gone .. {MINT}\n{SIGN}"
def t_out(nc): return f"Dreamer's Hut is sold out .. {CAP}/{CAP} 🎈\nThank you to all {nc} collectors .. the sky is full of your balloons now.\n{SIGN}"

# ---------------- state ----------------
def load():
    if os.path.exists(STATE):
        with open(STATE) as f: return json.load(f)
    return {'last': FROM_BLOCK - 1, 'total': 0, 'collectors': [], 'done': [], 'queue': [], 'soldout': False}
def save(st):
    with open(STATE, 'w') as f: json.dump(st, f, indent=1)
    if os.environ.get('GITHUB_ACTIONS') == 'true' and not DRY:
        subprocess.run('git add vt_state.json && (git diff --cached --quiet || (git -c user.name=vt-watcher -c user.email=41898282+github-actions[bot]@users.noreply.github.com commit -qm vt-state && git pull -q --rebase && git push -q))', shell=True)

def emit(st, key, text, title, x=True):
    if key in st['done']: return
    st['done'].append(key)
    st['queue'].append({'key': key, 'text': text, 'title': title, 'x': None if x else 'skip', 'ntfy': not NTFY})

def flush(st):
    parent = os.environ.get('VT_PARENT', '').strip()
    for m in st['queue']:
        if not m['ntfy']:
            try:
                urllib.request.urlopen(urllib.request.Request(f'https://ntfy.sh/{NTFY}', data=m['text'].replace('\n' + SIGN, '').encode(), method='POST',
                    headers={'Title': m['title'].encode('ascii', 'ignore').decode(), 'Click': MINT, 'Tags': 'balloon', 'Priority': 'high', **V1.UA}), timeout=20)
                m['ntfy'] = True
            except Exception as e: print('ntfy failed (retry next poll):', str(e)[:120])
        if m['x'] is None:
            if DRY or not all(V1.XK.values()): print('[dry] x reply:\n' + m['text'] + '\n'); m['x'] = 'dry'
            elif parent:
                try:
                    r = V1._x('POST', 'https://api.x.com/2/tweets', json.dumps({'text': m['text'], 'reply': {'in_reply_to_tweet_id': parent}}).encode())
                    m['x'] = r['data']['id']; print('[x] posted', m['x'], '|', m['text'].replace('\n', ' / '))
                except Exception as e: print('x post failed (retry next poll):', str(e)[:200])
            else: print('[x] waiting for VT_PARENT, queued:', m['title'])
    st['queue'] = [m for m in st['queue'] if not (m['ntfy'] and m['x'])]

# ---------------- chain ----------------
def mints(frm, to):
    """{tx: {'w': buyer, 'n': editions, 'bn', 'li'}} for token-1 mints (from 0x0) in blocks frm..to"""
    out = {}
    for a in range(frm, to + 1, 2000):
        b = min(to, a + 1999)
        for l in rpc('eth_getLogs', [{'address': CONTRACT, 'fromBlock': hex(a), 'toBlock': hex(b), 'topics': [[TS, TB]]}]):
            t, d = l['topics'], l['data'][2:]
            if int(t[2], 16) != 0: continue                                   # only mints
            to_w = ('0x' + t[3][-40:]).lower()
            if int(to_w, 16) == 0: continue                                   # token creation (0 -> 0)
            if t[0] == TS:
                pairs = [(int(d[0:64], 16), int(d[64:128], 16))]
            else:                                                             # (ids[], values[]) dynamic arrays
                w = [int(d[i:i + 64], 16) for i in range(0, len(d), 64)]
                o1, o2 = w[0] // 32, w[1] // 32; n1 = w[o1]; ids = w[o1 + 1:o1 + 1 + n1]; vals = w[o2 + 1:o2 + 1 + w[o2]]
                pairs = list(zip(ids, vals))
            n = sum(v for i, v in pairs if i == TOKEN)
            if not n: continue
            tx = l['transactionHash']
            e = out.setdefault(tx, {'w': to_w, 'n': 0, 'bn': int(l['blockNumber'], 16), 'li': int(l['logIndex'], 16)})
            e['n'] += n
    return dict(sorted(out.items(), key=lambda kv: (kv[1]['bn'], kv[1]['li'])))

def poll(st):
    head = int(rpc('eth_blockNumber', []), 16)
    buys = []
    for tx, e in mints(st['last'] + 1, head).items():
        if tx in st['done']: continue
        st['total'] += e['n']
        if e['w'] not in st['collectors']: st['collectors'].append(e['w'])
        if e['w'] in TEAM: st['done'].append(tx); emit(st, tx + ':team', f"Team mint: {ed(e['n'])} to {who(e['w'])} .. {st['total']}/{CAP}", 'Dreamer\'s Hut: team mint', x=False); continue
        buys.append((tx, e, st['total']))
    if len(buys) > 3:                                                         # burst: one grouped reply
        for tx, _, _ in buys: st['done'].append(tx)
        emit(st, 'burst:' + buys[-1][0], t_burst([(e['w'], e['n']) for _, e, _ in buys], st['total']), f"Dreamer's Hut: {len(buys)} buys, {st['total']}/{CAP}")
    else:
        for tx, e, tot in buys:
            emit(st, tx, t_buy(e['w'], e['n'], tot), f"Dreamer's Hut: {ed(e['n'])} to {who(e['w'])}, {tot}/{CAP}")
    st['last'] = head
    if not st['soldout'] and st['total'] >= CAP:
        st['soldout'] = True; emit(st, 'soldout', t_out(len([c for c in st['collectors'] if c not in TEAM])), "Dreamer's Hut: SOLD OUT")
    flush(st)
    save(st)

def finished(st): return st['soldout'] and not st['queue']

if __name__ == '__main__':
    st = load()
    if '--once' in sys.argv:
        poll(st); print(json.dumps({k: st[k] for k in ('last', 'total', 'collectors', 'soldout')}, indent=1)); sys.exit()
    stop = time.time() + 60 * float(os.environ.get('RUN_MIN', 340))
    while time.time() < stop and not finished(st):
        try: poll(st)
        except Exception as e: print('poll failed:', str(e)[:200])
        time.sleep(15)
    print('finished' if finished(st) else 'run window over')
    with open(os.environ.get('GITHUB_OUTPUT', os.devnull), 'a') as f: f.write(f'finished={str(finished(st)).lower()}\n')
