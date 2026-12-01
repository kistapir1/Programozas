import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Sidebar from "./components/Sidebar";
import Navbar from "./components/Navbar";
import AuthPanel, { type AuthResponse } from "./components/AuthPanel";
import Profile from "./components/Profile";
import RouteMapModal from "./components/RouteMapModal";
import RouteResultCard, {
  getRouteKey,
  type SavedRouteItem,
  type ScheduleResult,
} from "./components/RouteResultCard";
import SavedRoutesPanel from "./components/SavedRoutesPanel";
import ShareRouteModal from "./components/ShareRouteModal";
import {
  getCachedUserRoutes,
  parseJwtUser,
  saveCachedUserRoutes,
} from "./utils/offlineRoutesDb";
import "./index.css";

// Az API végpont base URL-je
const API_BASE = "http://localhost:8000";

interface SearchParams {
  origin: string;
  destination: string;
  waypoints: string[];
  transport_modes: string[];
  max_transfers: number;
  min_transfer_time?: number;
  bikes_allowed?: boolean;
  wheelchair_accessible?: boolean;
  wheelchair_boarding?: boolean;
  time_mode: "departure" | "arrival";
  date: string;
  time: string;
}

interface UserSearchHit {
  user_id: number;
  username: string;
}

interface UserSearchResponse {
  results: UserSearchHit[];
}

interface UserRoutesResponse {
  saved: SavedRouteItem[];
  shared: SavedRouteItem[];
}

