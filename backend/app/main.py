from fastapi import FastAPI, HTTPException, Request, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import JSONResponse, FileResponse
from pydantic import BaseModel, validator
from typing import Dict, List
from datetime import datetime, timedelta, date
from collections import Counter, defaultdict
import psycopg2
import time
import os

app = FastAPI(title="Curify Admin Portal")

# ------------------- CORS -------------------
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # 生产环境请按需调整
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ------------------- Static Files -------------------
# 这里用绝对路径，确保空格不会影响
FRONTEND_DIR = "/Users/ziyanhu/Curify-Admin-Portal-main 2/frontend"
if not os.path.exists(FRONTEND_DIR):
    os.makedirs(FRONTEND_DIR)

app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")

@app.get("/")
def root():
    index_path = os.path.join(FRONTEND_DIR, "index.html")
    if os.path.exists(index_path):
        return FileResponse(index_path)
    else:
        return JSONResponse(status_code=404, content={"detail": "index.html not found"})

# ------------------- DB连接 -------------------
def get_db_connection():
    return psycopg2.connect(
        dbname="postgres",
        user="curify_readonly",
        password="yourpassword",  # 请替换成真实密码
        host="db.sytgvbqgbxrvdbgojzxf.supabase.co",
        port="5432"
    )

# ------------------- 业务指标API -------------------
@app.get("/admin/metrics/business")
def get_metrics(query_date: date = Query(default=date(2025, 6, 30))):
    conn = get_db_connection()
    cursor = conn.cursor()

    today = query_date
    week_ago = today - timedelta(days=6)
    start_30_days_ago = today - timedelta(days=30)
    start_date = today - timedelta(days=6)
    end_date = today

    cursor.execute("SELECT COUNT(DISTINCT user_id) FROM project WHERE created_at::date = %s", (today,))
    dau = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(DISTINCT user_id) FROM project WHERE created_at::date BETWEEN %s AND %s", (week_ago, today))
    wau = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(*) FROM \"user\" WHERE created_at::date = %s", (today,))
    new_users = cursor.fetchone()[0]

    cursor.execute("SELECT COALESCE(SUM(amount), 0) FROM transaction WHERE created_at::date = %s", (today,))
    daily_revenue = float(cursor.fetchone()[0])

    cursor.execute("SELECT COALESCE(SUM(amount), 0) FROM transaction WHERE created_at::date BETWEEN %s AND %s", (start_30_days_ago, today))
    monthly_revenue = float(cursor.fetchone()[0])

    cursor.execute("SELECT COUNT(DISTINCT user_id) FROM transaction WHERE created_at::date = %s", (today,))
    paying_users = cursor.fetchone()[0]

    cursor.execute("""
        SELECT 'Free' AS bucket, COUNT(*) FROM "user"
        WHERE user_id NOT IN (
            SELECT DISTINCT user_id FROM subscription WHERE is_active = TRUE AND plan_name = 'Pro'
        )
        UNION
        SELECT 'Pro' AS bucket, COUNT(*) FROM "user"
        WHERE user_id IN (
            SELECT DISTINCT user_id FROM subscription WHERE is_active = TRUE AND plan_name = 'Pro'
        )
    """)
    buckets = cursor.fetchall()
    user_bucket_distribution = {row[0]: row[1] for row in buckets}

    cursor.execute("""
        SELECT created_at::date, SUM(amount)
        FROM transaction
        WHERE created_at::date BETWEEN %s AND %s
        GROUP BY created_at::date ORDER BY created_at::date
    """, (start_date, end_date))
    rows = cursor.fetchall()
    revenue_by_day = {row[0].isoformat(): float(row[1]) for row in rows}

    cursor.close()
    conn.close()

    return {
        "date": today.isoformat(),
        "daily_active_users": dau,
        "weekly_active_users": wau,
        "new_registrations_today": new_users,
        "daily_revenue": daily_revenue,
        "monthly_revenue": monthly_revenue,
        "paying_user_count": paying_users,
        "user_bucket_distribution": user_bucket_distribution,
        "revenue_by_day": revenue_by_day
    }

# ------------------- Mock作业和笔记接口 -------------------
class Note(BaseModel):
    content: str

    @validator('content')
    def validate_content(cls, v):
        if not v or not v.strip():
            raise ValueError('Note content cannot be empty')
        if len(v.strip()) > 1000:
            raise ValueError('Note content too long (max 1000 characters)')
        return v.strip()

