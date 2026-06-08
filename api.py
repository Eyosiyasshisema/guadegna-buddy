import os
import uuid
import json
from jose import jwt
from datetime import datetime, timedelta, timezone
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Depends, status, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from fastapi.security import OAuth2PasswordBearer
from pydantic import BaseModel
from passlib.context import CryptContext
from sqlmodel import SQLModel, Field, create_engine, Session, select
from typing import Optional, List
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.messages import HumanMessage, SystemMessage, AIMessage

load_dotenv()

REQUIRED_VARS = ["GOOGLE_API_KEY", "SECRET_KEY", "DATABASE_URL"]
for var in REQUIRED_VARS:
    if not os.getenv(var):
        raise EnvironmentError(f"{var} environment variable is missing. Deployment aborted.")

DATABASE_URL = os.getenv("DATABASE_URL")
SECRET_KEY   = os.getenv("SECRET_KEY")
ALGORITHM    = "HS256"
ACCESS_TOKEN_EXPIRE_DAYS = 90

app = FastAPI(title="ጓደኛ (Buddy) API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

engine = create_engine(DATABASE_URL, echo=False)

def create_db_and_tables():
    SQLModel.metadata.create_all(engine)

# ── Models ─────────────────────────────────────────────────────────────────
class User(SQLModel, table=True):
    id: uuid.UUID               = Field(default_factory=uuid.uuid4, primary_key=True)
    username: str               = Field(unique=True, index=True)
    email: str                  = Field(unique=True, index=True)
    hashed_password: str
    ideal_friend_config: Optional[str] = Field(default=None)
    buddy_name: Optional[str]          = Field(default=None)


class ChatMessage(SQLModel, table=True):
    """Persists every message so history survives restarts and returns after months."""
    id: uuid.UUID     = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID= Field(index=True)
    role: str                          # "human" or "ai"
    content: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class RevokedToken(SQLModel, table=True):
    """Blacklist for logged-out JWT tokens (Redis-free)."""
    token: str    = Field(primary_key=True)
    expires_at: datetime

class UserCreate(BaseModel):
    username: str
    email: str
    password: str

class LoginResponse(BaseModel):
    access_token: str
    token_type: str
    has_buddy: bool = False

class ChatRequest(BaseModel):
    message: str
    ideal_friend: Optional[str] = None
    buddy_name: Optional[str]   = None

class ChatHistoryResponse(BaseModel):
    ideal_friend: Optional[str] = None
    buddy_name: Optional[str]   = None
    history: List[dict]

pwd_context   = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="token")

def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)

def get_password_hash(password: str) -> str:
    return pwd_context.hash(password)

def create_access_token(data: dict, expires_delta: timedelta | None = None) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + (expires_delta or timedelta(days=ACCESS_TOKEN_EXPIRE_DAYS))
    to_encode["exp"] = expire
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

def get_current_user(token: str = Depends(oauth2_scheme)) -> str:
    with Session(engine) as session:
        revoked = session.get(RevokedToken, token)
        if revoked:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token has been revoked")
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id: str = payload.get("sub")
        if not user_id:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
        return user_id
    except jwt.JWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")

# ── LLM setup ─────────────────────────────────────────────────────────────
model = ChatGoogleGenerativeAI(model="gemini-2.5-flash")

HISTORY_WINDOW = 40   # last N messages sent to the LLM for context

def build_lc_messages(ideal_friend: str, db_history: list) -> list:
    """Convert DB rows into LangChain message objects for the LLM call."""
    messages = [
        SystemMessage(content=(
            f"You are {db_history[0]['buddy_name'] if db_history else 'Buddy'}, "
            f"an imaginary friend with the following personality and characteristics: "
            f"{ideal_friend}. "
            "Act as their real friend — never mention being an AI or a bot. "
            "Keep continuity with everything the user has told you across all past conversations."
        ))
    ]
    for row in db_history[-HISTORY_WINDOW:]:
        cls = HumanMessage if row["role"] == "human" else AIMessage
        messages.append(cls(content=row["content"]))
    return messages

@app.on_event("startup")
def on_startup():
    create_db_and_tables()
    # Purge expired revoked tokens to keep the table small
    with Session(engine) as session:
        now = datetime.now(timezone.utc)
        expired = session.exec(
            select(RevokedToken).where(RevokedToken.expires_at < now)
        ).all()
        for t in expired:
            session.delete(t)
        session.commit()

app.mount("/static", StaticFiles(directory="static"), name="static")

