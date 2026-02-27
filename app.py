"""
Ayushman Bharat Fraud Detection Agent — Main FastAPI Application
"""

import os
import uuid
import json
import shutil
import asyncio
import logging
from datetime import datetime, timedelta
from typing import List, Optional, Dict, Any

import pandas as pd
from fastapi import (FastAPI, UploadFile, File, Depends, HTTPException,
                     WebSocket, WebSocketDisconnect, Request, Form, status)
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session
from sqlalchemy import func

from database import create_tables, get_db, Claim, Hospital, Alert, User, BatchUpload
from auth import (authenticate_user, create_access_token, get_current_user,
                  require_user, get_password_hash, ACCESS_TOKEN_EXPIRE_MINUTES)
from predict import run_prediction

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────
# App Setup
# ─────────────────────────────────────────────────────────────
app = FastAPI(title="Ayushman Bharat Fraud Detection Agent", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

UPLOAD_FOLDER = "uploads"
OUTPUT_FOLDER = "outputs"
STATIC_FOLDER = "static"
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(OUTPUT_FOLDER, exist_ok=True)
os.makedirs(STATIC_FOLDER, exist_ok=True)

templates = Jinja2Templates(directory="templates")
app.mount("/static", StaticFiles(directory=STATIC_FOLDER), name="static")

# ─────────────────────────────────────────────────────────────
# WebSocket Manager
# ─────────────────────────────────────────────────────────────
class ConnectionManager:
    def __init__(self):
        self.active_connections: List[WebSocket] = []

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self.active_connections.append(ws)

    def disconnect(self, ws: WebSocket):
        self.active_connections.remove(ws)

    async def broadcast(self, message: dict):
        dead = []
        for conn in self.active_connections:
            try:
                await conn.send_json(message)
            except Exception:
                dead.append(conn)
        for d in dead:
            self.active_connections.remove(d)

manager = ConnectionManager()

# ─────────────────────────────────────────────────────────────
# Startup: create tables + seed admin user
# ─────────────────────────────────────────────────────────────
@app.on_event("startup")
async def startup():
    create_tables()
    db = next(get_db())
    try:
        if not db.query(User).filter(User.username == "admin").first():
            db.add(User(username="admin", hashed_password=get_password_hash("admin123"), role="admin"))
        if not db.query(User).filter(User.username == "analyst").first():
            db.add(User(username="analyst", hashed_password=get_password_hash("analyst123"), role="analyst"))
        db.commit()
        logger.info("✅ Default users seeded")
    finally:
        db.close()

# ─────────────────────────────────────────────────────────────
# HTML Page Routes
# ─────────────────────────────────────────────────────────────
@app.get("/", response_class=HTMLResponse)
async def root(request: Request):
    return templates.TemplateResponse("login.html", {"request": request})

@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard_page(request: Request):
    return templates.TemplateResponse("dashboard.html", {"request": request})

@app.get("/upload", response_class=HTMLResponse)
async def upload_page(request: Request):
    return templates.TemplateResponse("upload.html", {"request": request})

@app.get("/investigate", response_class=HTMLResponse)
async def investigate_page(request: Request):
    return templates.TemplateResponse("investigate.html", {"request": request})

@app.get("/hospitals", response_class=HTMLResponse)
async def hospitals_page(request: Request):
    return templates.TemplateResponse("hospitals.html", {"request": request})

@app.get("/reports", response_class=HTMLResponse)
async def reports_page(request: Request):
    return templates.TemplateResponse("reports.html", {"request": request})

@app.get("/settings", response_class=HTMLResponse)
async def settings_page(request: Request):
    return templates.TemplateResponse("settings.html", {"request": request})

# ─────────────────────────────────────────────────────────────
# AUTH
# ─────────────────────────────────────────────────────────────
@app.post("/api/auth/token")
async def login(form_data: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    user = authenticate_user(db, form_data.username, form_data.password)
    if not user:
        raise HTTPException(status_code=400, detail="Invalid credentials")
    token = create_access_token({"sub": user.username, "role": user.role})
    return {"access_token": token, "token_type": "bearer", "role": user.role, "username": user.username}

@app.get("/api/auth/me")
async def get_me(current_user: User = Depends(require_user)):
    return {"username": current_user.username, "role": current_user.role}

# ─────────────────────────────────────────────────────────────
# WEBSOCKET
# ─────────────────────────────────────────────────────────────
@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            data = await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)

# ─────────────────────────────────────────────────────────────
# UPLOAD & PREDICT
# ─────────────────────────────────────────────────────────────
@app.post("/api/upload")
async def upload_and_predict(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user)
):
    if not file.filename.endswith(".csv"):
        raise HTTPException(status_code=400, detail="Only CSV files are accepted")

    batch_id = str(uuid.uuid4())[:8].upper()
    file_path = os.path.join(UPLOAD_FOLDER, f"{batch_id}_{file.filename}")

    # Save file
    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    # Validate columns
    try:
        df_check = pd.read_csv(file_path, nrows=5)
        cols_lower = [c.lower() for c in df_check.columns]
        required = ["claim_id", "patient_id", "hospital_id", "doctor_id",
                    "diagnosis_code", "treatment_code", "admission_date",
                    "discharge_date", "claim_amount", "approved_amount", "location"]
        missing = [r for r in required if r not in cols_lower]
        if missing:
            os.remove(file_path)
            return JSONResponse(status_code=422, content={"error": f"Missing columns: {missing}"})
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Cannot read CSV: {str(e)}")

    # Record batch
    username = current_user.username if current_user else "anonymous"
    batch = BatchUpload(batch_id=batch_id, filename=file.filename, status="processing", uploaded_by=username)
    db.add(batch)
    db.commit()

    # Broadcast processing start
    await manager.broadcast({"type": "processing_start", "batch_id": batch_id})

    try:
        output_path = os.path.join(OUTPUT_FOLDER, f"{batch_id}_output.csv")
        df_result = run_prediction(file_path, output_path)

        # Persist claims to DB
        high_risk_count = 0
        for _, row in df_result.iterrows():
            def g(col):
                for c in df_result.columns:
                    if c.lower() == col.lower():
                        return row.get(c, "")
                return ""

            risk_level = str(row.get("risk_level", "Low"))
            risk_score = float(row.get("risk_score", 0))
            flags = str(row.get("fraud_flags", ""))
            hospital_id = str(g("Hospital_ID"))

            claim = Claim(
                claim_id=str(g("Claim_ID")),
                patient_id=str(g("Patient_ID")),
                hospital_id=hospital_id,
                doctor_id=str(g("Doctor_ID")),
                diagnosis_code=str(g("Diagnosis_Code")),
                treatment_code=str(g("Treatment_Code")),
                admission_date=str(g("Admission_Date")),
                discharge_date=str(g("Discharge_Date")),
                claim_amount=float(g("Claim_Amount") or 0),
                approved_amount=float(g("Approved_Amount") or 0),
                location=str(g("Location")),
                risk_score=risk_score,
                risk_level=risk_level,
                fraud_flags=flags,
                batch_id=batch_id,
                status="Flagged" if risk_level == "High" else "Review" if risk_level == "Medium" else "Clear"
            )
            db.add(claim)

            if risk_level == "High":
                high_risk_count += 1
                alert = Alert(
                    claim_id=str(g("Claim_ID")),
                    hospital_id=hospital_id,
                    message=f"High-risk claim detected: Score {risk_score:.1f}. {flags[:200] if flags else 'Anomaly detected.'}",
                    severity="high"
                )
                db.add(alert)

        # Update hospital profiles
        hid_col = next((c for c in df_result.columns if c.lower() == "hospital_id"), None)
        if hid_col:
            for hosp_id, grp in df_result.groupby(hid_col):
                h = db.query(Hospital).filter(Hospital.hospital_id == str(hosp_id)).first()
                avg_risk = float(grp["risk_score"].mean())
                flagged = int((grp["risk_level"] == "High").sum())
                if not h:
                    h = Hospital(
                        hospital_id=str(hosp_id),
                        name=f"Hospital {hosp_id}",
                        location=str(grp.get("Location", pd.Series(["Unknown"])).iloc[0]) if "Location" in grp.columns else "Unknown",
                        total_claims=len(grp),
                        flagged_claims=flagged,
                        avg_risk_score=avg_risk,
                        risk_level="High" if avg_risk >= 70 else "Medium" if avg_risk >= 41 else "Low"
                    )
                    db.add(h)
                else:
                    h.total_claims += len(grp)
                    h.flagged_claims += flagged
                    h.avg_risk_score = round((h.avg_risk_score + avg_risk) / 2, 2)
                    h.risk_level = "High" if h.avg_risk_score >= 70 else "Medium" if h.avg_risk_score >= 41 else "Low"
                    h.last_updated = datetime.utcnow()

        # Update batch
        batch.total_records = len(df_result)
        batch.flagged_records = high_risk_count
        batch.status = "complete"
        db.commit()

        # Broadcast completion
        await manager.broadcast({
            "type": "processing_complete",
            "batch_id": batch_id,
            "total": len(df_result),
            "flagged": high_risk_count,
            "stats": _get_stats_dict(db)
        })

        return {
            "success": True,
            "batch_id": batch_id,
            "total_records": len(df_result),
            "flagged": high_risk_count,
            "risk_distribution": df_result["risk_level"].value_counts().to_dict()
        }

    except Exception as e:
        batch.status = "failed"
        db.commit()
        logger.error(f"Prediction error: {e}", exc_info=True)
        await manager.broadcast({"type": "processing_error", "batch_id": batch_id, "error": str(e)})
        raise HTTPException(status_code=500, detail=f"Prediction failed: {str(e)}")


