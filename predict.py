"""
Updated ML Prediction Module for Ayushman Bharat Fraud Detection Agent
Uses existing fraud_model2.pkl and scaler (1).pkl
"""

import pandas as pd
import numpy as np
import joblib
import os
from datetime import datetime

# ================================
# LOAD MODEL & SCALER
# ================================

MODEL_PATH = "fraud_model2.pkl"
SCALER_PATH = "scaler (1).pkl"

_model = None
_scaler = None


def load_model():
    global _model, _scaler
    if _model is None:
        if os.path.exists(MODEL_PATH):
            _model = joblib.load(MODEL_PATH)
            print("✅ Fraud model loaded")
        else:
            print("⚠️ Model not found, using fallback Isolation Forest")
            from sklearn.ensemble import IsolationForest
            _model = IsolationForest(contamination=0.1, random_state=42)

    if _scaler is None:
        if os.path.exists(SCALER_PATH):
            _scaler = joblib.load(SCALER_PATH)
            print("✅ Scaler loaded")
        else:
            _scaler = None
    return _model, _scaler


def classify_risk(score: float) -> str:
    if score >= 70:
        return "High"
    elif score >= 41:
        return "Medium"
    else:
        return "Low"


def generate_fraud_flags(row: pd.Series, hospital_avg: float) -> list:
    """Rule-based fraud explanation engine"""
    flags = []

    # Flag 1: Claim amount 2x hospital average
    if hospital_avg > 0 and row.get('Claim_Amount', 0) > 2 * hospital_avg:
        flags.append("Claim amount exceeds 2× hospital average")

    # Flag 2: Long stay anomaly
    try:
        admit = pd.to_datetime(row.get('Admission_Date', ''))
        discharge = pd.to_datetime(row.get('Discharge_Date', ''))
        stay_days = (discharge - admit).days
        if stay_days > 30:
            flags.append(f"Unusually long hospital stay ({stay_days} days)")
        elif stay_days < 0:
            flags.append("Discharge date before admission date")
    except Exception:
        pass

    # Flag 3: Over-approval
    claim_amt = row.get('Claim_Amount', 0)
    approved_amt = row.get('Approved_Amount', 0)
    if approved_amt > 0 and claim_amt > 0 and approved_amt > claim_amt:
        flags.append("Approved amount exceeds claimed amount (potential up-coding)")

    # Flag 4: Claim/approved ratio
    if approved_amt > 0 and claim_amt > 0:
        ratio = claim_amt / approved_amt
        if ratio > 3:
            flags.append(f"Claim amount is {ratio:.1f}× approved amount (suspicious billing)")

    return flags


