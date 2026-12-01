export interface Leg {
  route_short_name: string;
  route_long_name: string;
  transport_mode: string;
  operator: string;
  origin_station: string;
  origin_lat?: number | null;
  origin_lon?: number | null;
  departure_time: string;
  destination_station: string;
  destination_lat?: number | null;
  destination_lon?: number | null;
  arrival_time: string;
  walk_seconds_before?: number;
  transfer_station?: string;
  bikes_allowed?: number;
  wheelchair_accessible?: number;
  shape_points?: [number, number][];
}

export interface ScheduleResult {
  trip_id: number | string;
  route_short_name: string;
  route_long_name: string;
  transport_mode: string;
  operator: string;
  origin_station: string;
  origin_lat?: number | null;
  origin_lon?: number | null;
  departure_time: string;
  destination_station: string;
  destination_lat?: number | null;
  destination_lon?: number | null;
  arrival_time: string;
  transfers?: number;
  walk_seconds_before?: number;
  transfer_station?: string;
  bikes_allowed?: number;
  wheelchair_accessible?: number;
  shape_points?: [number, number][];
  legs?: Leg[];
}

export interface SavedRouteItem {
  id: number;
  label?: string | null;
  shared_by_user_id?: number | null;
  shared_by_username?: string | null;
  created_at?: string | null;
  snapshot: ScheduleResult;
}

// Transport mode → Magyar szöveg + ikon (közvetlenül az adatbázisbeli route_types.type_name szerint)
export const MODE_LABELS: Record<string, { label: string; icon: string }> = {
  "Metró":                 { label: "Metró",     icon: "🚇" },
  "Villamos":              { label: "Villamos",  icon: "🚋" },
  "Busz":                  { label: "Busz",      icon: "🚌" },
  "Trolibusz":             { label: "Trolibusz", icon: "🚎" },
  "Elővárosi vasút / HÉV": { label: "HÉV",       icon: "🚆" },
  "Komp":                  { label: "Komp",      icon: "⛴️" },
  "Vasút":                 { label: "Vasút",     icon: "🚆" },
};

export function formatDisplayTime(time: string): string {
  const match = /^(\d{1,2}):(\d{2})(?::\d{2}(?:\.\d+)?)?$/.exec(time);
  return match ? `${match[1].padStart(2, "0")}:${match[2]}` : time;
}

export function getRouteKey(route: ScheduleResult): string {
  return [
    route.route_short_name,
    route.origin_station,
    route.departure_time,
    route.destination_station,
    route.arrival_time,
  ].join("|");
}

interface RouteResultCardProps {
  route: ScheduleResult;
  onOpenMap?: (route: ScheduleResult) => void;
  onSave?: (route: ScheduleResult) => void;
  isSaved?: boolean;
  isSaving?: boolean;
  onShare?: () => void;
  onDelete?: () => void;
  isDeleting?: boolean;
  sharedByUsername?: string | null;
}

