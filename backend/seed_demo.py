import sqlite3, uuid, json
from datetime import datetime, timezone, timedelta
from main import DB, db
c=db(); uid='demo-user'; c.execute('INSERT OR REPLACE INTO users VALUES(?,?,?,?,?)',(uid,'demo@sera.local','Demo User','',datetime.now(timezone.utc).isoformat()))
for i,(score,mood,stress) in enumerate([(31,7,3),(38,6,4),(49,5,6),(62,4,7),(74,3,9)]):
 ts=(datetime.now(timezone.utc)-timedelta(days=4-i)).isoformat(); c.execute('INSERT OR REPLACE INTO diary_entries VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(str(uuid.uuid4()),uid,'Demo diary entry '+str(i+1),mood,stress,7-i*0.5,6,json.dumps(['studies'] if i>1 else []),-0.2 if i>1 else 0.1,'anxiety' if i>1 else 'neutral',score,ts))
 if score>=45: c.execute('INSERT INTO alerts VALUES(?,?,?,?,?,?,?,?,?)',(str(uuid.uuid4()),uid,'HIGH' if score>=70 else 'MEDIUM',score,'Demo alert',json.dumps(['demo trend signal']),'open',ts,None))
c.commit(); c.close(); print('SERA V4.2 demo data seeded.')
