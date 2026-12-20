"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import Image from "next/image";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { api, stateLabel, type AccountView, type Case, type Match, type Role, type Session, type Stock, type Task, type Upload, type Volunteer } from "@/lib/api";
import { finishSignIn, readSession, sessionFromToken, signIn, signOut } from "@/lib/auth";

type Dashboard = {cases: Case[]; stock: Stock[]; metrics: {completed: number}; tasks: Task[]; volunteers: Volunteer[]};
type View = "home" | "report" | "track" | "signup" | "signin" | Role;
type Profile = {display_name?: string; location?: [number,number]; contact?: string; share_contact?: boolean; availability?: number; approval?: Volunteer["approval"]};
type ReporterUpdate = {status: string; assignment_status?: string; notes?: string};
type Receipt = {id: string; reporter_access?: string; area: string};
const journey = [
  {title:"Report a case",detail:"Tell us where an animal needs help and what you observed."},
  {title:"Match and assign",detail:"A coordinator reviews the case and chooses a feasible kit and volunteer."},
  {title:"Deliver and verify",detail:"The volunteer submits evidence. A coordinator verifies delivery and closes the case."},
];
function activeTask(task: Task) {
  return (task.status === "offered" && task.expires_at * 1000 > Date.now()) ||
    ["accepted","pending_verification"].includes(task.status);
}
function devicePosition() {
  return new Promise<{latitude: number; longitude: number}>((resolve,reject)=>{
    if (!navigator.geolocation) {reject(Error("Location is unavailable on this device."));return;}
    navigator.geolocation.getCurrentPosition(({coords})=>resolve({
      latitude:Number(coords.latitude.toFixed(5)),longitude:Number(coords.longitude.toFixed(5)),
    }),()=>reject(Error("Location could not be read. You can enter coordinates manually.")),{timeout:10000});
  });
}
const fieldClass = "min-h-11 w-full rounded-lg border border-border bg-white px-3 py-2 focus-visible:outline-2 focus-visible:outline-ring";

