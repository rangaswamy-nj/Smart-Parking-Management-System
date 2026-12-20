from __future__ import annotations

import math
import os
import secrets
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from flask import Flask, current_app, g, jsonify, render_template, request

from vision import InvalidMedia, VisionUnavailable, scan_image, scan_video


VEHICLE_TYPES = {"bike", "car", "bus"}
HOURLY_RATES = {"bike": 20, "car": 40, "bus": 80}
VIDEO_TYPES = {".avi", ".mkv", ".mov", ".mp4", ".webm"}
IMAGE_TYPES = {".jpg", ".jpeg", ".png", ".webp"}


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SPMS_SECRET_KEY", "local-demo-key-change-before-deployment"),
        DATABASE=os.environ.get(
            "SPMS_DATABASE", str(Path(app.instance_path) / "parking.sqlite3")
        ),
        MAX_CONTENT_LENGTH=64 * 1024 * 1024,
        VEHICLE_MODEL_PATH=os.environ.get(
            "SPMS_VEHICLE_MODEL",
            str(Path(app.root_path) / "yolov8n.pt"),
        ),
        PLATE_MODEL_PATH=os.environ.get(
            "SPMS_PLATE_MODEL",
            str(Path(app.root_path) / "yolov8n.pt"),
        ),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
    )
    if test_config:
        app.config.update(test_config)
    Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)
    init_db(app)

    @app.teardown_appcontext
    def close_db(_error: BaseException | None = None) -> None:
        del _error
        db = g.pop("db", None)
        if db is not None:
            db.close()

    @app.get("/")
    def index() -> Any:
        return render_template("index.html")

    @app.errorhandler(413)
    def upload_too_large(_error: Any) -> Any:
        del _error
        return jsonify(error="Upload is too large. Maximum video size is 64 MB."), 413

    @app.get("/api/dashboard")
    def dashboard() -> Any:
        db = get_db()
        slots = [dict(row) for row in db.execute("SELECT * FROM slots ORDER BY id")]
        active_entries = [
            dict(row)
            for row in db.execute(
                """SELECT stays.*, slots.zone, slots.direction
                   FROM stays JOIN slots ON slots.id = stays.slot_id
                   WHERE stays.status = 'active' ORDER BY stays.started_at DESC"""
            )
        ]
        bookings = [
            dict(row)
            for row in db.execute(
                """SELECT bookings.*, slots.zone, slots.direction
                   FROM bookings JOIN slots ON slots.id = bookings.slot_id
                   WHERE bookings.status IN ('pending_payment', 'reserved', 'checked_in')
                   ORDER BY bookings.starts_at"""
            )
        ]
        history = [
            dict(row)
            for row in db.execute(
                """SELECT id, plate, vehicle_type, slot_id, started_at, ended_at,
                          duration_hours, fee, status, ticket_code
                   FROM stays WHERE status = 'paid'
                   ORDER BY ended_at DESC LIMIT 20"""
            )
        ]
        return jsonify(
            slots=slots,
            active_entries=active_entries,
            bookings=bookings,
            history=history,
            rates=HOURLY_RATES,
            stats={
                "total": len(slots),
                "occupied": sum(slot["status"] == "occupied" for slot in slots),
                "reserved": sum(slot["status"] == "reserved" for slot in slots),
                "available": sum(slot["status"] == "available" for slot in slots),
            },
        )

    @app.get("/api/search")
    def search() -> Any:
        plate = normalize_plate(request.args.get("plate", ""))
        if not plate:
            return jsonify(results=[])
        pattern = f"%{plate}%"
        db = get_db()
        stays = [
            {**dict(row), "record_type": "entry"}
            for row in db.execute(
                """SELECT id, plate, vehicle_type, slot_id, started_at, ended_at,
                          status, ticket_code
                   FROM stays WHERE plate LIKE ? ORDER BY started_at DESC LIMIT 25""",
                (pattern,),
            )
        ]
        bookings = [
            {**dict(row), "record_type": "booking"}
            for row in db.execute(
                """SELECT id, plate, vehicle_type, slot_id, starts_at, hours,
                          status, ticket_code
                   FROM bookings WHERE plate LIKE ? ORDER BY starts_at DESC LIMIT 25""",
                (pattern,),
            )
        ]
        results = sorted(stays + bookings, key=lambda row: row.get("started_at") or row["starts_at"], reverse=True)
        return jsonify(results=results)

    @app.get("/api/recommendation")
    def recommendation() -> Any:
        vehicle_type = request.args.get("vehicle_type", "").lower()
        if vehicle_type not in VEHICLE_TYPES:
            return jsonify(error="Choose bike, car, or bus."), 400
        slot = get_db().execute(
            """SELECT * FROM slots WHERE vehicle_type = ? AND status = 'available'
               ORDER BY id LIMIT 1""",
            (vehicle_type,),
        ).fetchone()
        if slot is None:
            return jsonify(error=f"No {vehicle_type} slots are currently available."), 409
        return jsonify(slot=dict(slot))

    @app.post("/api/entries")
    def create_entry() -> Any:
        payload = request.get_json(silent=True) or {}
        plate = normalize_plate(payload.get("plate", ""))
        vehicle_type = str(payload.get("vehicle_type", "")).lower()
        if not valid_vehicle(vehicle_type, plate):
            return jsonify(error="Enter a valid plate and select bike, car, or bus."), 400

        db = get_db()
        try:
            db.execute("BEGIN IMMEDIATE")
            if has_active_plate_activity(db, plate):
                db.rollback()
                return jsonify(error="This vehicle already has an active entry or booking."), 409
            slot = find_available_slot(db, vehicle_type, payload.get("slot_id"))
            if slot is None:
                db.rollback()
                return jsonify(error=f"No {vehicle_type} slots are currently available."), 409
            started_at = datetime.now().isoformat(timespec="seconds")
            cursor = db.execute(
                """INSERT INTO stays (plate, vehicle_type, slot_id, started_at, status)
                   VALUES (?, ?, ?, ?, 'active')""",
                (plate, vehicle_type, slot["id"], started_at),
            )
            db.execute("UPDATE slots SET status = 'occupied' WHERE id = ?", (slot["id"],))
            db.commit()
        except sqlite3.IntegrityError:
            db.rollback()
            return jsonify(error="This vehicle already has an active parking entry."), 409
        return jsonify(
            entry={
                "id": cursor.lastrowid,
                "plate": plate,
                "vehicle_type": vehicle_type,
                "slot_id": slot["id"],
                "started_at": started_at,
                "zone": slot["zone"],
                "direction": slot["direction"],
            }
        ), 201

    @app.post("/api/arrivals/scan")
    def scan_arrival() -> Any:
        media = request.files.get("media")
        if media is None or not media.filename:
            return jsonify(error="Choose a video or capture a camera frame first."), 400
        suffix = Path(media.filename).suffix.lower()
        if suffix not in IMAGE_TYPES | VIDEO_TYPES:
            return jsonify(error="Upload an MP4, MOV, AVI, MKV, WebM, JPG, PNG, or WebP file."), 400

        try:
            media_bytes = media.read()
            if not media_bytes:
                return jsonify(error="The uploaded file is empty."), 400
            if suffix in IMAGE_TYPES:
                detection = scan_image(
                    media_bytes,
                    app.config["VEHICLE_MODEL_PATH"],
                    app.config["PLATE_MODEL_PATH"],
                )
            else:
                detection = scan_video(
                    media_bytes,
                    suffix,
                    app.config["VEHICLE_MODEL_PATH"],
                    app.config["PLATE_MODEL_PATH"],
                )
        except VisionUnavailable as error:
            return jsonify(error=str(error)), 503
        except InvalidMedia as error:
            return jsonify(error=str(error)), 400

        if detection is None:
            return jsonify(
                error="No readable bike, car, or bus plate was found. Try a clearer view."
            ), 422
        plate = normalize_plate(detection.get("plate", ""))
        vehicle_type = str(detection.get("vehicle_type", "")).lower()
        if not valid_vehicle(vehicle_type, plate):
            return jsonify(
                error="Recognition was inconclusive. Use a clearer view or record the arrival manually."
            ), 422

        arrival, status = register_recognized_arrival(get_db(), plate, vehicle_type)
        if status != 200 and status != 201:
            return jsonify(error=arrival), status
        return jsonify(detection=detection, arrival=arrival), status

    @app.post("/api/bookings")
    def create_booking() -> Any:
        payload = request.get_json(silent=True) or {}
        plate = normalize_plate(payload.get("plate", ""))
        vehicle_type = str(payload.get("vehicle_type", "")).lower()
        if not valid_vehicle(vehicle_type, plate):
            return jsonify(error="Enter a valid plate and select bike, car, or bus."), 400
        try:
            starts_at = datetime.fromisoformat(str(payload.get("starts_at", "")))
            hours = int(payload.get("hours", 1))
        except (TypeError, ValueError):
            return jsonify(error="Choose a valid booking date and duration."), 400
        if starts_at < datetime.now() or starts_at > datetime.now() + timedelta(days=30):
            return jsonify(error="Bookings must start within the next 30 days."), 400
        if hours < 1 or hours > 24:
            return jsonify(error="Booking duration must be from 1 to 24 hours."), 400

        db = get_db()
        try:
            db.execute("BEGIN IMMEDIATE")
            if has_active_plate_activity(db, plate):
                db.rollback()
                return jsonify(error="This vehicle already has an active entry or booking."), 409
            slot = find_available_slot(db, vehicle_type, payload.get("slot_id"))
            if slot is None:
                db.rollback()
                return jsonify(error=f"No {vehicle_type} slots are currently available."), 409
            cursor = db.execute(
                """INSERT INTO bookings
                   (plate, vehicle_type, slot_id, starts_at, hours, amount, status)
                   VALUES (?, ?, ?, ?, ?, ?, 'pending_payment')""",
                (
                    plate,
                    vehicle_type,
                    slot["id"],
                    starts_at.isoformat(timespec="minutes"),
                    hours,
                    hours * HOURLY_RATES[vehicle_type],
                ),
            )
            db.execute("UPDATE slots SET status = 'reserved' WHERE id = ?", (slot["id"],))
            db.commit()
        except sqlite3.IntegrityError:
            db.rollback()
            return jsonify(error="This vehicle already has an active booking."), 409
        return jsonify(
            booking={
                "id": cursor.lastrowid,
                "plate": plate,
                "vehicle_type": vehicle_type,
                "slot_id": slot["id"],
                "starts_at": starts_at.isoformat(timespec="minutes"),
                "hours": hours,
                "amount": hours * HOURLY_RATES[vehicle_type],
                "zone": slot["zone"],
                "direction": slot["direction"],
            }
        ), 201

    @app.post("/api/bookings/<int:booking_id>/pay")
    def pay_booking(booking_id: int) -> Any:
        db = get_db()
        booking = db.execute(
            """SELECT bookings.*, slots.zone, slots.direction
               FROM bookings JOIN slots ON slots.id = bookings.slot_id
               WHERE bookings.id = ?""",
            (booking_id,),
        ).fetchone()
        if booking is None:
            return jsonify(error="Booking not found."), 404
        if booking["status"] != "pending_payment":
            return jsonify(error="This booking is not awaiting payment."), 409
        ticket = ticket_code()
        db.execute(
            "UPDATE bookings SET status = 'reserved', ticket_code = ? WHERE id = ?",
            (ticket, booking_id),
        )
        db.commit()
        return jsonify(ticket=booking_ticket(booking, ticket))

    @app.post("/api/bookings/<int:booking_id>/check-in")
    def check_in_booking(booking_id: int) -> Any:
        db = get_db()
        try:
            db.execute("BEGIN IMMEDIATE")
            booking = db.execute(
                "SELECT * FROM bookings WHERE id = ?", (booking_id,)
            ).fetchone()
            if booking is None:
                db.rollback()
                return jsonify(error="Booking not found."), 404
            if booking["status"] != "reserved":
                db.rollback()
                return jsonify(error="Pay for this booking before check-in."), 409
            if datetime.fromisoformat(booking["starts_at"]) > datetime.now():
                db.rollback()
                return jsonify(error="Check-in opens at the booked start time."), 409
            started_at = datetime.now().isoformat(timespec="seconds")
            cursor = db.execute(
                """INSERT INTO stays
                   (plate, vehicle_type, slot_id, started_at, status, booking_id)
                   VALUES (?, ?, ?, ?, 'active', ?)""",
                (
                    booking["plate"],
                    booking["vehicle_type"],
                    booking["slot_id"],
                    started_at,
                    booking_id,
                ),
            )
            db.execute("UPDATE bookings SET status = 'checked_in' WHERE id = ?", (booking_id,))
            db.execute("UPDATE slots SET status = 'occupied' WHERE id = ?", (booking["slot_id"],))
            db.commit()
        except sqlite3.IntegrityError:
            db.rollback()
            return jsonify(error="This vehicle already has an active entry."), 409
        return jsonify(entry_id=cursor.lastrowid, started_at=started_at)

    @app.post("/api/bookings/<int:booking_id>/cancel")
    def cancel_booking(booking_id: int) -> Any:
        db = get_db()
        db.execute("BEGIN IMMEDIATE")
        booking = db.execute(
            "SELECT * FROM bookings WHERE id = ?", (booking_id,)
        ).fetchone()
        if booking is None:
            db.rollback()
            return jsonify(error="Booking not found."), 404
        if booking["status"] not in {"pending_payment", "reserved"}:
            db.rollback()
            return jsonify(error="This booking can no longer be cancelled."), 409
        db.execute("UPDATE bookings SET status = 'cancelled' WHERE id = ?", (booking_id,))
        db.execute("UPDATE slots SET status = 'available' WHERE id = ?", (booking["slot_id"],))
        db.commit()
        return jsonify(ok=True)

    @app.post("/api/entries/<int:entry_id>/pay")
    def pay_entry(entry_id: int) -> Any:
        db = get_db()
        try:
            db.execute("BEGIN IMMEDIATE")
            entry = db.execute(
                """SELECT stays.*, slots.zone, slots.direction
                   FROM stays JOIN slots ON slots.id = stays.slot_id
                   WHERE stays.id = ?""",
                (entry_id,),
            ).fetchone()
            if entry is None:
                db.rollback()
                return jsonify(error="Parking entry not found."), 404
            if entry["status"] != "active":
                db.rollback()
                return jsonify(error="This parking entry has already been paid."), 409
            ended_at = datetime.now()
            started_at = datetime.fromisoformat(entry["started_at"])
            duration_hours = max(1, math.ceil((ended_at - started_at).total_seconds() / 3600))
            prepaid_hours = 0
            if entry["booking_id"] is not None:
                booking = db.execute(
                    "SELECT hours FROM bookings WHERE id = ?", (entry["booking_id"],)
                ).fetchone()
                if booking is not None:
                    prepaid_hours = booking["hours"]
            billable_hours = max(0, duration_hours - prepaid_hours)
            amount = billable_hours * HOURLY_RATES[entry["vehicle_type"]]
            ticket = ticket_code()
            db.execute(
                """UPDATE stays SET ended_at = ?, duration_hours = ?, fee = ?,
                   status = 'paid', ticket_code = ? WHERE id = ?""",
                (
                    ended_at.isoformat(timespec="seconds"),
                    duration_hours,
                    amount,
                    ticket,
                    entry_id,
                ),
            )
            if entry["booking_id"] is not None:
                db.execute(
                    "UPDATE bookings SET status = 'completed' WHERE id = ?",
                    (entry["booking_id"],),
                )
            db.execute("UPDATE slots SET status = 'available' WHERE id = ?", (entry["slot_id"],))
            db.commit()
        except sqlite3.Error:
            db.rollback()
            raise
        return jsonify(
            ticket={
                "code": ticket,
                "plate": entry["plate"],
                "vehicle_type": entry["vehicle_type"],
                "slot_id": entry["slot_id"],
                "zone": entry["zone"],
                "direction": entry["direction"],
                "duration_hours": duration_hours,
                "prepaid_hours": prepaid_hours,
                "billable_hours": billable_hours,
                "amount": amount,
                "started_at": entry["started_at"],
                "ended_at": ended_at.isoformat(timespec="seconds"),
            }
        )

    return app


