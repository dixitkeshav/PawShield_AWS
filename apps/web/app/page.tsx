"use client";

import { useEffect, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { api, stateLabel, type Case, type Match, type Role, type Session, type Stock, type Task, type Upload } from "@/lib/api";
import { finishSignIn, signIn, signOut } from "@/lib/auth";

type Dashboard = {cases: Case[]; stock: Stock[]; metrics: {completed: number}; tasks: Task[]};
type View = "report" | Role;
const fieldClass = "min-h-11 w-full rounded-lg border border-border bg-white px-3 py-2 focus-visible:outline-2 focus-visible:outline-ring";

export default function PawShield() {
  const [view,setView] = useState<View>("report");
  const [session,setSession] = useState<Session | null>(null);
  const [cloud,setCloud] = useState(false);
  const [dashboard,setDashboard] = useState<Dashboard | null>(null);
  const [tasks,setTasks] = useState<Task[]>([]);
  const [matches,setMatches] = useState<Record<string,Match>>({});
  const [tracking,setTracking] = useState("");
  const [notice,setNotice] = useState("");
  const [busy,setBusy] = useState(false);

  async function run(work: () => Promise<void>) {
    setBusy(true);
    setNotice("");
    try { await work(); }
    catch (error) { setNotice(error instanceof Error ? error.message : "Something went wrong."); }
    finally { setBusy(false); }
  }

  async function load(role: Role, user: Session | null) {
    if (role === "volunteer") {
      setTasks(await api<Task[]>("assignments",role,user));
    } else {
      const [cases,stock,metrics,assigned] = await Promise.all([
        api<Case[]>("cases",role,user), api<Stock[]>("resources",role,user),
        api<Dashboard["metrics"]>("dashboard/metrics",role,user), api<Task[]>("assignments",role,user),
      ]);
      setDashboard({cases: [...cases].sort((a,b)=>b.urgency-a.urgency),stock,metrics,tasks:assigned});
      setMatches({});
    }
    setView(role);
  }

  useEffect(()=>{
    const auth = window.PAWSHIELD_CONFIG?.auth;
    if (!auth) return;
    setCloud(true);
    const query = new URLSearchParams(location.search);
    if (!query.has("code") && !query.has("error")) return;
    void run(async ()=>{
      const result = await finishSignIn(auth,query);
      setSession(result.session);
      if (!result.session.groups.includes(result.role)) throw Error("This account does not have access to that role.");
      await load(result.role,result.session);
    });
  },[]);

  function open(next: View) {
    if (next === "report") { setView(next); setNotice(""); return; }
    void run(async ()=>{
      const auth = window.PAWSHIELD_CONFIG?.auth;
      if (auth && (!session || session.expires <= Date.now())) return signIn(auth,next);
      if (auth && !session?.groups.includes(next)) throw Error("Sign out before choosing another account.");
      await load(next,session);
    });
  }

  function report(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    void run(async ()=>{
      const result = await api<{id:string}>("cases",undefined,null,"POST",{
        species: fields.get("species"), area: fields.get("area"), count:Number(fields.get("count")),
        latitude:Number(fields.get("latitude")), longitude:Number(fields.get("longitude")),
        observations:fields.get("observations"), flags:fields.get("flag") ? [fields.get("flag")] : [],
      });
      setTracking(result.id);
      setNotice("Report saved. Tracking code: " + result.id);
    });
  }

  function track(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void run(async ()=>{
      const result = await api<{status:string}>("cases/"+encodeURIComponent(tracking.trim()));
      setNotice("Current status: " + stateLabel(result.status));
    });
  }

  async function mutate(path: string, role: Role, body?: unknown, method = "POST") {
    await api(path,role,session,method,body);
    await load(role,session);
  }

  function complete(event: FormEvent<HTMLFormElement>, task: Task) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    void run(async ()=>{
      const notes = String(fields.get("notes") ?? "").trim();
      if (!notes) throw Error("Enter delivery notes.");
      const file = fields.get("photo");
      const body: {notes: string; object_key?: string} = {notes};
      if (file instanceof File && file.size) {
        if (file.size > 5*1024*1024) throw Error("Photo must be 5 MB or smaller.");
        const upload = await api<Upload>("uploads/presign","volunteer",session,"POST",{assignment_id:task.id,content_type:file.type});
        const form = new FormData();
        Object.entries(upload.fields).forEach(([key,value])=>form.append(key,value));
        form.append("file",file);
        if (!(await fetch(upload.url,{method:"POST",body:form})).ok) throw Error("Photo upload failed.");
        body.object_key = upload.object_key;
      }
      await mutate("assignments/"+task.id+"/complete","volunteer",body);
    });
  }

  const title = "text-2xl font-semibold tracking-tight";
  const badge = (status: string) => <span className="inline-block rounded-full bg-accent px-3 py-1 text-sm font-semibold capitalize">{stateLabel(status)}</span>;
  const action = (name: string, work: () => Promise<void>, secondary = false) =>
    <Button disabled={busy} variant={secondary ? "outline" : "default"} onClick={()=>void run(work)}>{name}</Button>;

  return <main className="mx-auto max-w-6xl px-4 pb-12 sm:px-8">
    <header className="flex items-center justify-between gap-3 py-5">
      <a href="/" className="font-bold tracking-tight">PawShield AI</a>
      {session ? <div className="flex items-center gap-3"><span className="hidden text-sm sm:inline">{session.username}</span>
        <Button variant="outline" onClick={()=>{const auth=window.PAWSHIELD_CONFIG?.auth;if(auth)signOut(auth);}}>Sign out</Button></div>
        : <span className="text-sm text-muted-foreground">{cloud ? "AWS demo" : "Local demo"} · Jaipur</span>}
    </header>
    <section className="grid gap-6 rounded-3xl bg-[#163b30] p-7 text-white sm:p-12 md:grid-cols-[1.25fr_1fr] md:items-center">
      <div><p className="mb-3 text-sm font-semibold text-accent">ShelterGrid</p>
        <h1 className="max-w-[13ch] font-serif text-4xl leading-[.98] tracking-tight sm:text-6xl">Winter care for street animals</h1>
        <p className="mt-4 max-w-md text-[#dcebe0]">Report an animal in need, match a shelter kit, and follow the delivery through verification.</p></div>
      <iframe className="aspect-[4/3] w-full rounded-xl bg-card" src="/winter-shelter.html" title="Interactive winter shelter" loading="lazy" />
    </section>
    <nav className="my-5 flex flex-wrap gap-2 border-b border-border pb-4" aria-label="Workspaces">
      {(["report","coordinator","volunteer"] as const).map((entry)=>
        <Button key={entry} variant={view===entry?"secondary":"outline"} aria-pressed={view===entry} disabled={busy} onClick={()=>open(entry)}>
          {{report:"Report & track",coordinator:"Coordinator",volunteer:"Volunteer"}[entry]}
        </Button>)}
    </nav>
    <div role="status" className={notice || busy ? "mb-4 break-words rounded-lg bg-[#f5e4bd] p-3" : ""}>{busy ? "Working…" : notice}</div>
    {view==="report" && <div className="grid items-start gap-4 md:grid-cols-[1.7fr_1fr]">
      <Card><h2 className={title}>Report an animal</h2><form onSubmit={report} className="mt-4 grid gap-4">
        <div className="grid grid-cols-2 gap-3">
          <label>Animal<select name="species" className={fieldClass}><option value="dog">Dog</option><option value="cat">Cat</option><option value="other">Other</option></select></label>
          <label>Animal count<Input name="count" type="number" min={1} max={100} defaultValue={1} required /></label>
        </div>
        <label>Approximate area<Input name="area" minLength={2} maxLength={100} placeholder="Neighbourhood or landmark" required /></label>
        <div className="grid grid-cols-2 gap-3">
          <label>Private latitude<Input name="latitude" type="number" min={-90} max={90} step="any" defaultValue="26.918" required /></label>
          <label>Private longitude<Input name="longitude" type="number" min={-180} max={180} step="any" defaultValue="75.805" required /></label>
        </div>
        <label>Observed condition<select name="flag" className={fieldClass}><option value="">Unknown</option><option value="exposed">Exposed to cold</option><option value="wet">Wet</option><option value="no_shelter">No shelter observed</option><option value="needs_human_review">Needs human review</option></select></label>
        <label>Observations<textarea name="observations" maxLength={1000} rows={3} className={fieldClass} /></label>
        <Button type="submit" className="justify-self-start" disabled={busy}>Submit report</Button>
      </form></Card>
      <Card><h2 className={title}>Track a case</h2><form onSubmit={track} className="mt-4 grid gap-4">
        <label>Tracking code<Input name="tracking" value={tracking} onChange={(event)=>setTracking(event.target.value)} required /></label>
        <Button type="submit" variant="outline" className="justify-self-start" disabled={busy}>Check status</Button>
      </form></Card>
    </div>}
    {view==="coordinator" && dashboard && <section className="grid gap-4">
      <h2 className={title}>Coordinator dashboard</h2>
      <div className="grid grid-cols-3 gap-2 sm:gap-4">
        {[[dashboard.metrics.completed,"Verified deliveries"],[dashboard.stock[0]?.available ?? 0,"Kits available"],[dashboard.stock[0]?.reserved ?? 0,"Kits reserved"]].map(([value,label])=>
          <Card key={label} className="p-3"><strong className="block text-2xl">{value}</strong><span className="text-sm text-muted-foreground">{label}</span></Card>)}
      </div>
      {!dashboard.cases.length && <Card>No reports received yet.</Card>}
      {dashboard.cases.map((item)=>{
        const task=dashboard.tasks.find((row)=>row.id===item.offer_id);
        const match=matches[item.id];
        return <Card key={item.id} className="grid gap-3">
          <div className="flex flex-wrap items-center justify-between gap-2"><h3 className="font-semibold">{item.area} · {item.species}</h3>{badge(item.status)}</div>
          <p className="text-sm text-muted-foreground">Priority score {item.urgency}</p>
          {item.observations && <p className="break-words">{item.observations}</p>}
          {task?.notes && <p className="break-words">{task.notes}</p>}
          <div className="flex flex-wrap gap-2">
            {item.status==="new" && <>
              {action("Approve",()=>mutate("cases/"+item.id+"/review","coordinator",{status:"approved"},"PATCH"))}
              {action("Mark duplicate",()=>mutate("cases/"+item.id+"/review","coordinator",{status:"duplicate"},"PATCH"),true)}
              {action("Mark invalid",()=>mutate("cases/"+item.id+"/review","coordinator",{status:"invalid"},"PATCH"),true)}
            </>}
            {item.status==="approved" && action("Preview allocation",async()=>{
              const result=await api<Match>("matches/preview","coordinator",session,"POST",{case_id:item.id});
              setMatches((current)=>({...current,[item.id]:result}));
            })}
            {!cloud && item.status==="offered" && action("Replace expired offer",()=>mutate("assignments","coordinator",{case_id:item.id}),true)}
            {task?.object_key && action("Get evidence photo",async()=>{
              const {url}=await api<{url:string}>("evidence/"+task.id+"/download","coordinator",session);
              location.assign(url);
            },true)}
            {task && item.status==="pending_verification" && action("Verify delivery",()=>mutate("assignments/"+task.id+"/verify","coordinator"))}
            {task && ["offered","accepted","pending_verification"].includes(item.status) && action("Cancel assignment",()=>mutate("assignments/"+task.id+"/cancel","coordinator"),true)}
          </div>
          {match && <section className="grid gap-3 border-t border-border pt-3">
            <h4 className="font-semibold">ShelterGrid matches</h4>
            {!match.ranked.length && <p>No feasible matches for this case.</p>}
            {match.ranked.map((candidate)=><div key={candidate.resource_id+" "+candidate.volunteer_id} className="grid gap-2 rounded-xl bg-[#eef4e5] p-4">
              <strong>{candidate.resource_id} · {Math.round(candidate.score*100)}/100</strong>
              <p className="break-all text-sm">{candidate.volunteer_id} · {candidate.distance_km} km · {candidate.quantity} units</p>
              <details><summary className="cursor-pointer">Score breakdown</summary>
                {Object.entries(candidate.components).map(([key,value])=><p key={key} className="capitalize">{key} {Math.round(value*100)}%</p>)}
                {candidate.notes?.map((note)=><p key={note}>{note}</p>)}
              </details>
              <div>{action("Offer this match",()=>mutate("assignments","coordinator",{case_id:item.id,resource_id:candidate.resource_id,volunteer_id:candidate.volunteer_id}))}</div>
            </div>)}
            {!!match.rejected.length && <details><summary className="cursor-pointer">{match.rejected.length} ineligible pairings</summary>
              {match.rejected.map((candidate)=><p key={candidate.resource_id+" "+candidate.volunteer_id}>{candidate.resource_id} / {candidate.volunteer_id} · {candidate.reasons.join(", ")}</p>)}
            </details>}
          </section>}
        </Card>;
      })}
    </section>}
    {view==="volunteer" && <section className="grid gap-4">
      <h2 className={title}>My volunteer tasks</h2>
      {!tasks.length && <Card>No assignments yet.</Card>}
      {tasks.map((task)=><Card key={task.id} className="grid gap-3">
        <div className="flex flex-wrap items-center justify-between gap-2"><h3 className="font-semibold">{task.area}</h3>{badge(task.status)}</div>
        {task.status==="offered" && <>
          <p>Offer expires {new Date(task.expires_at*1000).toLocaleString()}</p>
          <div className="flex flex-wrap gap-2">{action("Accept",()=>mutate("assignments/"+task.id+"/accept","volunteer"))}
            {action("Decline",()=>mutate("assignments/"+task.id+"/decline","volunteer"),true)}</div>
        </>}
        {task.status==="accepted" && <form onSubmit={(event)=>complete(event,task)} className="grid gap-3">
          <label>Delivery evidence notes<textarea name="notes" required maxLength={1000} rows={3} className={fieldClass} /></label>
          {cloud && <label>Optional evidence photo<Input type="file" name="photo" accept="image/jpeg,image/png,image/webp" /></label>}
          <Button type="submit" disabled={busy} className="justify-self-start">Submit for verification</Button>
        </form>}
      </Card>)}
    </section>}
  </main>;
}
