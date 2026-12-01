import RouteResultCard, {
  type SavedRouteItem,
  type ScheduleResult,
} from "./RouteResultCard";

interface SavedRoutesPanelProps {
  savedRoutes: SavedRouteItem[];
  sharedRoutes: SavedRouteItem[];
  loading: boolean;
  error: string | null;
  isOffline?: boolean;
  offlineCachedAt?: string | null;
  deletingIds: Record<number, boolean>;
  onShareRoute?: (item: SavedRouteItem) => void;
  onDeleteRoute?: (id: number) => void;
  onOpenMap?: (route: ScheduleResult) => void;
  onBack: () => void;
}

function formatOfflineTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return ` (Utolsó szinkron: ${date.toLocaleString("hu-HU")})`;
}

function SavedRoutesPanel({
  savedRoutes,
  sharedRoutes,
  loading,
  error,
  isOffline = false,
  offlineCachedAt = null,
  deletingIds,
  onShareRoute,
  onDeleteRoute,
  onOpenMap,
  onBack,
}: SavedRoutesPanelProps) {
  return (
    <div className="saved-routes-panel">
      <button type="button" className="saved-routes-back-btn" onClick={onBack}>
        ← Vissza
      </button>

      {isOffline && (
        <div className="saved-routes-offline-banner" role="status">
          📡 Offline mód – hálózati hiba miatt a helyben gyorsítótárazott
          útvonalak láthatók{formatOfflineTime(offlineCachedAt)}.
        </div>
      )}

      {error && (
        <div className="placeholder-card error-card saved-routes-error">
          <p>⚠️ {error}</p>
        </div>
      )}

      <div className="saved-routes-split">
        {/* ── Bal oldal: Mentett útvonalak ──────────────────────────────── */}
        <section className="saved-routes-col">
          <h2 className="saved-routes-col-title">⭐ Mentett útvonalak</h2>

          {loading ? (
            <div className="saved-routes-empty">⏳ Betöltés…</div>
          ) : savedRoutes.length === 0 ? (
            <div className="saved-routes-empty">Nincs mentett útvonalad</div>
          ) : (
            <div className="saved-routes-list">
              {savedRoutes.map((item) => (
                <RouteResultCard
                  key={item.id}
                  route={item.snapshot}
                  onOpenMap={isOffline ? undefined : onOpenMap}
                  onShare={
                    !isOffline && onShareRoute ? () => onShareRoute(item) : undefined
                  }
                  onDelete={
                    !isOffline && onDeleteRoute ? () => onDeleteRoute(item.id) : undefined
                  }
                  isDeleting={Boolean(deletingIds[item.id])}
                />
              ))}
            </div>
          )}
        </section>

        <div className="saved-routes-divider" />

        {/* ── Jobb oldal: Megosztott útvonalak ───────────────────────────── */}
        <section className="saved-routes-col">
          <h2 className="saved-routes-col-title">🤝 Megosztott útvonalak</h2>

          {loading ? (
            <div className="saved-routes-empty">⏳ Betöltés…</div>
          ) : sharedRoutes.length === 0 ? (
            <div className="saved-routes-empty">Nincs megosztott útvonalad</div>
          ) : (
            <div className="saved-routes-list">
              {sharedRoutes.map((item) => (
                <RouteResultCard
                  key={item.id}
                  route={item.snapshot}
                  sharedByUsername={item.shared_by_username}
                  onOpenMap={isOffline ? undefined : onOpenMap}
                  onDelete={
                    !isOffline && onDeleteRoute ? () => onDeleteRoute(item.id) : undefined
                  }
                  isDeleting={Boolean(deletingIds[item.id])}
                />
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

export default SavedRoutesPanel;
