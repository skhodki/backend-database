import os
from datetime import datetime
from typing import List, Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from psycopg2.extras import RealDictCursor
from pydantic import BaseModel
from fastapi.staticfiles import StaticFiles
from pathlib import Path
import hashlib

from database import get_db_connection

app = FastAPI(
    title="Skhodka API",
    description="Backend for finding interest-based meetups and events",
)

origins = os.getenv("ALLOWED_ORIGINS", "http://localhost:5173").split(",")

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# === NEW PYDANTIC SCHEMAS ===

class UserRegister(BaseModel):
    username: str
    email: str
    password: str
    city: Optional[str] = None
    bio: Optional[str] = None
    tags: List[str] = []


class UserLogin(BaseModel):
    email: str
    password: str


# === PASSWORD HASHING HELPER ===

def hash_password(password: str) -> str:
    """Hash password using SHA-256."""
    return hashlib.sha256(password.encode()).hexdigest()


# === AUTH ENDPOINTS ===

@app.post("/register")
def register_user(user: UserRegister):
    """Register a new user with hashed password and tags."""
    conn = get_db_connection()
    if not conn:
        raise HTTPException(status_code=500, detail="Database connection error")

    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            # Check if email already exists
            cursor.execute("SELECT user_id FROM users WHERE email = %s;", (user.email,))
            if cursor.fetchone():
                raise HTTPException(status_code=400, detail="Email already registered")

            hashed_pwd = hash_password(user.password)

            cursor.execute(
                """
                INSERT INTO users (username, email, password_hash, city, bio)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING user_id;
                """,
                (user.username, user.email, hashed_pwd, user.city, user.bio),
            )
            new_user_id = cursor.fetchone()["user_id"]

            if user.tags:
                set_user_tags(cursor, new_user_id, user.tags)

            conn.commit()
            return {"message": "User successfully registered!", "user_id": new_user_id}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()


@app.post("/login")
def login_user(credentials: UserLogin):
    """Authenticate user by email and password."""
    conn = get_db_connection()
    if not conn:
        raise HTTPException(status_code=500, detail="Database connection error")

    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                "SELECT user_id, username, email, password_hash FROM users WHERE email = %s;",
                (credentials.email,),
            )
            user = cursor.fetchone()

            if not user or user["password_hash"] != hash_password(credentials.password):
                raise HTTPException(status_code=401, detail="Invalid email or password")

            return {
                "message": "Login successful!",
                "user_id": user["user_id"],
                "username": user["username"],
                "email": user["email"]
            }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()

# === PYDANTIC SCHEMAS ===

class UserRegister(BaseModel):
    username: str
    email: str
    password: str


class UserCreate(BaseModel):
    username: str
    email: str
    city: Optional[str] = None
    bio: Optional[str] = None
    tags: List[str] = []


class UserUpdate(BaseModel):
    username: Optional[str] = None
    email: Optional[str] = None
    city: Optional[str] = None
    bio: Optional[str] = None
    tags: Optional[List[str]] = None


class EventCreate(BaseModel):
    title: str
    description: Optional[str] = None
    location_id: int
    event_date: datetime
    min_participants: int = 2
    max_participants: Optional[int] = 10
    creator_id: int
    tags: List[str] = []


class EventUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    location_id: Optional[int] = None
    event_date: Optional[datetime] = None
    min_participants: Optional[int] = None
    max_participants: Optional[int] = None
    tags: Optional[List[str]] = None


class JoinEvent(BaseModel):
    user_id: int


# === HELPER FUNCTIONS ===

def get_or_create_interest_id(cursor, tag_name: str) -> Optional[int]:
    """Find an interest by name or create it if it does not exist."""
    clean_tag = tag_name.strip()
    if not clean_tag:
        return None
    cursor.execute(
        """
        INSERT INTO interests (name)
        VALUES (%s)
        ON CONFLICT (name) DO NOTHING;
        """,
        (clean_tag,),
    )
    cursor.execute(
        "SELECT interest_id FROM interests WHERE name = %s;",
        (clean_tag,),
    )
    return cursor.fetchone()["interest_id"]


def set_user_tags(cursor, user_id: int, tags: List[str]):
    """Replace all interest tags for a user."""
    cursor.execute("DELETE FROM user_interests WHERE user_id = %s;", (user_id,))
    for tag in tags:
        interest_id = get_or_create_interest_id(cursor, tag)
        if interest_id:
            cursor.execute(
                """
                INSERT INTO user_interests (user_id, interest_id)
                VALUES (%s, %s)
                ON CONFLICT (user_id, interest_id) DO NOTHING;
                """,
                (user_id, interest_id),
            )


def set_event_tags(cursor, event_id: int, tags: List[str]):
    """Replace all interest tags for an event."""
    cursor.execute("DELETE FROM event_interests WHERE event_id = %s;", (event_id,))
    for tag in tags:
        interest_id = get_or_create_interest_id(cursor, tag)
        if interest_id:
            cursor.execute(
                """
                INSERT INTO event_interests (event_id, interest_id)
                VALUES (%s, %s)
                ON CONFLICT (event_id, interest_id) DO NOTHING;
                """,
                (event_id, interest_id),
            )