def init_db(app: Flask) -> None:
    connection = sqlite3.connect(app.config["DATABASE"])
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS slots (
            id TEXT PRIMARY KEY,
            vehicle_type TEXT NOT NULL CHECK (vehicle_type IN ('bike', 'car', 'bus')),
            zone TEXT NOT NULL,
            direction TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'available'
                CHECK (status IN ('available', 'occupied', 'reserved'))
        );
        CREATE TABLE IF NOT EXISTS stays (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plate TEXT NOT NULL,
            vehicle_type TEXT NOT NULL CHECK (vehicle_type IN ('bike', 'car', 'bus')),
            slot_id TEXT NOT NULL REFERENCES slots(id),
            started_at TEXT NOT NULL,
            ended_at TEXT,
            duration_hours INTEGER,
            fee INTEGER,
            status TEXT NOT NULL CHECK (status IN ('active', 'paid')),
            ticket_code TEXT,
            booking_id INTEGER
        );
        CREATE TABLE IF NOT EXISTS bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plate TEXT NOT NULL,
            vehicle_type TEXT NOT NULL CHECK (vehicle_type IN ('bike', 'car', 'bus')),
            slot_id TEXT NOT NULL REFERENCES slots(id),
            starts_at TEXT NOT NULL,
            hours INTEGER NOT NULL,
            amount INTEGER NOT NULL,
            status TEXT NOT NULL CHECK (
                status IN ('pending_payment', 'reserved', 'checked_in', 'completed', 'cancelled')
            ),
            ticket_code TEXT
        );
        """
    )
    stay_columns = {
        row[1] for row in connection.execute("PRAGMA table_info(stays)").fetchall()
    }
    if "booking_id" not in stay_columns:
        connection.execute("ALTER TABLE stays ADD COLUMN booking_id INTEGER")
    for table in ("stays", "bookings"):
        schema = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
        ).fetchone()[0]
        if "unique(plate,status)" not in "".join(schema.lower().split()):
            continue
        old_table = f"{table}_legacy"
        connection.execute(f"ALTER TABLE {table} RENAME TO {old_table}")
        if table == "stays":
            connection.execute(
                """CREATE TABLE stays (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    plate TEXT NOT NULL,
                    vehicle_type TEXT NOT NULL CHECK (vehicle_type IN ('bike', 'car', 'bus')),
                    slot_id TEXT NOT NULL REFERENCES slots(id),
                    started_at TEXT NOT NULL,
                    ended_at TEXT,
                    duration_hours INTEGER,
                    fee INTEGER,
                    status TEXT NOT NULL CHECK (status IN ('active', 'paid')),
                    ticket_code TEXT,
                    booking_id INTEGER
                )"""
            )
            connection.execute(
                """INSERT INTO stays
                   (id, plate, vehicle_type, slot_id, started_at, ended_at,
                    duration_hours, fee, status, ticket_code, booking_id)
                   SELECT id, plate, vehicle_type, slot_id, started_at, ended_at,
                          duration_hours, fee, status, ticket_code, NULL
                   FROM stays_legacy"""
            )
        else:
            connection.execute(
                """CREATE TABLE bookings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    plate TEXT NOT NULL,
                    vehicle_type TEXT NOT NULL CHECK (vehicle_type IN ('bike', 'car', 'bus')),
                    slot_id TEXT NOT NULL REFERENCES slots(id),
                    starts_at TEXT NOT NULL,
                    hours INTEGER NOT NULL,
                    amount INTEGER NOT NULL,
                    status TEXT NOT NULL CHECK (
                        status IN ('pending_payment', 'reserved', 'checked_in', 'completed', 'cancelled')
                    ),
                    ticket_code TEXT
                )"""
            )
            connection.execute(
                """INSERT INTO bookings
                   (id, plate, vehicle_type, slot_id, starts_at, hours, amount, status, ticket_code)
                   SELECT id, plate, vehicle_type, slot_id, starts_at, hours, amount, status, ticket_code
                   FROM bookings_legacy"""
            )
        connection.execute(f"DROP TABLE {old_table}")
    connection.executescript(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS one_active_stay_per_plate
            ON stays (plate) WHERE status = 'active';
        CREATE UNIQUE INDEX IF NOT EXISTS one_stay_per_booking
            ON stays (booking_id) WHERE booking_id IS NOT NULL;
        CREATE UNIQUE INDEX IF NOT EXISTS one_open_booking_per_plate
            ON bookings (plate)
            WHERE status IN ('pending_payment', 'reserved', 'checked_in');
        """
    )
    for vehicle_type, slot_count, zone, direction in (
        ("bike", 4, "A", "Keep left after the entrance"),
        ("car", 6, "B", "Continue straight, then turn right"),
        ("bus", 2, "C", "Follow the outer lane to the far end"),
    ):
        prefix = {"bike": "B", "car": "C", "bus": "U"}[vehicle_type]
        connection.executemany(
            """INSERT OR IGNORE INTO slots (id, vehicle_type, zone, direction)
               VALUES (?, ?, ?, ?)""",
            [
                (f"{prefix}-{number:02}", vehicle_type, f"Zone {zone}", direction)
                for number in range(1, slot_count + 1)
            ],
        )
    connection.commit()
    connection.close()


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"], timeout=10)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def normalize_plate(value: Any) -> str:
    value = "" if value is None else str(value)
    return "".join(character for character in value.upper() if character.isalnum())[:12]


