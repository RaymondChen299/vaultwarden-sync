#!/usr/bin/env python3
import os,sys,json,hmac,hashlib,subprocess,fcntl,pathlib,collections,copy
D=os.environ.get("VAULTWARDEN_SYNC_STATE_DIR","/app/backups/sync-state"); os.makedirs(D,mode=0o700,exist_ok=True); os.chmod(D,0o700)
L=open(D+"/lock","w")
try: fcntl.flock(L,fcntl.LOCK_EX|fcntl.LOCK_NB)
except BlockingIOError: print("Sync skipped: active run"); sys.exit(0)
K=D+"/key"; 
if not os.path.exists(K): open(K,"wb").write(os.urandom(32)); os.chmod(K,0o600)
KEY=open(K,"rb").read(); SP=D+"/state.json"; FOLDER_NAMES={"cloud":{},"local":{}}
def out(s): print(s,flush=True)
def call(args,env,stdin=None,check=True):
 p=subprocess.run(args,input=stdin,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env,timeout=180)
 if check and p.returncode: raise RuntimeError("CLI failure at "+args[1])
 return p.stdout.strip()
class Side:
 def __init__(self,n,p):
  self.n=n; self.p=p
  self.server=os.environ[p+"_SERVER"].rstrip("/")
  self.account=os.environ[p+"_ACCOUNT"]
  self.password=os.environ[p+"_PASSWORD"]
  self.e=os.environ.copy()
  for prefix in ("CLOUD","LOCAL"):
   for suffix in ("CLIENT_ID","CLIENT_SECRET","PASSWORD","SERVER","ACCOUNT"):
    self.e.pop(prefix+"_"+suffix,None)
  self.e["BITWARDENCLI_APPDATA_DIR"]=os.path.join(D,"cli-profiles",n)
  pathlib.Path(self.e["BITWARDENCLI_APPDATA_DIR"]).mkdir(parents=True,exist_ok=True)
  os.chmod(self.e["BITWARDENCLI_APPDATA_DIR"],0o700)
  self.e["BW_CLIENTID"]=os.environ[p+"_CLIENT_ID"]
  self.e["BW_CLIENTSECRET"]=os.environ[p+"_CLIENT_SECRET"]
  self.e.pop("BW_PASSWORD",None)
  self.e.pop("BW_SESSION",None)
  self.s=None
 def cmd(self,*a,stdin=None,session=True,check=True,extra_env=None):
  e=self.e.copy()
  if extra_env:e.update(extra_env)
  if session and self.s:e["BW_SESSION"]=self.s
  return call(["bw",*a],e,stdin,check)
 def read_status(self,session=False):
  try:
   value=json.loads(self.cmd("status",session=session))
  except (TypeError,ValueError) as exc:
   raise RuntimeError("Could not parse Bitwarden CLI status for "+self.n) from exc
  if not isinstance(value,dict):
   raise RuntimeError("Unexpected Bitwarden CLI status response for "+self.n)
  return value
 def verify_profile(self,status):
  actual_server=str(status.get("serverUrl") or "").rstrip("/").casefold()
  expected_server=self.server.casefold()
  if actual_server != expected_server:
   raise RuntimeError("Refusing to use persistent "+self.n+" CLI profile: server URL mismatch")
  actual_account=str(status.get("userEmail") or "").strip().casefold()
  expected_account=self.account.strip().casefold()
  if not actual_account or actual_account != expected_account:
   raise RuntimeError("Refusing to use persistent "+self.n+" CLI profile: account identity mismatch")
 def ensure_logged_in(self):
  status=self.read_status(session=False)
  state=status.get("status")
  if state=="unauthenticated":
   configured_server=str(status.get("serverUrl") or "").rstrip("/").casefold()
   if configured_server != self.server.casefold():
    self.cmd("config","server",self.server,session=False)
   self.cmd("login",self.account,"--apikey","--raw",session=False)
   status=self.read_status(session=False)
   state=status.get("status")
  if state not in ("locked","unlocked"):
   raise RuntimeError("Unexpected Bitwarden CLI authentication state for "+self.n+": "+str(state))
  self.verify_profile(status)
 def login(self):
  # The profile is persistent; only authenticate again when the CLI reports
  # unauthenticated. Unlock is deliberately per-process and never persisted.
  self.ensure_logged_in()
  self.s=self.cmd("unlock","--passwordenv","BW_PASSWORD","--raw",session=False,extra_env={"BW_PASSWORD":self.password})
  if not self.s: raise RuntimeError("Unlock failed "+self.n)
  status=self.read_status(session=True)
  if status.get("status")!="unlocked":
   raise RuntimeError("Bitwarden CLI did not enter the unlocked state for "+self.n)
  self.verify_profile(status)
  # Always pull remote changes before reading ciphers or folders.
  self.cmd("sync")
 def items(self,t=False): return json.loads(self.cmd("list","items",*(["--trash"] if t else [])))
 def folders(self): return json.loads(self.cmd("list","folders"))
 def enc(self,x): return self.cmd("encode",stdin=json.dumps(x,separators=(",",":"),ensure_ascii=False))
 def create(self,x): return json.loads(self.cmd("create","item",stdin=self.enc(x)))
 def edit(self,i,x): self.cmd("edit","item",i,stdin=self.enc(x))
 def delete(self,i): self.cmd("delete","item",i)
 def restore(self,i): self.cmd("restore","item",i)
 def lock(self):
  if self.s:
   try:
    self.cmd("lock",check=False)
   finally:
    self.s=None
