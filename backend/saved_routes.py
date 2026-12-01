"""
saved_routes.py – Mentett és megosztott útvonalak végpontjai (favorite_routes tábla)
====================================================================================

Végpontok (prefix: /api/routes):
  GET    ""                  – a bejelentkezett felhasználó mentett és vele megosztott útvonalai
  POST   "/save"             – egy útvonal-találat elmentése (snapshot JSONB)
  POST   "/{route_id}/share" – egy mentett útvonal megosztása elfogadott baráttal
  DELETE "/{route_id}"       – saját mentett vagy kapott megosztott útvonal törlése
"""

from __future__ import annotations

import json
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from auth import get_current_user
from database import get_db_connection

router = APIRouter(prefix="/api/routes", tags=["routes"])


class SaveRouteRequest(BaseModel):
    snapshot: dict[str, Any]
    transport_modes: Optional[list[str]] = None
    max_transfers: Optional[int] = None
    label: Optional[str] = Field(default=None, max_length=100)


class ShareRouteRequest(BaseModel):
    friend_id: int


def _snapshot_identity(snapshot: dict[str, Any]) -> tuple[str, str, str, str, str]:
    return (
        str(snapshot.get("route_short_name") or ""),
        str(snapshot.get("origin_station") or ""),
        str(snapshot.get("departure_time") or ""),
        str(snapshot.get("destination_station") or ""),
        str(snapshot.get("arrival_time") or ""),
    )


def _find_duplicate_route(
    cur,
    recipient_user_id: int,
    shared_by_user_id: Optional[int],
    snapshot: dict[str, Any],
) -> Optional[dict]:
    route_short_name, origin_station, departure_time, destination_station, arrival_time = (
        _snapshot_identity(snapshot)
    )
    sharer_clause = (
        "shared_by_user_id IS NULL"
        if shared_by_user_id is None
        else "shared_by_user_id = %s"
    )
    params: list[Any] = [recipient_user_id]
    if shared_by_user_id is not None:
        params.append(shared_by_user_id)
    params.extend(
        [
            route_short_name,
            origin_station,
            departure_time,
            destination_station,
            arrival_time,
        ]
    )
    cur.execute(
        f"""
        SELECT id, shared_by_user_id, label, snapshot, created_at
        FROM favorite_routes
        WHERE user_id = %s
          AND {sharer_clause}
          AND COALESCE(snapshot->>'route_short_name', '') = %s
          AND COALESCE(snapshot->>'origin_station', '') = %s
          AND COALESCE(snapshot->>'departure_time', '') = %s
          AND COALESCE(snapshot->>'destination_station', '') = %s
          AND COALESCE(snapshot->>'arrival_time', '') = %s
        LIMIT 1
        """,
        tuple(params),
    )
    row = cur.fetchone()
    return dict(row) if row else None


def _find_stop_id(cur, stop_name: Optional[str]) -> Optional[str]:
    if not stop_name or not stop_name.strip():
        return None
    cur.execute(
        "SELECT stop_id FROM stops WHERE stop_name = %s LIMIT 1",
        (stop_name.strip(),),
    )
    row = cur.fetchone()
    return row["stop_id"] if row else None


def _serialize_route_row(row: dict) -> dict:
    created_at = row.get("created_at")
    return {
        "id": row["id"],
        "label": row.get("label"),
        "shared_by_user_id": row.get("shared_by_user_id"),
        "shared_by_username": row.get("shared_by_username"),
        "created_at": created_at.isoformat() if created_at else None,
        "snapshot": row["snapshot"],
    }