def _get_stats_dict(db: Session) -> dict:
    total = db.query(func.count(Claim.id)).scalar() or 0
    flagged = db.query(func.count(Claim.id)).filter(Claim.risk_level == "High").scalar() or 0
    suspicious_amt = db.query(func.sum(Claim.claim_amount)).filter(Claim.risk_level == "High").scalar() or 0
    unread_alerts = db.query(func.count(Alert.id)).filter(Alert.is_read == False).scalar() or 0
    return {
        "total_claims": total,
        "flagged_claims": flagged,
        "suspicious_amount": round(float(suspicious_amt), 2),
        "unread_alerts": unread_alerts
    }

# ─────────────────────────────────────────────────────────────
# DASHBOARD STATS
# ─────────────────────────────────────────────────────────────
@app.get("/api/dashboard/stats")
async def dashboard_stats(db: Session = Depends(get_db)):
    return _get_stats_dict(db)

@app.get("/api/dashboard/risk-distribution")
async def risk_distribution(db: Session = Depends(get_db)):
    rows = db.query(Claim.risk_level, func.count(Claim.id)).group_by(Claim.risk_level).all()
    return {r[0]: r[1] for r in rows}

@app.get("/api/dashboard/trend")
async def fraud_trend(db: Session = Depends(get_db)):
    claims = db.query(Claim).order_by(Claim.created_at).all()
    trend = {}
    for c in claims:
        day = c.created_at.strftime("%Y-%m-%d") if c.created_at else "Unknown"
        if day not in trend:
            trend[day] = {"total": 0, "high": 0}
        trend[day]["total"] += 1
        if c.risk_level == "High":
            trend[day]["high"] += 1
    return [{"date": d, **v} for d, v in sorted(trend.items())]