function App() {
  const [results, setResults] = useState<ScheduleResult[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [searched, setSearched] = useState(false);
  const [showAuth, setShowAuth] = useState(false);
  const [showProfile, setShowProfile] = useState(false);
  const [showSavedRoutes, setShowSavedRoutes] = useState(false);
  const [mapRoute, setMapRoute] = useState<ScheduleResult | null>(null);
  const [shareRouteTarget, setShareRouteTarget] = useState<SavedRouteItem | null>(null);
  const [lastSearchParams, setLastSearchParams] = useState<SearchParams | null>(null);
  const [savedRoutes, setSavedRoutes] = useState<SavedRouteItem[]>([]);
  const [sharedRoutes, setSharedRoutes] = useState<SavedRouteItem[]>([]);
  const [routesLoading, setRoutesLoading] = useState(false);
  const [routesError, setRoutesError] = useState<string | null>(null);
  const [isOnline, setIsOnline] = useState<boolean>(() =>
    typeof navigator !== "undefined" ? navigator.onLine : true
  );
  const [isRoutesOffline, setIsRoutesOffline] = useState(false);
  const [offlineCachedAt, setOfflineCachedAt] = useState<string | null>(null);
  const [savingRouteKeys, setSavingRouteKeys] = useState<Record<string, boolean>>({});
  const [saveRouteError, setSaveRouteError] = useState<string | null>(null);
  const [deletingRouteIds, setDeletingRouteIds] = useState<Record<number, boolean>>({});
  const [accessToken, setAccessToken] = useState<string | null>(() => {
    localStorage.removeItem("access_token");
    return sessionStorage.getItem("access_token");
  });
  const [currentUser, setCurrentUser] = useState<AuthResponse["user"] | null>(() => {
    const token = sessionStorage.getItem("access_token");
    if (!token) return null;
    const jwtUser = parseJwtUser(token);
    return jwtUser ? { user_id: jwtUser.userId, username: jwtUser.username, email: "" } : null;
  });
  const currentUserRef = useRef(currentUser);
  currentUserRef.current = currentUser;

  useEffect(() => {
    const handleOnline = () => setIsOnline(true);
    const handleOffline = () => {
      setIsOnline(false);
      setMapRoute(null);
    };
    window.addEventListener("online", handleOnline);
    window.addEventListener("offline", handleOffline);
    return () => {
      window.removeEventListener("online", handleOnline);
      window.removeEventListener("offline", handleOffline);
    };
  }, []);

  useEffect(() => {
    if (!accessToken || (currentUser && currentUser.email)) return;

    const controller = new AbortController();
    fetch(`${API_BASE}/api/auth/me`, {
      headers: { Authorization: `Bearer ${accessToken}` },
      signal: controller.signal,
    })
      .then((res) => {
        if (res.status === 401 || res.status === 403) {
          throw new Error("UNAUTHORIZED");
        }
        if (!res.ok) {
          throw new Error(`HTTP_${res.status}`);
        }
        return res.json();
      })
      .then((user: AuthResponse["user"]) => {
        setCurrentUser(user);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        if (err instanceof Error && err.message === "UNAUTHORIZED") {
          sessionStorage.removeItem("access_token");
          setAccessToken(null);
          setCurrentUser(null);
          return;
        }
        const jwtUser = parseJwtUser(accessToken);
        if (jwtUser && !currentUser) {
          setCurrentUser({
            user_id: jwtUser.userId,
            username: jwtUser.username,
            email: "",
          });
        }
      });

    return () => controller.abort();
  }, [accessToken, currentUser]);
  const [userSearchQuery, setUserSearchQuery] = useState("");
  const [userSearchResults, setUserSearchResults] = useState<UserSearchHit[]>([]);
  const [userSearchLoading, setUserSearchLoading] = useState(false);
  const [userSearchComplete, setUserSearchComplete] = useState(false);
  const [userSearchError, setUserSearchError] = useState<string | null>(null);
  const [friendRequestStates, setFriendRequestStates] = useState<Record<number, "sending" | "sent">>({});
  const [friendRequestError, setFriendRequestError] = useState<string | null>(null);

  useEffect(() => {
    const query = userSearchQuery.trim();
    if (!accessToken || !query) {
      setUserSearchResults([]);
      setUserSearchLoading(false);
      setUserSearchComplete(false);
      setUserSearchError(null);
      return;
    }

    const controller = new AbortController();
    setUserSearchResults([]);
    setUserSearchLoading(true);
    setUserSearchComplete(false);
    setUserSearchError(null);

    const timeoutId = window.setTimeout(async () => {
      try {
        const searchParams = new URLSearchParams({ q: query });
        const response = await fetch(`${API_BASE}/api/users/search?${searchParams}`, {
          headers: { Authorization: `Bearer ${accessToken}` },
          signal: controller.signal,
        });

        if (!response.ok) {
          throw new Error(
            response.status === 401
              ? "A munkamenet lejárt. Kérjük, jelentkezzen be újra."
              : `A felhasználókeresés nem sikerült (HTTP ${response.status}).`
          );
        }

        const data: UserSearchResponse = await response.json();
        setUserSearchResults(data.results);
        setUserSearchComplete(true);
      } catch (e: unknown) {
        if (controller.signal.aborted) return;
        setUserSearchError(e instanceof Error ? e.message : "Ismeretlen hiba történt.");
      } finally {
        if (!controller.signal.aborted) {
          setUserSearchLoading(false);
        }
      }
    }, 300);

    return () => {
      window.clearTimeout(timeoutId);
      controller.abort();
    };
  }, [accessToken, userSearchQuery]);

  const getRouteCacheIdentity = useCallback((token: string) => {
    const jwtUser = parseJwtUser(token);
    const user = currentUserRef.current;
    return {
      userId: user?.user_id ?? jwtUser?.userId ?? null,
      username: user?.username ?? jwtUser?.username ?? null,
    };
  }, []);

  const persistRoutesToCache = useCallback(
    (token: string, nextSaved: SavedRouteItem[], nextShared: SavedRouteItem[]) => {
      const { userId, username } = getRouteCacheIdentity(token);
      if (userId != null && username) {
        void saveCachedUserRoutes({
          userId,
          username,
          saved: nextSaved,
          shared: nextShared,
        });
      }
    },
    [getRouteCacheIdentity]
  );

  const fetchUserRoutes = useCallback(
    async (token: string) => {
      setRoutesLoading(true);
      setRoutesError(null);

      const loadFromOfflineCache = async () => {
        const identity = getRouteCacheIdentity(token);
        const cached = await getCachedUserRoutes(identity);
        if (cached) {
          setSavedRoutes(cached.saved ?? []);
          setSharedRoutes(cached.shared ?? []);
          setIsRoutesOffline(true);
          setOfflineCachedAt(cached.updatedAt);
          setMapRoute(null);
          setRoutesError(null);
        } else {
          setIsRoutesOffline(true);
          setOfflineCachedAt(null);
          setMapRoute(null);
          setRoutesError(
            "Hálózati hiba történt, és ehhez a fiókhoz még nincs offline gyorsítótárazott útvonal."
          );
        }
      };

      if (typeof navigator !== "undefined" && !navigator.onLine) {
        await loadFromOfflineCache();
        setRoutesLoading(false);
        return;
      }

      try {
        const response = await fetch(`${API_BASE}/api/routes`, {
          headers: { Authorization: `Bearer ${token}` },
        });
        if (response.status === 401 || response.status === 403) {
          sessionStorage.removeItem("access_token");
          setAccessToken(null);
          setCurrentUser(null);
          setSavedRoutes([]);
          setSharedRoutes([]);
          return;
        }
        if (!response.ok) {
          const err = await response.json().catch(() => null);
          throw new Error(
            typeof err?.detail === "string"
              ? err.detail
              : `Nem sikerült betölteni a mentett útvonalakat (HTTP ${response.status}).`
          );
        }
        const data: UserRoutesResponse = await response.json();
        const nextSaved = data.saved ?? [];
        const nextShared = data.shared ?? [];
        setSavedRoutes(nextSaved);
        setSharedRoutes(nextShared);
        setIsRoutesOffline(false);
        setOfflineCachedAt(null);
        persistRoutesToCache(token, nextSaved, nextShared);
      } catch (e: unknown) {
        const isNetworkFailure =
          e instanceof TypeError ||
          (typeof navigator !== "undefined" && !navigator.onLine);
        if (isNetworkFailure) {
          await loadFromOfflineCache();
        } else {
          setRoutesError(e instanceof Error ? e.message : "Ismeretlen hiba történt.");
        }
      } finally {
        setRoutesLoading(false);
      }
    },
    [getRouteCacheIdentity, persistRoutesToCache]
  );

  useEffect(() => {
    if (!accessToken) {
      setSavedRoutes([]);
      setSharedRoutes([]);
      setRoutesError(null);
      setIsRoutesOffline(false);
      setOfflineCachedAt(null);
      return;
    }
    void fetchUserRoutes(accessToken);
  }, [accessToken, isOnline, fetchUserRoutes]);

  const savedRouteKeys = useMemo(
    () => new Set(savedRoutes.map((item) => getRouteKey(item.snapshot))),
    [savedRoutes]
  );

  const handleLoginSuccess = (auth: AuthResponse) => {
    sessionStorage.setItem("access_token", auth.access_token);
    setAccessToken(auth.access_token);
    setCurrentUser(auth.user);
    setFriendRequestStates({});
    setFriendRequestError(null);
    setSaveRouteError(null);
    setShowAuth(false);
  };

  const handleRegisterSuccess = () => {};

  // Kijelentkezés
  const handleLogout = () => {
    sessionStorage.removeItem("access_token");
    localStorage.removeItem("access_token");
    setAccessToken(null);
    setCurrentUser(null);
    setUserSearchQuery("");
    setFriendRequestStates({});
    setFriendRequestError(null);
    setSavedRoutes([]);
    setSharedRoutes([]);
    setSaveRouteError(null);
    setIsRoutesOffline(false);
    setOfflineCachedAt(null);
    setShareRouteTarget(null);
    setShowProfile(false);
    setShowSavedRoutes(false);
  };

  const handleSaveRoute = async (route: ScheduleResult) => {
    if (!accessToken) return;
    const key = getRouteKey(route);
    setSavingRouteKeys((prev) => ({ ...prev, [key]: true }));
    setSaveRouteError(null);

    try {
      const response = await fetch(`${API_BASE}/api/routes/save`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${accessToken}`,
        },
        body: JSON.stringify({
          snapshot: route,
          transport_modes: lastSearchParams?.transport_modes ?? null,
          max_transfers: lastSearchParams?.max_transfers ?? null,
        }),
      });
      if (!response.ok) {
        const data = await response.json().catch(() => null);
        throw new Error(
          typeof data?.detail === "string"
            ? data.detail
            : `Az útvonal mentése nem sikerült (HTTP ${response.status}).`
        );
      }
      const savedItem: SavedRouteItem = await response.json();
      setSavedRoutes((prev) => {
        const nextSaved = prev.some((item) => item.id === savedItem.id)
          ? prev
          : [savedItem, ...prev];
        persistRoutesToCache(accessToken, nextSaved, sharedRoutes);
        return nextSaved;
      });
    } catch (e: unknown) {
      setSaveRouteError(e instanceof Error ? e.message : "Ismeretlen hiba történt.");
    } finally {
      setSavingRouteKeys((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });
    }
  };

  const handleDeleteSavedRoute = async (routeId: number) => {
    if (!accessToken) return;
    setDeletingRouteIds((prev) => ({ ...prev, [routeId]: true }));
    setRoutesError(null);

    try {
      const response = await fetch(`${API_BASE}/api/routes/${routeId}`, {
        method: "DELETE",
        headers: { Authorization: `Bearer ${accessToken}` },
      });
      if (!response.ok) {
        const data = await response.json().catch(() => null);
        throw new Error(
          typeof data?.detail === "string"
            ? data.detail
            : `Az útvonal törlése nem sikerült (HTTP ${response.status}).`
        );
      }
      const nextSaved = savedRoutes.filter((item) => item.id !== routeId);
      const nextShared = sharedRoutes.filter((item) => item.id !== routeId);
      setSavedRoutes(nextSaved);
      setSharedRoutes(nextShared);
      persistRoutesToCache(accessToken, nextSaved, nextShared);
    } catch (e: unknown) {
      setRoutesError(e instanceof Error ? e.message : "Ismeretlen hiba történt.");
    } finally {
      setDeletingRouteIds((prev) => {
        const next = { ...prev };
        delete next[routeId];
        return next;
      });
    }
  };

  const handleSendFriendRequest = async (target: UserSearchHit) => {
    if (!accessToken) return;
    setFriendRequestStates((states) => ({ ...states, [target.user_id]: "sending" }));
    setFriendRequestError(null);

    try {
      const response = await fetch(`${API_BASE}/api/friends/requests/${target.user_id}`, {
        method: "POST",
        headers: { Authorization: `Bearer ${accessToken}` },
      });
      if (!response.ok) {
        const data = await response.json().catch(() => null);
        throw new Error(
          typeof data?.detail === "string"
            ? data.detail
            : `A barátkérelem küldése nem sikerült (HTTP ${response.status}).`
        );
      }
      setFriendRequestStates((states) => ({ ...states, [target.user_id]: "sent" }));
    } catch (e: unknown) {
      setFriendRequestStates((states) => {
        const nextStates = { ...states };
        delete nextStates[target.user_id];
        return nextStates;
      });
      setFriendRequestError(e instanceof Error ? e.message : "Ismeretlen hiba történt.");
    }
  };

  const handleSearch = async (params: SearchParams) => {
    if (!params.origin.trim() || !params.destination.trim()) {
      setError("Kérem adja meg az indulási pontot és a célt!");
      return;
    }

    setLastSearchParams(params);
    setLoading(true);
    setError(null);
    setSaveRouteError(null);
    setSearched(true);

    try {
      const response = await fetch(`${API_BASE}/api/search`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(params),
      });

      if (!response.ok) {
        const err = await response.json();
        throw new Error(err.detail ?? "Szerverhiba történt.");
      }

      const data = await response.json();
      setResults(data.results ?? []);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Ismeretlen hiba.");
      setResults([]);
    } finally {
      setLoading(false);
    }
  };

  return (
    <>
      <Navbar 
        onAuthClick={() => {
          setShowAuth(true);
          setShowProfile(false);
          setShowSavedRoutes(false);
        }}
        isLoggedIn={Boolean(accessToken)}
        onLogout={handleLogout}
        onProfileClick={() => {
          setShowProfile(true);
          setShowAuth(false);
          setShowSavedRoutes(false);
        }}
        onSavedRoutesClick={() => {
          setShowSavedRoutes(true);
          setShowAuth(false);
          setShowProfile(false);
          if (accessToken) {
            void fetchUserRoutes(accessToken);
          }
        }}
        userSearchQuery={userSearchQuery}
        userSearchResults={userSearchResults}
        userSearchLoading={userSearchLoading}
        userSearchComplete={userSearchComplete}
        userSearchError={userSearchError}
        friendRequestStates={friendRequestStates}
        friendRequestError={friendRequestError}
        onSendFriendRequest={handleSendFriendRequest}
        onUserSearch={setUserSearchQuery}
      />
        {showAuth ? (
          <div className="app-shell">
            <AuthPanel 
              onBack={() => setShowAuth(false)} 
              onLogin={handleLoginSuccess}
              onRegister={handleRegisterSuccess}
            />
          </div>
        ): showProfile ? (
          <div className="app-shell">
            <Profile user={currentUser} accessToken={accessToken} onBack={() => setShowProfile(false)} />
          </div>
        ): showSavedRoutes ? (
          <div className="app-shell">
            <SavedRoutesPanel
              savedRoutes={savedRoutes}
              sharedRoutes={sharedRoutes}
              loading={routesLoading}
              error={routesError}
              isOffline={!isOnline || isRoutesOffline}
              offlineCachedAt={offlineCachedAt}
              deletingIds={deletingRouteIds}
              onShareRoute={setShareRouteTarget}
              onDeleteRoute={handleDeleteSavedRoute}
              onOpenMap={isOnline && !isRoutesOffline ? setMapRoute : undefined}
              onBack={() => setShowSavedRoutes(false)}
            />
          </div>
        ):(
      <div className="app-shell">
        {/* ── Bal oldal: keresőpanel ──────────────────────────────────────── */}
        <Sidebar onSearch={handleSearch} />

        {/* ── Jobb oldal: találatok ──────────────────────────────────────── */}
        <main className="main-content">
          {!searched && (
            <div className="placeholder-card">
              <h2>Menetrend eredmények</h2>
              <p>
                Adja meg az indulási pontot és a célt a bal oldali panelen, majd
                kattintson a <strong>Keresés</strong> gombra.
              </p>
            </div>
          )}

          {loading && (
            <div className="placeholder-card">
              <p>⏳ Keresés folyamatban…</p>
            </div>
          )}

          {error && (
            <div className="placeholder-card error-card">
              <p>⚠️ {error}</p>
            </div>
          )}

          {saveRouteError && (
            <div className="placeholder-card error-card">
              <p>⚠️ {saveRouteError}</p>
            </div>
          )}

          {!loading && searched && !error && results.length === 0 && (
            <div className="placeholder-card">
              <h2>Nincs találat</h2>
              <p>Nincs a kritériumoknak megfelelő találat.</p>
            </div>
          )}

          {!loading && results.length > 0 && (
            <div className="results-list">
              <h2 className="results-title">
                {results.length} találat
              </h2>
              {results.map((r, idx) => {
                const routeKey = getRouteKey(r);
                return (
                  <RouteResultCard
                    key={`${routeKey}-${idx}`}
                    route={r}
                    onOpenMap={isOnline && !isRoutesOffline ? setMapRoute : undefined}
                    onSave={accessToken ? handleSaveRoute : undefined}
                    isSaved={savedRouteKeys.has(routeKey)}
                    isSaving={Boolean(savingRouteKeys[routeKey])}
                  />
                );
              })}
            </div>
          )}
        </main>
      </div>
      )}
      <RouteMapModal route={mapRoute} onClose={() => setMapRoute(null)} />
      <ShareRouteModal
        routeItem={shareRouteTarget}
        accessToken={accessToken}
        onClose={() => setShareRouteTarget(null)}
      />
    </>
  );
}

export default App;
