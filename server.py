from fastapi import FastAPI, APIRouter, HTTPException, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
import os
import logging
from pathlib import Path
from pydantic import BaseModel
from typing import List, Optional
import uuid
from datetime import datetime, timezone
import jwt
import bcrypt
from youtube_transcript_api import YouTubeTranscriptApi
import re

ROOT_DIR = Path(__file__).parent

SUPPORTED_LANGUAGES = {
    "en-GB": "English (UK)",
    "en-US": "English (US)",
    "fr": "French",
    "es": "Spanish",
    "ko": "Korean",
    "ja": "Japanese",
    "de": "German"
}

load_dotenv(ROOT_DIR / '.env')

mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ['DB_NAME']]

JWT_SECRET = os.environ.get('JWT_SECRET', 'markup-secret-key')
JWT_ALGORITHM = "HS256"

app = FastAPI()
api_router = APIRouter(prefix="/api")
security = HTTPBearer()

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ==================== MODELS ====================

class UserRegister(BaseModel):
    email: str
    password: str
    name: str

class UserLogin(BaseModel):
    email: str
    password: str

class UserResponse(BaseModel):
    id: str
    email: str
    name: str
    tier: str
    country: Optional[str] = None
    education_level: Optional[str] = None
    exam_board: Optional[str] = None
    language: str = "en-GB"

class EducationSetup(BaseModel):
    country: str
    education_level: str
    exam_board: str
    language: str = "en-GB"

class ExamAnswerRequest(BaseModel):
    subject: str
    question: str
    task_type: str
    marks: Optional[int] = None
    include_insight: bool = False

class ExamAnswerResponse(BaseModel):
    id: str
    subject: str
    question: str
    task_type: str
    marks: Optional[int] = None
    answer: str
    insight: Optional[str]
    created_at: str

class TierUpgrade(BaseModel):
    tier: str

# ==================== EDUCATION DATA ====================

EDUCATION_DATA = {
    "UK": {
        "levels": ["GCSE", "A-level"],
        "boards": {
            "GCSE": ["AQA", "Edexcel", "OCR", "WJEC"],
            "A-level": ["AQA", "Edexcel", "OCR"]
        }
    },
    "USA": {
        "levels": ["High School", "AP"],
        "boards": {
            "High School": ["State Standards"],
            "AP": ["College Board"]
        }
    }
}

# ==================== AUTH HELPERS ====================

def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

def verify_password(password: str, hashed: str) -> bool:
    return bcrypt.checkpw(password.encode('utf-8'), hashed.encode('utf-8'))

def create_token(user_id: str) -> str:
    payload = {"user_id": user_id, "exp": datetime.now(timezone.utc).timestamp() + 86400 * 30}
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)