@app.get("/api/dashboard/top-hospitals")
async def top_hospitals(db: Session = Depends(get_db)):
    hospitals = db.query(Hospital).order_by(Hospital.avg_risk_score.desc()).limit(5).all()
    return [{"hospital_id": h.hospital_id, "name": h.name, "avg_risk_score": h.avg_risk_score,
             "flagged_claims": h.flagged_claims, "risk_level": h.risk_level} for h in hospitals]

@app.get("/api/dashboard/location-heatmap")
async def location_heatmap(db: Session = Depends(get_db)):
    rows = db.query(Claim.location, func.count(Claim.id), func.avg(Claim.risk_score)).group_by(Claim.location).all()
    return [{"location": r[0], "count": r[1], "avg_risk": round(r[2] or 0, 2)} for r in rows]

# ─────────────────────────────────────────────────────────────
# CLAIMS
# ─────────────────────────────────────────────────────────────
@app.get("/api/claims")
async def get_claims(
    skip: int = 0,
    limit: int = 100,
    risk_level: Optional[str] = None,
    hospital_id: Optional[str] = None,
    min_risk: Optional[float] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    db: Session = Depends(get_db)
):
    q = db.query(Claim)
    if risk_level:
        q = q.filter(Claim.risk_level == risk_level)
    if hospital_id:
        q = q.filter(Claim.hospital_id == hospital_id)
    if min_risk is not None:
        q = q.filter(Claim.risk_score >= min_risk)
    if date_from:
        q = q.filter(Claim.admission_date >= date_from)
    if date_to:
        q = q.filter(Claim.admission_date <= date_to)

    total = q.count()
    claims = q.order_by(Claim.risk_score.desc()).offset(skip).limit(limit).all()
    return {
        "total": total,
        "claims": [{
            "id": c.id, "claim_id": c.claim_id, "patient_id": c.patient_id,
            "hospital_id": c.hospital_id, "doctor_id": c.doctor_id,
            "diagnosis_code": c.diagnosis_code, "treatment_code": c.treatment_code,
            "admission_date": c.admission_date, "discharge_date": c.discharge_date,
            "claim_amount": c.claim_amount, "approved_amount": c.approved_amount,
            "location": c.location, "risk_score": c.risk_score,
            "risk_level": c.risk_level, "status": c.status,
            "fraud_flags": c.fraud_flags
        } for c in claims]
    }

