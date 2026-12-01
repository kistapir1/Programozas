import { useEffect, useState } from "react";
import { formatDisplayTime, type SavedRouteItem } from "./RouteResultCard";

const API_BASE = "http://localhost:8000";

interface FriendOption {
  id: number;
  username: string;
}

interface ShareRouteModalProps {
  routeItem: SavedRouteItem | null;
  accessToken: string | null;
  onClose: () => void;
}

export default function ShareRouteModal({
  routeItem,
  accessToken,
  onClose,
}: ShareRouteModalProps) {
  const [friends, setFriends] = useState<FriendOption[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [shareStates, setShareStates] = useState<
    Record<number, "sending" | "sent" | "already_shared">
  >({});
  const [shareError, setShareError] = useState<string | null>(null);

  useEffect(() => {
    if (!routeItem) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [routeItem, onClose]);

  useEffect(() => {
    if (!routeItem || !accessToken) return;

    const controller = new AbortController();
    setLoading(true);
    setError(null);
    setShareStates({});
    setShareError(null);

    fetch(`${API_BASE}/api/friends`, {
      headers: { Authorization: `Bearer ${accessToken}` },
      signal: controller.signal,
    })
      .then(async (res) => {
        if (!res.ok) {
          const data = await res.json().catch(() => null);
          throw new Error(
            typeof data?.detail === "string"
              ? data.detail
              : `A barátlista betöltése nem sikerült (HTTP ${res.status}).`
          );
        }
        return res.json();
      })
      .then((data) => {
        const list = Array.isArray(data) ? data : data.friends ?? [];
        setFriends(list);
      })
      .catch((e: unknown) => {
        if (controller.signal.aborted) return;
        setError(e instanceof Error ? e.message : "Ismeretlen hiba történt.");
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      });

    return () => controller.abort();
  }, [routeItem, accessToken]);

  if (!routeItem) return null;

  const handleShareWithFriend = async (friendId: number) => {
    if (!accessToken) return;
    setShareStates((prev) => ({ ...prev, [friendId]: "sending" }));
    setShareError(null);

    try {
      const response = await fetch(
        `${API_BASE}/api/routes/${routeItem.id}/share`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${accessToken}`,
          },
          body: JSON.stringify({ friend_id: friendId }),
        }
      );

      if (response.status === 409) {
        setShareStates((prev) => ({ ...prev, [friendId]: "already_shared" }));
        return;
      }

      if (!response.ok) {
        const data = await response.json().catch(() => null);
        throw new Error(
          typeof data?.detail === "string"
            ? data.detail
            : `Az útvonal megosztása nem sikerült (HTTP ${response.status}).`
        );
      }

      setShareStates((prev) => ({ ...prev, [friendId]: "sent" }));
    } catch (e: unknown) {
      setShareStates((prev) => {
        const next = { ...prev };
        delete next[friendId];
        return next;
      });
      setShareError(e instanceof Error ? e.message : "Ismeretlen hiba történt.");
    }
  };

  const snap = routeItem.snapshot;
  const departureTime = formatDisplayTime(snap.departure_time);
  const arrivalTime = formatDisplayTime(snap.arrival_time);

  return (
    <div
      className="share-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="share-modal-title"
      onClick={onClose}
    >
      <div className="share-modal-dialog" onClick={(e) => e.stopPropagation()}>
        <div className="share-modal-header">
          <div>
            <h3 id="share-modal-title" className="share-modal-title">
              📤 Útvonal megosztása
            </h3>
            <p className="share-modal-subtitle">
              <strong>{snap.route_short_name}</strong> · {snap.origin_station} →{" "}
              {snap.destination_station} ({departureTime} → {arrivalTime})
            </p>
          </div>
          <button
            type="button"
            className="share-modal-close-btn"
            onClick={onClose}
          >
            Bezárás
          </button>
        </div>

        <div className="share-modal-body">
          {shareError && (
            <p className="share-modal-error" role="alert">
              ⚠️ {shareError}
            </p>
          )}

          {loading ? (
            <p className="share-modal-empty">⏳ Barátok betöltése…</p>
          ) : error ? (
            <p className="share-modal-error" role="alert">
              ⚠️ {error}
            </p>
          ) : friends.length === 0 ? (
            <p className="share-modal-empty">
              Még nincsenek barátaid, akikkel megoszthatnád az útvonalat.
            </p>
          ) : (
            <ul className="share-friends-list">
              {friends.map((friend) => {
                const state = shareStates[friend.id];
                const isDone = state === "sent" || state === "already_shared";
                return (
                  <li key={friend.id} className="share-friend-item">
                    <span className="share-friend-name">👤 {friend.username}</span>
                    <button
                      type="button"
                      className={`share-friend-send-btn ${isDone ? "done" : ""}`}
                      disabled={state !== undefined}
                      onClick={() => void handleShareWithFriend(friend.id)}
                    >
                      {state === "sending"
                        ? "Küldés…"
                        : state === "sent"
                          ? "✓ Megosztva"
                          : state === "already_shared"
                            ? "Már megosztva"
                            : "Megosztás"}
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}