async def get_current_user(credentials: HTTPAuthorizationCredentials = Depends(security)):
    try:
        payload = jwt.decode(credentials.credentials, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        user = await db.users.find_one({"id": payload["user_id"]}, {"_id": 0})
        if not user:
            raise HTTPException(status_code=401, detail="User not found")
        return user
    except:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

# ==================== AUTH ENDPOINTS ====================

@api_router.post("/auth/register")
async def register(data: UserRegister):
    existing = await db.users.find_one({"email": data.email})
    if existing:
        raise HTTPException(status_code=400, detail="Email already registered")

    user_id = str(uuid.uuid4())
    user_doc = {
        "id": user_id,
        "email": data.email,
        "password": hash_password(data.password),
        "name": data.name,
        "tier": "free",
        "country": None,
        "education_level": None,
        "exam_board": None,
        "language": "en-GB",
        "created_at": datetime.now(timezone.utc).isoformat()
    }

    await db.users.insert_one(user_doc)
    token = create_token(user_id)
    return {"token": token, "user": UserResponse(id=user_id, email=data.email, name=data.name, tier="free")}

@api_router.post("/auth/login")
async def login(data: UserLogin):
    user = await db.users.find_one({"email": data.email}, {"_id": 0})
    if not user or not verify_password(data.password, user["password"]):
        raise HTTPException(status_code=401, detail="Invalid credentials")

    token = create_token(user["id"])
    return {"token": token, "user": UserResponse(**{k: v for k, v in user.items() if k != "password"})}

@api_router.get("/auth/me", response_model=UserResponse)
async def get_me(user=Depends(get_current_user)):
    return UserResponse(**{k: v for k, v in user.items() if k != "password"})

# ==================== EDUCATION ENDPOINTS ====================

@api_router.get("/education/countries")
async def get_countries():
    return {"countries": list(EDUCATION_DATA.keys())}

@api_router.get("/education/levels/{country}")
async def get_levels(country: str):
    if country not in EDUCATION_DATA:
        raise HTTPException(status_code=404, detail="Country not found")
    return {"levels": EDUCATION_DATA[country]["levels"]}

@api_router.get("/education/boards/{country}/{level}")
async def get_boards(country: str, level: str):
    if country not in EDUCATION_DATA:
        raise HTTPException(status_code=404, detail="Country not found")
    return {"boards": EDUCATION_DATA[country]["boards"].get(level, [])}

@api_router.post("/education/setup")
async def setup_education(data: EducationSetup, user=Depends(get_current_user)):
    await db.users.update_one(
        {"id": user["id"]},
        {"$set": {
            "country": data.country,
            "education_level": data.education_level,
            "exam_board": data.exam_board,
            "language": data.language
        }}
    )
    return {"message": "Education setup updated"}

# ==================== EXAM ANSWER (AI REMOVED) ====================

@api_router.post("/exam-answer", response_model=ExamAnswerResponse)
async def generate_exam_answer(data: ExamAnswerRequest, user=Depends(get_current_user)):
    try:
        answer = ""
        insight = None

        answer_id = str(uuid.uuid4())
        created_at = datetime.now(timezone.utc).isoformat()

        await db.exam_answers.insert_one({
            "id": answer_id,
            "user_id": user["id"],
            "subject": data.subject,
            "question": data.question,
            "task_type": data.task_type,
            "marks": data.marks,
            "answer": answer,
            "insight": insight,
            "created_at": created_at
        })

        return ExamAnswerResponse(
            id=answer_id,
            subject=data.subject,
            question=data.question,
            task_type=data.task_type,
            marks=data.marks,
            answer=answer,
            insight=insight,
            created_at=created_at
        )

    except Exception as e:
        logger.error(f"Exam answer error: {e}")
        raise HTTPException(status_code=500, detail="Failed to generate answer")

# ==================== HISTORY ====================

@api_router.get("/exam-answers/history")
async def get_answer_history(user=Depends(get_current_user)):
    if user["tier"] == "free":
        raise HTTPException(status_code=403, detail="Answer history requires Study+ or Pro tier")

    answers = await db.exam_answers.find(
        {"user_id": user["id"]},
        {"_id": 0}
    ).sort("created_at", -1).limit(50).to_list(50)

    return {"answers": answers}

# ==================== TIER MANAGEMENT ====================

@api_router.post("/upgrade")
async def upgrade_tier(data: TierUpgrade, user=Depends(get_current_user)):
    valid = ["free", "study_plus", "pro"]
    if data.tier not in valid:
        raise HTTPException(status_code=400, detail="Invalid tier")

    await db.users.update_one({"id": user["id"]}, {"$set": {"tier": data.tier}})
    return {"message": f"Upgraded to {data.tier}", "tier": data.tier}

# ==================== THE MARKER (AI REMOVED) ====================

@api_router.post("/the-marker")
async def the_marker_chat(data: dict, user=Depends(get_current_user)):
    try:
        return {"response": ""}
    except:
        raise HTTPException(status_code=500, detail="Failed to get response")

# ==================== YOUTUBE NOTES (AI REMOVED) ====================

@api_router.post("/study-tools/youtube-notes")
async def youtube_to_notes(data: dict, user=Depends(get_current_user)):
    try:
        return {"notes": "", "language": user.get("language", "en-GB")}
    except:
        raise HTTPException(status_code=500, detail="Failed to generate notes")

# ==================== FLASHCARDS (AI REMOVED) ====================

@api_router.post("/study-tools/flashcards")
async def generate_flashcards(data: dict, user=Depends(get_current_user)):
    try:
        return {"flashcards": [], "count": 0}
    except:
        raise HTTPException(status_code=500, detail="Failed to generate flashcards")

# ==================== ROOT ====================

@api_router.get("/")
async def root():
    return {"message": "MarkUp API - Exam Answer Generator"}

app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get('CORS_ORIGINS', '*').split(','),
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()