function RouteResultCard({
  route,
  onOpenMap,
  onSave,
  isSaved = false,
  isSaving = false,
  onShare,
  onDelete,
  isDeleting = false,
  sharedByUsername,
}: RouteResultCardProps) {
  const transfersCount = route.transfers ?? (route.legs ? route.legs.length - 1 : 0);
  const legsToRender = route.legs && route.legs.length > 0 ? route.legs : [route];
  const departureTime = formatDisplayTime(route.departure_time);
  const arrivalTime = formatDisplayTime(route.arrival_time);

  return (
    <div className="result-card">
      {sharedByUsername && (
        <div className="shared-route-meta">
          🤝 Megosztotta: <strong>{sharedByUsername}</strong>
        </div>
      )}

      {/* Összesített fejléc (különösen hasznos átszállás esetén) */}
      <div className="result-journey-summary">
        <div className="journey-total-time">
          <span className="journey-time-main">
            {departureTime} → {arrivalTime}
          </span>
          <span className="journey-station-sub">
            {route.origin_station} → {route.destination_station}
          </span>
        </div>

        <div className="journey-badges">
          {route.bikes_allowed === 1 && (
            <span className="accessibility-badge" title="Kerékpárszállítás megengedett">
              🚲
            </span>
          )}
          {route.wheelchair_accessible === 1 && (
            <span className="accessibility-badge" title="Akadálymentes jármű">
              ♿
            </span>
          )}
          <span
            className={`result-transfer-badge ${
              transfersCount === 0 ? "direct" : "transfer"
            }`}
          >
            {transfersCount === 0 ? "Közvetlen" : `${transfersCount} átszállás`}
          </span>
        </div>

        <div className="journey-actions">
          {onSave && (
            <button
              type="button"
              className={`save-route-btn ${isSaved ? "saved" : ""}`}
              onClick={() => onSave(route)}
              disabled={isSaved || isSaving}
              title={isSaved ? "Ez az útvonal már el van mentve" : "Útvonal mentése"}
            >
              {isSaving ? "Mentés…" : isSaved ? "✓ Mentve" : "⭐ Mentés"}
            </button>
          )}

          {onShare && (
            <button
              type="button"
              className="share-route-btn"
              onClick={onShare}
              title="Útvonal megosztása baráttal"
            >
              📤 Megosztás
            </button>
          )}

          {onDelete && (
            <button
              type="button"
              className="delete-route-btn"
              onClick={onDelete}
              disabled={isDeleting}
              title="Útvonal eltávolítása"
              aria-label="Útvonal eltávolítása"
            >
              {isDeleting ? "…" : "🗑️"}
            </button>
          )}

          {onOpenMap && (
            <button
              type="button"
              className="open-map-btn"
              title="Térkép megnyitása"
              aria-label="Térkép megnyitása"
              onClick={() => onOpenMap(route)}
            >
              🗺️
            </button>
          )}
        </div>
      </div>

      {/* Szakaszok (legs) listázása */}
      <div className="result-legs-list">
        {legsToRender.map((leg, legIdx) => {
          const mode = MODE_LABELS[leg.transport_mode] ?? {
            label: leg.transport_mode,
            icon: "🚏",
          };
          const legDepartureTime = formatDisplayTime(leg.departure_time);
          const legArrivalTime = formatDisplayTime(leg.arrival_time);
          return (
            <div key={legIdx} className="result-leg-wrapper">
              {legIdx > 0 && (
                <div className="result-transfer-divider">
                  <span className="transfer-icon">🔄</span>
                  <span className="transfer-text">
                    Átszállás:{" "}
                    <strong>{leg.transfer_station || leg.origin_station}</strong>
                    {leg.walk_seconds_before
                      ? ` (~${Math.round(leg.walk_seconds_before / 60)} perc séta / csatlakozás)`
                      : ""}
                  </span>
                </div>
              )}

              <div className="result-leg-item">
                <div className="result-header">
                  <span className="result-icon">{mode.icon}</span>
                  <span className="result-route-name">{leg.route_short_name}</span>
                  {leg.bikes_allowed === 1 && (
                    <span
                      className="accessibility-icon"
                      title="Kerékpárszállítás megengedett"
                    >
                      🚲
                    </span>
                  )}
                  {leg.wheelchair_accessible === 1 && (
                    <span className="accessibility-icon" title="Akadálymentes jármű">
                      ♿
                    </span>
                  )}
                  <span className="result-mode-badge">{mode.label}</span>
                </div>
                <p className="result-long-name">{leg.route_long_name}</p>
                <div className="result-times">
                  <div className="result-stop">
                    <span className="time">{legDepartureTime}</span>
                    <span className="station">{leg.origin_station}</span>
                  </div>
                  <span className="result-arrow">→</span>
                  <div className="result-stop">
                    <span className="time">{legArrivalTime}</span>
                    <span className="station">{leg.destination_station}</span>
                  </div>
                </div>
                <p className="result-operator">🏢 {leg.operator}</p>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export default RouteResultCard;