def valid_vehicle(vehicle_type: str, plate: str) -> bool:
    return vehicle_type in VEHICLE_TYPES and 4 <= len(plate) <= 12


def find_available_slot(
    db: sqlite3.Connection, vehicle_type: str, requested_slot: Any
) -> sqlite3.Row | None:
    if vehicle_type not in VEHICLE_TYPES:
        return None
    if requested_slot:
        return db.execute(
            """SELECT * FROM slots WHERE id = ? AND vehicle_type = ?
               AND status = 'available'""",
            (str(requested_slot), vehicle_type),
        ).fetchone()
    return db.execute(
        """SELECT * FROM slots WHERE vehicle_type = ? AND status = 'available'
           ORDER BY id LIMIT 1""",
        (vehicle_type,),
    ).fetchone()


def has_active_plate_activity(db: sqlite3.Connection, plate: str) -> bool:
    return db.execute(
        """SELECT EXISTS (
               SELECT 1 FROM stays WHERE plate = ? AND status = 'active'
               UNION ALL
               SELECT 1 FROM bookings WHERE plate = ?
                   AND status IN ('pending_payment', 'reserved', 'checked_in')
           )""",
        (plate, plate),
    ).fetchone()[0] == 1


def register_recognized_arrival(
    db: sqlite3.Connection, plate: str, vehicle_type: str
) -> tuple[dict[str, Any] | str, int]:
    try:
        db.execute("BEGIN IMMEDIATE")
        active = db.execute(
            """SELECT stays.id, stays.slot_id, stays.vehicle_type, slots.zone, slots.direction
               FROM stays JOIN slots ON slots.id = stays.slot_id
               WHERE stays.plate = ? AND stays.status = 'active'""",
            (plate,),
        ).fetchone()
        if active is not None:
            db.rollback()
            return {
                "id": active["id"],
                "plate": plate,
                "vehicle_type": active["vehicle_type"],
                "slot_id": active["slot_id"],
                "zone": active["zone"],
                "direction": active["direction"],
                "reserved": False,
                "already_parked": True,
            }, 200

        booking = db.execute(
            """SELECT bookings.*, slots.zone, slots.direction, slots.status AS slot_status
               FROM bookings JOIN slots ON slots.id = bookings.slot_id
               WHERE bookings.plate = ?
                 AND bookings.status IN ('pending_payment', 'reserved')
               ORDER BY bookings.id DESC LIMIT 1""",
            (plate,),
        ).fetchone()
        if booking is not None and booking["status"] == "pending_payment":
            db.rollback()
            return "A booking for this plate is awaiting payment.", 409
        if booking is not None:
            if booking["vehicle_type"] != vehicle_type:
                db.rollback()
                return "Detected vehicle type does not match this plate's reservation.", 409
            if booking["slot_status"] != "reserved":
                db.rollback()
                return "The reserved space is no longer available. Ask parking staff for help.", 409
            slot_id = booking["slot_id"]
            zone = booking["zone"]
            direction = booking["direction"]
            cursor = db.execute(
                """INSERT INTO stays
                   (plate, vehicle_type, slot_id, started_at, status, booking_id)
                   VALUES (?, ?, ?, ?, 'active', ?)""",
                (plate, vehicle_type, slot_id, datetime.now().isoformat(timespec="seconds"), booking["id"]),
            )
            db.execute(
                "UPDATE bookings SET status = 'checked_in' WHERE id = ?", (booking["id"],)
            )
            db.execute("UPDATE slots SET status = 'occupied' WHERE id = ?", (slot_id,))
            reserved = True
        else:
            slot = find_available_slot(db, vehicle_type, None)
            if slot is None:
                db.rollback()
                return f"No {vehicle_type} spaces are available.", 409
            slot_id = slot["id"]
            zone = slot["zone"]
            direction = slot["direction"]
            cursor = db.execute(
                """INSERT INTO stays (plate, vehicle_type, slot_id, started_at, status)
                   VALUES (?, ?, ?, ?, 'active')""",
                (plate, vehicle_type, slot_id, datetime.now().isoformat(timespec="seconds")),
            )
            db.execute("UPDATE slots SET status = 'occupied' WHERE id = ?", (slot_id,))
            reserved = False
        db.commit()
        return {
            "id": cursor.lastrowid,
            "plate": plate,
            "vehicle_type": vehicle_type,
            "slot_id": slot_id,
            "zone": zone,
            "direction": direction,
            "reserved": reserved,
            "already_parked": False,
        }, 201
    except sqlite3.IntegrityError:
        db.rollback()
        return "This vehicle already has an active parking entry.", 409


def ticket_code() -> str:
    return f"SP-{secrets.token_hex(3).upper()}"


def booking_ticket(booking: sqlite3.Row, code: str) -> dict[str, Any]:
    return {
        "code": code,
        "plate": booking["plate"],
        "vehicle_type": booking["vehicle_type"],
        "slot_id": booking["slot_id"],
        "zone": booking["zone"],
        "direction": booking["direction"],
        "starts_at": booking["starts_at"],
        "hours": booking["hours"],
        "amount": booking["amount"],
        "booking": True,
    }


app = create_app()


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