MOCK_JOBS = [
    {
        "job_id": "abc123",
        "user": "john_doe",
        "status": "completed",
        "created_at": "2024-01-15T04:30:00Z",
        "video_url": "/static/videos/sample1.mp4",
        "translated_video_url": "/static/videos/sample1_translated.mp4",
        "transcripts": {"original": "Hello world", "translated": "Hola mundo"},
        "runtime_config": {"language": "es", "speed": 1.0, "voice_id": "xyz"}
    },
    {
        "job_id": "def456",
        "user": "jane_smith",
        "status": "in_progress",
        "created_at": "2024-01-16T03:15:00Z",
        "video_url": "/static/videos/sample2.mp4",
        "translated_video_url": None,
        "transcripts": {"original": "Good morning", "translated": None},
        "runtime_config": {"language": "fr", "speed": 1.2, "voice_id": "abc"}
    },
    {
        "job_id": "ghi789",
        "user": "bob_wilson",
        "status": "failed",
        "created_at": "2024-01-17T05:00:00Z",
        "video_url": "/static/videos/sample3.mp4",
        "translated_video_url": None,
        "transcripts": {"original": "Testing", "translated": None},
        "runtime_config": {"language": "de", "speed": 0.9, "voice_id": "def"}
    }
]

JOB_NOTES: Dict[str, List[dict]] = {}
RATE_LIMIT_DURATION = timedelta(minutes=1)
MAX_REQUESTS = 100
request_history: Dict[str, List[float]] = defaultdict(list)

def is_rate_limited(client_ip: str) -> bool:
    now = time.time()
    request_history[client_ip] = [t for t in request_history[client_ip] if now - t < RATE_LIMIT_DURATION.total_seconds()]
    if len(request_history[client_ip]) >= MAX_REQUESTS:
        return True
    request_history[client_ip].append(now)
    return False

@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    client_ip = request.client.host
    if is_rate_limited(client_ip):
        return JSONResponse(status_code=429, content={"detail": "Too many requests. Please try again later."})
    return await call_next(request)

@app.get("/admin/jobs")
def get_jobs():
    return JSONResponse(content=MOCK_JOBS)

@app.get("/admin/job/{job_id}")
def get_job(job_id: str):
    job = next((job for job in MOCK_JOBS if job["job_id"] == job_id), None)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job

@app.get("/admin/job/{job_id}/notes")
def get_job_notes(job_id: str, request: Request):
    job = next((job for job in MOCK_JOBS if job["job_id"] == job_id), None)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job_id not in JOB_NOTES:
        JOB_NOTES[job_id] = []
    return JOB_NOTES[job_id]

@app.post("/admin/job/{job_id}/notes")
def add_job_note(job_id: str, note: Note, request: Request):
    job = next((job for job in MOCK_JOBS if job["job_id"] == job_id), None)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job_id not in JOB_NOTES:
        JOB_NOTES[job_id] = []
    if len(JOB_NOTES[job_id]) >= 100:
        raise HTTPException(status_code=400, detail="Maximum number of notes reached for this job")
    new_note = {
        "id": f"note_{len(JOB_NOTES[job_id]) + 1}",
        "content": note.content,
        "timestamp": datetime.now().isoformat(),
        "user": "admin"
    }
    JOB_NOTES[job_id].append(new_note)
    return new_note

@app.get("/admin/job-stats")
def get_job_stats():
    total_jobs = len(MOCK_JOBS)
    status_counts = Counter(job["status"] for job in MOCK_JOBS)
    language_counts = Counter(job["runtime_config"]["language"] for job in MOCK_JOBS)
    completed_jobs = [job for job in MOCK_JOBS if job["status"] == "completed"]
    avg_processing_time = 120
    return {
        "total_jobs": total_jobs,
        "status_distribution": dict(status_counts),
        "language_distribution": dict(language_counts),
        "performance_metrics": {
            "avg_processing_time": avg_processing_time,
            "completed_jobs_count": len(completed_jobs),
            "success_rate": round((len(completed_jobs) / total_jobs) * 100, 2) if total_jobs > 0 else 0
        }
    }
