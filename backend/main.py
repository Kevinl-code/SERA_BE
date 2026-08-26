import os, re, sqlite3, json, uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, HTTPException, Header, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from dotenv import load_dotenv
from textblob import TextBlob

BASE=Path(__file__).resolve().parent
load_dotenv(BASE/'.env')
DB=BASE/'sera_local.db'
SUPABASE_URL=os.getenv('SUPABASE_URL','').rstrip('/')
SUPABASE_SERVICE_ROLE_KEY=os.getenv('SUPABASE_SERVICE_ROLE_KEY','')
ALLOW_DEV=os.getenv('ALLOW_DEV_AUTH','true').lower()=='true'
ORIGINS=[x.strip() for x in os.getenv('CORS_ORIGINS','*').split(',')]
app=FastAPI(title='SERA V4.2 API', version='4.2.0')
app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_credentials=True, allow_methods=['*'], allow_headers=['*'])

SCHEMA='''
CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,email TEXT,name TEXT,avatar_url TEXT,created_at TEXT);
CREATE TABLE IF NOT EXISTS diary_entries(id TEXT PRIMARY KEY,user_id TEXT,body TEXT,mood REAL,stress REAL,sleep REAL,energy REAL,factors TEXT,sentiment REAL,emotion TEXT,distress REAL,created_at TEXT);
CREATE TABLE IF NOT EXISTS context_events(id TEXT PRIMARY KEY,user_id TEXT,source TEXT,event_type TEXT,category TEXT,duration_sec INTEGER,metadata TEXT,created_at TEXT);
CREATE TABLE IF NOT EXISTS alerts(id TEXT PRIMARY KEY,user_id TEXT,level TEXT,score REAL,title TEXT,reasons TEXT,status TEXT,created_at TEXT,resolved_at TEXT);
CREATE TABLE IF NOT EXISTS support_requests(id TEXT PRIMARY KEY,user_id TEXT,priority TEXT,note TEXT,status TEXT,created_at TEXT);
CREATE TABLE IF NOT EXISTS devices(id TEXT PRIMARY KEY,user_id TEXT,device_type TEXT,device_name TEXT,enabled INTEGER,last_seen TEXT,created_at TEXT);
CREATE TABLE IF NOT EXISTS uploads(id TEXT PRIMARY KEY,user_id TEXT,kind TEXT,filename TEXT,content_type TEXT,created_at TEXT);
'''
def db():
    c=sqlite3.connect(DB); c.row_factory=sqlite3.Row; c.executescript(SCHEMA); return c
db().close()

def now(): return datetime.now(timezone.utc).isoformat()

def auth(authorization: Optional[str]):
    """Authenticate a Supabase access token through Supabase Auth.

    This avoids depending on the project's legacy JWT secret. The browser sends
    the user's access token; Supabase validates it and returns the user record.
    """
    if ALLOW_DEV and (not authorization or authorization == 'Bearer demo-token'):
        return {'id':'demo-user','email':'demo@sera.local','name':'Demo User'}
    if not authorization or not authorization.startswith('Bearer '):
        raise HTTPException(401, 'Authentication required')
    token = authorization.split(' ', 1)[1].strip()
    if not token:
        raise HTTPException(401, 'Authentication required')
    if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY:
        raise HTTPException(503, 'Supabase is not configured on the backend')
    try:
        import requests
        r = requests.get(
            f"{SUPABASE_URL}/auth/v1/user",
            headers={
                'apikey': SUPABASE_SERVICE_ROLE_KEY,
                'Authorization': f'Bearer {token}',
            },
            timeout=8,
        )
        if not r.ok:
            raise HTTPException(401, 'Invalid or expired authentication token')
        payload = r.json()
        uid = payload.get('id')
        email = payload.get('email', '')
        meta = payload.get('user_metadata') or {}
        if not uid:
            raise HTTPException(401, 'Invalid authentication token')
        return {
            'id': uid,
            'email': email,
            'name': meta.get('full_name') or meta.get('name') or (email.split('@')[0] if email else 'SERA User'),
            'avatar_url': meta.get('avatar_url') or meta.get('picture') or '',
        }
    except HTTPException:
        raise
    except requests.RequestException:
        raise HTTPException(503, 'Unable to reach Supabase Auth')
    except Exception:
        raise HTTPException(401, 'Invalid authentication token')