def engineer_features(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()

    # Normalize column names
    df.columns = [c.strip() for c in df.columns]

    # Map standard column names to lowercase for processing
    col_map = {c.lower(): c for c in df.columns}

    def get_col(name: str, default=None):
        lc = name.lower()
        for c in df.columns:
            if c.lower() == lc:
                return df[c]
        return pd.Series([default] * len(df))

    patient_id_col = get_col("patient_id", "P0")
    hospital_id_col = get_col("hospital_id", "H0")

    # Use actual column names
    pid_col = next((c for c in df.columns if c.lower() == "patient_id"), None)
    hid_col = next((c for c in df.columns if c.lower() == "hospital_id"), None)
    amt_col = next((c for c in df.columns if c.lower() == "claim_amount"), None)

    # Feature: previous claims count per patient
    if pid_col:
        df['previous_claims_count'] = df[pid_col].map(df[pid_col].value_counts()).fillna(1)
    else:
        df['previous_claims_count'] = 1

    # Feature: cost deviation from hospital average
    if hid_col and amt_col:
        hospital_mean = df.groupby(hid_col)[amt_col].transform('mean')
        df['cost_deviation'] = (df[amt_col] / hospital_mean).replace([np.inf, -np.inf], 1).fillna(1)
    else:
        df['cost_deviation'] = 1.0

    # Feature: claim amount (raw)
    if amt_col:
        df['claim_amount_feat'] = pd.to_numeric(df[amt_col], errors='coerce').fillna(0)
    else:
        df['claim_amount_feat'] = 0

    # Feature: stay duration
    adm_col = next((c for c in df.columns if c.lower() == "admission_date"), None)
    dis_col = next((c for c in df.columns if c.lower() == "discharge_date"), None)
    if adm_col and dis_col:
        try:
            df['stay_days'] = (
                pd.to_datetime(df[dis_col], errors='coerce') -
                pd.to_datetime(df[adm_col], errors='coerce')
            ).dt.days.fillna(0).clip(lower=0)
        except Exception:
            df['stay_days'] = 0
    else:
        df['stay_days'] = 0

    # Feature: approved vs claim ratio
    app_col = next((c for c in df.columns if c.lower() == "approved_amount"), None)
    if amt_col and app_col:
        claim_amt = pd.to_numeric(df[amt_col], errors='coerce').fillna(1)
        approv_amt = pd.to_numeric(df[app_col], errors='coerce').fillna(1)
        df['approval_ratio'] = (claim_amt / approv_amt.replace(0, 1)).clip(0, 10)
    else:
        df['approval_ratio'] = 1.0

    return df


def run_prediction(input_path: str, output_path: str = None) -> pd.DataFrame:
    print(f"📥 Reading: {input_path}")
    df = pd.read_csv(input_path)
    original_df = df.copy()

    model, scaler = load_model()

    # Engineer features
    df_feat = engineer_features(df)

    FEATURE_COLS = ['previous_claims_count', 'cost_deviation', 'claim_amount_feat', 'stay_days', 'approval_ratio']

    # Ensure features exist
    for col in FEATURE_COLS:
        if col not in df_feat.columns:
            df_feat[col] = 0

    X = df_feat[FEATURE_COLS].copy()

    # Handle scaler
    if scaler is not None:
        try:
            # Try to use existing scaler feature names
            expected = list(scaler.feature_names_in_) if hasattr(scaler, 'feature_names_in_') else FEATURE_COLS
            for col in expected:
                if col not in X.columns:
                    X[col] = 0
            X_use = X[expected] if all(c in X.columns for c in expected) else X[FEATURE_COLS]
            X_scaled = scaler.transform(X_use)
        except Exception as e:
            print(f"⚠️ Scaler transform failed: {e}, using raw features")
            from sklearn.preprocessing import StandardScaler
            temp_scaler = StandardScaler()
            X_scaled = temp_scaler.fit_transform(X[FEATURE_COLS])
    else:
        from sklearn.preprocessing import StandardScaler
        temp_scaler = StandardScaler()
        X_scaled = temp_scaler.fit_transform(X[FEATURE_COLS])

    # Model prediction
    try:
        if hasattr(model, 'decision_function'):
            scores_raw = -model.decision_function(X_scaled)
        else:
            from sklearn.ensemble import IsolationForest
            fallback = IsolationForest(contamination=0.15, random_state=42)
            fallback.fit(X_scaled)
            scores_raw = -fallback.decision_function(X_scaled)
    except Exception as e:
        print(f"⚠️ Model prediction failed: {e}, using fallback")
        from sklearn.ensemble import IsolationForest
        fallback = IsolationForest(contamination=0.15, random_state=42)
        fallback.fit(X_scaled)
        scores_raw = -fallback.decision_function(X_scaled)

    # Normalize 0–100
    s_min, s_max = scores_raw.min(), scores_raw.max()
    if s_max == s_min:
        normalized = np.full(len(scores_raw), 30.0)
    else:
        normalized = ((scores_raw - s_min) / (s_max - s_min)) * 100

    # Add extra variance using rule-based components
    hid_col = next((c for c in original_df.columns if c.lower() == "hospital_id"), None)
    amt_col = next((c for c in original_df.columns if c.lower() == "claim_amount"), None)

    hospital_avgs = {}
    if hid_col and amt_col:
        hospital_avgs = original_df.groupby(hid_col)[amt_col].mean().to_dict()

    # Compute fraud flags for each row
    all_flags = []
    for i, row in original_df.iterrows():
        h_avg = hospital_avgs.get(row.get(hid_col, ""), 0) if hid_col else 0
        flags = generate_fraud_flags(row, h_avg)

        # Boost score based on rules
        boost = len(flags) * 8
        normalized[len(all_flags)] = min(100, normalized[len(all_flags)] + boost)
        all_flags.append("|".join(flags) if flags else "")

    result_df = original_df.copy()
    result_df['risk_score'] = normalized.round(2)
    result_df['risk_level'] = result_df['risk_score'].apply(classify_risk)
    result_df['fraud_flags'] = all_flags

    if output_path:
        os.makedirs(os.path.dirname(output_path) if os.path.dirname(output_path) else ".", exist_ok=True)
        result_df.to_csv(output_path, index=False)
        print(f"📁 Saved to {output_path}")

    print("✅ Prediction done:", result_df['risk_level'].value_counts().to_dict())
    return result_df