@app.get("/", response_class=FileResponse)
def serve_index():
    return FileResponse("static/index.html")

@app.get("/health")
def health():
    return {"status": "ok"}

@app.post("/api/signup", response_model=LoginResponse)
def signup(user_data: UserCreate):
    with Session(engine) as session:
        if session.exec(select(User).where(User.email == user_data.email)).first():
            raise HTTPException(status_code=400, detail="Email already registered")
        if session.exec(select(User).where(User.username == user_data.username)).first():
            raise HTTPException(status_code=400, detail="Username already taken")

        new_user = User(
            username=user_data.username,
            email=user_data.email,
            hashed_password=get_password_hash(user_data.password),
        )
        session.add(new_user)
        session.commit()
        session.refresh(new_user)

        token = create_access_token({"sub": str(new_user.id)})
        return {"access_token": token, "token_type": "bearer", "has_buddy": False}

@app.post("/api/login", response_model=LoginResponse)
def login(user_data: UserCreate):
    with Session(engine) as session:
        user = session.exec(select(User).where(User.email == user_data.email)).first()
        if not user or not verify_password(user_data.password, user.hashed_password):
            raise HTTPException(status_code=401, detail="Incorrect email or password")

        token     = create_access_token({"sub": str(user.id)})
        has_buddy = bool(user.ideal_friend_config and user.buddy_name)
        return {"access_token": token, "token_type": "bearer", "has_buddy": has_buddy}

@app.post("/api/logout")
def logout(request: Request, user_id: str = Depends(get_current_user)):
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        raise HTTPException(status_code=400, detail="Missing Authorization header")
    token = auth_header.split(" ")[1]
    try:
        payload    = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        expires_at = datetime.fromtimestamp(payload["exp"], tz=timezone.utc)
    except jwt.JWTError:
        return {"message": "Logout successful"}

    with Session(engine) as session:
        session.add(RevokedToken(token=token, expires_at=expires_at))
        session.commit()
    return {"message": "Logout successful"}

@app.get("/api/history", response_model=ChatHistoryResponse)
def get_history(user_id: str = Depends(get_current_user)):
    with Session(engine) as session:
        user = session.get(User, uuid.UUID(user_id))
        if not user or not user.ideal_friend_config:
            raise HTTPException(status_code=404, detail="Buddy personality not configured.")

        rows = session.exec(
            select(ChatMessage)
            .where(ChatMessage.user_id == uuid.UUID(user_id))
            .order_by(ChatMessage.created_at)
        ).all()

        history = [{"sender": r.role, "content": r.content} for r in rows]
        return {
            "ideal_friend": user.ideal_friend_config,
            "buddy_name":   user.buddy_name,
            "history":      history,
        }

@app.post("/api/chat")
def chat(request: ChatRequest, user_id: str = Depends(get_current_user)):
    uid = uuid.UUID(user_id)

    with Session(engine) as session:
        user = session.get(User, uid)
        if not user:
            raise HTTPException(status_code=404, detail="User not found")

        # First chat ever — save the buddy config
        if not user.ideal_friend_config:
            if not request.ideal_friend or not request.buddy_name:
                raise HTTPException(
                    status_code=400,
                    detail="Buddy personality and name are required for your first chat."
                )
            user.ideal_friend_config = request.ideal_friend
            user.buddy_name          = request.buddy_name
            session.add(user)
            session.commit()
            session.refresh(user)

        current_ideal_friend = user.ideal_friend_config
        current_buddy_name   = user.buddy_name

        # Load full DB history for context window
        rows = session.exec(
            select(ChatMessage)
            .where(ChatMessage.user_id == uid)
            .order_by(ChatMessage.created_at)
        ).all()
        db_history = [{"role": r.role, "content": r.content, "buddy_name": current_buddy_name}
                      for r in rows]

    # Build messages for LLM
    lc_messages = build_lc_messages(current_ideal_friend, db_history)
    lc_messages.append(HumanMessage(content=request.message))

    try:
        ai_response = model.invoke(lc_messages)
        reply = ai_response.content
    except Exception as e:
        print(f"LLM error: {e}")
        raise HTTPException(status_code=500, detail="AI service error. Please try again.")

    # Persist both the human message and AI reply
    with Session(engine) as session:
        session.add(ChatMessage(user_id=uid, role="human", content=request.message))
        session.add(ChatMessage(user_id=uid, role="ai",    content=reply))
        session.commit()

    return {"response": reply}