def cloud_insert(table, row):
    if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY or SUPABASE_URL.startswith('https://YOUR_'): return False
    try:
        import requests
        r=requests.post(f"{SUPABASE_URL}/rest/v1/{table}",headers={'apikey':SUPABASE_SERVICE_ROLE_KEY,'Authorization':f'Bearer {SUPABASE_SERVICE_ROLE_KEY}','Content-Type':'application/json','Prefer':'return=minimal'},json=row,timeout=8)
        return r.ok
    except Exception: return False

def cloud_select(table, user_id, limit=20):
    if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY or SUPABASE_URL.startswith('https://YOUR_'): return []
    try:
        import requests
        r=requests.get(f"{SUPABASE_URL}/rest/v1/{table}",headers={'apikey':SUPABASE_SERVICE_ROLE_KEY,'Authorization':f'Bearer {SUPABASE_SERVICE_ROLE_KEY}'},params={'user_id':f'eq.{user_id}','order':'created_at.desc','limit':limit},timeout=8)
        return r.json() if r.ok else []
    except Exception: return []

def ensure_user(u):
    c=db(); c.execute('INSERT OR IGNORE INTO users(id,email,name,created_at) VALUES(?,?,?,?)',(u['id'],u.get('email',''),u.get('name',''),now())); c.commit(); c.close()

def signals(text):
    t=(text or '').lower(); polarity=TextBlob(text or '').sentiment.polarity
    neg=sum(w in t for w in ['sad','hopeless','alone','anxious','panic','stress','stressed','cry','tired','worthless','hate myself','cannot cope','can\'t cope','blackmail','bully','harass'])
    crisis=sum(w in t for w in ['suicide','kill myself','end my life','self harm','hurt myself','die'])
    emo='neutral'
    if any(w in t for w in ['anxious','panic','fear']): emo='anxiety'
    elif any(w in t for w in ['sad','cry','hopeless','worthless']): emo='sadness'
    elif any(w in t for w in ['angry','hate','frustrated']): emo='anger'
    elif any(w in t for w in ['happy','good','excited']): emo='positive'
    return polarity,emo,neg,crisis

def calc(data, prev=None, ctx=0):
    polarity,emo,neg,crisis=signals(data.get('body',''))
    mood=float(data.get('mood',5)); stress=float(data.get('stress',5)); sleep=float(data.get('sleep',7)); energy=float(data.get('energy',5))
    score=50 + (5-mood)*6 + stress*3 + max(0,7-sleep)*2.5 + (5-energy)*2 + neg*4 + ctx*2 - polarity*8 + crisis*30
    if prev is not None: score += max(0,score-prev)*0.18
    score=max(0,min(100,round(score,1)))
    level='HIGH' if score>=70 or crisis else 'MEDIUM' if score>=45 else 'LOW'
    trend='stable' if prev is None or abs(score-prev)<5 else ('increasing' if score>prev else 'decreasing')
    reasons=[]
    if stress>=7: reasons.append('high reported stress')
    if sleep<6: reasons.append('reduced sleep')
    if mood<=3: reasons.append('low mood')
    if energy<=3: reasons.append('low energy')
    if neg: reasons.append('distress-related language in diary')
    if ctx>=3: reasons.append('repeated contextual activity signals')
    if prev is not None and score>prev+5: reasons.append('risk increased from personal baseline')
    if crisis: reasons.append('safety-critical language detected; human review recommended')
    return score,level,trend,reasons,polarity,emo

class Checkin(BaseModel):
    body:str=''; mood:float=5; stress:float=5; sleep:float=7; energy:float=5; factors:list[str]=[]
class Context(BaseModel):
    source:str='web'; event_type:str='activity'; category:str='other'; duration_sec:int=0; metadata:dict={}
class Support(BaseModel):
    priority:str='normal'; note:str=''

@app.get('/api/health')
def health(): return {'ok':True,'version':'4.2.0'}
@app.get('/api/me')
def me(authorization:Optional[str]=Header(None)):
    u=auth(authorization); ensure_user(u); return u
