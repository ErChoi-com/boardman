"""python run.py PROGRAM [lives [seed]]: the power goes away in the middle of a write, again and again. Every value must be the old or the new one. About one cut in
ten thousand leaves flash in a state that Zephyr's store refuses; then everything must be gone at once and saving must work again."""
import os, random, subprocess, sys, tempfile
exe, lives = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 2000
rnd, bad, cut, emptied = random.Random(int(sys.argv[3]) if len(sys.argv) > 3 else 1), 0, 0, 0
for junk in ('', '0', 'x'):
    with tempfile.TemporaryDirectory() as d:
        have = {}; doing = None
        for life in range(lives // 3):
            e = {**os.environ, 'SEED': str(rnd.randrange(1 << 30)), 'STOP': str(rnd.randrange(1, 400)), 'SAVES': '60'}
            if junk and not life: e['JUNK'] = junk; e['STOP'] = '100000'
            o = subprocess.run([exe, f'-flash={d}/flash.bin', '-stop_at=100'], env=e, capture_output=True, text=True).stdout.split('\n')
            if 'LOADED 0' not in o and 'GONE' not in o: bad += 1; print(junk, life, 'did not start', o[:6])
            now = {int(w[1]): int(w[2]) for w in map(str.split, o) if w[:1] == ['HAS']}
            if now and not any(now.values()) and sum(map(bool, have.values())) > 3: emptied += 1; have = {}; doing = None
            for x in o:
                w = x.split()
                if w[:1] == ['HAS']:
                    i, n = int(w[1]), int(w[2]); ok = {have.get(i, 0)} | ({doing[1]} if doing and doing[0] == i else set())
                    if n not in ok: bad += 1; print(junk, life, x, 'should be', ok)
                    have[i] = n
                    if i == 17: doing = None
                elif w[:1] == ['BEGIN']: doing = (int(w[1]), int(w[2]))
                elif w[:1] == ['DONE']: have[int(w[1])] = int(w[2]); doing = None
                elif w[:1] in (['FAIL'], ['STRANGE']): bad += 1; print(junk, life, x)
            cut += doing is not None
print(f'{lives // 3 * 3} lives, {cut} ended in the middle of a save, {emptied} times it had to start empty, {bad} wrong'); sys.exit(bad != 0 or emptied > lives / 3000)