@router.get("")
def list_user_routes(user: dict = Depends(get_current_user)):
    user_id = user["user_id"]
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    fr.id,
                    fr.shared_by_user_id,
                    sharer.username AS shared_by_username,
                    fr.label,
                    fr.snapshot,
                    fr.created_at
                FROM favorite_routes fr
                LEFT JOIN users sharer ON sharer.user_id = fr.shared_by_user_id
                WHERE fr.user_id = %s
                ORDER BY fr.created_at DESC, fr.id DESC
                """,
                (user_id,),
            )
            rows = [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

    saved = [_serialize_route_row(r) for r in rows if r.get("shared_by_user_id") is None]
    shared = [_serialize_route_row(r) for r in rows if r.get("shared_by_user_id") is not None]
    return {"saved": saved, "shared": shared}


@router.post("/save", status_code=status.HTTP_201_CREATED)
def save_route(body: SaveRouteRequest, user: dict = Depends(get_current_user)):
    user_id = user["user_id"]
    snapshot = body.snapshot
    origin_station = str(snapshot.get("origin_station") or "")
    destination_station = str(snapshot.get("destination_station") or "")

    if not origin_station or not destination_station:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Érvénytelen útvonal-adatok a mentéshez.",
        )

    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            existing = _find_duplicate_route(cur, user_id, None, snapshot)
            if existing:
                return _serialize_route_row(existing)

            origin_stop_id = _find_stop_id(cur, origin_station)
            destination_stop_id = _find_stop_id(cur, destination_station)
            modes_json = (
                json.dumps(body.transport_modes)
                if body.transport_modes is not None
                else None
            )

            cur.execute(
                """
                INSERT INTO favorite_routes (
                    user_id,
                    shared_by_user_id,
                    origin_stop_id,
                    destination_stop_id,
                    transport_modes,
                    max_transfers,
                    label,
                    snapshot
                )
                VALUES (%s, NULL, %s, %s, %s::jsonb, %s, %s, %s::jsonb)
                RETURNING id, shared_by_user_id, label, snapshot, created_at
                """,
                (
                    user_id,
                    origin_stop_id,
                    destination_stop_id,
                    modes_json,
                    body.max_transfers,
                    body.label,
                    json.dumps(snapshot),
                ),
            )
            created = dict(cur.fetchone())
        conn.commit()
        created["shared_by_username"] = None
        return _serialize_route_row(created)
    finally:
        conn.close()


@router.post("/{route_id}/share", status_code=status.HTTP_201_CREATED)
def share_route(
    route_id: int,
    body: ShareRouteRequest,
    user: dict = Depends(get_current_user),
):
    user_id = user["user_id"]
    friend_id = body.friend_id
    if friend_id == user_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Saját magaddal nem oszthatsz meg útvonalat.",
        )

    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    id,
                    origin_stop_id,
                    destination_stop_id,
                    transport_modes,
                    max_transfers,
                    label,
                    snapshot
                FROM favorite_routes
                WHERE id = %s AND user_id = %s AND shared_by_user_id IS NULL
                """,
                (route_id, user_id),
            )
            source = cur.fetchone()
            if not source:
                conn.rollback()
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="A mentett útvonal nem található.",
                )

            cur.execute(
                """
                SELECT 1
                FROM friendships
                WHERE status = 'accepted'
                  AND ((user_id = %s AND friend_id = %s)
                    OR (user_id = %s AND friend_id = %s))
                LIMIT 1
                """,
                (user_id, friend_id, friend_id, user_id),
            )
            if cur.fetchone() is None:
                conn.rollback()
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Csak elfogadott barátokkal oszthatsz meg útvonalat.",
                )

            snapshot = source["snapshot"]
            existing = _find_duplicate_route(cur, friend_id, user_id, snapshot)
            if existing:
                conn.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Ezt az útvonalat már megosztottad ezzel a barátoddal.",
                )

            modes_json = (
                json.dumps(source["transport_modes"])
                if source["transport_modes"] is not None
                else None
            )
            cur.execute(
                """
                INSERT INTO favorite_routes (
                    user_id,
                    shared_by_user_id,
                    origin_stop_id,
                    destination_stop_id,
                    transport_modes,
                    max_transfers,
                    label,
                    snapshot
                )
                VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s, %s::jsonb)
                RETURNING id
                """,
                (
                    friend_id,
                    user_id,
                    source["origin_stop_id"],
                    source["destination_stop_id"],
                    modes_json,
                    source["max_transfers"],
                    source["label"],
                    json.dumps(snapshot),
                ),
            )
            created_id = cur.fetchone()["id"]
        conn.commit()
        return {"message": "Útvonal sikeresen megosztva.", "shared_route_id": created_id}
    finally:
        conn.close()


@router.delete("/{route_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_route(route_id: int, user: dict = Depends(get_current_user)):
    user_id = user["user_id"]
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                DELETE FROM favorite_routes
                WHERE id = %s AND user_id = %s
                """,
                (route_id, user_id),
            )
            if cur.rowcount == 0:
                conn.rollback()
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="A mentett vagy megosztott útvonal nem található.",
                )
        conn.commit()
    finally:
        conn.close()