@app.post('/api/checkins')
def checkin(data:Checkin, authorization:Optional[str]=Header(None)):
    u=auth(authorization); ensure_user(u); c=db(); row=c.execute('SELECT distress FROM diary_entries WHERE user_id=? ORDER BY created_at DESC LIMIT 1',(u['id'],)).fetchone(); prev=row['distress'] if row else None
    ctx=c.execute("SELECT COUNT(*) n FROM context_events WHERE user_id=? AND created_at>datetime('now','-24 hours')",(u['id'],)).fetchone()['n']
    score,level,trend,reasons,pol,emo=calc(data.model_dump(),prev,ctx)
    did=str(uuid.uuid4()); ts=now(); c.execute('INSERT INTO diary_entries VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(did,u['id'],data.body,data.mood,data.stress,data.sleep,data.energy,json.dumps(data.factors),pol,emo,score,ts))
    if level in ('MEDIUM','HIGH'):
        aid=str(uuid.uuid4()); c.execute('INSERT INTO alerts VALUES(?,?,?,?,?,?,?,?,?)',(aid,u['id'],level,score,'SERA early-warning alert',json.dumps(reasons),'open',ts,None))
    c.commit(); c.close()
    cloud_insert('diary_entries',{'id':did,'user_id':u['id'],'body':data.body,'mood':data.mood,'stress':data.stress,'sleep':data.sleep,'energy':data.energy,'factors':data.factors,'sentiment':pol,'emotion':emo,'distress':score,'created_at':ts})
    if level in ('MEDIUM','HIGH'): cloud_insert('alerts',{'id':aid,'user_id':u['id'],'level':level,'score':score,'title':'SERA early-warning alert','reasons':reasons,'status':'open','created_at':ts})
    return {'score':score,'level':level,'trend':trend,'reasons':reasons,'sentiment':pol,'emotion':emo}
@app.post('/api/context')
def context(data:Context, authorization:Optional[str]=Header(None)):
    u=auth(authorization); ensure_user(u); c=db(); eid=str(uuid.uuid4()); c.execute('INSERT INTO context_events VALUES(?,?,?,?,?,?,?,?)',(eid,u['id'],data.source,data.event_type,data.category,data.duration_sec,json.dumps(data.metadata),now())); c.commit(); c.close(); return {'ok':True,'id':eid}
@app.get('/api/dashboard')
def dashboard(authorization:Optional[str]=Header(None)):
    u=auth(authorization); ensure_user(u)
    c=db()
    rows=c.execute('SELECT * FROM diary_entries WHERE user_id=? ORDER BY created_at DESC LIMIT 20',(u['id'],)).fetchall()
    alerts=c.execute('SELECT * FROM alerts WHERE user_id=? ORDER BY created_at DESC LIMIT 10',(u['id'],)).fetchall()
    ctx=c.execute('SELECT * FROM context_events WHERE user_id=? ORDER BY created_at DESC LIMIT 20',(u['id'],)).fetchall()
    c.close()
    # If Supabase is configured, use cloud rows as the source of truth.
    cloud_rows=cloud_select('diary_entries',u['id'],20)
    cloud_alerts=cloud_select('alerts',u['id'],10)
    cloud_ctx=cloud_select('context_events',u['id'],20)
    return {
        'checkins': cloud_rows or [dict(x) for x in rows],
        'alerts': cloud_alerts or [dict(x) for x in alerts],
        'context': cloud_ctx or [dict(x) for x in ctx],
        'user': u,
    }

@app.post('/api/support')
def support(data:Support, authorization:Optional[str]=Header(None)):
    u=auth(authorization); ensure_user(u); c=db(); sid=str(uuid.uuid4()); c.execute('INSERT INTO support_requests VALUES(?,?,?,?,?,?)',(sid,u['id'],data.priority,data.note,'open',now())); c.commit(); c.close(); return {'ok':True,'id':sid,'status':'open'}
@app.post('/api/device')
def device(data:dict, authorization:Optional[str]=Header(None)):
    u=auth(authorization); ensure_user(u); c=db(); did=data.get('id') or str(uuid.uuid4()); c.execute('INSERT OR REPLACE INTO devices VALUES(?,?,?,?,?,?,?)',(did,u['id'],data.get('device_type','extension'),data.get('device_name','SERA Companion'),1,now(),now())); c.commit(); c.close(); return {'ok':True,'id':did}
@app.post('/api/upload')
async def upload(kind:str='screen', file:UploadFile=File(...), authorization:Optional[str]=Header(None)):
    u=auth(authorization); ensure_user(u); uploads=BASE/'uploads'; uploads.mkdir(exist_ok=True); safe=re.sub(r'[^a-zA-Z0-9._-]','_',file.filename or 'upload.bin'); path=uploads/f'{uuid.uuid4()}_{safe}'; path.write_bytes(await file.read()); c=db(); uid=str(uuid.uuid4()); c.execute('INSERT INTO uploads VALUES(?,?,?,?,?,?)',(uid,u['id'],kind,safe,file.content_type or '',now())); c.commit(); c.close(); return {'ok':True,'id':uid,'kind':kind,'filename':safe}
