"""Table of the repeat of Experiment 2, no model: python bench/exp2/pool_repeat.py"""
import collections,json,pathlib,random,statistics as st
R=[json.loads(l) for l in open(pathlib.Path(__file__).with_name("repeat_20261223.jsonl"))]
n=collections.Counter(r['block'] for r in R); R=[r for r in R if n[r['block']]==24]
print('blocks',len({r['block'] for r in R}),'runs',len(R),'without usage',sum(r['calls'] is None for r in R))
tot=lambda r:sum((r['usage'] or {}).get(k,0) or 0 for k in ('input','output'))
def boot(v):  # whole tasks are drawn: repetitions of one task are not independent
    g=collections.defaultdict(list); [g[t].append(d) for t,d in v]; g=list(g.values()); q=random.Random(1)
    m=sorted(st.fmean([d for c in q.choices(g,k=len(g)) for d in c]) for _ in range(4000)); return m[100],m[3899]
for a in ('long','compact','bounded','bounded_guarded'):
    r=[x for x in R if x['arm']==a]; s=sum(x['success'] for x in r); u=sum(x['usd_ledger'] or 0 for x in r)
    print(f"{a:16s} runs {len(r)} ok {s} calls {sum(x['calls'] or 0 for x in r)} tokens {sum(map(tot,r)):,} ${u:.4f} per success ${u/max(s,1):.5f} median s {st.median(x['latency_s'] for x in r):.0f}")
K={(x['task'],x['block'],x['arm']):x for x in R}
for a in ('compact','bounded','bounded_guarded'):
    p=[(x,K[t,b,'long']) for (t,b,z),x in K.items() if z==a]
    for name,f in (('usd',lambda x:x['usd_ledger'] or 0),('success',lambda x:float(x['success'])),('tokens',tot)):
        d=[f(x)-f(y) for x,y in p]; lo,hi=boot([(x['task'],f(x)-f(y)) for x,y in p]); print(a,'minus long',name,f"{st.fmean(d):,.4f} [{lo:,.4f}, {hi:,.4f}] ratio {sum(f(x) for x,_ in p)/max(sum(f(y) for _,y in p),1e-9):.3f}")
for t in sorted({x['task'] for x in R}): print(t,{a:f"{sum(x['success'] for x in R if x['arm']==a and x['task']==t)}/{sum(x['arm']==a and x['task']==t for x in R)}" for a in ('long','compact','bounded','bounded_guarded')})
