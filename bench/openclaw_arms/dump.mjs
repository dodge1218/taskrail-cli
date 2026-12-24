// all transcript events of every session, one JSON line each: {sid, seq, ev}
import {DatabaseSync} from 'node:sqlite'; import zlib from 'node:zlib';
const db=new DatabaseSync(process.argv[2],{readOnly:true});
for(const r of db.prepare('select session_id,seq,event_json,event_zstd from transcript_events order by session_id,seq').all()){
  const s=r.event_json&&r.event_json.length>2?r.event_json:zlib.zstdDecompressSync(r.event_zstd).toString();
  console.log(JSON.stringify({sid:r.session_id,seq:r.seq,ev:JSON.parse(s)}));}