export default function PawShield() {
  const [view,setView] = useState<View>("home");
  const [session,setSession] = useState<Session | null>(null);
  const [signInRole,setSignInRole] = useState<AccountView>("volunteer");
  const [cloud,setCloud] = useState(false);
  const [dashboard,setDashboard] = useState<Dashboard | null>(null);
  const [tasks,setTasks] = useState<Task[]>([]);
  const [matches,setMatches] = useState<Record<string,Match>>({});
  const [tracking,setTracking] = useState("");
  const [trackedCase,setTrackedCase] = useState("");
  const [reportUpdate,setReportUpdate] = useState<ReporterUpdate | null>(null);
  const [notice,setNotice] = useState("");
  const [busy,setBusy] = useState(false);

  const receivedSignIn = useRef(false);
  const [signupRole,setSignupRole] = useState<AccountView>("volunteer");
  const [pendingUsername,setPendingUsername] = useState("");
  const [manualConfirmation,setManualConfirmation] = useState(false);
  const [coords,setCoords] = useState({latitude:"",longitude:""});
  const [area,setArea] = useState("");
  const [receipts,setReceipts] = useState<Receipt[]>([]);
  const [contact,setContact] = useState<{name?: string;contact?: string}>({});
  const [profile,setProfile] = useState<Profile>({});
  const [taskTab,setTaskTab] = useState<"ongoing" | "history">("ongoing");

  function remember(receipt: Receipt) {
    const next = [receipt,...receipts.filter((item)=>item.id!==receipt.id)].slice(0,30);
    setReceipts(next);
    try {localStorage.setItem("pawshield-reports",JSON.stringify(next));} catch {}
  }

  function locate(profile = false) {
    void run(async ()=>{
      const position = await devicePosition();
      setCoords({latitude:String(position.latitude),longitude:String(position.longitude)});
      if (!profile && window.PAWSHIELD_CONFIG?.auth) {
        const result = await api<{area:string}>("location/area",undefined,null,"POST",position);
        if (result.area) setArea(result.area);
        else setNotice("Coordinates saved. Enter your area to complete the report.");
      }
    });
  }

  async function uploadPhoto(file: File, path: string, role?: Role, extra: object = {}) {
    if (!["image/jpeg","image/png","image/webp"].includes(file.type) || file.size > 5*1024*1024) {
      throw Error("Choose a JPEG, PNG or WebP photo up to 5 MB.");
    }
    const upload = await api<Upload>(path,role,session,"POST",{...extra,content_type:file.type});
    const form = new FormData();
    Object.entries(upload.fields).forEach(([key,value])=>form.append(key,value));
    form.append("file",file);
    if (!(await fetch(upload.url,{method:"POST",body:form})).ok) throw Error("Photo upload failed.");
    return upload.object_key;
  }

  async function run(work: () => Promise<void>) {
    setBusy(true);
    setNotice("");
    try { await work(); }
    catch (error) { setNotice(error instanceof Error ? error.message : "Something went wrong."); }
    finally { setBusy(false); }
  }

  async function openVolunteer(user: Session | null) {
    if (window.PAWSHIELD_CONFIG?.auth && user) {
      const details = await api<Profile>("volunteers/profile","reporter",user);
      setProfile(details);
      setCoords({latitude:details.location?.[0]?.toString() ?? "",longitude:details.location?.[1]?.toString() ?? ""});
      if (details.approval !== "approved") {setTasks([]);setView("volunteer");return;}
    }
    await load("volunteer",user);
  }

  async function load(role: Role, user: Session | null) {
    if (role === "volunteer") {
      setTasks(await api<Task[]>("assignments",role,user));
    } else {
      const [cases,stock,metrics,assigned,volunteers] = await Promise.all([
        api<Case[]>("cases",role,user), api<Stock[]>("resources",role,user),
        api<Dashboard["metrics"]>("dashboard/metrics",role,user), api<Task[]>("assignments",role,user),
        user ? api<Volunteer[]>("volunteers",role,user) : Promise.resolve([]),
      ]);
      setDashboard({cases: [...cases].sort((a,b)=>b.urgency-a.urgency),stock,metrics,tasks:assigned,volunteers});
      setMatches({});
    }
    setView(role);
  }

  async function enterRole(user: Session, role: AccountView) {
    setSession(user);
    if (user.groups.includes("coordinator")) {
      await load("coordinator",user);
      return;
    }
    await openVolunteer(user);
    if (role === "coordinator") setNotice("Coordinator access is invite-only.");
  }

  function showSignIn(role: AccountView) {
    setSignInRole(role);
    setView("signin");
    setNotice("");
  }

  function submitSignIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    void run(async ()=>{
      const {id_token} = await api<{id_token:string}>("accounts/login",undefined,null,"POST",{
        email:String(fields.get("email") ?? "").trim(),password:fields.get("password"),
      });
      await enterRole(sessionFromToken(id_token),signInRole);
    });
  }

  useEffect(()=>{
    try {setReceipts(JSON.parse(localStorage.getItem("pawshield-reports") || "[]"));} catch {}
    const auth = window.PAWSHIELD_CONFIG?.auth;
    if (!auth) return;
    setCloud(true);
    if (receivedSignIn.current) return;
    receivedSignIn.current = true;
    const query = new URLSearchParams(location.search);
    if (!query.has("code") && !query.has("error")) {
      const stored = readSession();
      if (!stored) return;
      setSession(stored);
      void run(()=>stored.groups.includes("coordinator") ? load("coordinator",stored) : openVolunteer(stored));
      return;
    }
    void run(async ()=>{
      const result = await finishSignIn(auth,query);
      await enterRole(result.session,result.role);
    });
  },[]);

  function open(next: Exclude<View, "signin">) {
    if (next === "report" || next === "home" || next === "track" || next === "signup") { setView(next); setNotice(""); return; }
    void run(async ()=>{
      const auth = window.PAWSHIELD_CONFIG?.auth;
      if (auth && (!session || session.expires <= Date.now())) {showSignIn(next);return;}
      if (next === "volunteer") {await openVolunteer(session);return;}
      if (auth && !session?.groups.includes(next)) {showSignIn(next);return;}
      await load(next,session);
    });
  }

  function account(create = false, role: AccountView = "volunteer") {
    const auth = window.PAWSHIELD_CONFIG?.auth;
    if (!auth) return;
    if (create) {
      setSignupRole(role);
      setPendingUsername("");
      setManualConfirmation(false);
      open("signup");
    } else {
      showSignIn(role);
    }
  }

  function submitAccount(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    void run(async ()=>{
      const result = await api<{confirmed:boolean}>("accounts/signup",undefined,null,"POST",{
        username:fields.get("username"),email:fields.get("email"),password:fields.get("password"),
      });
      if (result.confirmed) {account(false,signupRole);return;}
      setPendingUsername(String(fields.get("username")));
      setNotice("Cognito sent a confirmation code to your email.");
    });
  }

  function confirmAccount(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    void run(async ()=>{
      await api("accounts/confirm",undefined,null,"POST",{
        username:pendingUsername || fields.get("username"),code:fields.get("code"),
      });
      account(false,signupRole);
    });
  }

  function saveProfile(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    void run(async ()=>{
      const result = await api<{verified:boolean}>("volunteers/profile","reporter",session,"PUT",{
        display_name:fields.get("name"),latitude:Number(fields.get("latitude")),longitude:Number(fields.get("longitude")),
        contact:fields.get("contact"),share_contact:fields.has("share"),available:fields.has("available"),
      });
      setProfile({...profile, approval:result.verified ? "approved" : profile.approval === "suspended" ? "suspended" : "pending"});
      setNotice(result.verified ? "Volunteer profile saved." : "Profile saved. Coordinator approval is required before you can receive assignments.");
    });
  }

  function report(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    void run(async ()=>{
      const file = fields.get("photo");
      if (file instanceof File && file.size && (!["image/jpeg","image/png","image/webp"].includes(file.type) || file.size > 5*1024*1024)) throw Error("Choose a JPEG, PNG or WebP photo up to 5 MB.");
      const result = await api<{id:string; reporter_access?:string}>("cases",undefined,null,"POST",{
        species: fields.get("species"), area: fields.get("area"), count:Number(fields.get("count")),
        latitude:Number(fields.get("latitude")), longitude:Number(fields.get("longitude")),
        requested_help:fields.get("requested_help"), observations:fields.get("observations"), flags:fields.get("flag") ? [fields.get("flag")] : [],
      });
      setTracking(result.id);
      setTrackedCase(result.id);
      setReportUpdate({status:"new"});
      setContact({});
      remember({...result,area:String(fields.get("area"))});
      setView("track");
      if (file instanceof File && file.size && result.reporter_access) {
        try {
          const proof = {reporter_access:result.reporter_access};
          const key = await uploadPhoto(file,"cases/"+result.id+"/photo-upload",undefined,proof);
          await api("cases/"+result.id+"/photo",undefined,null,"POST",{...proof,object_key:key});
        } catch {
          setNotice("Report saved. Photo upload failed. Your report is still in tracking.");
          return;
        }
      }
      setNotice("Report saved. Tracking code: " + result.id);
    });
  }

  async function fetchReportUpdate(code: string) {
    const key = "cases/" + encodeURIComponent(code);
    const receipt = receipts.find((item)=>item.id===code);
    if (receipt?.reporter_access) {
      const proof = {reporter_access:receipt.reporter_access};
      const result = await api<ReporterUpdate>(key+"/update",undefined,null,"POST",proof);
      const nextContact = ["accepted","pending_verification"].includes(result.status)
        ? await api<typeof contact>(key+"/contact",undefined,null,"POST",proof)
        : {};
      return {result,contact:nextContact};
    }
    const result = await api<ReporterUpdate>(key);
    return {result,contact:{}};
  }

  useEffect(()=>{
    if (view !== "track" || !trackedCase) return;
    let current = true;
    const timer = window.setInterval(()=>{
      void fetchReportUpdate(trackedCase).then((update)=>{
        if (current) {
          setReportUpdate(update.result);
          setContact(update.contact);
        }
      }).catch(()=>{});
    },15000);
    return ()=>{current = false;window.clearInterval(timer);};
  },[view,trackedCase,receipts]);

  function track(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setTrackedCase("");
    setReportUpdate(null);
    setContact({});
    void run(async ()=>{
      const code = tracking.trim();
      const update = await fetchReportUpdate(code);
      setTrackedCase(code);
      setReportUpdate(update.result);
      setContact(update.contact);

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

  return <main className="mx-auto max-w-[1440px] px-5 pb-12 md:px-12 xl:px-[88px]">
    <header className="site-header">
      {session
        ? <span className="wordmark">PawShield</span>
        : <button type="button" className="wordmark" onClick={()=>open("home")}>PawShield</button>}
      <nav className="landing-nav" aria-label="Main navigation">
        {view==="home" && !session && <a className="hidden sm:inline" href="#how-it-works">How it works</a>}
        {!session && (view==="home" || view==="report" || view==="track") && <button type="button" onClick={()=>open("track")}>Track a case</button>}
        {session && <Button type="button" variant="outline" onClick={()=>{
          const auth=window.PAWSHIELD_CONFIG?.auth;
          if(auth)signOut(auth);
        }}>Sign out<span className="sr-only"> {session.username}</span></Button>}
      </nav>
    </header>
    <div role="status" className={notice || busy ? "mb-4 break-words rounded-lg bg-notice p-3" : ""}>{busy ? "Working…" : notice}</div>
    {view==="home" && !session && <div className="landing-page">
      <section className="landing-stage" aria-labelledby="landing-title">
        <div className="landing-copy">
          <span>Powered by ShelterGrid</span>
          <h1 id="landing-title">Winter care for<br className="hidden xl:block" /> community animals.</h1>
          <p>Report an animal in need. PawShield helps local teams match winter supplies, coordinate volunteers, and verify delivery.</p>
          <Button variant="secondary" className="landing-soft-button" onClick={()=>open("report")}>Report an animal</Button>
        </div>
        <Image className="landing-photo" src="/pawshield-shelter.webp" width={1024} height={1024}
          alt="Illustration of a tan dog resting on a blanket inside a wooden shelter" preload unoptimized />
      </section>
      <section aria-labelledby="role-title">
        <h2 id="role-title" className="landing-heading">How would you like to help?</h2>
        <div className="landing-roles">
          <article className="landing-role">
            <span>Reporter</span><h3>Report and track</h3>
            <p>Send a location and what you observed. Keep the case code to check progress.</p>
            <Button onClick={()=>open("report")}>Report an animal</Button>
            <small>No account needed</small>
          </article>
          <article className="landing-role">
            <span>Volunteer</span><h3>Deliver supplies</h3>
            <p>Set up your profile, accept an assignment, and submit delivery notes or photo evidence.</p>
            <Button variant="secondary" className="landing-soft-button" disabled={busy} onClick={()=>open("volunteer")}>
              Volunteer sign in
            </Button>
            {cloud && !session && <button type="button" className="landing-link" onClick={()=>account(true,"volunteer")}>New volunteer? Create an account</button>}
          </article>
          <article className="landing-role">
            <span>Coordinator</span><h3>Review and assign</h3>
            <p>Review reports, choose a ShelterGrid match, and verify delivery.</p>
            <Button variant="secondary" className="landing-soft-button" disabled={busy} onClick={()=>open("coordinator")}>
              Coordinator sign in
            </Button>
            <small>Invited coordinators only</small>
          </article>
        </div>
      </section>
      <section id="how-it-works" className="landing-journey" aria-labelledby="journey-title">
        <h2 id="journey-title" className="landing-heading">From report to verified delivery</h2>
        <ol>{journey.map((item)=><li key={item.title}>
          <h3>{item.title}</h3><p>{item.detail}</p>
        </li>)}</ol>
      </section>
      <footer className="landing-footer">PawShield · ShelterGrid</footer>
    </div>}
    {(view==="report" || view==="track") && !session && <nav className="workspace-nav" aria-label="Reporter tools">
      {(["report","track"] as const).map((entry)=>
        <Button key={entry} variant={view===entry?"secondary":"outline"} aria-pressed={view===entry} disabled={busy} onClick={()=>open(entry)}>
          {{report:"Report",track:"Tracking"}[entry]}
        </Button>)}
    </nav>}
    {view==="signin" && <Card className="mx-auto max-w-xl">
      <h2 className={title}>{signInRole==="coordinator" ? "Coordinator sign-in" : "Volunteer sign-in"}</h2>
      {signInRole==="coordinator" && <p className="mt-2">Coordinator access is invite-only.</p>}
      <form onSubmit={submitSignIn} className="mt-4 grid gap-4">
        <label>Confirmed email<Input name="email" type="email" autoComplete="username" required /></label>
        <label>Password<Input name="password" type="password" autoComplete="current-password" required /></label>
        <div className="flex flex-wrap gap-2">
          <Button type="submit" disabled={busy}>Sign in with email</Button>
          <Button type="button" variant="outline" disabled={busy} onClick={()=>{
            const auth=window.PAWSHIELD_CONFIG?.auth;
            if(auth) void run(()=>signIn(auth,signInRole));
          }}>Use username or reset password</Button>
        </div>
      </form>
      {signInRole==="volunteer" && <Button type="button" className="mt-4" variant="outline"
        onClick={()=>account(true,"volunteer")}>Create volunteer account</Button>}
    </Card>}
    {view==="signup" && <Card className="mx-auto max-w-xl">
      <h2 className={title}>{pendingUsername || manualConfirmation ? "Confirm your account" : signupRole==="volunteer" ? "Create a volunteer account" : "Create a PawShield account"}</h2>
      {pendingUsername || manualConfirmation
        ? <form onSubmit={confirmAccount} className="mt-4 grid gap-4">
          <label>Username<Input name="username" defaultValue={pendingUsername} readOnly={Boolean(pendingUsername)} required /></label>
          <label>Email confirmation code<Input name="code" autoComplete="one-time-code" inputMode="numeric" pattern="[0-9]{6}" required /></label>
          <div className="flex flex-wrap gap-2"><Button type="submit" disabled={busy}>Confirm and sign in</Button>
            <Button type="button" variant="outline" onClick={()=>account(false,signupRole)}>Already confirmed? Sign in</Button></div>
        </form>
        : <form onSubmit={submitAccount} className="mt-4 grid gap-4">
          <label>Username<Input name="username" minLength={3} maxLength={50} autoComplete="username" required /></label>
          <label>Email<Input name="email" type="email" autoComplete="email" required /></label>
          <label>Password<Input name="password" type="password" minLength={8} autoComplete="new-password" required /></label>
          <p>Use uppercase and lowercase letters, a number, and a symbol.</p>
          <div className="flex flex-wrap gap-2"><Button type="submit" disabled={busy}>Create account and send code</Button>
            <Button type="button" variant="outline" onClick={()=>setManualConfirmation(true)}>Enter a confirmation code</Button>
            <Button type="button" variant="outline" onClick={()=>open("report")}>Continue as guest</Button></div>
        </form>}
    </Card>}
    {view==="report" && <div className="max-w-2xl">
      <Card><h2 className={title}>Report an animal</h2><form onSubmit={report} className="mt-4 grid gap-4">
        <div className="grid grid-cols-2 gap-3">
          <label>Animal<select name="species" className={fieldClass}><option value="dog">Dog</option><option value="cat">Cat</option><option value="other">Other</option></select></label>
          <label>Animal count<Input name="count" type="number" min={1} max={100} defaultValue={1} required /></label>
        </div>
        <label>Approximate area<Input name="area" minLength={2} maxLength={100} placeholder="Neighbourhood or landmark" value={area} onChange={(event)=>setArea(event.target.value)} required /></label>
        <div><Button type="button" variant="outline" disabled={busy} onClick={()=>locate()}>Use my location</Button></div>
        <div className="grid grid-cols-2 gap-3">
          <label>Private latitude<Input name="latitude" type="number" min={-90} max={90} step="any" value={coords.latitude} onChange={(event)=>setCoords({...coords,latitude:event.target.value})} required /></label>
          <label>Private longitude<Input name="longitude" type="number" min={-180} max={180} step="any" value={coords.longitude} onChange={(event)=>setCoords({...coords,longitude:event.target.value})} required /></label>
        </div>
        <label>Observed condition<select name="flag" className={fieldClass}><option value="">Unknown</option><option value="exposed">Exposed to cold</option><option value="wet">Wet</option><option value="no_shelter">No shelter observed</option><option value="needs_human_review">Needs human review</option></select></label>
        <label>Help needed<select name="requested_help" className={fieldClass}><option value="unsure">Not sure</option><option value="shelter_kit">Shelter kit</option><option value="bedding">Bedding</option><option value="food_water">Food or water</option><option value="welfare_check">Welfare check</option></select></label>
        {cloud && <label>Optional report photo<Input type="file" name="photo" accept="image/jpeg,image/png,image/webp" /></label>}
        <label>Observations<textarea name="observations" maxLength={1000} rows={3} className={fieldClass} /></label>
        <Button type="submit" className="justify-self-start" disabled={busy}>Submit report</Button>
      </form></Card>
    </div>}
    {view==="track" && <div className="grid gap-4 md:grid-cols-2">
      <Card><h2 className={title}>Track a case</h2><form onSubmit={track} className="mt-4 grid gap-4">
        <label>Tracking code<Input name="tracking" value={tracking} onChange={(event)=>setTracking(event.target.value)} required /></label>
        <Button type="submit" variant="outline" className="justify-self-start" disabled={busy}>Check status</Button>
      </form>
        {reportUpdate && <div className="mt-4 grid gap-2" aria-live="polite">
          <p><strong>{stateLabel(reportUpdate.status)}</strong></p>
          {reportUpdate.assignment_status && ["declined","cancelled","expired"].includes(reportUpdate.assignment_status) &&
            <p>The last offer was {reportUpdate.assignment_status}. The coordinator can assign another volunteer.</p>}
          {reportUpdate.notes && <p className="break-words"><strong>Delivery update</strong><br/>{reportUpdate.notes}</p>}
        </div>}
        {contact.contact && <p className="mt-4"><strong>{contact.name}</strong><br/><a className="underline" href={(contact.contact.includes("@")?"mailto:":"tel:")+encodeURIComponent(contact.contact)}>{contact.contact}</a></p>}</Card>
      <Card><h2 className={title}>Reports on this device</h2>
        {!receipts.length && <p className="mt-3">Reports you submit appear here.</p>}
        <ul className="mt-3 grid gap-2">{receipts.map((receipt)=><li key={receipt.id}><Button variant="outline" onClick={()=>{setTracking(receipt.id);setTrackedCase("");setReportUpdate(null);setContact({});setNotice("");}}>{receipt.area}</Button></li>)}</ul>
      </Card>
    </div>}
    {view==="coordinator" && dashboard && <section className="grid gap-4">
      <h2 className={title}>Coordinator dashboard</h2>
      <div className="grid grid-cols-3 gap-2 sm:gap-4">
        {[[dashboard.metrics.completed,"Verified deliveries"],[dashboard.stock[0]?.available ?? 0,"Kits available"],[dashboard.stock[0]?.reserved ?? 0,"Kits reserved"]].map(([value,label])=>
          <Card key={label} className="p-3"><strong className="block text-2xl">{value}</strong><span className="text-sm text-muted-foreground">{label}</span></Card>)}
      </div>
      {cloud && <details className="rounded-xl border border-border bg-card p-4">
        <summary className="cursor-pointer font-semibold">Volunteer profiles ({dashboard.volunteers.length})</summary>
        <div className="mt-4 grid gap-3">
          {!dashboard.volunteers.length && <p>No submitted volunteer profiles.</p>}
          {dashboard.volunteers.map((person)=><div key={person.id} className="rounded-lg border border-border p-3">
            <p><strong>{person.display_name || "Volunteer"}</strong> · {person.approval}</p>
            <p className="break-all text-sm">{person.id}</p>
            {person.contact && <p className="break-words text-sm">{person.contact}</p>}
            <p className="text-sm">{person.availability ? "Available" : "Unavailable"}</p>
            {person.approval === "approved"
              ? action("Suspend volunteer",()=>mutate("volunteers/"+person.id+"/review","coordinator",{approval:"suspended"},"PATCH"),true)
              : action("Approve volunteer",()=>mutate("volunteers/"+person.id+"/review","coordinator",{approval:"approved"},"PATCH"))}
          </div>)}
        </div>
      </details>}
      {!dashboard.cases.length && <Card>No reports received yet.</Card>}
      {dashboard.cases.map((item)=>{
        const task=dashboard.tasks.find((row)=>row.id===item.offer_id);
        const match=matches[item.id];
        return <Card key={item.id} className="grid gap-3">
          <div className="flex flex-wrap items-center justify-between gap-2"><h3 className="font-semibold">{item.area} · {item.species}</h3>{badge(item.status)}</div>
          <p className="text-sm text-muted-foreground">Priority score {item.urgency}</p>
          {item.requested_help && item.requested_help!=="unsure" && <p>Requested help: {item.requested_help.replaceAll("_"," ")}</p>}
          {item.observations && <p className="break-words">{item.observations}</p>}
          {task?.volunteer_id && <p className="break-all text-sm">Assigned volunteer: {
            dashboard.volunteers.find((person)=>person.id===task.volunteer_id)?.display_name || task.volunteer_id
          } · {stateLabel(task.status)}</p>}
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
            {Boolean(item.report_photo) && action("View report photo",async()=>{
              const {url}=await api<{url:string}>("cases/"+item.id+"/photo","coordinator",session);
              location.assign(url);
            },true)}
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
            {[...match.ranked].sort((a,b)=>(a.proximity_km ?? a.distance_km)-(b.proximity_km ?? b.distance_km) || b.score-a.score).map((candidate)=><div key={candidate.resource_id+" "+candidate.volunteer_id} className="grid gap-2 rounded-xl bg-match p-4">
              <strong>{candidate.resource_id} · {Math.round(candidate.score*100)}/100</strong>
              <p className="break-all text-sm">{candidate.volunteer_name || candidate.volunteer_id} / {candidate.proximity_km ?? candidate.distance_km} km from report / {candidate.distance_km} km via pickup / {candidate.quantity} units</p>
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
      {cloud && profile.approval === "pending" && <p>Submit your profile for coordinator approval to receive requests.</p>}
      {cloud && profile.approval === "suspended" && <p>Your volunteer access is suspended. Contact the coordinator.</p>}
      {cloud && profile.approval === "approved" && <Button className="justify-self-start" variant="outline"
        disabled={busy} onClick={()=>void run(()=>openVolunteer(session))}>Refresh my requests</Button>}
      {cloud && session && <Card><h3 className="font-semibold">Volunteer profile</h3>
        <form onSubmit={saveProfile} className="mt-3 grid gap-3">
          <label>Name shown on assignments<Input name="name" defaultValue={profile.display_name} required minLength={2} maxLength={80} /></label>
          <label>Optional phone or email<Input name="contact" defaultValue={profile.contact} maxLength={120} /></label>
          <label><input name="share" type="checkbox" defaultChecked={profile.share_contact} /> Share contact with the reporter while my assignment is active</label>
          <label><input name="available" type="checkbox" defaultChecked={profile.availability !== 0} /> Available for assignments</label>
          <div><Button type="button" variant="outline" disabled={busy} onClick={()=>locate(true)}>Use my location</Button></div>
          <div className="grid grid-cols-2 gap-3">
            <label>Private latitude<Input name="latitude" type="number" min={-90} max={90} step="any" value={coords.latitude} onChange={(event)=>setCoords({...coords,latitude:event.target.value})} required /></label>
            <label>Private longitude<Input name="longitude" type="number" min={-180} max={180} step="any" value={coords.longitude} onChange={(event)=>setCoords({...coords,longitude:event.target.value})} required /></label>
          </div>
          <div><Button type="submit" disabled={busy}>Save volunteer profile</Button></div>
        </form>
      </Card>}
      <div className="flex gap-2" aria-label="Task filters">{(["ongoing","history"] as const).map((tab)=><Button key={tab} variant={taskTab===tab?"secondary":"outline"} aria-pressed={taskTab===tab} onClick={()=>setTaskTab(tab)}>{tab==="ongoing"?"Ongoing":"History"}</Button>)}</div>
      {!tasks.some((task)=>activeTask(task)===(taskTab==="ongoing")) && <Card>{taskTab==="ongoing"?"No ongoing assignments.":"No past assignments."}</Card>}
      {tasks.filter((task)=>activeTask(task)===(taskTab==="ongoing")).map((task)=><Card key={task.id} className="grid gap-3">
        <div className="flex flex-wrap items-center justify-between gap-2"><h3 className="font-semibold">{task.area}</h3>{badge(task.status==="offered"&&!activeTask(task)?"expired":task.status)}</div>
        {task.case_id && <p className="break-all text-sm">Request ID: {task.case_id}</p>}
        {task.species && <p>{task.count} {task.species} · {(task.requested_help || "unsure").replaceAll("_"," ")}</p>}
        {task.observations && <p className="break-words">{task.observations}</p>}
        {task.notes && <p className="break-words">Your delivery response: {task.notes}</p>}
        {task.status==="offered" && activeTask(task) && <>
          <p>Offer expires {new Date(task.expires_at*1000).toLocaleString()}</p>
          <div className="flex flex-wrap gap-2">{action("Accept",()=>mutate("assignments/"+task.id+"/accept","volunteer"))}
            {action("Decline",()=>mutate("assignments/"+task.id+"/decline","volunteer"),true)}</div>
        </>}
        {task.location && ["accepted","pending_verification"].includes(task.status) &&
          <p className="text-sm text-muted-foreground">Private delivery coordinates: {task.location.join(", ")}</p>}
        {task.status==="accepted" && <form onSubmit={(event)=>complete(event,task)} className="grid gap-3">
          <label>Delivery evidence notes (shared with the reporter)<textarea name="notes" required maxLength={1000} rows={3} className={fieldClass} /></label>
          {cloud && <label>Optional evidence photo<Input type="file" name="photo" accept="image/jpeg,image/png,image/webp" /></label>}
          <Button type="submit" disabled={busy} className="justify-self-start">Submit for verification</Button>
        </form>}
      </Card>)}
    </section>}
  </main>;
}
