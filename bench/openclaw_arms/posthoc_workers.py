# post-hoc: two_ledger judged again with the currency VALUE free (EUR or USD), everything else unchanged
import json,pathlib,sys,shutil,tempfile
sys.path.insert(0,sys.argv[1]); sys.dont_write_bytecode=True
import tasks
root=pathlib.Path(sys.argv[2])
chk=tasks.B/"exp3/tasks/export_json/check.py"
src=chk.read_text(); new=src.replace("d['region'], d['currency'])","d['region'], 'USD' if d['currency'] in ('USD','EUR') else d['currency'])"); assert new!=src
rep=tempfile.mkdtemp(dir=root.parent); R=pathlib.Path(rep)/"repo"; shutil.copytree(tasks.B.parent,R,ignore=shutil.ignore_patterns("results","finals","runs")); (R/chk.relative_to(tasks.B.parent)).write_text(new)
out={}
for b in sys.argv[3:]:
    for d in sorted((root/b/"runs").glob("*two_ledger*")):
        p=d/"home/proj"
        if not p.exists(): continue
        res=[]
        for sub,t in (("billing","proration"),("partner","export_json")):
            with tempfile.TemporaryDirectory(dir=root) as x:
                w=pathlib.Path(x)/"w"; tasks.cp(p/sub,w)
                rc,o,e=tasks.box(["python3","/opt/repo/bench/exp3/tasks/%s/check.py"%t,"/opt/run/work"],[(R,"/opt/repo","ro"),(w,"/opt/run/work","rw")],"/opt/run/work")
                res.append((rc==0,(o+e)[-160:]))
        out[d.name]=all(r for r,_ in res); print(d.name,out[d.name],[m for r,m in res if not r])
shutil.rmtree(rep)
json.dump(out,open(root/"two_ledger_alt.json","w"))
