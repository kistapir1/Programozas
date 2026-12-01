import type { SavedRouteItem } from "../components/RouteResultCard";

const DB_NAME = "menetrend_offline_db";
const DB_VERSION = 1;
const STORE_NAME = "user_routes";

export interface CachedUserRoutes {
  userId: number;
  username: string;
  saved: SavedRouteItem[];
  shared: SavedRouteItem[];
  updatedAt: string;
}

function openRoutesDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    if (typeof indexedDB === "undefined") {
      reject(new Error("IndexedDB nem érhető el ebben a környezetben."));
      return;
    }

    const request = indexedDB.open(DB_NAME, DB_VERSION);

    request.onupgradeneeded = () => {
      const db = request.result;
      if (!db.objectStoreNames.contains(STORE_NAME)) {
        const store = db.createObjectStore(STORE_NAME, { keyPath: "userId" });
        store.createIndex("by_username", "username", { unique: false });
      }
    };

    request.onsuccess = () => resolve(request.result);
    request.onerror = () =>
      reject(request.error ?? new Error("IndexedDB megnyitási hiba."));
  });
}

export async function saveCachedUserRoutes(
  record: Omit<CachedUserRoutes, "updatedAt">
): Promise<void> {
  let db: IDBDatabase | null = null;
  try {
    db = await openRoutesDb();
    await new Promise<void>((resolve, reject) => {
      const tx = db!.transaction(STORE_NAME, "readwrite");
      const store = tx.objectStore(STORE_NAME);
      const payload: CachedUserRoutes = {
        ...record,
        updatedAt: new Date().toISOString(),
      };
      store.put(payload);
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error ?? new Error("IndexedDB írási hiba."));
    });
  } catch (err) {
    console.warn("Offline útvonal cache mentése sikertelen:", err);
  } finally {
    db?.close();
  }
}

export async function getCachedUserRoutes(identity: {
  userId?: number | null;
  username?: string | null;
}): Promise<CachedUserRoutes | null> {
  const { userId, username } = identity;
  if (userId == null && !username) return null;

  let db: IDBDatabase | null = null;
  try {
    db = await openRoutesDb();
    return await new Promise<CachedUserRoutes | null>((resolve, reject) => {
      const tx = db!.transaction(STORE_NAME, "readonly");
      const store = tx.objectStore(STORE_NAME);

      const lookupByUsername = () => {
        if (!username) {
          resolve(null);
          return;
        }
        const index = store.index("by_username");
        const req = index.get(username);
        req.onsuccess = () => resolve((req.result as CachedUserRoutes) ?? null);
        req.onerror = () => reject(req.error ?? new Error("IndexedDB olvasási hiba."));
      };

      if (userId != null) {
        const req = store.get(userId);
        req.onsuccess = () => {
          if (req.result) {
            resolve(req.result as CachedUserRoutes);
          } else {
            lookupByUsername();
          }
        };
        req.onerror = () => reject(req.error ?? new Error("IndexedDB olvasási hiba."));
      } else {
        lookupByUsername();
      }
    });
  } catch (err) {
    console.warn("Offline útvonal cache olvasása sikertelen:", err);
    return null;
  } finally {
    db?.close();
  }
}

export function parseJwtUser(
  token: string
): { userId: number; username: string } | null {
  try {
    const parts = token.split(".");
    if (parts.length < 2) return null;
    const base64 = parts[1].replace(/-/g, "+").replace(/_/g, "/");
    const padded = base64.padEnd(base64.length + ((4 - (base64.length % 4)) % 4), "=");
    const binary = atob(padded);
    const bytes = Uint8Array.from(binary, (c) => c.charCodeAt(0));
    const json = new TextDecoder().decode(bytes);
    const payload = JSON.parse(json) as { sub?: string; username?: string };
    const userId = Number(payload.sub);
    if (!Number.isFinite(userId) || !payload.username) return null;
    return { userId, username: payload.username };
  } catch {
    return null;
  }
}
