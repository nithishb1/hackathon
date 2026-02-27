"""
Database models for Ayushman Bharat Fraud Detection Agent
"""

from sqlalchemy import create_engine, Column, Integer, String, Float, DateTime, Text, Boolean
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from datetime import datetime

DATABASE_URL = "sqlite:///./fraud_detection.db"

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True)
    hashed_password = Column(String)
    role = Column(String, default="analyst")  # admin or analyst
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class Claim(Base):
    __tablename__ = "claims"

    id = Column(Integer, primary_key=True, index=True)
    claim_id = Column(String, index=True)
    patient_id = Column(String, index=True)
    hospital_id = Column(String, index=True)
    doctor_id = Column(String)
    diagnosis_code = Column(String)
    treatment_code = Column(String)
    admission_date = Column(String)
    discharge_date = Column(String)
    claim_amount = Column(Float)
    approved_amount = Column(Float)
    location = Column(String)
    risk_score = Column(Float, default=0.0)
    risk_level = Column(String, default="Low")
    status = Column(String, default="Pending")
    fraud_flags = Column(Text, default="")
    batch_id = Column(String, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class Hospital(Base):
    __tablename__ = "hospitals"

    id = Column(Integer, primary_key=True, index=True)
    hospital_id = Column(String, unique=True, index=True)
    name = Column(String)
    location = Column(String)
    total_claims = Column(Integer, default=0)
    flagged_claims = Column(Integer, default=0)
    avg_risk_score = Column(Float, default=0.0)
    risk_level = Column(String, default="Low")
    last_updated = Column(DateTime, default=datetime.utcnow)


class Alert(Base):
    __tablename__ = "alerts"

    id = Column(Integer, primary_key=True, index=True)
    claim_id = Column(String)
    hospital_id = Column(String)
    message = Column(Text)
    severity = Column(String, default="medium")
    is_read = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class BatchUpload(Base):
    __tablename__ = "batch_uploads"

    id = Column(Integer, primary_key=True, index=True)
    batch_id = Column(String, unique=True, index=True)
    filename = Column(String)
    total_records = Column(Integer, default=0)
    flagged_records = Column(Integer, default=0)
    status = Column(String, default="processing")  # processing, complete, failed
    uploaded_by = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def create_tables():
    Base.metadata.create_all(bind=engine)
