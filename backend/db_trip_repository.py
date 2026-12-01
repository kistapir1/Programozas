"""
db_trip_repository.py – PostgreSQL alapú TripRepository implementáció
GTFS adatbázis (BKK Budapest) lekérdezése.
"""

from __future__ import annotations

from database import get_db_connection
from transfer_graph import TransferGraph


def time_to_seconds(t: str) -> int:
    """Időpont (HH:MM vagy HH:MM:SS) konvertálása másodpercre."""
    if not t:
        return 0
    parts = t.strip().split(":")
    h = int(parts[0])
    m = int(parts[1]) if len(parts) > 1 else 0
    s = int(parts[2]) if len(parts) > 2 else 0
    return h * 3600 + m * 60 + s


def seconds_to_time(sec: int) -> str:
    """Másodperc konvertálása HH:MM:SS formátumra."""
    h = sec // 3600
    rem = sec % 3600
    return f"{h:02d}:{(rem // 60):02d}:{(rem % 60):02d}"


def add_seconds_to_time(t: str, add_sec: int) -> str:
    """Időponthoz másodpercek hozzáadása."""
    return seconds_to_time(time_to_seconds(t) + add_sec)


def get_route_weight(short_name: str, type_name: str) -> float:
    """Gerincvonalak súlyozása átszállópont-választáshoz."""
    if type_name == "Metró":
        return 15.0
    if type_name == "Elővárosi vasút / HÉV":
        return 12.0
    if type_name == "Villamos":
        return 8.0
    if short_name.startswith("9") and len(short_name) >= 3:
        return 0.2
    return 4.0