# === LOCATIONS ===

@app.get("/locations")
def get_all_locations():
    """Get all locations."""
    conn = get_db_connection()
    if not conn:
        raise HTTPException(status_code=500, detail="Database connection error")

    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute("SELECT * FROM locations ORDER BY location_id;")
            return cursor.fetchall()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()


# === USERS ENDPOINTS ===

@app.get("/users")
def get_all_users():
    """Get all users with their interest tags."""
    conn = get_db_connection()
    if not conn:
        raise HTTPException(status_code=500, detail="Database connection error")

    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            query = """
                SELECT
                    u.user_id,
                    u.username,
                    u.email,
                    u.city,
                    u.bio,
                    u.created_at,
                    COALESCE(
                        ARRAY_AGG(DISTINCT i.name) FILTER (WHERE i.name IS NOT NULL),
                        '{}'
                    ) AS tags
                FROM users u
                LEFT JOIN user_interests ui ON u.user_id = ui.user_id
                LEFT JOIN interests i ON ui.interest_id = i.interest_id
                GROUP BY u.user_id
                ORDER BY u.user_id;
            """
            cursor.execute(query)
            return cursor.fetchall()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()


@app.post("/user")
def create_user(user: UserRegister):
    """Create a new user with email and password."""
    conn = get_db_connection()
    if not conn:
        raise HTTPException(status_code=500, detail="Database connection error")

    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """
                INSERT INTO users (username, email, hash)
                VALUES (%s, %s, %s)
                RETURNING user_id;
                """,
                (user.username, user.email, user.password),
            )
            new_user_id = cursor.fetchone()["user_id"]

            conn.commit()
            return {"message": "User successfully created!", "user_id": new_user_id}
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()


@app.post("/users")
def create_user(user: UserCreate):
    """Create a new user with optional interest tags."""
    conn = get_db_connection()
    if not conn:
        raise HTTPException(status_code=500, detail="Database connection error")

    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """
                INSERT INTO users (username, email, city, bio)
                VALUES (%s, %s, %s, %s)
                RETURNING user_id;
                """,
                (user.username, user.email, user.city, user.bio),
            )
            new_user_id = cursor.fetchone()["user_id"]

            if user.tags:
                set_user_tags(cursor, new_user_id, user.tags)

            conn.commit()
            return {"message": "User successfully created!", "user_id": new_user_id}
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()


@app.put("/users/{user_id}")
def update_user(user_id: int, user: UserUpdate):
    """Edit an existing user and/or their interest tags."""
    conn = get_db_connection()
    if not conn:
        raise HTTPException(status_code=500, detail="Database connection error")

    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute("SELECT user_id FROM users WHERE user_id = %s;", (user_id,))
            if not cursor.fetchone():
                raise HTTPException(status_code=404, detail="User not found")

            update_fields = []
            values = []

            if user.username is not None:
                update_fields.append("username = %s")
                values.append(user.username)
            if user.email is not None:
                update_fields.append("email = %s")
                values.append(user.email)
            if user.city is not None:
                update_fields.append("city = %s")
                values.append(user.city)
            if user.bio is not None:
                update_fields.append("bio = %s")
                values.append(user.bio)

            if update_fields:
                values.append(user_id)
                query = f"UPDATE users SET {', '.join(update_fields)} WHERE user_id = %s;"
                cursor.execute(query, tuple(values))

            if user.tags is not None:
                set_user_tags(cursor, user_id, user.tags)

            conn.commit()
            return {"message": "User successfully updated!", "user_id": user_id}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()


# === EVENTS ENDPOINTS ===

@app.get("/events")
def get_all_events():
    """Get all events with full details, participant count, creator info, and tags."""
    conn = get_db_connection()
    if not conn:
        raise HTTPException(status_code=500, detail="Database connection error")

    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            query = """
                SELECT
                    e.event_id,
                    e.title,
                    e.description,
                    e.location_id,
                    l.name AS location_name,
                    e.event_date,
                    e.min_participants,
                    e.max_participants,
                    COUNT(DISTINCT ep.user_id) AS current_participants,
                    e.status,
                    e.creator_id,
                    u.username AS creator_username,
                    COALESCE(
                        ARRAY_AGG(DISTINCT i.name) FILTER (WHERE i.name IS NOT NULL),
                        '{}'
                    ) AS tags
                FROM events e
                LEFT JOIN locations l ON e.location_id = l.location_id
                LEFT JOIN users u ON e.creator_id = u.user_id
                LEFT JOIN event_participants ep ON e.event_id = ep.event_id
                LEFT JOIN event_interests ei ON e.event_id = ei.event_id
                LEFT JOIN interests i ON ei.interest_id = i.interest_id
                GROUP BY e.event_id, l.name, u.username
                ORDER BY e.event_id;
            """
            cursor.execute(query)
            return cursor.fetchall()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()