C=Side("cloud","CLOUD"); N=Side("local","LOCAL")
def refresh_folder_names():
 FOLDER_NAMES["cloud"]={f.get("id"):f.get("name","") for f in C.folders()}
 FOLDER_NAMES["local"]={f.get("id"):f.get("name","") for f in N.folders()}
EX={"id","organizationId","folderId","revisionDate","creationDate","deletedDate","attachments","object","key"}
def sig(x,side=None):
 if not x:return None
 body={k:v for k,v in x.items() if k not in EX}
 if side:body["_syncFolderName"]=FOLDER_NAMES[side].get(x.get("folderId"),"")
 return hmac.new(KEY,json.dumps(body,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode(),hashlib.sha256).hexdigest()
def ident(x):
 l=x.get("login") or {}; u=sorted({str(y.get("uri") or "").strip().lower() for y in (l.get("uris") or []) if isinstance(y,dict) and y.get("uri")})
 return json.dumps([x.get("type"),str(x.get("name") or "").strip().casefold(),str(l.get("username") or "").strip().casefold(),u],ensure_ascii=False,separators=(",",":"))
def groups(xs):
 d=collections.defaultdict(list)
 for x in xs:d[ident(x)].append(x)
 return d
def status(x,t):return "missing" if x is None else ("trash" if x["id"] in t else "active")
def snapshots(s):
 a=s.items();t=s.items(True);return a,t,{x["id"]:x for x in a},{x["id"]:x for x in t}
def folder_maps(src,dst,side):
 sm={x.get("id"):x.get("name","") for x in src};dm={x.get("name","").casefold():x.get("id") for x in dst}
 for n in sorted(set(sm.values()),key=str.casefold):
  if n and n.casefold() not in dm:
   r=json.loads(side.cmd("create","folder",stdin=side.enc({"name":n})));dm[n.casefold()]=r["id"]
 return sm,dm
def payload(src,dst,sm,dm,new=False):
 p=copy.deepcopy(src)
 for k in ("revisionDate","creationDate","deletedDate","object"):p.pop(k,None)
 n=sm.get(src.get("folderId"));p["folderId"]=dm.get(n.casefold()) if n else None
 if new:
  for k in ("id","organizationId","attachments","collectionIds","key"):p.pop(k,None)
 else:
  p["id"]=dst["id"]
  if dst.get("organizationId"):p["organizationId"]=dst["organizationId"]
  else:p.pop("organizationId",None)
  p["attachments"]=copy.deepcopy(dst.get("attachments") or []); p["key"]=dst.get("key") if dst.get("key") else p.pop("key",None)
  if dst.get("collectionIds"):p["collectionIds"]=copy.deepcopy(dst["collectionIds"])
  else:p.pop("collectionIds",None)
 return p
def persist(rs):
 q=SP+".tmp"
 with open(q,"w") as f:json.dump({"version":1,"bootstrap_done":True,"records":rs},f,separators=(",",":"))
 os.chmod(q,0o600);os.replace(q,SP)
def load():return json.load(open(SP)) if os.path.exists(SP) else None
def bootstrap(ca,ct,na,nt,dry):
 cg,ng=groups(ca+ct),groups(na+nt);keys=set(cg)|set(ng)
 amb={k for k in keys if len(cg.get(k,[]))>1 or len(ng.get(k,[]))>1};pairs=[];plan=collections.Counter();cti={x["id"] for x in ct};nti={x["id"] for x in nt}
 for k in keys-amb:
  c=cg.get(k,[None])[0];n=ng.get(k,[None])[0];pairs.append((c,n))
  if c and status(c,cti)=="active" and not n:plan["create_local"]+=1
  elif n and not c and status(n,nti)=="active":plan["soft_delete_local_only"]+=1
  elif c and n:
   cs,ns=status(c,cti),status(n,nti)
   if cs=="active" and ns=="trash":plan["restore_local"]+=1
   elif cs=="trash" and ns=="active":plan["soft_delete_local"]+=1
   elif cs=="active" and ns=="active" and sig(c,"cloud")!=sig(n,"local"):plan["cloud_update_local"]+=1
 plan["ambiguous_frozen"]=len(amb)
 out("Bootstrap inventory cloud active=%d trash=%d; local active=%d trash=%d"%(len(ca),len(ct),len(na),len(nt)))
 out("Bootstrap plan "+json.dumps(dict(plan),sort_keys=True))
 if dry:return
 sm,dm=folder_maps(C.folders(),N.folders(),N);refresh_folder_names();rs=[]
 for c,n in pairs:
  if c and status(c,cti)=="trash":
   if n and status(n,nti)=="active":N.delete(n["id"])
  elif not c:
   if n and status(n,nti)=="active":N.delete(n["id"])
  elif status(c,cti)=="active":
   if not n:n=N.create(payload(c,None,sm,dm,True))
   elif status(n,nti)=="trash":N.restore(n["id"])
   if sig(c,"cloud")!=sig(n,"local"):N.edit(n["id"],payload(c,n,sm,dm))
  rs.append({"cloud_id":c.get("id") if c else None,"local_id":n.get("id") if n else None})
 C.cmd("sync");N.cmd("sync");ca,ct,ci,cd=snapshots(C);na,nt,ni,nd=snapshots(N);cti={x["id"] for x in ct};nti={x["id"] for x in nt}
 for r in rs:
  c=(ci.get(r["cloud_id"]) or cd.get(r["cloud_id"])) if r["cloud_id"] else None;n=(ni.get(r["local_id"]) or nd.get(r["local_id"])) if r["local_id"] else None
  r.update(cloud_state=status(c,cti),local_state=status(n,nti),cloud_sig=sig(c,"cloud"),local_sig=sig(n,"local"))
 persist(rs);out("Cloud-first bootstrap applied to unambiguous records.")
def rebase(ca,ct,na,nt,dry):
 st=load()
 if not st:raise RuntimeError("No state baseline to rebase")
 ci={x["id"]:x for x in ca+ct};ni={x["id"]:x for x in na+nt};cti={x["id"] for x in ct};nti={x["id"] for x in nt}
 for r in st["records"]:
  c=ci.get(r.get("cloud_id"));n=ni.get(r.get("local_id"))
  r.update(cloud_state=status(c,cti),local_state=status(n,nti),cloud_sig=sig(c,"cloud"),local_sig=sig(n,"local"))
 if dry:out("Baseline rebase preview records="+str(len(st["records"])));return
 persist(st["records"]);out("Baseline signatures refreshed for folder-aware comparisons.")
def regular(st,ca,ct,na,nt,dry):
 rs=st["records"];ci={x["id"]:x for x in ca+ct};ni={x["id"]:x for x in na+nt};cti={x["id"] for x in ct};nti={x["id"] for x in nt}
 uc={r["cloud_id"] for r in rs if r.get("cloud_id")};un={r["local_id"] for r in rs if r.get("local_id")}
 # Pair newly discovered items, retaining unmatched items as one-sided records.
 for xs,ys,ux,uy,cloud_side in ((ca+ct,na+nt,uc,un,True),(na+nt,ca+ct,un,uc,False)):
  gy=groups([y for y in ys if y["id"] not in uy])
  for x in xs:
   if x["id"] in ux:continue
   cand=gy.get(ident(x),[])
   if len(cand)==1:
    y=cand[0];rs.append({"cloud_id":x["id"],"local_id":y["id"]} if cloud_side else {"cloud_id":y["id"],"local_id":x["id"]});ux.add(x["id"]);uy.add(y["id"])
   elif not cand:rs.append({"cloud_id":x["id"],"local_id":None} if cloud_side else {"cloud_id":None,"local_id":x["id"]});ux.add(x["id"])
 smc,dmc=folder_maps(C.folders(),N.folders(),N);smn,dmn=folder_maps(N.folders(),C.folders(),C);refresh_folder_names();plan=collections.Counter()
 for r in rs:
  c=ci.get(r.get("cloud_id"));n=ni.get(r.get("local_id"));cs= status(c,cti);ns=status(n,nti);hc=cs!=r.get("cloud_state",cs) or sig(c,"cloud")!=r.get("cloud_sig");hn=ns!=r.get("local_state",ns) or sig(n,"local")!=r.get("local_sig")
  src="local" if hn else ("cloud" if hc else None)
  if hc and hn:src="local"
  if src:
   s,d=(n,c) if src=="local" else (c,n);ss,ds=(ns,cs) if src=="local" else (cs,ns);side=C if src=="local" else N;sm,dm=(smn,dmn) if src=="local" else (smc,dmc)
   if ss in ("missing","trash"):
    if ds=="active" and d:plan[src+"_soft_delete"]+=1; side.delete(d["id"]) if not dry else None
   else:
    if ds=="trash" and d:plan[src+"_restore"]+=1;side.restore(d["id"]) if not dry else None
    elif ds=="missing":
     plan[src+"_create"]+=1
     if not dry:
      d=side.create(payload(s,None,sm,dm,True))
      if src=="local":r["cloud_id"]=d["id"];ci[d["id"]]=d
      else:r["local_id"]=d["id"];ni[d["id"]]=d
    elif ds=="active" and d and sig(c,"cloud")!=sig(n,"local"):
     plan[src+"_edit"]+=1;side.edit(d["id"],payload(s,d,sm,dm)) if not dry else None
 out("Sync plan "+json.dumps(dict(plan),sort_keys=True))
 if dry:return
 C.cmd("sync");N.cmd("sync");ca,ct,ci,cd=snapshots(C);na,nt,ni,nd=snapshots(N);cti={x["id"] for x in ct};nti={x["id"] for x in nt}
 for r in rs:
  c=(ci.get(r.get("cloud_id")) or cd.get(r.get("cloud_id"))) if r.get("cloud_id") else None;n=(ni.get(r.get("local_id")) or nd.get(r.get("local_id"))) if r.get("local_id") else None
  r.update(cloud_state=status(c,cti),local_state=status(n,nti),cloud_sig=sig(c,"cloud"),local_sig=sig(n,"local"))
 persist(rs);out("Sync cycle complete.")
def main():
 mode=sys.argv[1] if len(sys.argv)>1 else "once";dry="--dry-run" in sys.argv
 try:
  C.login();N.login();refresh_folder_names();ca,ct,_,_=snapshots(C);na,nt,_,_=snapshots(N);st=load()
  if mode=="bootstrap":bootstrap(ca,ct,na,nt,dry)
  elif mode=="rebase":rebase(ca,ct,na,nt,dry)
  elif not st or not st.get("bootstrap_done"):raise RuntimeError("Run cloud-first bootstrap first")
  else:regular(st,ca,ct,na,nt,dry)
 except Exception as e:out("Sync failed safely: "+str(e));sys.exit(1)
 finally:
  C.lock();N.lock()
if __name__=="__main__":main()
