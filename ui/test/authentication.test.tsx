import {afterEach, beforeEach, expect, it, vi} from "vitest";
import {cleanup, fireEvent, render, screen, waitFor} from "@testing-library/react";
import {AuthenticationGate} from "../src/AuthenticationGate";
import {AccessSettings} from "../src/AccessSettings";
import {api, ApiError, setCsrfToken} from "../src/api";
import {setUserStorageScope, userStorage} from "../src/authStorage";

beforeEach(()=>{window.localStorage.clear();setUserStorageScope(null);setCsrfToken("");});
afterEach(()=>{cleanup();vi.restoreAllMocks();vi.unstubAllGlobals();});
const identity={issuer:"https://login.example/safari/",sub:"6",email:"owner@example.com",name:"Irshad"};
const tables={Team:[{id:1,Name:"Irshad",Username:"Irshad",Email:"owner@example.com",AuthentikUserId:"6",Role:["L","Admin"],Active:true}],
 SafariRoles:[{id:1,RoleKey:"Admin",Name:"Admin",Enabled:true}],SafariRolePermissions:[],
 SafariApprovalPolicy:[{id:1,PolicyKey:"engineering_change",ApproverRoles:["L","Admin"],ApproverUsers:["L"],AllowSubmitterApproval:true,Enabled:true}]};
const settings={tables,version:"v1",permissions:{"app.read":"View app"}};

it("does not mount the app until an authenticated member is authorized",async()=>{
 const status=vi.spyOn(api,"authenticationStatus").mockResolvedValue({enabled:true,configured:true,authenticated:false,authorized:false});
 render(<AuthenticationGate><p>Private workbench</p></AuthenticationGate>);
 expect(await screen.findByRole("link",{name:"Sign in with Authentik"})).toBeTruthy();
 expect(screen.queryByText("Private workbench")).toBeNull();
 status.mockResolvedValue({enabled:true,configured:true,authenticated:true,authorized:true,identity,name:"Irshad",roles:["Admin"],permissions:["access.manage"],csrfToken:"csrf"});
 fireEvent.click(screen.getByText("Check access again"));
 expect(await screen.findByText("Private workbench")).toBeTruthy();
 expect(screen.getByRole("button",{name:"Users & permissions"})).toBeTruthy();
});

it("isolates accounts and migrates old retry bytes only for the configured owner",()=>{
 window.localStorage.setItem("draft",'{"key":"original","payload":"preserved"}');
 setUserStorageScope({...identity,sub:"7"});
 expect(userStorage.getItem("draft")).toBeNull();
 userStorage.setItem("draft","other user's work");
 setUserStorageScope(identity,true);
 expect(userStorage.getItem("draft")).toBe('{"key":"original","payload":"preserved"}');
 expect(window.localStorage.getItem("draft")).toBeNull();
 setUserStorageScope({...identity,sub:"7"});
 expect(userStorage.getItem("draft")).toBe("other user's work");
});

it("sends the session CSRF token on writes without persisting it",async()=>{
 const fetcher=vi.fn().mockResolvedValue({ok:true,json:async()=>({signedOut:true})});
 vi.stubGlobal("fetch",fetcher);setCsrfToken("session-csrf");await api.signOut();
 expect(fetcher.mock.calls[0][1].headers["X-CSRF-Token"]).toBe("session-csrf");
 expect(window.localStorage.length).toBe(0);
});

it("retains and retries the original access request after an uncertain result",async()=>{
 vi.spyOn(api,"accessSettings").mockResolvedValue(settings);
 const update=vi.spyOn(api,"updateAccessSettings").mockRejectedValueOnce(new Error("Lost response")).mockResolvedValue({...settings,version:"v2"});
 render(<AccessSettings onChanged={()=>{}}/>);
 fireEvent.change(await screen.findByLabelText("Reason for access change"),{target:{value:"Review engineering approval"}});
 fireEvent.click(screen.getByRole("button",{name:"Engineering approval"}));
 fireEvent.click(screen.getByRole("button",{name:"Save approval policy"}));
 expect(await screen.findByRole("button",{name:"Retry original access change"})).toBeTruthy();
 const first=update.mock.calls[0];
 fireEvent.click(screen.getByRole("button",{name:"Retry original access change"}));
 await waitFor(()=>expect(update).toHaveBeenCalledTimes(2));
 expect(update.mock.calls[1]).toEqual(first);
 await waitFor(()=>expect(screen.queryByRole("button",{name:"Retry original access change"})).toBeNull());
});

it("keeps last-admin validation editable for correction",async()=>{
 vi.spyOn(api,"accessSettings").mockResolvedValue(settings);
 vi.spyOn(api,"updateAccessSettings").mockRejectedValue(new ApiError("Cannot remove last Admin",409,"LAST_ADMIN_REQUIRED","safe_to_edit"));
 render(<AccessSettings onChanged={()=>{}}/>);
 fireEvent.change(await screen.findByLabelText("Reason for access change"),{target:{value:"Access review"}});
 fireEvent.click(screen.getByRole("button",{name:"Engineering approval"}));
 fireEvent.click(screen.getByRole("button",{name:"Save approval policy"}));
 expect(await screen.findByRole("alert")).toBeTruthy();
 expect(screen.queryByRole("button",{name:"Retry original access change"})).toBeNull();
});
