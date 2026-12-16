// Local drafts/retry payloads are scoped to the authenticated identity. Grist
// remains the authority for saved facts. Only the configured original owner
// may recover the pre-authentication local retry records.
let scope = "", migrateLegacy = false;
export function setUserStorageScope(identity: {issuer: string; sub: string} | null, legacyOwner = false) {
  scope = identity ? `safari.user:${encodeURIComponent(`${identity.issuer}|${identity.sub}`)}:` : "";
  migrateLegacy = Boolean(identity && legacyOwner);
}
export const userStorage = {
  getItem(key: string) {
    const current = window.localStorage.getItem(scope + key);
    if (current !== null || !scope || !migrateLegacy) return current;
    const legacy = window.localStorage.getItem(key);
    if (legacy !== null) {
      window.localStorage.setItem(scope + key, legacy);
      window.localStorage.removeItem(key);
    }
    return legacy;
  },
  setItem(key: string, value: string) { window.localStorage.setItem(scope + key, value); },
  removeItem(key: string) { window.localStorage.removeItem(scope + key); },
};