class DbTripRepository:
    """GTFS adatbázis implementáció a TripRepository protokollhoz."""

    _route_weights_cache: dict[str, float] | None = None
    _stop_name_cache: dict[str, str] = {}
    _shape_cache: dict[str, list[list[float]]] = {}

    def _get_route_weights(self, cur) -> dict[str, float]:
        if DbTripRepository._route_weights_cache is None:
            cur.execute(
                """
                SELECT r.route_id, r.route_short_name, rt.type_name
                FROM routes r JOIN route_types rt ON r.route_type = rt.route_type
                """
            )
            DbTripRepository._route_weights_cache = {
                r["route_id"]: get_route_weight(r["route_short_name"], r["type_name"])
                for r in cur.fetchall()
            }
        return DbTripRepository._route_weights_cache

    def _get_stop_names_batch(self, cur, stop_ids: list[str]) -> dict[str, str]:
        missing = [sid for sid in set(stop_ids) if sid and sid not in DbTripRepository._stop_name_cache]
        if missing:
            cur.execute(
                "SELECT stop_id, stop_name FROM stops WHERE stop_id = ANY(%s)",
                (missing,),
            )
            for r in cur.fetchall():
                if r.get("stop_name"):
                    DbTripRepository._stop_name_cache[r["stop_id"]] = r["stop_name"]
        return {sid: DbTripRepository._stop_name_cache[sid] for sid in set(stop_ids) if sid in DbTripRepository._stop_name_cache}

    def _get_shape_points_batch(self, cur, trip_ids: list[str | int | None]) -> dict[str, list[list[float]]]:
        missing = [str(tid) for tid in trip_ids if tid and str(tid) not in DbTripRepository._shape_cache]
        if missing:
            unique_missing = list(set(missing))
            cur.execute(
                """
                SELECT t.trip_id::text AS trip_id, sh.shape_pt_lat, sh.shape_pt_lon
                FROM trips t JOIN shapes sh ON t.shape_id = sh.shape_id
                WHERE t.trip_id::text = ANY(%s) AND t.shape_id IS NOT NULL
                ORDER BY t.trip_id, sh.shape_pt_sequence ASC
                """,
                (unique_missing,),
            )
            grouped: dict[str, list[list[float]]] = {tid: [] for tid in unique_missing}
            for r in cur.fetchall():
                if r["shape_pt_lat"] is not None and r["shape_pt_lon"] is not None:
                    grouped[r["trip_id"]].append([float(r["shape_pt_lat"]), float(r["shape_pt_lon"])])
            DbTripRepository._shape_cache.update(grouped)
        return {str(tid): DbTripRepository._shape_cache.get(str(tid), []) for tid in trip_ids if tid}

    def _resolve_stop_ids(self, cur, stop_query: str, wheelchair_boarding: bool = False) -> list[str]:
        sql = "SELECT stop_id FROM stops WHERE stop_name ILIKE %s AND (location_type = 0 OR location_type IS NULL)"
        if wheelchair_boarding:
            sql += " AND wheelchair_boarding = 1"
        cur.execute(sql, (f"%{stop_query.strip()}%",))
        return [r["stop_id"] for r in cur.fetchall()]

    def _resolve_stop_ids_by_exact_names(
        self, cur, stop_names: list[str], wheelchair_boarding: bool = False
    ) -> dict[str, list[str]]:
        if not stop_names:
            return {}
        sql = "SELECT stop_name, stop_id FROM stops WHERE stop_name = ANY(%s) AND (location_type = 0 OR location_type IS NULL)"
        if wheelchair_boarding:
            sql += " AND wheelchair_boarding = 1"
        cur.execute(sql, (list(set(stop_names)),))
        mapping: dict[str, list[str]] = {}
        for r in cur.fetchall():
            mapping.setdefault(r["stop_name"], []).append(r["stop_id"])
        return mapping

    def _route_filter_sql(
        self,
        transport_modes: list[str] | None = None,
        bikes_allowed: bool = False,
        wheelchair_accessible: bool = False,
    ) -> tuple[str, list]:
        clause = ""
        params: list = []
        if transport_modes:
            clause += " AND RT.type_name = ANY(%s)"
            params.append(transport_modes)
        if bikes_allowed:
            clause += " AND T.bikes_allowed = 1"
        if wheelchair_accessible:
            clause += " AND T.wheelchair_accessible = 1"
        return clause, params

    def _query_legs_by_stop_ids(
        self,
        cur,
        origin_stop_ids: list[str],
        dest_stop_ids: list[str],
        transport_modes: list[str],
        departure_time_from: str | None = None,
        departure_time_to: str | None = None,
        limit: int = 25,
        bikes_allowed: bool = False,
        wheelchair_accessible: bool = False,
        wheelchair_boarding: bool = False,
        allow_next_day_fallback: bool = True,
        include_shapes: bool = True,
    ) -> list[dict]:
        if not origin_stop_ids or not dest_stop_ids:
            return []

        extra_sql, extra_params = self._route_filter_sql(
            transport_modes, bikes_allowed, wheelchair_accessible
        )
        board_sql = " AND S1.wheelchair_boarding = 1 AND S2.wheelchair_boarding = 1" if wheelchair_boarding else ""

        base_sql = f"""
            SELECT
                MIN(ST1.trip_id) AS trip_id,
                R.route_short_name,
                COALESCE(R.route_desc, R.route_long_name, '') AS route_long_name,
                RT.type_name AS transport_mode,
                A.agency_name AS operator,
                S1.stop_name AS origin_station,
                ST1.departure_time::text AS departure_time,
                S2.stop_name AS destination_station,
                MIN(ST2.arrival_time::text) AS arrival_time,
                COALESCE(MAX(T.bikes_allowed), 0) AS bikes_allowed,
                COALESCE(MAX(T.wheelchair_accessible), 0) AS wheelchair_accessible,
                COALESCE(MAX(S1.wheelchair_boarding), 0) AS wheelchair_boarding,
                MIN(S1.stop_lat) AS origin_lat,
                MIN(S1.stop_lon) AS origin_lon,
                MIN(S2.stop_lat) AS destination_lat,
                MIN(S2.stop_lon) AS destination_lon
            FROM stop_times ST1
            JOIN stop_times ST2 ON ST1.trip_id = ST2.trip_id
            JOIN stops S1 ON ST1.stop_id = S1.stop_id
            JOIN stops S2 ON ST2.stop_id = S2.stop_id
            JOIN trips T ON ST1.trip_id = T.trip_id
            JOIN routes R ON T.route_id = R.route_id
            JOIN route_types RT ON R.route_type = RT.route_type
            JOIN agency A ON R.agency_id = A.agency_id
            WHERE ST1.stop_id = ANY(%s) AND ST2.stop_id = ANY(%s)
              AND ST1.stop_sequence < ST2.stop_sequence
              {extra_sql} {board_sql}
        """
        tail_sql = f"""
            GROUP BY R.route_short_name, R.route_desc, R.route_long_name,
                     RT.type_name, A.agency_name, S1.stop_name, ST1.departure_time, S2.stop_name
            ORDER BY MIN(ST2.arrival_time) ASC, ST1.departure_time ASC
            LIMIT {limit}
        """

        time_sql = ""
        time_params: list = []
        for op, val in ((">=", departure_time_from), ("<=", departure_time_to)):
            if val and val.strip():
                t_val = val.strip() + (":00" if len(val.strip()) == 5 else "")
                time_sql += f" AND ST1.departure_time {op} %s"
                time_params.append(t_val)

        cur.execute(base_sql + time_sql + tail_sql, [origin_stop_ids, dest_stop_ids, *extra_params, *time_params])
        rows = cur.fetchall()
        if not rows and departure_time_from and allow_next_day_fallback:
            cur.execute(base_sql + tail_sql, [origin_stop_ids, dest_stop_ids, *extra_params])
            rows = cur.fetchall()

        shape_map = self._get_shape_points_batch(cur, [r["trip_id"] for r in rows]) if include_shapes and rows else {}
        results: list[dict] = []
        for row in rows:
            item = dict(row)
            for k in ("origin_lat", "origin_lon", "destination_lat", "destination_lon"):
                item[k] = float(item[k]) if item.get(k) is not None else None
            tid_str = str(item["trip_id"]) if item.get("trip_id") is not None else ""
            item["shape_points"] = shape_map.get(tid_str, []) if include_shapes else []
            results.append(item)
        return results

    def find_trips(
        self,
        origin: str,
        destination: str,
        transport_modes: list[str],
        departure_time_from: str | None = None,
        limit: int = 25,
        bikes_allowed: bool = False,
        wheelchair_accessible: bool = False,
        wheelchair_boarding: bool = False,
    ) -> list[dict]:
        """Közvetlen járatok keresése origin és destination között."""
        conn = get_db_connection()
        cur = conn.cursor()
        try:
            origin_ids = self._resolve_stop_ids(cur, origin, wheelchair_boarding)
            dest_ids = self._resolve_stop_ids(cur, destination, wheelchair_boarding)
            return self._query_legs_by_stop_ids(
                cur, origin_ids, dest_ids, transport_modes,
                departure_time_from=departure_time_from, limit=limit,
                bikes_allowed=bikes_allowed, wheelchair_accessible=wheelchair_accessible,
                wheelchair_boarding=wheelchair_boarding,
            )
        finally:
            cur.close()
            conn.close()

    def _get_endpoint_routes_and_stops(
        self,
        cur,
        stop_ids: list[str],
        transport_modes: list[str] | None,
        bikes_allowed: bool,
        wheelchair_accessible: bool,
        wheelchair_boarding: bool,
    ) -> tuple[list[str], list[dict]]:
        extra_sql, extra_params = self._route_filter_sql(transport_modes, bikes_allowed, wheelchair_accessible)
        cur.execute(
            f"""
            SELECT DISTINCT T.route_id
            FROM trips T
            JOIN routes R ON T.route_id = R.route_id
            JOIN route_types RT ON R.route_type = RT.route_type
            JOIN stop_times ST ON T.trip_id = ST.trip_id
            WHERE ST.stop_id = ANY(%s) {extra_sql}
            """,
            [stop_ids, *extra_params],
        )
        route_ids = [r["route_id"] for r in cur.fetchall()]
        if not route_ids:
            return [], []

        board_sql = " AND S.wheelchair_boarding = 1" if wheelchair_boarding else ""
        cur.execute(
            f"""
            SELECT DISTINCT T.route_id, ST.stop_id, S.stop_name
            FROM trips T
            JOIN stop_times ST ON T.trip_id = ST.trip_id
            JOIN stops S ON ST.stop_id = S.stop_id
            WHERE T.route_id = ANY(%s) {board_sql}
            """,
            (route_ids,),
        )
        return route_ids, cur.fetchall()

    def _get_stop_backbone_scores(
        self,
        cur,
        stop_ids: list[str],
        weights: dict[str, float],
        transport_modes: list[str] | None,
        bikes_allowed: bool,
        wheelchair_accessible: bool,
    ) -> dict[str, float]:
        """Megállónként kiszámítja a rajta áthaladó vonalak súlyösszegét (gerincvonalak kiemeléséhez)."""
        if not stop_ids:
            return {}
        extra_sql, extra_params = self._route_filter_sql(transport_modes, bikes_allowed, wheelchair_accessible)
        cur.execute(
            f"""
            SELECT DISTINCT ST.stop_id, T.route_id
            FROM stop_times ST
            JOIN trips T ON ST.trip_id = T.trip_id
            JOIN routes R ON T.route_id = R.route_id
            JOIN route_types RT ON R.route_type = RT.route_type
            WHERE ST.stop_id = ANY(%s) {extra_sql}
            """,
            [list(set(stop_ids)), *extra_params],
        )
        scores: dict[str, float] = {}
        for r in cur.fetchall():
            scores[r["stop_id"]] = scores.get(r["stop_id"], 0.0) + weights.get(r["route_id"], 1.0)
        return scores

    def _find_transfer_hubs_with_cursor(
        self,
        cur,
        origin: str,
        destination: str,
        transport_modes: list[str] | None = None,
        limit: int = 15,
        bikes_allowed: bool = False,
        wheelchair_accessible: bool = False,
        wheelchair_boarding: bool = False,
    ) -> list[dict]:
        tg = TransferGraph.instance()
        weights = self._get_route_weights(cur)
        orig_stops = self._resolve_stop_ids(cur, origin, wheelchair_boarding)
        dest_stops = self._resolve_stop_ids(cur, destination, wheelchair_boarding)
        if not orig_stops or not dest_stops:
            return []

        orig_set, dest_set = set(orig_stops), set(dest_stops)
        r1, o_rows = self._get_endpoint_routes_and_stops(cur, orig_stops, transport_modes, bikes_allowed, wheelchair_accessible, wheelchair_boarding)
        r2, d_rows = self._get_endpoint_routes_and_stops(cur, dest_stops, transport_modes, bikes_allowed, wheelchair_accessible, wheelchair_boarding)
        if not r1 or not r2:
            return []

        o_routes: dict[str, set[str]] = {}
        o_names: dict[str, str] = {}
        for r in o_rows:
            o_names[r["stop_id"]] = r["stop_name"]
            o_routes.setdefault(r["stop_id"], set()).add(r["route_id"])

        d_routes: dict[str, set[str]] = {}
        d_names: dict[str, str] = {}
        for r in d_rows:
            d_names[r["stop_id"]] = r["stop_name"]
            d_routes.setdefault(r["stop_id"], set()).add(r["route_id"])

        hubs: dict[tuple[str, str], dict] = {}
        for sid in set(o_routes) & set(d_routes):
            if sid in orig_set or sid in dest_set:
                continue
            score = sum(weights.get(x, 1.0) for x in o_routes[sid]) * sum(weights.get(x, 1.0) for x in d_routes[sid])
            key = (o_names[sid], o_names[sid])
            if key not in hubs or score > hubs[key]["score"]:
                hubs[key] = {"from_stop_name": o_names[sid], "to_stop_name": o_names[sid], "walk_seconds": 60, "score": score}

        for s_o, r_o in o_routes.items():
            if s_o in orig_set:
                continue
            for s_d, walk_sec in tg.get_transfers(s_o):
                if s_d in d_routes and s_d not in dest_set:
                    score = sum(weights.get(x, 1.0) for x in r_o) * sum(weights.get(x, 1.0) for x in d_routes[s_d])
                    key = (o_names[s_o], d_names[s_d])
                    if key not in hubs or score > hubs[key]["score"]:
                        hubs[key] = {"from_stop_name": o_names[s_o], "to_stop_name": d_names[s_d], "walk_seconds": walk_sec, "score": score}

        return sorted(hubs.values(), key=lambda h: h["score"], reverse=True)[:limit]

    def find_transfer_hubs(
        self,
        origin: str,
        destination: str,
        transport_modes: list[str] | None = None,
        limit: int = 15,
        bikes_allowed: bool = False,
        wheelchair_accessible: bool = False,
        wheelchair_boarding: bool = False,
    ) -> list[dict]:
        conn = get_db_connection()
        cur = conn.cursor()
        try:
            return self._find_transfer_hubs_with_cursor(
                cur, origin, destination, transport_modes, limit,
                bikes_allowed, wheelchair_accessible, wheelchair_boarding,
            )
        finally:
            cur.close()
            conn.close()

    def _find_two_hop_hub_chains(
        self,
        cur,
        origin: str,
        destination: str,
        transport_modes: list[str] | None = None,
        limit: int = 12,
        bikes_allowed: bool = False,
        wheelchair_accessible: bool = False,
        wheelchair_boarding: bool = False,
    ) -> list[tuple[dict, dict]]:
        """2 átszállásos (pl. Busz -> Metró/HÉV/Villamos -> Busz) csomópontláncok keresése."""
        tg = TransferGraph.instance()
        weights = self._get_route_weights(cur)
        orig_stops = self._resolve_stop_ids(cur, origin, wheelchair_boarding)
        dest_stops = self._resolve_stop_ids(cur, destination, wheelchair_boarding)
        if not orig_stops or not dest_stops:
            return []

        excluded = set(orig_stops) | set(dest_stops)
        r1, o_rows = self._get_endpoint_routes_and_stops(cur, orig_stops, transport_modes, bikes_allowed, wheelchair_accessible, wheelchair_boarding)
        r2, d_rows = self._get_endpoint_routes_and_stops(cur, dest_stops, transport_modes, bikes_allowed, wheelchair_accessible, wheelchair_boarding)
        if not r1 or not r2:
            return []

        def collect_side_nodes(rows: list[dict]) -> dict[str, tuple[str, str, int, float]]:
            # stop_id -> (from_stop_name, to_stop_name, walk_seconds, score)
            nodes: dict[str, tuple[str, str, int, float]] = {}
            for r in rows:
                sid = r["stop_id"]
                if sid in excluded:
                    continue
                w = weights.get(r["route_id"], 1.0)
                sname = r["stop_name"]
                prev = nodes.get(sid)
                nodes[sid] = (sname, sname, 60, (prev[3] if prev else 0.0) + w)

            neighbor_ids = [
                nb_sid
                for sid in list(nodes.keys())
                for nb_sid, _ in tg.get_transfers(sid)
                if nb_sid not in excluded
            ]
            nb_names = self._get_stop_names_batch(cur, neighbor_ids)
            for sid, (from_name, _, _, base_w) in list(nodes.items()):
                for nb_sid, walk_sec in tg.get_transfers(sid):
                    if nb_sid in excluded:
                        continue
                    to_name = nb_names.get(nb_sid) or from_name
                    adj_score = base_w * 0.9
                    prev = nodes.get(nb_sid)
                    if prev is None or adj_score > prev[3]:
                        nodes[nb_sid] = (from_name, to_name, walk_sec, adj_score)
            return nodes

        raw_h1 = collect_side_nodes(o_rows)
        raw_h2 = collect_side_nodes(d_rows)
        if not raw_h1 or not raw_h2:
            return []

        bb1 = self._get_stop_backbone_scores(cur, list(raw_h1.keys()), weights, transport_modes, bikes_allowed, wheelchair_accessible)
        bb2 = self._get_stop_backbone_scores(cur, list(raw_h2.keys()), weights, transport_modes, bikes_allowed, wheelchair_accessible)

        ranked_h1 = {
            sid: (fn, tn, ws, sc + bb1.get(sid, 0.0) * 1.5)
            for sid, (fn, tn, ws, sc) in raw_h1.items()
        }
        ranked_h2 = {
            sid: (fn, tn, ws, sc + bb2.get(sid, 0.0) * 1.5)
            for sid, (fn, tn, ws, sc) in raw_h2.items()
        }

        top_h1 = sorted(ranked_h1.items(), key=lambda kv: kv[1][3], reverse=True)[:24]
        top_h2 = sorted(ranked_h2.items(), key=lambda kv: kv[1][3], reverse=True)[:24]

        extra_sql, extra_params = self._route_filter_sql(transport_modes, bikes_allowed, wheelchair_accessible)
        cur.execute(
            f"""
            SELECT DISTINCT ST1.stop_id AS s1, ST2.stop_id AS s2, T.route_id
            FROM stop_times ST1
            JOIN stop_times ST2 ON ST1.trip_id = ST2.trip_id
            JOIN trips T ON ST1.trip_id = T.trip_id
            JOIN routes R ON T.route_id = R.route_id
            JOIN route_types RT ON R.route_type = RT.route_type
            WHERE ST1.stop_id = ANY(%s) AND ST2.stop_id = ANY(%s)
              AND ST1.stop_sequence < ST2.stop_sequence {extra_sql}
            """,
            [[x[0] for x in top_h1], [x[0] for x in top_h2], *extra_params],
        )

        h1_map, h2_map = dict(top_h1), dict(top_h2)
        pairs: dict[tuple[str, str, str, str], tuple[dict, dict, float]] = {}
        for row in cur.fetchall():
            s1, s2, rid = row["s1"], row["s2"], row["route_id"]
            if s1 not in h1_map or s2 not in h2_map:
                continue
            fn1, tn1, w1, sc1 = h1_map[s1]
            fn2, tn2, w2, sc2 = h2_map[s2]
            if tn1.strip().lower() == fn2.strip().lower():
                continue
            mid_weight = weights.get(rid, 1.0)
            # Gerincvonalak (Metró/HÉV/Villamos) előnyben részesítése a középső szakaszon
            backbone_bonus = 2.0 if mid_weight >= 8.0 else 1.0
            total = sc1 * mid_weight * backbone_bonus * sc2
            pair_key = (fn1, tn1, fn2, tn2)
            if pair_key not in pairs or total > pairs[pair_key][2]:
                pairs[pair_key] = (
                    {"from_stop_name": fn1, "to_stop_name": tn1, "walk_seconds": w1, "score": sc1},
                    {"from_stop_name": fn2, "to_stop_name": tn2, "walk_seconds": w2, "score": sc2},
                    total,
                )

        return [(p[0], p[1]) for p in sorted(pairs.values(), key=lambda x: x[2], reverse=True)[:limit]]

    def _build_journey(self, legs: list[dict], walk_seconds: list[int]) -> dict:
        first, last = legs[0], legs[-1]
        operators = list(dict.fromkeys(l.get("operator", "") for l in legs if l.get("operator")))
        formatted_legs = []
        for idx, leg in enumerate(legs):
            entry = {
                "_tid": leg.get("trip_id"),
                "route_short_name": leg["route_short_name"],
                "route_long_name": leg["route_long_name"],
                "transport_mode": leg["transport_mode"],
                "operator": leg["operator"],
                "origin_station": leg["origin_station"],
                "origin_lat": leg.get("origin_lat"),
                "origin_lon": leg.get("origin_lon"),
                "departure_time": leg["departure_time"],
                "destination_station": leg["destination_station"],
                "destination_lat": leg.get("destination_lat"),
                "destination_lon": leg.get("destination_lon"),
                "arrival_time": leg["arrival_time"],
                "bikes_allowed": leg.get("bikes_allowed", 0),
                "wheelchair_accessible": leg.get("wheelchair_accessible", 0),
                "shape_points": leg.get("shape_points", []),
            }
            if idx > 0:
                entry["walk_seconds_before"] = walk_seconds[idx - 1]
                entry["transfer_station"] = legs[idx - 1]["destination_station"]
            formatted_legs.append(entry)

        return {
            "trip_id": first["trip_id"],
            "route_short_name": " → ".join(l["route_short_name"] for l in legs),
            "route_long_name": " / ".join(l["route_long_name"] for l in legs),
            "transport_mode": first["transport_mode"],
            "operator": ", ".join(operators),
            "origin_station": first["origin_station"],
            "departure_time": first["departure_time"],
            "destination_station": last["destination_station"],
            "arrival_time": last["arrival_time"],
            "transfers": len(legs) - 1,
            "bikes_allowed": 1 if all(l.get("bikes_allowed") == 1 for l in legs) else 0,
            "wheelchair_accessible": 1 if all(l.get("wheelchair_accessible") == 1 for l in legs) else 0,
            "legs": formatted_legs,
        }

    def find_transfer_trips(
        self,
        origin: str,
        destination: str,
        transport_modes: list[str],
        departure_time_from: str | None = None,
        max_transfers: int = 2,
        min_transfer_seconds: int = 300,
        bikes_allowed: bool = False,
        wheelchair_accessible: bool = False,
        wheelchair_boarding: bool = False,
    ) -> list[dict]:
        """Gyors, batch SQL-alapú 1..max_transfers átszállásos útvonaltervezés."""
        if max_transfers < 1:
            return []

        conn = get_db_connection()
        cur = conn.cursor()
        try:
            ref_sec = time_to_seconds(departure_time_from) if departure_time_from else 0

            def norm_sec(t_str: str, base_sec: int) -> int:
                s = time_to_seconds(t_str)
                return s + 86400 if (base_sec and s < base_sec) else s

            origin_ids = self._resolve_stop_ids(cur, origin, wheelchair_boarding)
            dest_ids = self._resolve_stop_ids(cur, destination, wheelchair_boarding)
            if not origin_ids or not dest_ids:
                return []

            hubs = self._find_transfer_hubs_with_cursor(
                cur, origin, destination, transport_modes, 12,
                bikes_allowed, wheelchair_accessible, wheelchair_boarding,
            )
            chains = (
                self._find_two_hop_hub_chains(
                    cur, origin, destination, transport_modes, 12,
                    bikes_allowed, wheelchair_accessible, wheelchair_boarding,
                )
                if max_transfers >= 2 else []
            )

            hub_names = [h["from_stop_name"] for h in hubs] + [h["to_stop_name"] for h in hubs]
            for h1, h2 in chains:
                hub_names.extend([h1["from_stop_name"], h1["to_stop_name"], h2["from_stop_name"], h2["to_stop_name"]])
            if not hub_names:
                return []

            stop_map = self._resolve_stop_ids_by_exact_names(cur, hub_names, wheelchair_boarding)
            max_dep_str = seconds_to_time(ref_sec + 4 * 3600) if departure_time_from else None
            found_journeys: list[dict] = []
            seen_combos: set[tuple] = set()

            # 1 átszállásos batch útvonalak
            if hubs:
                h1_from_ids = list({sid for h in hubs for sid in stop_map.get(h["from_stop_name"], [])})
                h1_to_ids = list({sid for h in hubs for sid in stop_map.get(h["to_stop_name"], [])})
                all_l1 = self._query_legs_by_stop_ids(
                    cur, origin_ids, h1_from_ids, transport_modes,
                    departure_time_from=departure_time_from, departure_time_to=max_dep_str,
                    limit=45, bikes_allowed=bikes_allowed, wheelchair_accessible=wheelchair_accessible,
                    wheelchair_boarding=wheelchair_boarding, include_shapes=False,
                )
                l1_by_dest: dict[str, list[dict]] = {}
                for l1 in all_l1:
                    if not departure_time_from or (norm_sec(l1["departure_time"], ref_sec) - ref_sec) <= 4 * 3600:
                        l1_by_dest.setdefault(l1["destination_station"], []).append(l1)

                earliest_l2 = None
                for h in hubs:
                    w = max(h["walk_seconds"], min_transfer_seconds)
                    for l1 in l1_by_dest.get(h["from_stop_name"], [])[:4]:
                        t_s = time_to_seconds(l1["arrival_time"]) + w
                        earliest_l2 = t_s if earliest_l2 is None else min(earliest_l2, t_s)

                if earliest_l2 is not None and h1_to_ids:
                    all_l2 = self._query_legs_by_stop_ids(
                        cur, h1_to_ids, dest_ids, transport_modes,
                        departure_time_from=seconds_to_time(earliest_l2),
                        departure_time_to=seconds_to_time(earliest_l2 + 5 * 3600),
                        limit=60, bikes_allowed=bikes_allowed, wheelchair_accessible=wheelchair_accessible,
                        wheelchair_boarding=wheelchair_boarding, allow_next_day_fallback=False, include_shapes=False,
                    )
                    l2_by_orig: dict[str, list[dict]] = {}
                    for l2 in all_l2:
                        l2_by_orig.setdefault(l2["origin_station"], []).append(l2)

                    for h in hubs:
                        w = max(h["walk_seconds"], min_transfer_seconds)
                        for l1 in l1_by_dest.get(h["from_stop_name"], [])[:4]:
                            l1_arr = norm_sec(l1["arrival_time"], norm_sec(l1["departure_time"], ref_sec))
                            matched = 0
                            for l2 in l2_by_orig.get(h["to_stop_name"], []):
                                if l1.get("trip_id") == l2.get("trip_id"):
                                    continue
                                l2_dep = norm_sec(l2["departure_time"], l1_arr)
                                if l2_dep < l1_arr + w or (l2_dep - l1_arr) > 90 * 60:
                                    continue
                                key = (l1["route_short_name"], l1["departure_time"], l2["route_short_name"], l2["departure_time"])
                                if key not in seen_combos:
                                    seen_combos.add(key)
                                    found_journeys.append(self._build_journey([l1, l2], [w]))
                                    matched += 1
                                    if matched >= 2:
                                        break

            # 2 átszállásos batch útvonalak
            if max_transfers >= 2 and chains:
                h1_f = list({sid for h1, _ in chains for sid in stop_map.get(h1["from_stop_name"], [])})
                h1_t = list({sid for h1, _ in chains for sid in stop_map.get(h1["to_stop_name"], [])})
                h2_f = list({sid for _, h2 in chains for sid in stop_map.get(h2["from_stop_name"], [])})
                h2_t = list({sid for _, h2 in chains for sid in stop_map.get(h2["to_stop_name"], [])})

                l1_2h = self._query_legs_by_stop_ids(
                    cur, origin_ids, h1_f, transport_modes,
                    departure_time_from=departure_time_from, departure_time_to=max_dep_str,
                    limit=45, bikes_allowed=bikes_allowed, wheelchair_accessible=wheelchair_accessible,
                    wheelchair_boarding=wheelchair_boarding, include_shapes=False,
                )
                l1_2h_map: dict[str, list[dict]] = {}
                for l1 in l1_2h:
                    l1_2h_map.setdefault(l1["destination_station"], []).append(l1)

                earliest_mid = None
                for h1, _ in chains:
                    w1 = max(h1["walk_seconds"], min_transfer_seconds)
                    for l1 in l1_2h_map.get(h1["from_stop_name"], [])[:4]:
                        t_s = time_to_seconds(l1["arrival_time"]) + w1
                        earliest_mid = t_s if earliest_mid is None else min(earliest_mid, t_s)

                if earliest_mid is not None and h1_t and h2_f:
                    mid_all = self._query_legs_by_stop_ids(
                        cur, h1_t, h2_f, transport_modes,
                        departure_time_from=seconds_to_time(earliest_mid),
                        departure_time_to=seconds_to_time(earliest_mid + 5 * 3600),
                        limit=60, bikes_allowed=bikes_allowed, wheelchair_accessible=wheelchair_accessible,
                        wheelchair_boarding=wheelchair_boarding, allow_next_day_fallback=False, include_shapes=False,
                    )
                    mid_map: dict[tuple[str, str], list[dict]] = {}
                    for m in mid_all:
                        mid_map.setdefault((m["origin_station"], m["destination_station"]), []).append(m)

                    prefixes = []
                    earliest_l3 = None
                    for h1, h2 in chains:
                        w1 = max(h1["walk_seconds"], min_transfer_seconds)
                        w2 = max(h2["walk_seconds"], min_transfer_seconds)
                        for l1 in l1_2h_map.get(h1["from_stop_name"], [])[:4]:
                            l1_arr = norm_sec(l1["arrival_time"], norm_sec(l1["departure_time"], ref_sec))
                            for m in mid_map.get((h1["to_stop_name"], h2["from_stop_name"]), []):
                                if m.get("trip_id") == l1.get("trip_id"):
                                    continue
                                m_dep = norm_sec(m["departure_time"], l1_arr)
                                if m_dep < l1_arr + w1 or (m_dep - l1_arr) > 75 * 60:
                                    continue
                                prefixes.append((l1, m, w1, w2, h2["to_stop_name"]))
                                t_s = time_to_seconds(m["arrival_time"]) + w2
                                earliest_l3 = t_s if earliest_l3 is None else min(earliest_l3, t_s)
                                break

                    if earliest_l3 is not None and h2_t:
                        l3_all = self._query_legs_by_stop_ids(
                            cur, h2_t, dest_ids, transport_modes,
                            departure_time_from=seconds_to_time(earliest_l3),
                            departure_time_to=seconds_to_time(earliest_l3 + 5 * 3600),
                            limit=60, bikes_allowed=bikes_allowed, wheelchair_accessible=wheelchair_accessible,
                            wheelchair_boarding=wheelchair_boarding, allow_next_day_fallback=False, include_shapes=False,
                        )
                        l3_map: dict[str, list[dict]] = {}
                        for l3 in l3_all:
                            l3_map.setdefault(l3["origin_station"], []).append(l3)

                        for l1, m, w1, w2, h2_to in prefixes:
                            m_arr = norm_sec(m["arrival_time"], norm_sec(m["departure_time"], ref_sec))
                            for l3 in l3_map.get(h2_to, []):
                                if l3.get("trip_id") == m.get("trip_id"):
                                    continue
                                l3_dep = norm_sec(l3["departure_time"], m_arr)
                                if l3_dep < m_arr + w2 or (l3_dep - m_arr) > 75 * 60:
                                    continue
                                key = (
                                    l1["route_short_name"], l1["departure_time"],
                                    m["route_short_name"], m["departure_time"],
                                    l3["route_short_name"], l3["departure_time"],
                                )
                                if key not in seen_combos:
                                    seen_combos.add(key)
                                    found_journeys.append(self._build_journey([l1, m, l3], [w1, w2]))
                                    break

            def rank_key(j: dict) -> tuple[int, int, int]:
                dep_s = norm_sec(j["departure_time"], ref_sec)
                arr_s = norm_sec(j["arrival_time"], dep_s)
                # Kiegyensúlyozott pontozás: korai érkezés + mérsékelt átszállási büntetés (4 perc/átszállás) + menetidő
                return (arr_s + j.get("transfers", 0) * 240, max(0, arr_s - dep_s), j.get("transfers", 0))

            found_journeys.sort(key=rank_key)
            top_journeys = found_journeys[:12]

            trip_ids = [
                leg.get("_tid")
                for j in top_journeys
                for leg in j.get("legs", [])
                if leg.get("_tid") is not None
            ]
            shape_map = self._get_shape_points_batch(cur, trip_ids) if trip_ids else {}
            for j in top_journeys:
                for leg in j.get("legs", []):
                    tid = leg.pop("_tid", None)
                    if tid is not None:
                        leg["shape_points"] = shape_map.get(str(tid), [])
            for j in found_journeys[12:]:
                for leg in j.get("legs", []):
                    leg.pop("_tid", None)

            return top_journeys
        finally:
            cur.close()
            conn.close()