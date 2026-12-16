import { useEffect, useState } from "react";
import { api, ApiError } from "./api";
import { userStorage } from "./authStorage";

const selections = (value: any): any[] => Array.isArray(value) ? value[0] === "L" ? value.slice(1) : value : value ? [value] : [];
type Attempt = { key: string; payload: any };
function restored(): Attempt | null { try { return JSON.parse(userStorage.getItem("safari.access-attempt") || "null"); } catch { return null; } }

export function AccessSettings({ registryUrl, onChanged }: { registryUrl?: string; onChanged: () => void }) {
  const [data, setData] = useState<any>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState<Attempt | null>(() => restored());
  const [tab, setTab] = useState("Team");
  const [editing, setEditing] = useState<any>(null);
  const [role, setRole] = useState("Admin");
  const locked = busy || Boolean(attempt);
  const reload = () => api.accessSettings().then(setData).catch(cause => setError(String(cause)));
  useEffect(() => { void reload(); }, []);
  async function save(table: string, id: number | null, fields: any, original?: Attempt) {
    const saved = original || { key: `access:${crypto.randomUUID()}`, payload: { table, id, fields, version: data.version, reason: reason.trim() } };
    setBusy(true); setAttempt(saved); setError(""); setNotice("");
    userStorage.setItem("safari.access-attempt", JSON.stringify(saved));
    try {
      const result = await api.updateAccessSettings(saved.payload, saved.key);
      setData(result); setEditing(null); setAttempt(null); userStorage.removeItem("safari.access-attempt");
      setNotice("Access change saved in Grist with its audit record. Permissions take effect on subsequent requests."); onChanged();
    } catch (cause) {
      setError(String(cause));
      if (cause instanceof ApiError && cause.retryDisposition === "safe_to_edit") { setAttempt(null); userStorage.removeItem("safari.access-attempt"); }
    } finally { setBusy(false); }
  }
  if (!data) return <main className="access-settings"><h1>Users & permissions</h1><p role="status">{error || "Loading Grist Team and roles…"}</p><button className="button" onClick={() => void reload()}>Reload settings</button></main>;
  const roles = data.tables.SafariRoles;
  return <main className="access-settings"><h1>Users & permissions</h1>
    <p>Authentik manages accounts and sign-in. Team controls membership in Safari; roles and the engineering policy control what each member can do.</p>
    {registryUrl && <a href={registryUrl} target="_blank" rel="noreferrer">Open shared Authentik user registry</a>}
    <div className="access-tabs">{[["Team", "Users"], ["SafariRoles", "Roles"], ["SafariRolePermissions", "Role permissions"], ["SafariApprovalPolicy", "Engineering approval"]].map(([key, label]) => <button className={`button ${tab === key ? "primary" : ""}`} key={key} disabled={locked} onClick={() => { setTab(key); setEditing(null); }}>{label}</button>)}</div>
    {error && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
    {attempt && <p role="status">The saved access request needs confirmation. Keep its original payload and request key. <button className="button" disabled={busy} onClick={() => void save("", null, {}, attempt)}>Retry original access change</button></p>}
    <label>Reason for access change<input value={reason} disabled={locked} onChange={event => setReason(event.target.value)} placeholder="Required for the audit record"/></label>
    {tab === "Team" && <><table><thead><tr><th>Name / audit name</th><th>Email</th><th>Authentik ID</th><th>Roles</th><th>Active</th><th/></tr></thead><tbody>{data.tables.Team.map((row: any) => <tr key={row.id}><td>{row.Name} / {row.Username}</td><td>{row.Email}</td><td>{row.AuthentikUserId}</td><td>{selections(row.Role).join(", ")}</td><td>{row.Active ? "Yes" : "No"}</td><td><button className="button" disabled={locked} onClick={() => setEditing({...row})}>Edit user</button></td></tr>)}</tbody></table>
      <button className="button" disabled={locked} onClick={() => setEditing({Name:"",Username:"",Email:"",AuthentikUserId:"",Role:[],Active:true})}>Add Team user</button>
      {editing && <fieldset disabled={locked}><legend>{editing.id ? "Edit Team user" : "Add existing Authentik user to Team"}</legend>
        {[['Name','Display name'],['Username','Audit name'],['Email','Authentik email'],['AuthentikUserId','Authentik user ID']].map(([key,label]) => <label key={key}>{label}<input value={editing[key] || ""} onChange={event => setEditing((old: any) => ({...old,[key]:event.target.value}))}/></label>)}
        <p>Use the ID and email of the existing shared Authentik account. Safari does not create a separate password or grant access from an email match alone.</p>
        <div className="access-choices">{roles.map((item: any) => <label key={item.RoleKey}><input type="checkbox" checked={selections(editing.Role).includes(item.RoleKey)} onChange={event => setEditing((old: any) => ({...old,Role:event.target.checked ? [...selections(old.Role),item.RoleKey] : selections(old.Role).filter(key => key !== item.RoleKey)}))}/>{item.Name || item.RoleKey}</label>)}</div>
        <label><input type="checkbox" checked={Boolean(editing.Active)} onChange={event => setEditing((old: any) => ({...old,Active:event.target.checked}))}/>Active app membership</label>
        <button className="button primary" disabled={!reason.trim()} onClick={() => { const {id,...fields}=editing; void save(tab,id || null,fields); }}>Save Team user</button>
      </fieldset>}</>}
    {tab === "SafariRoles" && <><table><thead><tr><th>Role key</th><th>Name</th><th>Enabled</th><th/></tr></thead><tbody>{roles.map((row: any) => <tr key={row.id}><td>{row.RoleKey}</td><td>{row.Name}</td><td>{row.Enabled ? "Yes" : "No"}</td><td><button className="button" disabled={locked} onClick={() => setEditing({...row})}>Edit role</button></td></tr>)}</tbody></table>
      <button className="button" disabled={locked} onClick={() => setEditing({RoleKey:"",Name:"",Enabled:true})}>Add role</button>
      {editing && <fieldset disabled={locked}><legend>Role</legend><label>Role key<input readOnly={Boolean(editing.id)} value={editing.RoleKey} onChange={event => setEditing((old: any) => ({...old,RoleKey:event.target.value}))}/></label><label>Name<input value={editing.Name} onChange={event => setEditing((old: any) => ({...old,Name:event.target.value}))}/></label><label><input type="checkbox" checked={Boolean(editing.Enabled)} onChange={event => setEditing((old: any) => ({...old,Enabled:event.target.checked}))}/>Enabled</label><button className="button primary" disabled={!reason.trim()} onClick={() => {const {id,...fields}=editing;void save(tab,id || null,fields);}}>Save role</button></fieldset>}</>}
    {tab === "SafariRolePermissions" && <><label>Role<select value={role} disabled={locked} onChange={event => setRole(event.target.value)}>{roles.map((item: any) => <option key={item.RoleKey}>{item.RoleKey}</option>)}</select></label><p>Each grant is saved separately with the reason above. Removing the last active Admin is blocked.</p><div className="access-grants">{Object.entries(data.permissions).map(([permission,label]) => { const row=data.tables.SafariRolePermissions.find((item: any) => item.RoleKey===role && item.Permission===permission);return <PermissionGrant key={`${data.version}:${role}:${permission}`} label={String(label)} permission={permission} allowed={Boolean(row?.Allowed)} disabled={locked || !reason.trim()} onSave={allowed => void save(tab,row?.id || null,{RoleKey:role,Permission:permission,Allowed:allowed})}/>;})}</div></>}
    {tab === "SafariApprovalPolicy" && <ApprovalPolicy key={data.version} policy={data.tables.SafariApprovalPolicy[0]} roles={roles} team={data.tables.Team} disabled={locked || !reason.trim()} onSave={(fields: any) => void save(tab,data.tables.SafariApprovalPolicy[0].id,fields)}/>}
  </main>;
}

function PermissionGrant({ label, permission, allowed, disabled, onSave }: { label: string; permission: string; allowed: boolean; disabled: boolean; onSave: (value: boolean) => void }) {
  const [selected,setSelected]=useState(allowed);
  return <div><label><input type="checkbox" checked={selected} disabled={disabled} onChange={event=>setSelected(event.target.checked)}/>{label}</label><small>{permission}</small><button className="button" disabled={disabled || selected===allowed} onClick={()=>onSave(selected)}>Save grant</button></div>;
}
function ApprovalPolicy({policy,roles,team,disabled,onSave}:any) {
  const [value,setValue]=useState({...policy,ApproverRoles:selections(policy.ApproverRoles),ApproverUsers:selections(policy.ApproverUsers)});
  const toggle=(field:string,key:any,checked:boolean)=>setValue((old:any)=>({...old,[field]:checked?[...old[field],key]:old[field].filter((item:any)=>item!==key)}));
  return <fieldset disabled={disabled}><legend>Single engineering approval</legend><p>One eligible approver reviews and publishes each Change Request. An approver needs both the approval permission and a matching role or named-user selection below.</p>
    <label><input type="checkbox" checked={Boolean(value.Enabled)} onChange={event=>setValue({...value,Enabled:event.target.checked})}/>Engineering approval enabled</label>
    <h3>Approver roles</h3><div className="access-choices">{roles.map((role:any)=><label key={role.RoleKey}><input type="checkbox" checked={value.ApproverRoles.includes(role.RoleKey)} onChange={event=>toggle('ApproverRoles',role.RoleKey,event.target.checked)}/>{role.Name || role.RoleKey}</label>)}</div>
    <h3>Named approvers</h3><div className="access-choices">{team.map((member:any)=><label key={member.id}><input type="checkbox" checked={value.ApproverUsers.includes(member.id)} onChange={event=>toggle('ApproverUsers',member.id,event.target.checked)}/>{member.Name} · {member.Email}</label>)}</div>
    <label><input type="checkbox" checked={Boolean(value.AllowSubmitterApproval)} onChange={event=>setValue({...value,AllowSubmitterApproval:event.target.checked})}/>Allow the submitter to approve their own change</label>
    <button className="button primary" onClick={()=>{const {id,...fields}=value;onSave(fields);}}>Save approval policy</button>
  </fieldset>;
}