@app.get("/api/claims/{claim_id}/explain")
async def explain_claim(claim_id: str, db: Session = Depends(get_db)):
    claim = db.query(Claim).filter(Claim.claim_id == claim_id).first()
    if not claim:
        raise HTTPException(status_code=404, detail="Claim not found")

    explanations = []
    flags = claim.fraud_flags.split("|") if claim.fraud_flags else []
    for f in flags:
        if f.strip():
            explanations.append(f.strip())

    # Additional rule checks
    if claim.risk_score >= 70:
        explanations.append(f"ML anomaly score of {claim.risk_score:.1f} indicates statistical outlier")

    # Duplicate patient check
    dup_count = db.query(func.count(Claim.id)).filter(Claim.patient_id == claim.patient_id).scalar()
    if dup_count and dup_count > 1:
        explanations.append(f"Patient {claim.patient_id} has {dup_count} claims (potential duplicate billing)")

    if not explanations:
        explanations.append("No specific fraud indicators detected — low-risk claim")

    return {
        "claim_id": claim_id,
        "risk_score": claim.risk_score,
        "risk_level": claim.risk_level,
        "explanations": explanations,
        "summary": f"This claim has a fraud risk score of {claim.risk_score:.1f}/100 classified as {claim.risk_level} risk."
    }

# ─────────────────────────────────────────────────────────────
# HOSPITALS
# ─────────────────────────────────────────────────────────────
@app.get("/api/hospitals")
async def get_hospitals(db: Session = Depends(get_db)):
    hospitals = db.query(Hospital).order_by(Hospital.avg_risk_score.desc()).all()
    return [{
        "hospital_id": h.hospital_id, "name": h.name, "location": h.location,
        "total_claims": h.total_claims, "flagged_claims": h.flagged_claims,
        "avg_risk_score": h.avg_risk_score, "risk_level": h.risk_level,
        "last_updated": h.last_updated.isoformat() if h.last_updated else None
    } for h in hospitals]

@app.get("/api/hospitals/{hospital_id}")
async def get_hospital_detail(hospital_id: str, db: Session = Depends(get_db)):
    h = db.query(Hospital).filter(Hospital.hospital_id == hospital_id).first()
    if not h:
        raise HTTPException(status_code=404, detail="Hospital not found")
    claims = db.query(Claim).filter(Claim.hospital_id == hospital_id).order_by(Claim.risk_score.desc()).limit(50).all()
    return {
        "hospital": {
            "hospital_id": h.hospital_id, "name": h.name, "location": h.location,
            "total_claims": h.total_claims, "flagged_claims": h.flagged_claims,
            "avg_risk_score": h.avg_risk_score, "risk_level": h.risk_level
        },
        "claims": [{
            "claim_id": c.claim_id, "claim_amount": c.claim_amount,
            "risk_score": c.risk_score, "risk_level": c.risk_level,
            "admission_date": c.admission_date, "status": c.status
        } for c in claims]
    }