@app.post("/events")
def create_event(event: EventCreate):
    """Create a new event with optional interest tags."""
    conn = get_db_connection()
    if not conn:
        raise HTTPException(status_code=500, detail="Database connection error")

    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """
                INSERT INTO events (
                    title, description, location_id, event_date,
                    min_participants, max_participants, creator_id
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING event_id;
                """,
                (
                    event.title,
                    event.description,
                    event.location_id,
                    event.event_date,
                    event.min_participants,
                    event.max_participants,
                    event.creator_id,
                ),
            )
            new_event_id = cursor.fetchone()["event_id"]

            if event.tags:
                set_event_tags(cursor, new_event_id, event.tags)

            conn.commit()
            return {"message": "Event successfully created!", "event_id": new_event_id}
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()


@app.put("/events/{event_id}")
def update_event(event_id: int, event: EventUpdate):
    """Edit an existing event's details and/or tags."""
    conn = get_db_connection()
    if not conn:
        raise HTTPException(status_code=500, detail="Database connection error")

    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute("SELECT event_id FROM events WHERE event_id = %s;", (event_id,))
            if not cursor.fetchone():
                raise HTTPException(status_code=404, detail="Event not found")

            update_fields = []
            values = []

            if event.title is not None:
                update_fields.append("title = %s")
                values.append(event.title)
            if event.description is not None:
                update_fields.append("description = %s")
                values.append(event.description)
            if event.location_id is not None:
                update_fields.append("location_id = %s")
                values.append(event.location_id)
            if event.event_date is not None:
                update_fields.append("event_date = %s")
                values.append(event.event_date)
            if event.min_participants is not None:
                update_fields.append("min_participants = %s")
                values.append(event.min_participants)
            if event.max_participants is not None:
                update_fields.append("max_participants = %s")
                values.append(event.max_participants)

            if update_fields:
                values.append(event_id)
                query = f"UPDATE events SET {', '.join(update_fields)} WHERE event_id = %s;"
                cursor.execute(query, tuple(values))

            if event.tags is not None:
                set_event_tags(cursor, event_id, event.tags)

            conn.commit()
            return {"message": "Event successfully updated!", "event_id": event_id}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()


@app.post("/events/{event_id}/join")
def join_event(event_id: int, join_data: JoinEvent):
    """Join an event and automatically confirm it once min_participants is reached."""
    conn = get_db_connection()
    if not conn:
        raise HTTPException(status_code=500, detail="Database connection error")

    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """
                INSERT INTO event_participants (event_id, user_id)
                VALUES (%s, %s)
                ON CONFLICT (event_id, user_id) DO NOTHING;
                """,
                (event_id, join_data.user_id),
            )

            cursor.execute(
                """
                SELECT e.min_participants, COUNT(ep.user_id) AS current_count
                FROM events e
                LEFT JOIN event_participants ep ON e.event_id = ep.event_id
                WHERE e.event_id = %s
                GROUP BY e.event_id;
                """,
                (event_id,),
            )

            result = cursor.fetchone()
            if not result:
                raise HTTPException(status_code=404, detail="Event not found")

            if result["current_count"] >= result["min_participants"]:
                cursor.execute(
                    "UPDATE events SET status = 'confirmed' WHERE event_id = %s;",
                    (event_id,),
                )

            conn.commit()
            return {
                "message": "Successfully joined!",
                "current_participants": result["current_count"],
                "required": result["min_participants"],
            }
    except HTTPException:
        conn.rollback()
        raise
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()


@app.get("/events/match/{user_id}")
def get_matching_events(user_id: int):
    """Find events matching a user's interest tags."""
    conn = get_db_connection()
    if not conn:
        raise HTTPException(status_code=500, detail="Database connection error")

    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            query = """
                SELECT
                    e.event_id,
                    e.title,
                    e.description,
                    e.location_id,
                    l.name AS location_name,
                    e.event_date,
                    e.min_participants,
                    e.max_participants,
                    COUNT(DISTINCT ep.user_id) AS current_participants,
                    e.status,
                    e.creator_id,
                    u.username AS creator_username,
                    COALESCE(
                        ARRAY_AGG(DISTINCT i.name) FILTER (WHERE i.name IS NOT NULL),
                        '{}'
                    ) AS tags
                FROM events e
                LEFT JOIN locations l ON e.location_id = l.location_id
                LEFT JOIN users u ON e.creator_id = u.user_id
                LEFT JOIN event_participants ep ON e.event_id = ep.event_id
                LEFT JOIN event_interests ei ON e.event_id = ei.event_id
                LEFT JOIN interests i ON ei.interest_id = i.interest_id
                WHERE e.status != 'cancelled'
                  AND e.event_id IN (
                      SELECT ei2.event_id
                      FROM event_interests ei2
                      JOIN user_interests ui ON ei2.interest_id = ui.interest_id
                      WHERE ui.user_id = %s
                  )
                GROUP BY e.event_id, l.name, u.username
                ORDER BY e.event_id;
            """
            cursor.execute(query, (user_id,))
            matched_events = cursor.fetchall()

            if not matched_events:
                return {"message": "No matching events found yet, but you can create your own!"}

            return matched_events
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()

# Ensure that a request for "/" serves up "public/index.html"
app.mount("/", StaticFiles(directory=Path("public"), html=True))