# ─────────────────────────────────────────────────────────────
# ALERTS
# ─────────────────────────────────────────────────────────────
@app.get("/api/alerts")
async def get_alerts(db: Session = Depends(get_db)):
    alerts = db.query(Alert).order_by(Alert.created_at.desc()).limit(50).all()
    return [{
        "id": a.id, "claim_id": a.claim_id, "hospital_id": a.hospital_id,
        "message": a.message, "severity": a.severity, "is_read": a.is_read,
        "created_at": a.created_at.isoformat() if a.created_at else None
    } for a in alerts]

@app.post("/api/alerts/{alert_id}/read")
async def mark_alert_read(alert_id: int, db: Session = Depends(get_db)):
    alert = db.query(Alert).filter(Alert.id == alert_id).first()
    if alert:
        alert.is_read = True
        db.commit()
    return {"success": True}

@app.post("/api/alerts/read-all")
async def mark_all_read(db: Session = Depends(get_db)):
    db.query(Alert).update({"is_read": True})
    db.commit()
    return {"success": True}

# ─────────────────────────────────────────────────────────────
# REPORTS
# ─────────────────────────────────────────────────────────────
@app.get("/api/reports/summary")
async def report_summary(db: Session = Depends(get_db)):
    stats = _get_stats_dict(db)
    high_risk = db.query(Claim).filter(Claim.risk_level == "High").order_by(Claim.risk_score.desc()).limit(20).all()
    top_hospitals = db.query(Hospital).order_by(Hospital.avg_risk_score.desc()).limit(5).all()
    return {
        "stats": stats,
        "high_risk_claims": [{
            "claim_id": c.claim_id, "hospital_id": c.hospital_id,
            "claim_amount": c.claim_amount, "risk_score": c.risk_score,
            "location": c.location, "fraud_flags": c.fraud_flags
        } for c in high_risk],
        "top_hospitals": [{
            "hospital_id": h.hospital_id, "avg_risk_score": h.avg_risk_score,
            "flagged_claims": h.flagged_claims, "risk_level": h.risk_level
        } for h in top_hospitals],
        "generated_at": datetime.utcnow().isoformat()
    }

@app.get("/api/reports/download-csv")
async def download_csv(db: Session = Depends(get_db)):
    claims = db.query(Claim).filter(Claim.risk_level == "High").all()
    df = pd.DataFrame([{
        "Claim_ID": c.claim_id, "Hospital_ID": c.hospital_id,
        "Claim_Amount": c.claim_amount, "Risk_Score": c.risk_score,
        "Risk_Level": c.risk_level, "Location": c.location,
        "Fraud_Flags": c.fraud_flags, "Status": c.status
    } for c in claims])
    path = os.path.join(OUTPUT_FOLDER, "high_risk_report.csv")
    df.to_csv(path, index=False)
    return FileResponse(path, media_type="text/csv", filename="high_risk_claims_report.csv")

# ─────────────────────────────────────────────────────────────
# SETTINGS
# ─────────────────────────────────────────────────────────────
_settings = {"fraud_threshold": 70, "alert_email": "admin@ayushman.gov.in", "auto_flag": True}

@app.get("/api/settings")
async def get_settings():
    return _settings

@app.post("/api/settings")
async def update_settings(data: dict):
    _settings.update(data)
    return {"success": True, "settings": _settings}

@app.delete("/api/data/clear")
async def clear_data(db: Session = Depends(get_db)):
    db.query(Claim).delete()
    db.query(Hospital).delete()
    db.query(Alert).delete()
    db.query(BatchUpload).delete()
    db.commit()
    return {"success": True, "message": "All data cleared"}