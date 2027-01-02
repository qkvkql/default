import os
import io
import requests
import pandas as pd
import numpy as np
from flask import Flask, render_template, request, jsonify, redirect, url_for, flash, session
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import func
from user_agents import parse
from datetime import datetime
from flask_login import UserMixin, login_user, LoginManager, login_required, logout_user, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from functools import wraps
import concurrent.futures
import threading
from dotenv import load_dotenv
from flask_wtf.csrf import CSRFProtect, generate_csrf
import json
import re
import calendar
import uuid
import time
from pathlib import Path
from decimal import Decimal, ROUND_HALF_UP
import shapely
from shapely.geometry import Polygon, Point
from shapely.ops import unary_union
from shapely.prepared import prep

load_dotenv()

app = Flask(__name__)

# --- CONFIGURATION ---
basedir = os.path.abspath(os.path.dirname(__file__))
instance_path = os.path.join(basedir, 'instance')
if not os.path.exists(instance_path):
    os.makedirs(instance_path)

app.config['SQLALCHEMY_DATABASE_URI'] = f'sqlite:///{os.path.join(instance_path, "visitors.db")}'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['SECRET_KEY'] = os.getenv('SECRET_KEY', 'dev-change-this-key')
app.config['WTF_CSRF_SECRET_KEY'] = os.getenv('WTF_CSRF_SECRET_KEY', app.config['SECRET_KEY'])
app.config['MAX_CONTENT_LENGTH'] = 32 * 1024 * 1024

db = SQLAlchemy(app)
csrf = CSRFProtect(app)

# --- TRANSLATIONS ---
TRANSLATIONS = {}
TRANSLATIONS_FILE = 'translations.json'
if os.path.exists(TRANSLATIONS_FILE):
    with open(TRANSLATIONS_FILE, 'r', encoding='utf-8') as f:
        TRANSLATIONS = json.load(f)

def get_translation(key, lang=None, **kwargs):
    """Get translation for a key, with optional format parameters"""
    if lang is None:
        lang = session.get('language', 'zh')
    keys = key.split('.')
    try:
        value = TRANSLATIONS.get(lang, TRANSLATIONS.get('en', {}))
        for k in keys:
            value = value[k]
        if kwargs:
            return value.format(**kwargs)
        return value
    except (KeyError, TypeError, AttributeError):
        # Fallback to English, then to key itself
        try:
            value = TRANSLATIONS.get('en', {})
            for k in keys:
                value = value[k]
            if kwargs:
                return value.format(**kwargs)
            return value
        except (KeyError, TypeError, AttributeError):
            return key

def get_current_language():
    """Get current language from session, default to 'en'"""
    return session.get('language', 'zh')

@app.context_processor
def inject_csrf_token():
    return dict(csrf_token=generate_csrf, t=get_translation, lang=get_current_language)

# --- LOGIN MANAGER ---
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

# --- CUSTOM DECORATORS ---
def admin_required(f):
    @wraps(f)
    @login_required
    def decorated_function(*args, **kwargs):
        if not current_user.is_admin:
            flash("Access denied.") 
            return redirect(url_for('home'))
        return f(*args, **kwargs)
    return decorated_function

def advanced_permission_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        # Check if user is authenticated and has advanced access
        if current_user.is_authenticated:
            if not (current_user.is_admin or current_user.user_level == 'advanced'):
                return jsonify({'status': 'error', 'message': 'Permission denied.'}), 403
        # Check if visitor has advanced access
        elif session.get('is_visitor_access') and session.get('visitor_level') == 'advanced':
            pass  # Allow access
        else:
            return jsonify({'status': 'error', 'message': 'Permission denied.'}), 403
        return f(*args, **kwargs)
    return decorated_function

# Decorator to allow Logged In Users OR Special Visitors
def auth_or_visitor_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        is_user = current_user.is_authenticated
        is_visitor = session.get('is_visitor_access')
        
        if not is_user and not is_visitor:
            # Check if this is a JSON request (POST with JSON content-type or GET with 'q' param)
            if request.content_type and 'application/json' in request.content_type:
                return jsonify({'status': 'error', 'message': 'Authentication required'}), 401
            if 'q' in request.args:
                return jsonify({'status': 'error', 'message': 'Authentication required'}), 401
            return redirect(url_for('login'))
            
        return f(*args, **kwargs)
    return decorated_function

# --- MODELS ---
class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(150), unique=True, nullable=False)
    password_hash = db.Column(db.String(150), nullable=False)
    is_admin = db.Column(db.Boolean, default=False)
    user_level = db.Column(db.String(20), default='basic')

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

class Visitor(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(150), nullable=True) 
    ip_address = db.Column(db.String(50))
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)
    country = db.Column(db.String(50))
    city = db.Column(db.String(50))
    device_type = db.Column(db.String(50))
    os = db.Column(db.String(50))
    browser = db.Column(db.String(50))
    device_brand = db.Column(db.String(50))

class Invitation(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(50), unique=True, nullable=False)
    platform = db.Column(db.String(50))
    note = db.Column(db.String(200))
    level_grant = db.Column(db.String(20), default='basic') 
    is_used = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    used_at = db.Column(db.DateTime, nullable=True)
    used_by = db.Column(db.String(150), nullable=True) 

with app.app_context():
    db.create_all()

# --- CACHE & STATION LOADING ---
GHCND_FILE = 'ghcnd-stations.txt'
GSOD_FILE = 'isd-history.txt'
SSOD_FILE = 'ghcnh-station-list.csv'
GSOD_LOCAL_DATA_DIR = r'D:\NOAA Data'
GSOD_LOCAL_CACHE = {}
CHINESE_STATION_DATA_PATH = r'D:\文档\国家站气温记录'
GHCND_DF = None
GSOD_DF = None
SSOD_DF = None
CHINESE_STATIONS_DF = None
CHINESE_STATION_FILES = {}
CHINESE_STATION_DATA_CACHE = {}
XLSX_DATASETS = {}
XLSX_STATION_INFO = {}
_USE_REQUEST_CONTEXT = object()
SSOD_API_REQUEST_SEMAPHORE = threading.BoundedSemaphore(8)

def load_ghcnd_stations():
    global GHCND_DF
    if os.path.exists(GHCND_FILE):
        print(f"Loading GHCND stations from {GHCND_FILE}...")
        col_specs = [(0, 11), (12, 20), (21, 30), (31, 37), (38, 40), (41, 71)]
        col_names = ['ID', 'LAT', 'LON', 'ELEV', 'STATE', 'NAME']
        try:
            df = pd.read_fwf(GHCND_FILE, colspecs=col_specs, names=col_names, header=None)
            df['LAT'] = pd.to_numeric(df['LAT'], errors='coerce')
            df['LON'] = pd.to_numeric(df['LON'], errors='coerce')
            df['ELEV'] = pd.to_numeric(df['ELEV'], errors='coerce')
            # Elevation Range Check: -500 to 9000 meters
            df.loc[(df['ELEV'] < -500) | (df['ELEV'] > 9000), 'ELEV'] = np.nan
            df['NAME'] = df['NAME'].str.strip()
            df['STATE'] = df['STATE'].fillna('')
            GHCND_DF = df
            print(f"Successfully loaded {len(df)} GHCND stations.")
        except Exception: pass

def load_gsod_stations():
    global GSOD_DF
    if os.path.exists(GSOD_FILE):
        print(f"Loading GSOD stations from {GSOD_FILE}...")
        col_specs = [(0, 6), (7, 12), (13, 42), (43, 45), (48, 50), (57, 64), (65, 73), (74, 81)]
        col_names = ['USAF', 'WBAN', 'NAME', 'CTRY', 'STATE', 'LAT', 'LON', 'ELEV']
        try:
            with open(GSOD_FILE, 'r') as f:
                lines = f.readlines()
            header_idx = 0
            for i, line in enumerate(lines[:50]):
                if "USAF" in line and "WBAN" in line:
                    header_idx = i
                    break
            df = pd.read_fwf(GSOD_FILE, colspecs=col_specs, names=col_names, header=None, skiprows=header_idx+1)
            df = df.dropna(subset=['USAF', 'WBAN'])
            df['ID'] = df['USAF'].astype(str).str.zfill(6) + df['WBAN'].astype(str).str.zfill(5)
            df['LAT'] = pd.to_numeric(df['LAT'], errors='coerce')
            df['LON'] = pd.to_numeric(df['LON'], errors='coerce')
            df['ELEV'] = pd.to_numeric(df['ELEV'], errors='coerce')
            # Elevation Range Check: -500 to 9000 meters
            df.loc[(df['ELEV'] < -500) | (df['ELEV'] > 9000), 'ELEV'] = np.nan
            df['NAME'] = df['NAME'].fillna('').astype(str).str.strip()
            df['CTRY'] = df['CTRY'].fillna('')
            df['STATE'] = df['STATE'].fillna('')
            GSOD_DF = df
            print(f"Successfully loaded {len(df)} GSOD stations.")
        except Exception: pass

def load_ssod_stations():
    """Load the GHCNh station catalog used by SSODv2."""
    global SSOD_DF
    if not os.path.exists(SSOD_FILE):
        return
    try:
        df = pd.read_csv(SSOD_FILE, dtype={'GHCN_ID': str, 'ISO_CODE': str, 'STATE': str})
        df = df.rename(columns={
            'GHCN_ID': 'ID', 'LATITUDE': 'LAT', 'LONGITUDE': 'LON',
            'ELEVATION': 'ELEV', 'ISO_CODE': 'CTRY'
        })
        df['ID'] = df['ID'].astype(str).str.strip()
        df['NAME'] = df['NAME'].fillna('').astype(str).str.strip()
        for column in ('LAT', 'LON', 'ELEV'):
            df[column] = pd.to_numeric(df[column], errors='coerce')
        df['CTRY'] = df['CTRY'].fillna('').astype(str).str.strip()
        df['STATE'] = df['STATE'].fillna('').astype(str).str.strip()
        SSOD_DF = df[['ID', 'NAME', 'LAT', 'LON', 'ELEV', 'CTRY', 'STATE']]
        print(f"Successfully loaded {len(df)} SSODv2 stations.")
    except Exception as exc:
        print(f"Could not load SSODv2 station list: {exc}")

def load_chinese_stations(data_path=None):
    """Load the Chinese station catalog and index each station workbook."""
    global CHINESE_STATIONS_DF, CHINESE_STATION_FILES, CHINESE_STATION_DATA_CACHE, CHINESE_STATION_DATA_PATH
    candidate_path = str(data_path).strip() if data_path is not None else CHINESE_STATION_DATA_PATH
    root = Path(candidate_path).expanduser()
    metadata_path = root / 'stations metadata.xlsx'
    station_folder = root / 'Data by Station'
    if not metadata_path.is_file():
        return False, f"Metadata workbook not found: {metadata_path}"
    try:
        metadata = pd.read_excel(metadata_path, dtype={'Station number': str})
        required = ['Station number', 'Station name', 'Latitude', 'Longitude', 'Elevation']
        if not all(column in metadata.columns for column in required):
            return False, 'Metadata workbook must contain Station number, Station name, Latitude, Longitude, and Elevation columns.'
        df = metadata[required].copy()
        df['ID'] = df['Station number'].fillna('').astype(str).str.strip().str.replace(r'\.0$', '', regex=True)
        df['NAME'] = df['Station name'].fillna('').astype(str).str.strip()
        df['LAT'] = pd.to_numeric(df['Latitude'], errors='coerce')
        df['LON'] = pd.to_numeric(df['Longitude'], errors='coerce')
        df['ELEV'] = pd.to_numeric(df['Elevation'], errors='coerce')
        df['CTRY'] = 'CN'
        df['STATE'] = df['NAME'].str.split('-', n=1).str[0].str.strip()
        df = df[df['ID'] != ''].drop_duplicates('ID').reset_index(drop=True)
        if not station_folder.is_dir():
            return False, f"Station data folder not found: {station_folder}"
        files = {}
        for file_path in station_folder.glob('*.csv'):
            match = re.match(r'^(\d+)_', file_path.name)
            if match:
                files[match.group(1)] = str(file_path)
        CHINESE_STATIONS_DF = df[['ID', 'NAME', 'LAT', 'LON', 'ELEV', 'CTRY', 'STATE']]
        CHINESE_STATION_FILES = files
        CHINESE_STATION_DATA_CACHE = {}
        CHINESE_STATION_DATA_PATH = candidate_path
        return True, f"Loaded {len(df)} stations; found data files for {len(files)} stations."
    except Exception as exc:
        return False, f"Could not load Chinese station metadata: {exc}"

load_ghcnd_stations()
load_gsod_stations()
load_ssod_stations()
load_chinese_stations()

def get_station_catalog(source):
    if source == 'GHCND':
        return GHCND_DF
    if source == 'GSOD':
        return GSOD_DF
    if source == 'SSODv2':
        return SSOD_DF
    if source == 'chinese':
        return CHINESE_STATIONS_DF
    return None

# --- HELPER FUNCTIONS ---
def clean_nan_for_json(obj):
    """Recursively replace NaN values with None for JSON serialization"""
    if isinstance(obj, dict):
        return {k: clean_nan_for_json(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [clean_nan_for_json(item) for item in obj]
    elif isinstance(obj, (float, np.floating)):
        if pd.isna(obj) or np.isnan(obj):
            return None
        return float(obj)
    elif isinstance(obj, (int, np.integer)):
        return int(obj)
    elif pd.isna(obj):
        return None
    return obj

def haversine_vectorized(lat1, lon1, lat2_series, lon2_series):
    R = 6371
    phi1, phi2 = np.radians(lat1), np.radians(lat2_series)
    dphi = np.radians(lat2_series - lat1)
    dlambda = np.radians(lon2_series - lon1)
    a = np.sin(dphi/2)**2 + np.cos(phi1)*np.cos(phi2) * np.sin(dlambda/2)**2
    c = 2 * np.arctan2(np.sqrt(a), np.sqrt(1-a))
    return R * c

def filter_valid_temperature_records(df, valid_temperature_range=None):
    """Drop missing and out-of-range temperatures consistently across sources."""
    if df.empty or 'DATA_VALUE' not in df.columns:
        return df
    df = df.copy()
    df['DATA_VALUE'] = pd.to_numeric(df['DATA_VALUE'], errors='coerce')
    low, high = valid_temperature_range or get_valid_temperature_range()
    return df[df['DATA_VALUE'].gt(low) & df['DATA_VALUE'].lt(high)].reset_index(drop=True)

def get_valid_temperature_range():
    """Read and remember the user's Celsius bounds for this session."""
    default_low, default_high = -110.0, 70.0
    payload = request.get_json(silent=True) if request.method in {'POST', 'PUT', 'PATCH'} else None
    payload = payload if isinstance(payload, dict) else {}
    low_value = payload.get('valid_temp_low', request.args.get('valid_temp_low'))
    high_value = payload.get('valid_temp_high', request.args.get('valid_temp_high'))
    low_value = session.get('valid_temp_low', default_low) if low_value is None else low_value
    high_value = session.get('valid_temp_high', default_high) if high_value is None else high_value
    try:
        low, high = float(low_value), float(high_value)
        if not np.isfinite(low) or not np.isfinite(high) or low >= high:
            raise ValueError
    except (TypeError, ValueError):
        low = float(session.get('valid_temp_low', default_low))
        high = float(session.get('valid_temp_high', default_high))
    session['valid_temp_low'] = low
    session['valid_temp_high'] = high
    return low, high

def get_period_season_name(period_mode, hemisphere='north'):
    """Map the fixed period boundaries to the local hemisphere's season."""
    is_winter = (hemisphere == 'north' and period_mode == 'p1') or \
                (hemisphere == 'south' and period_mode == 'p2')
    return 'winter' if is_winter else 'summer'

def calculate_advanced_seasonal_stats(records, season, hemisphere, period_mode,
                                      calendar_month, min_valid_core_days):
    """Return i1-i8 and the weighted cold/hot score for one station.

    ``records`` must already be clipped to the requested start/end dates and
    must not have the Month Focus filter applied. The definitions below use
    pooled daily TAVG values except i3, which first averages each YYYY-MM.

    i1: pooled TAVG in the selected coldest/hottest calendar month.
    i2: the more extreme period average: winter uses each period's lowest
        TMIN; summer uses each period's highest TMAX.
    i4: the other period average: winter uses lowest TMAX; summer uses highest
        TMIN. Each element/period qualifies independently when it has at least
        ``min_valid_core_days`` records in the 3-month seasonal core.
    i3: lowest/highest monthly mean TAVG among individual calendar months.
    i5: pooled TAVG in the seasonal 3-month core.
    i6: highest TMAX / lowest TMIN in the selected calendar month.
    i7: lowest TMIN / highest TMAX in the full requested date span.
    i8: pooled mean of every TAVG record in the full requested date span.

    Season periods follow Period Stats boundaries: p1 is Jul 16-Jul 15 and
    p2 is Jan 16-Jan 15. Missing any input item makes the score unavailable.
    Score formulas are Σ((0 - iN) * weightN) for winter station_0 and
    Σ((iN - 25) * weightN) for summer station_1. Both seasons use weights
    [35%, 20%, 15%, 10%, 8%, 5%, 5%, 2%] in i1-i8 order. Since i2 is always
    the more extreme seasonal-period item, it has the larger weight.
    """
    empty_result = {f'i{index}': '-' for index in range(1, 9)}
    empty_result['score'] = '-'
    if records is None or records.empty:
        return empty_result

    is_cold = season == 'winter'
    core_is_djf = (hemisphere == 'north' and is_cold) or (hemisphere == 'south' and not is_cold)
    core_months = [12, 1, 2] if core_is_djf else [6, 7, 8]
    by_element = {
        element: records[records['ELEMENT'] == element]
        for element in ('TMIN', 'TAVG', 'TMAX')
    }
    tmin_df, tavg_df, tmax_df = by_element['TMIN'], by_element['TAVG'], by_element['TMAX']

    def mean_or_dash(values):
        values = pd.Series(values).dropna()
        return float(values.mean()) if not values.empty else '-'

    def extreme_or_dash(values, method):
        values = pd.Series(values).dropna()
        if values.empty:
            return '-'
        return float(values.min() if method == 'min' else values.max())

    selected_month_avg = tavg_df.loc[tavg_df['DATE'].dt.month == calendar_month, 'DATA_VALUE']
    monthly_tavg_means = tavg_df.groupby(tavg_df['DATE'].dt.to_period('M'))['DATA_VALUE'].mean()
    single_month_avg = (
        float(monthly_tavg_means.min() if is_cold else monthly_tavg_means.max())
        if not monthly_tavg_means.empty else '-'
    )

    # Group daily records into Period Stats season-years before finding each
    # period extreme. Core-day counts are checked separately for TMIN/TMAX.
    season_records = records.copy()
    season_records['Season_Year'] = season_records['DATE'].dt.year
    if period_mode == 'p1':
        before_period_start = (
            (season_records['DATE'].dt.month < 7) |
            ((season_records['DATE'].dt.month == 7) & (season_records['DATE'].dt.day < 16))
        )
    else:
        before_period_start = (
            (season_records['DATE'].dt.month == 1) & (season_records['DATE'].dt.day < 16)
        )
    season_records.loc[before_period_start, 'Season_Year'] -= 1

    period_extrema = {'TMIN': [], 'TMAX': []}
    for _, period_records in season_records.groupby('Season_Year'):
        core_records = period_records[period_records['DATE'].dt.month.isin(core_months)]
        for element in ('TMIN', 'TMAX'):
            element_core = core_records[core_records['ELEMENT'] == element]
            if element_core['DATE'].nunique() < min_valid_core_days:
                continue
            values = period_records.loc[period_records['ELEMENT'] == element, 'DATA_VALUE'].dropna()
            if not values.empty:
                period_extrema[element].append(float(values.min() if is_cold else values.max()))

    core_tavg = tavg_df.loc[tavg_df['DATE'].dt.month.isin(core_months), 'DATA_VALUE']
    if is_cold:
        i6 = extreme_or_dash(
            tmax_df.loc[tmax_df['DATE'].dt.month == calendar_month, 'DATA_VALUE'], 'max'
        )
        i7 = extreme_or_dash(tmin_df['DATA_VALUE'], 'min')
    else:
        i6 = extreme_or_dash(
            tmin_df.loc[tmin_df['DATE'].dt.month == calendar_month, 'DATA_VALUE'], 'min'
        )
        i7 = extreme_or_dash(tmax_df['DATA_VALUE'], 'max')

    # Keep the item-to-weight mapping explicit to make score changes auditable.
    i_values = {
        'i1': mean_or_dash(selected_month_avg),
        'i2': mean_or_dash(period_extrema['TMIN' if is_cold else 'TMAX']),
        'i3': single_month_avg,
        'i4': mean_or_dash(period_extrema['TMAX' if is_cold else 'TMIN']),
        'i5': mean_or_dash(core_tavg),
        'i6': i6,
        'i7': i7,
        'i8': mean_or_dash(tavg_df['DATA_VALUE']),
    }
    result = dict(i_values)
    weights = {
        'i1': 0.35,
        'i2': 0.20,
        'i3': 0.15,
        'i4': 0.10,
        'i5': 0.08, 'i6': 0.05, 'i7': 0.05, 'i8': 0.02,
    }
    if all(isinstance(value, (int, float)) and np.isfinite(value) for value in i_values.values()):
        baseline = 0 if is_cold else 25
        # Cold items measure distance below the 0 C baseline; hot items measure
        # distance above 25 C. Item weights and ordering are otherwise shared.
        direction = -1 if is_cold else 1
        result['score'] = float(sum(
            (i_values[item] - baseline) * direction * weight
            for item, weight in weights.items()
        ))
    else:
        result['score'] = '-'
    return result

def calculate_running_mean(records, season, consecutive_days=30, running_mean_what='avg'):
    """Calculate lowest (winter) or highest (summer) strict consecutive N-day mean.

    Uses ``records`` clipped to the selected date range (without Month Focus).
    Windows with missing calendar days are skipped, and the winning mean is
    rounded half-up to 2 decimal places using exact ``Decimal`` arithmetic.
    Returns ``{'val': str, 'ranges': [{'start': str, 'end': str}, ...]}``.
    """
    empty = {'val': '-', 'ranges': []}
    if records is None or records.empty:
        return empty
    try:
        window_days = int(consecutive_days)
    except (TypeError, ValueError):
        window_days = 30
    if window_days < 1:
        window_days = 30

    element_map = {'min': 'TMIN', 'max': 'TMAX', 'avg': 'TAVG'}
    element = element_map.get(str(running_mean_what).lower(), 'TAVG')
    sub = records.loc[records['ELEMENT'] == element, ['DATE', 'DATA_VALUE']].dropna(subset=['DATE', 'DATA_VALUE']).copy()
    if len(sub) < window_days:
        return empty

    sub['DATE'] = sub['DATE'].dt.normalize()
    sub = sub.drop_duplicates(subset=['DATE'], keep='first').sort_values('DATE').reset_index(drop=True)
    if len(sub) < window_days:
        return empty

    is_winter = season == 'winter'
    groups = sub['DATE'].diff().ne(pd.Timedelta(days=1)).cumsum()
    best_float_sum = None
    kept_runs = []

    for _, run in sub.groupby(groups, sort=False):
        values = run['DATA_VALUE'].to_numpy(dtype=float)
        if len(values) < window_days:
            continue
        dates = run['DATE'].dt.strftime('%Y-%m-%d').to_numpy()
        cumsum = np.empty(len(values) + 1, dtype=float)
        cumsum[0] = 0.0
        np.cumsum(values, out=cumsum[1:])
        window_sums = cumsum[window_days:] - cumsum[:-window_days]
        run_best = float(window_sums.min() if is_winter else window_sums.max())
        tol = max(1e-7, abs(run_best) * 1e-9)

        if best_float_sum is None:
            best_float_sum = run_best
            kept_runs = [(values, dates, window_sums)]
        elif (is_winter and run_best < best_float_sum - tol) or (not is_winter and run_best > best_float_sum + tol):
            best_float_sum = run_best
            kept_runs = [(values, dates, window_sums)]
        elif abs(run_best - best_float_sum) <= max(tol, abs(best_float_sum) * 1e-9):
            best_float_sum = min(best_float_sum, run_best) if is_winter else max(best_float_sum, run_best)
            kept_runs.append((values, dates, window_sums))

    if not kept_runs:
        return empty

    final_tol = max(1e-7, abs(best_float_sum) * 1e-9)
    candidates = []
    for values, dates, window_sums in kept_runs:
        for idx in np.flatnonzero(np.abs(window_sums - best_float_sum) <= final_tol):
            window_values = values[idx:idx + window_days]
            exact_mean = sum((Decimal(str(v)) for v in window_values), Decimal(0)) / Decimal(window_days)
            candidates.append((exact_mean, str(dates[idx]), str(dates[idx + window_days - 1])))

    chosen_mean = min(c[0] for c in candidates) if is_winter else max(c[0] for c in candidates)
    rounded = chosen_mean.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    if rounded == 0:
        rounded = Decimal('0.00')
    ranges = sorted(
        [{'start': start, 'end': end} for mean, start, end in candidates if mean == chosen_mean],
        key=lambda item: (item['start'], item['end'])
    )
    return {'val': f"{rounded:.2f}", 'ranges': ranges}

def fetch_and_clean_data(source, station_id, start_date, end_date,
                         valid_temperature_range=None, xlsx_dataset_id=_USE_REQUEST_CONTEXT,
                         ssod_access_method='api', gsod_access_method='api',
                         raise_fetch_errors=False):
    # Resolve request-bound settings before entering any worker threads.
    if valid_temperature_range is None:
        valid_temperature_range = get_valid_temperature_range()
    if xlsx_dataset_id is _USE_REQUEST_CONTEXT:
        xlsx_dataset_id = session.get('xlsx_dataset_id')
    df = pd.DataFrame()
    if source == 'xlsx':
        dataset = XLSX_DATASETS.get(xlsx_dataset_id)
        if dataset is None:
            return df
        df = dataset[dataset['ID'] == str(station_id)].copy()
        if start_date:
            df = df[df['DATE'] >= pd.to_datetime(start_date)]
        if end_date:
            df = df[df['DATE'] <= pd.to_datetime(end_date)]
        return filter_valid_temperature_records(df, valid_temperature_range)
    if source == 'chinese':
        file_path = CHINESE_STATION_FILES.get(str(station_id))
        if not file_path:
            return df
        try:
            if file_path not in CHINESE_STATION_DATA_CACHE:
                required = ['Year', 'Month', 'Day', 'min', 'max', 'avg']
                frame = pd.read_csv(file_path, encoding='utf-8', usecols=required)
                if not all(column in frame.columns for column in required):
                    return df
                frame = frame[required].copy()
                for column in ('Year', 'Month', 'Day', 'min', 'max', 'avg'):
                    frame[column] = pd.to_numeric(frame[column], errors='coerce')
                frame = frame.dropna(subset=['Year', 'Month', 'Day'])
                frame['DATE'] = pd.to_datetime(dict(year=frame['Year'], month=frame['Month'], day=frame['Day']), errors='coerce')
                frame = frame.dropna(subset=['DATE'])
                frame['ID'] = str(station_id)
                frame = frame[['ID', 'DATE', 'min', 'avg', 'max']]
                CHINESE_STATION_DATA_CACHE[file_path] = frame
            df = CHINESE_STATION_DATA_CACHE[file_path]
            df = df.copy()
            if start_date: df = df[df['DATE'] >= pd.to_datetime(start_date)]
            if end_date: df = df[df['DATE'] <= pd.to_datetime(end_date)]
            df = df.melt(id_vars=['ID', 'DATE'], value_vars=['min', 'avg', 'max'], var_name='SOURCE_ELEMENT', value_name='DATA_VALUE')
            df['ELEMENT'] = df['SOURCE_ELEMENT'].map({'min': 'TMIN', 'avg': 'TAVG', 'max': 'TMAX'})
            df = df.drop(columns=['SOURCE_ELEMENT']).dropna(subset=['DATA_VALUE'])
            return filter_valid_temperature_records(df, valid_temperature_range)
        except Exception as exc:
            print(f"Chinese station retrieval failed for {station_id}: {exc}")
            return pd.DataFrame()
    if source == 'GHCND':
        url = f'https://noaa-ghcn-pds.s3.amazonaws.com/csv/by_station/{station_id}.csv'
        last_error = None
        for attempt in range(3):
            try:
                resp = requests.get(url, timeout=(10, 60))
                if resp.status_code != 200:
                    error = requests.HTTPError(f'GHCND request returned HTTP {resp.status_code} for station {station_id}')
                    if resp.status_code < 500 and resp.status_code != 429:
                        if raise_fetch_errors:
                            raise error
                        return df
                    raise error
                df = pd.read_csv(io.StringIO(resp.text), parse_dates=['DATE'], usecols=['ID', 'DATE', 'ELEMENT', 'DATA_VALUE'])
                if start_date: df = df[df['DATE'] >= start_date]
                if end_date: df = df[df['DATE'] <= end_date]
                df = df[df['ELEMENT'].isin(['TMIN', 'TAVG', 'TMAX'])].copy()
                df['DATA_VALUE'] = df['DATA_VALUE'] / 10.0
                last_error = None
                break
            except Exception as exc:
                last_error = exc
                if isinstance(exc, requests.HTTPError) and resp.status_code < 500 and resp.status_code != 429:
                    break
                if attempt < 2:
                    time.sleep(0.5 * (2 ** attempt))
        if last_error is not None:
            if raise_fetch_errors:
                raise RuntimeError(f'GHCND retrieval failed for station {station_id} after 3 attempts: {last_error}') from last_error
            return pd.DataFrame()
    elif source == 'GSOD':
        if gsod_access_method == 'local':
            try:
                local_root = Path(GSOD_LOCAL_DATA_DIR)
                station_key = str(station_id).split(' - ')[0].strip().zfill(11)
                start_ts = pd.to_datetime(start_date, errors='coerce') if start_date else pd.NaT
                end_ts = pd.to_datetime(end_date, errors='coerce') if end_date else pd.NaT
                first_year = start_ts.year if pd.notna(start_ts) else 1929
                last_year = end_ts.year if pd.notna(end_ts) else 2025
                frames = []
                if local_root.is_dir() and first_year <= last_year:
                    for year in range(first_year, last_year + 1):
                        file_path = local_root / str(year) / f'{station_key}.csv'
                        if not file_path.is_file():
                            continue
                        cache_key = str(file_path)
                        if cache_key not in GSOD_LOCAL_CACHE:
                            GSOD_LOCAL_CACHE[cache_key] = pd.read_csv(
                                file_path, usecols=['STATION', 'DATE', 'TEMP', 'MAX', 'MIN'],
                                dtype={'STATION': str}, low_memory=False
                            )
                        frames.append(GSOD_LOCAL_CACHE[cache_key])

                if frames:
                    temp_df = pd.concat(frames, ignore_index=True)
                    temp_df['DATE'] = pd.to_datetime(temp_df['DATE'], errors='coerce')
                    for col in ['TEMP', 'MAX', 'MIN']:
                        values = pd.to_numeric(
                            temp_df[col].astype(str).str.replace('*', '', regex=False).str.strip(),
                            errors='coerce'
                        )
                        values = values.where(values.abs() < 999)
                        temp_df[col] = ((values - 32) * 5.0 / 9.0).round(1)
                    temp_df = temp_df.rename(columns={'TEMP': 'TAVG', 'MAX': 'TMAX', 'MIN': 'TMIN'})
                    df = temp_df.melt(
                        id_vars=['STATION', 'DATE'], value_vars=['TAVG', 'TMAX', 'TMIN'],
                        var_name='ELEMENT', value_name='DATA_VALUE'
                    )
                    df = df.rename(columns={'STATION': 'ID'}).dropna(subset=['DATE', 'DATA_VALUE'])
                    if start_date:
                        df = df[df['DATE'] >= pd.to_datetime(start_date)]
                    if end_date:
                        df = df[df['DATE'] <= pd.to_datetime(end_date)]
            except Exception as exc:
                print(f'Local GSOD retrieval failed for {station_id}: {exc}')
        else:
            api_url = "https://www.ncei.noaa.gov/access/services/data/v1"
            # GSOD API requires startDate and endDate
            s_date = start_date if start_date else '1800-01-01'
            e_date = end_date if end_date else datetime.now().strftime('%Y-%m-%d')

            params = {
                'dataset': 'global-summary-of-the-day', 'stations': station_id,
                'startDate': s_date, 'endDate': e_date,
                'dataTypes': 'TEMP,MAX,MIN', 'format': 'json', 'units': 'standard', 'includeStationName': 'false',
                'limit': 1000
            }
            try:
                resp = requests.get(api_url, params=params, timeout=15)
                if resp.status_code == 200:
                    raw_data = resp.json()
                    if raw_data:
                        temp_df = pd.DataFrame(raw_data)
                        temp_df['DATE'] = pd.to_datetime(temp_df['DATE'])
                        for col in ['TEMP', 'MAX', 'MIN']:
                            if col in temp_df.columns:
                                temp_df[col] = temp_df[col].astype(str).str.replace('*', '', regex=False)
                                temp_df[col] = pd.to_numeric(temp_df[col], errors='coerce')
                                temp_df[col] = (temp_df[col] - 32) * 5.0 / 9.0
                                temp_df[col] = temp_df[col].round(1)
                        temp_df = temp_df.rename(columns={'TEMP': 'TAVG', 'MAX': 'TMAX', 'MIN': 'TMIN'})
                        df = temp_df.melt(id_vars=['STATION', 'DATE'], value_vars=['TAVG', 'TMAX', 'TMIN'], var_name='ELEMENT', value_name='DATA_VALUE')
                        df = df.rename(columns={'STATION': 'ID'})
                        df = df.dropna(subset=['DATA_VALUE'])
            except Exception: pass
    elif source == 'SSODv2':
        # SSODv2 supports both NOAA's Data Service API and bulk station CSVs.
        root_url = 'https://www.ncei.noaa.gov/oa/synoptic-summary-of-the-day/v2/access'
        try:
            frames = []
            if ssod_access_method != 'bulk':
                api_url = 'https://www.ncei.noaa.gov/access/services/data/v1'
                api_end_date = pd.to_datetime(end_date, errors='coerce') if end_date else pd.Timestamp.now()
                if pd.isna(api_end_date) or api_end_date > pd.Timestamp.now().normalize():
                    api_end_date = pd.Timestamp.now().normalize()
                api_start_date = pd.to_datetime(start_date, errors='coerce') if start_date else pd.Timestamp('1800-01-01')
                if pd.isna(api_start_date):
                    return df
                # SSOD records begin in 1900, and NOAA may return an empty
                # response when a station is queried across an excessively
                # broad period. Fetch decade-sized windows and combine them.
                api_start_date = max(api_start_date, pd.Timestamp('1900-01-01'))
                if api_start_date > api_end_date:
                    return df
                api_windows = []
                window_start = api_start_date
                while window_start <= api_end_date:
                    window_end = min(
                        api_end_date,
                        window_start + pd.DateOffset(years=10) - pd.Timedelta(days=1)
                    )
                    api_windows.append({
                        'dataset': 'synoptic-summary-of-the-day-v2',
                        'stations': station_id,
                        'startDate': window_start.strftime('%Y-%m-%d'),
                        'endDate': window_end.strftime('%Y-%m-%d'),
                        'format': 'csv',
                        'includeStationName': 'false'
                    })
                    window_start = window_end + pd.Timedelta(days=1)

                def fetch_api_window(params):
                    with SSOD_API_REQUEST_SEMAPHORE:
                        resp = requests.get(api_url, params=params, timeout=30)
                    resp.raise_for_status()
                    if not resp.text.strip():
                        return None
                    return pd.read_csv(io.StringIO(resp.text), low_memory=False)

                with concurrent.futures.ThreadPoolExecutor(
                    max_workers=min(4, len(api_windows))
                ) as executor:
                    for frame in executor.map(fetch_api_window, api_windows):
                        if frame is not None:
                            frames.append(frame)
            else:
                # Prefer smaller station/year files for short bounded queries;
                # use the station period-of-record file otherwise.
                start_ts = pd.to_datetime(start_date, errors='coerce') if start_date else pd.NaT
                end_ts = pd.to_datetime(end_date, errors='coerce') if end_date else pd.NaT
                if pd.notna(start_ts) and pd.notna(end_ts) and (end_ts.year - start_ts.year) <= 10:
                    url_groups = [
                        [
                            f"{root_url}/by-year/{year}/SSOD_{station_id}_{year}.csv",
                            f"{root_url}/by-year/{year}/ssod_{station_id}_{year}.csv"
                        ]
                        for year in range(start_ts.year, end_ts.year + 1)
                    ]
                else:
                    url_groups = [[
                        f"{root_url}/by-station/SSOD_{station_id}.csv",
                        f"{root_url}/by-station/ssod_{station_id}.csv"
                    ]]

                for url_group in url_groups:
                    for url in url_group:
                        resp = requests.get(url, timeout=30)
                        if resp.status_code == 404:
                            continue
                        resp.raise_for_status()
                        if resp.text.strip():
                            frames.append(pd.read_csv(io.StringIO(resp.text), low_memory=False))
                        break

            if frames:
                temp_df = pd.concat(frames, ignore_index=True)
                temp_df.columns = [str(column).strip().upper() for column in temp_df.columns]
                id_col = 'STATION' if 'STATION' in temp_df.columns else ('GHCN_ID' if 'GHCN_ID' in temp_df.columns else None)
                date_col = 'DATE' if 'DATE' in temp_df.columns else None
                value_columns = {
                    'MEAN_TEMPERATURE': 'TAVG',
                    'MIN_TEMPERATURE': 'TMIN',
                    'MAX_TEMPERATURE': 'TMAX'
                }
                available_values = [column for column in value_columns if column in temp_df.columns]
                if id_col and date_col and available_values:
                    date_text = temp_df[date_col].astype(str).str.strip()
                    compact_dates = date_text.str.fullmatch(r'\d{8}', na=False)
                    parsed_dates = pd.Series(pd.NaT, index=temp_df.index, dtype='datetime64[ns]')
                    parsed_dates.loc[compact_dates] = pd.to_datetime(
                        date_text.loc[compact_dates], format='%Y%m%d', errors='coerce'
                    )
                    parsed_dates.loc[~compact_dates] = pd.to_datetime(
                        date_text.loc[~compact_dates], errors='coerce'
                    )
                    temp_df['DATE'] = parsed_dates
                    for column in available_values:
                        values = temp_df[column].astype(str).str.replace('*', '', regex=False)
                        temp_df[column] = pd.to_numeric(values, errors='coerce')
                        temp_df.loc[temp_df[column] <= -9999, column] = np.nan
                    df = temp_df.melt(
                        id_vars=[id_col, 'DATE'], value_vars=available_values,
                        var_name='SOURCE_ELEMENT', value_name='DATA_VALUE'
                    )
                    df['ELEMENT'] = df['SOURCE_ELEMENT'].map(value_columns)
                    df = df.rename(columns={id_col: 'ID'}).drop(columns=['SOURCE_ELEMENT'])
                    df = df.dropna(subset=['DATE', 'DATA_VALUE'])
                    # SSODv2 CSV temperatures are in Celsius, matching GHCNh.
                    if start_date:
                        df = df[df['DATE'] >= pd.to_datetime(start_date)]
                    if end_date:
                        df = df[df['DATE'] <= pd.to_datetime(end_date)]
        except Exception as exc:
            print(f"SSODv2 retrieval failed for {station_id}: {exc}")
    return filter_valid_temperature_records(df, valid_temperature_range)

def get_xlsx_dataset():
    return XLSX_DATASETS.get(session.get('xlsx_dataset_id'))

def get_xlsx_station_metadata(station_id):
    name = XLSX_STATION_INFO.get(session.get('xlsx_dataset_id'), {}).get(str(station_id), '')
    return (f"{station_id} - {name}" if name else str(station_id), {'lat': '', 'lon': '', 'elev': ''})

@app.route('/set_chinese_station_path', methods=['POST'])
@auth_or_visitor_required
@csrf.exempt
def set_chinese_station_path():
    payload = request.get_json(silent=True) or {}
    path = str(payload.get('path', '')).strip()
    if not path:
        return jsonify({'status': 'error', 'message': 'Enter a data folder path.'}), 400
    ok, message = load_chinese_stations(path)
    if not ok:
        return jsonify({'status': 'error', 'message': message}), 400
    return jsonify({'status': 'ok', 'message': message, 'path': CHINESE_STATION_DATA_PATH})

@app.route('/upload_xlsx', methods=['POST'])
@auth_or_visitor_required
@csrf.exempt
def upload_xlsx():
    upload = request.files.get('file')
    if not upload or not upload.filename.lower().endswith('.xlsx'):
        return jsonify({'status': 'error', 'message': 'Please select an .xlsx file.'}), 400
    try:
        workbook = pd.ExcelFile(upload, engine='openpyxl')
        if len(workbook.sheet_names) != 1:
            return jsonify({'status': 'error', 'message': 'The workbook must contain exactly one worksheet.'}), 400
        frame = pd.read_excel(workbook, sheet_name=0, dtype={'Station number': str})
        required = ['Station number', 'Station name', 'Year', 'Month', 'Day', 'min', 'max', 'avg']
        if len(frame.columns) != 8 or list(frame.columns) != required:
            return jsonify({'status': 'error', 'message': 'The worksheet must have exactly these columns in order: ' + ', '.join(required)}), 400
        frame = frame[required].copy()
        frame['Station number'] = frame['Station number'].fillna('').astype(str).str.strip().str.replace(r'\.0$', '', regex=True)
        frame['Station name'] = frame['Station name'].fillna('').astype(str).str.strip()
        for col in ['Year', 'Month', 'Day', 'min', 'max', 'avg']:
            frame[col] = pd.to_numeric(frame[col], errors='coerce')
        frame = frame.dropna(subset=['Year', 'Month', 'Day'])
        frame['DATE'] = pd.to_datetime(dict(year=frame['Year'], month=frame['Month'], day=frame['Day']), errors='coerce')
        frame = frame.dropna(subset=['DATE'])
        frame = frame[frame['Station number'] != '']
        if frame.empty:
            return jsonify({'status': 'error', 'message': 'No valid station and date rows were found.'}), 400
        station_ids = frame['Station number'].drop_duplicates()
        if len(station_ids) != 1:
            return jsonify({'status': 'error', 'message': 'The workbook must contain daily records for exactly one station.'}), 400
        id_map = {'min': 'TMIN', 'max': 'TMAX', 'avg': 'TAVG'}
        id_columns = ['Station number', 'Station name', 'DATE']
        long_frame = frame.melt(id_vars=id_columns, value_vars=list(id_map), var_name='source_element', value_name='DATA_VALUE')
        long_frame['ELEMENT'] = long_frame['source_element'].map(id_map)
        long_frame = long_frame.dropna(subset=['DATA_VALUE'])
        long_frame = long_frame.rename(columns={'Station number': 'ID'})[['ID', 'DATE', 'ELEMENT', 'DATA_VALUE']]
        token = session.get('xlsx_dataset_id') or uuid.uuid4().hex
        session['xlsx_dataset_id'] = token
        XLSX_DATASETS[token] = long_frame
        station_id = station_ids.iloc[0]
        station_name = frame.loc[frame['Station name'] != '', 'Station name'].iloc[0] if (frame['Station name'] != '').any() else ''
        XLSX_STATION_INFO[token] = {station_id: station_name}
        return jsonify({'status': 'ok', 'station_count': 1, 'row_count': len(frame), 'station_id': station_id, 'station_name': station_name, 'filename': upload.filename})
    except Exception as exc:
        return jsonify({'status': 'error', 'message': f'Could not read workbook: {exc}'}), 400

@app.route('/api/multi-stations/id-set-columns', methods=['POST'])
@advanced_permission_required
@csrf.exempt
def multi_stations_id_set_columns():
    uploaded = request.files.get('file')
    if not uploaded or not uploaded.filename.lower().endswith('.xlsx'):
        return jsonify({'status': 'error', 'message': 'Please select an .xlsx file.'}), 400
    try:
        frame = pd.read_excel(uploaded, engine='openpyxl', nrows=0)
    except Exception as exc:
        return jsonify({'status': 'error', 'message': f'Could not read workbook: {exc}'}), 400
    return jsonify({'status': 'ok', 'columns': [str(col) for col in frame.columns]})


@app.route('/api/multi-stations/id-set-values', methods=['POST'])
@advanced_permission_required
@csrf.exempt
def multi_stations_id_set_values():
    uploaded = request.files.get('file')
    if not uploaded or not uploaded.filename.lower().endswith('.xlsx'):
        return jsonify({'status': 'error', 'message': 'Please select an .xlsx file.'}), 400
    column = request.form.get('column', '')
    if not column:
        return jsonify({'status': 'error', 'message': 'Please select an ID column.'}), 400
    try:
        frame = pd.read_excel(uploaded, engine='openpyxl', dtype=str)
        frame.columns = [str(col) for col in frame.columns]
    except Exception as exc:
        return jsonify({'status': 'error', 'message': f'Could not read workbook: {exc}'}), 400
    if column not in frame.columns:
        return jsonify({'status': 'error', 'message': 'Selected column was not found in the workbook.'}), 400
    selected = frame[column]
    if isinstance(selected, pd.DataFrame):
        selected = selected.iloc[:, 0]
    series = selected.dropna().astype(str).str.strip().str.replace(r'\.0$', '', regex=True)
    ids = list(dict.fromkeys(val for val in series if val))
    return jsonify({'status': 'ok', 'ids': ids})


# --- TRACKING ---
def get_ip_location(ip1):
    ip = '127.0.0.1'
    if ',' in ip1:
        ip = ip1.split(',')[0]
    else:
        ip = ip1
    if ip == '127.0.0.1': return "Local", "Local"
    try:
        response = requests.get(f'http://ip-api.com/json/{ip}', timeout=3)
        data = response.json()
        if data['status'] == 'success':
            return data.get('country', 'Unknown'), data.get('city', 'Unknown')
    except: pass
    return "Unknown", "Unknown"

@app.before_request
def track_visitor():
    if request.endpoint in ['static', 'search_stations', 'visitor_stats', 'clear_visitor_db', 'login', 'signup', 'logout', 'invitation']: 
        return
    if request.headers.getlist("X-Forwarded-For"): ip = request.headers.getlist("X-Forwarded-For")[0]
    else: ip = request.remote_addr
    ua_string = request.headers.get('User-Agent') or ''
    device_type = "PC"
    os_family, browser_family, device_brand = "Unknown", "Unknown", "Generic"
    try:
        user_agent = parse(ua_string) if ua_string else None
        if user_agent:
            if user_agent.is_mobile: device_type = "Mobile"
            if user_agent.is_tablet: device_type = "Tablet"
            os_family = user_agent.os.family
            browser_family = user_agent.browser.family
            device_brand = user_agent.device.brand or "Generic"
    except Exception:
        user_agent = None
    country, city = get_ip_location(ip)
    
    identity = "Visitor"
    if current_user.is_authenticated:
        identity = current_user.username
    elif session.get('is_visitor_access'):
        identity = "Special Visitor"

    new_visit = Visitor(
        username=identity,
        ip_address=ip,
        country=country,
        city=city,
        device_type=device_type,
        os=os_family,
        browser=browser_family,
        device_brand=device_brand
    )
    try:
        db.session.add(new_visit)
        db.session.commit()
    except Exception as e: print(f"Tracking Error: {e}")

# --- AUTH ROUTES ---
@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        user = User.query.filter_by(username=username).first()
        if user and user.check_password(password):
            login_user(user)
            session.pop('is_visitor_access', None)
            if user.is_admin: return redirect(url_for('visitor_stats'))
            else: return redirect(url_for('home'))
        else: flash('Invalid username or password')
    return render_template('login.html')

@app.route('/signup', methods=['GET', 'POST'])
def signup():
    # 1. SPECIAL VISITOR LOGIC
    code_str = request.args.get('guest')
    if code_str and code_str.startswith('as_visitor_'):
        invitation = Invitation.query.filter_by(code=code_str).first()
        # CHANGED: We check if it exists. We DO NOT mark it as used.
        # It allows unlimited reuse.
        if invitation:
            session['is_visitor_access'] = True
            # Check if this is an advanced visitor code
            if invitation.level_grant == 'advanced':
                session['visitor_level'] = 'advanced'
                flash("Welcome! You have advanced access.")
            else:
                session['visitor_level'] = 'basic'
                flash("Welcome! You have basic access.")
            return redirect(url_for('home'))
        else:
            flash("Invalid visitor access code.")
            return redirect(url_for('login'))

    is_admin_user = current_user.is_authenticated and current_user.is_admin
    is_first_user = (User.query.count() == 0)
    
    # 2. Check Invitation for Normal Signup
    if not is_first_user and not is_admin_user:
        if not code_str:
            flash("Invitation code required.")
            return render_template('signup.html')
        invitation = Invitation.query.filter_by(code=code_str).first()
        if not invitation:
            flash("Invalid invitation code.")
            return redirect(url_for('login'))
        if invitation.is_used:
            flash("This invitation code has already been used.")
            return redirect(url_for('login'))

    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        if User.query.filter_by(username=username).first():
            flash('Username already exists.')
            return redirect(url_for('signup', guest=code_str))
        
        user_level = 'basic' 
        if not is_first_user and not is_admin_user:
             invitation = Invitation.query.filter_by(code=code_str).first()
             if invitation and not invitation.is_used:
                 invitation.is_used = True
                 invitation.used_at = datetime.utcnow()
                 invitation.used_by = username
                 user_level = invitation.level_grant

        new_user = User(username=username, is_admin=is_first_user, user_level=user_level)
        new_user.set_password(password)
        db.session.add(new_user)
        db.session.commit()
        
        if not is_admin_user:
            login_user(new_user)
            if is_first_user: return redirect(url_for('visitor_stats'))
            return redirect(url_for('home'))
        else:
             flash(f"User {username} created successfully!")
             return redirect(url_for('visitor_stats'))

    return render_template('signup.html')

@app.route('/logout')
def logout():
    if current_user.is_authenticated:
        logout_user()
    session.pop('is_visitor_access', None)
    session.pop('visitor_level', None)
    return redirect(url_for('login'))

# --- INVITATION MANAGEMENT ---
@app.route('/invitation', methods=['GET', 'POST'])
@admin_required
def invitation_page():
    if request.method == 'POST':
        code = request.form.get('code')
        platform = request.form.get('platform')
        note = request.form.get('note')
        level = request.form.get('level')
        if code and platform and note:
            if Invitation.query.filter_by(code=code).first(): flash("Code already exists.")
            else:
                new_inv = Invitation(code=code, platform=platform, note=note, level_grant=level)
                db.session.add(new_inv)
                db.session.commit()
                flash("Invitation created.")
        else: flash("All fields required.")
        return redirect(url_for('invitation_page'))
    search_q = request.args.get('q', '').strip()
    limit = int(request.args.get('limit', 15))
    query = Invitation.query
    if search_q:
        query = query.filter((Invitation.code.contains(search_q)) | (Invitation.platform.contains(search_q)) | (Invitation.note.contains(search_q)))
    invitations = query.order_by(Invitation.created_at.desc()).limit(limit).all()
    return render_template('invitation.html', invitations=invitations, search_q=search_q, limit=limit)

@app.route('/invitation/edit/<int:id>', methods=['GET', 'POST'])
@admin_required
def edit_invitation(id):
    inv = Invitation.query.get_or_404(id)
    if request.method == 'POST':
        new_code = request.form.get('code')
        if new_code != inv.code and Invitation.query.filter_by(code=new_code).first():
            flash("Code already exists.")
            return redirect(url_for('edit_invitation', id=id))
        inv.code = new_code
        inv.platform = request.form.get('platform')
        inv.note = request.form.get('note')
        inv.level_grant = request.form.get('level')
        inv.is_used = True if request.form.get('is_used') else False
        if not inv.is_used: inv.used_by = None; inv.used_at = None
        db.session.commit()
        flash("Invitation updated.")
        return redirect(url_for('invitation_page'))
    return render_template('edit_invitation.html', inv=inv)

@app.route('/invitation/delete/<int:id>', methods=['POST'])
@admin_required
def delete_invitation(id):
    inv = Invitation.query.get_or_404(id)
    db.session.delete(inv)
    db.session.commit()
    flash("Invitation deleted.")
    return redirect(url_for('invitation_page'))

# --- APP ROUTES ---

@app.route('/')
def home():
    ghcnd_count = len(GHCND_DF) if GHCND_DF is not None else 0
    gsod_count = len(GSOD_DF) if GSOD_DF is not None else 0
    ssod_count = len(SSOD_DF) if SSOD_DF is not None else 0
    chinese_station_count = len(CHINESE_STATIONS_DF) if CHINESE_STATIONS_DF is not None else 0
    return render_template('index.html', ghcnd_count=ghcnd_count, gsod_count=gsod_count, ssod_count=ssod_count,
                           chinese_station_count=chinese_station_count, chinese_station_data_path=CHINESE_STATION_DATA_PATH)

@app.route('/nearby-places')
def nearby_places_page():
    return render_template('nearby_places.html')

@app.route('/api/nearby-places/columns', methods=['POST'])
def nearby_places_columns():
    uploaded = request.files.get('file')
    if not uploaded or not uploaded.filename:
        return jsonify({'error': 'Choose a .xlsx or .csv file.'}), 400
    filename = uploaded.filename.lower()
    try:
        if filename.endswith(('.xlsx', '.xls')):
            frame = pd.read_excel(uploaded, nrows=0)
        elif filename.endswith('.csv'):
            content = uploaded.read()
            frame = None
            for encoding in ('utf-8-sig', 'utf-8', 'cp1252', 'latin-1'):
                try:
                    frame = pd.read_csv(io.BytesIO(content), encoding=encoding, sep=None, engine='python', nrows=0)
                    break
                except UnicodeDecodeError:
                    continue
            if frame is None:
                return jsonify({'error': 'Could not decode the CSV file.'}), 400
        else:
            return jsonify({'error': 'Upload an .xlsx or .csv file.'}), 400
    except Exception as exc:
        return jsonify({'error': f'Could not read the uploaded file: {exc}'}), 400
    return jsonify({'columns': [str(column) for column in frame.columns]})

@app.route('/api/nearby-places', methods=['POST'])
def nearby_places_search():
    """Return uploaded places within a Haversine distance of target coordinates."""
    uploaded = request.files.get('file')
    if not uploaded or not uploaded.filename:
        return jsonify({'error': 'Choose a .xlsx or .csv file.'}), 400

    filename = uploaded.filename.lower()
    try:
        if filename.endswith(('.xlsx', '.xls')):
            frame = pd.read_excel(uploaded)
        elif filename.endswith('.csv'):
            content = uploaded.read()
            frame = None
            for encoding in ('utf-8-sig', 'utf-8', 'cp1252', 'latin-1'):
                try:
                    frame = pd.read_csv(io.BytesIO(content), encoding=encoding, sep=None, engine='python')
                    break
                except UnicodeDecodeError:
                    continue
            if frame is None:
                return jsonify({'error': 'Could not decode the CSV file.'}), 400
        else:
            return jsonify({'error': 'Upload an .xlsx or .csv file.'}), 400
    except Exception as exc:
        return jsonify({'error': f'Could not read the uploaded file: {exc}'}), 400

    columns = [str(column) for column in frame.columns]
    frame.columns = columns
    lat_col = request.form.get('latitude_column', '')
    lon_col = request.form.get('longitude_column', '')
    try:
        name_cols = json.loads(request.form.get('name_columns', '[]'))
        target_lat = float(request.form.get('target_latitude', ''))
        target_lon = float(request.form.get('target_longitude', ''))
        max_distance = float(request.form.get('max_distance', ''))
    except (ValueError, TypeError, json.JSONDecodeError):
        return jsonify({'error': 'Enter valid target coordinates and maximum distance.'}), 400

    if lat_col not in columns or lon_col not in columns or not isinstance(name_cols, list) or not name_cols or any(c not in columns for c in name_cols):
        return jsonify({'error': 'Select valid latitude, longitude, and name columns.'}), 400
    if not (np.isfinite(target_lat) and np.isfinite(target_lon) and np.isfinite(max_distance)) or not (-90 <= target_lat <= 90 and -180 <= target_lon <= 180) or max_distance < 0:
        return jsonify({'error': 'Latitude must be between -90 and 90, longitude between -180 and 180, and distance must be non-negative.'}), 400

    lat_values = pd.to_numeric(frame[lat_col], errors='coerce')
    lon_values = pd.to_numeric(frame[lon_col], errors='coerce')
    valid = lat_values.between(-90, 90) & lon_values.between(-180, 180)
    places = frame.loc[valid].copy()
    places['_nearby_lat'] = lat_values.loc[valid]
    places['_nearby_lon'] = lon_values.loc[valid]
    # Keep the first source row for each exact coordinate pair.
    places = places.drop_duplicates(subset=['_nearby_lat', '_nearby_lon'], keep='first')
    places['distance_km'] = haversine_vectorized(
        target_lat, target_lon, places['_nearby_lat'].to_numpy(), places['_nearby_lon'].to_numpy()
    )
    places = places[places['distance_km'] <= max_distance].sort_values('distance_km', ascending=True)

    results = []
    for _, row in places.iterrows():
        results.append({
            'latitude': float(row['_nearby_lat']),
            'longitude': float(row['_nearby_lon']),
            'distance_km': float(row['distance_km']),
            'names': [str(row[column]) if pd.notna(row[column]) else '' for column in name_cols],
        })
    return jsonify({'name_columns': name_cols, 'results': results, 'matched_count': len(results)})

@app.route('/set_language/<lang>')
def set_language(lang):
    """Set language preference"""
    if lang in TRANSLATIONS:
        session['language'] = lang
    return redirect(request.referrer or url_for('home'))

@app.route('/search_stations', methods=['GET'])
@auth_or_visitor_required
def search_stations():
    query = request.args.get('q', '').strip().upper()
    source = request.args.get('source', 'GHCND')
    if not query: return jsonify([])
    if source == 'xlsx':
        dataset_id = session.get('xlsx_dataset_id')
        dataset = XLSX_DATASETS.get(dataset_id)
        if dataset is None:
            return jsonify([])
        info = XLSX_STATION_INFO.get(dataset_id, {})
        results = []
        for station_id in dataset['ID'].drop_duplicates():
            name = info.get(station_id, '')
            if query not in station_id.upper() and query not in name.upper():
                continue
            results.append({'value': f"{station_id} - {name}" if name else station_id, 'id': station_id, 'name': name, 'lat': '', 'lon': '', 'elev': ''})
            if len(results) >= 20:
                break
        return jsonify(results)
    df = get_station_catalog(source)
    if df is None: return jsonify([])
    if source == 'GSOD': mask = (df['USAF'].str.contains(query, case=False)) | (df['NAME'].str.contains(query, case=False))
    else: mask = (df['ID'].str.contains(query, case=False)) | (df['NAME'].str.contains(query, case=False))
    results_df = df[mask].head(20)
    results = []
    for _, row in results_df.iterrows():
        label_text = row['NAME']
        state = str(row['STATE']).strip()
        if state and state.lower() != 'nan' and not (source == 'chinese' and state in label_text): label_text += f" ({state})"
        lat = row['LAT'] if pd.notna(row['LAT']) else '-'
        lon = row['LON'] if pd.notna(row['LON']) else '-'
        elev = row['ELEV'] if pd.notna(row['ELEV']) else '-'
        results.append({'value': f"{row['ID']} - {label_text}", 'id': row['ID'], 'name': label_text, 'lat': lat, 'lon': lon, 'elev': elev})
    return jsonify(results)

@app.route('/get_data', methods=['POST'])
@auth_or_visitor_required
@csrf.exempt
def get_data():
    try:
        req = request.json
        if req is None:
            return jsonify({'status': 'error', 'message': 'Invalid request: JSON data required'}), 400
        has_advanced_access = False
        if current_user.is_authenticated:
            if current_user.is_admin or current_user.user_level == 'advanced':
                has_advanced_access = True
        elif session.get('is_visitor_access') and session.get('visitor_level') == 'advanced':
            has_advanced_access = True
        
        source = req.get('source', 'GHCND')
        ssod_access_method = req.get('ssod_access_method', 'api')
        if ssod_access_method not in ('api', 'bulk'):
            ssod_access_method = 'api'
        gsod_access_method = req.get('gsod_access_method', 'api')
        if gsod_access_method not in ('api', 'local'):
            gsod_access_method = 'api'
        station_id = req.get('station_id', '').split(' - ')[0]
        start_date = req.get('start_date')
        end_date = req.get('end_date')
        month_filter = req.get('month_filter')
        day_filter = req.get('day_filter', '0')
        period_mode = req.get('period') 
        hemisphere = req.get('hemisphere', 'north')
        sort_by = req.get('sort_by', 'DATE')
        sort_dir = req.get('sort_dir', 'desc')
        selected_elements = req.get('selected_elements', ['TMIN', 'TAVG', 'TMAX'])
        raw_record_limit = str(req.get('limit', '5')).strip().lower()
        if raw_record_limit == 'unlimited':
            record_limit = None
        else:
            try:
                record_limit = max(0, int(raw_record_limit))
            except (TypeError, ValueError):
                record_limit = 5
        custom_avg_tmin = req.get('custom_avg_tmin')
        custom_avg_tavg = req.get('custom_avg_tavg')
        custom_avg_tmax = req.get('custom_avg_tmax')

        thresh_params = {'TMIN': {'val': req.get('tmin_val'), 'dir': req.get('tmin_dir')}, 'TAVG': {'val': req.get('tavg_val'), 'dir': req.get('tavg_dir')}, 'TMAX': {'val': req.get('tmax_val'), 'dir': req.get('tmax_dir')}}
        boundary_date_order = req.get('boundary_date_order', 'earliest')
        if boundary_date_order not in ('earliest', 'latest'):
            boundary_date_order = 'earliest'
        boundary_date_element = req.get('boundary_date_element', 'TMIN')
        if boundary_date_element not in ('TMIN', 'TMAX'):
            boundary_date_element = 'TMIN'
        boundary_date_operator = req.get('boundary_date_operator', 'lte')
        if boundary_date_operator not in ('lte', 'gte'):
            boundary_date_operator = 'lte'
        try:
            boundary_date_threshold = float(req.get('boundary_date_threshold', -40.0))
        except (TypeError, ValueError):
            boundary_date_threshold = -40.0

        df = fetch_and_clean_data(
            source, station_id, start_date, end_date,
            ssod_access_method=ssod_access_method,
            gsod_access_method=gsod_access_method
        )
        if df.empty:
            return jsonify({'status': 'error', 'message': get_translation('messages.station_data_error')})

        # Advanced cold/hot metrics use the selected date range regardless of
        # the separate Month Focus filter used by the ordinary index results.
        advanced_df = df.copy()
        season_selection = req.get('season', get_period_season_name(period_mode, hemisphere))
        if season_selection not in ('winter', 'summer'):
            season_selection = get_period_season_name(period_mode, hemisphere)
        try:
            cold_hot_month = int(req.get('cold_hot_month', 1 if season_selection == 'winter' else 7))
            if not 1 <= cold_hot_month <= 12:
                cold_hot_month = 1 if season_selection == 'winter' else 7
        except (TypeError, ValueError):
            cold_hot_month = 1 if season_selection == 'winter' else 7
        try:
            min_valid_core_days = int(req.get('min_days', 60))
        except (TypeError, ValueError):
            min_valid_core_days = 60

        if month_filter and month_filter != "0":
            if month_filter == "winter_3": df = df[df['DATE'].dt.month.isin([12, 1, 2])]
            elif month_filter == "summer_3": df = df[df['DATE'].dt.month.isin([6, 7, 8])]
            else: 
                df = df[df['DATE'].dt.month == int(month_filter)]
                # Apply day filter if specified and month is a single month (not winter_3 or summer_3)
                if day_filter and day_filter != "0":
                    df = df[df['DATE'].dt.day == int(day_filter)]

        boundary_date_result = {'md': '-', 'detail': '-'}
        boundary_sub = df[df['ELEMENT'] == boundary_date_element]
        if not boundary_sub.empty:
            if boundary_date_operator == 'lte':
                boundary_matches = boundary_sub[boundary_sub['DATA_VALUE'] <= boundary_date_threshold]
            else:
                boundary_matches = boundary_sub[boundary_sub['DATA_VALUE'] >= boundary_date_threshold]
            if not boundary_matches.empty:
                boundary_matches = boundary_matches.assign(_boundary_md=boundary_matches['DATE'].dt.strftime('%m-%d'))
                cycle_start_md = '07-16' if period_mode == 'p1' else '01-16'
                boundary_matches = boundary_matches.assign(
                    _boundary_cycle_group=(boundary_matches['_boundary_md'] < cycle_start_md).astype(int)
                ).sort_values(['_boundary_cycle_group', '_boundary_md', 'DATE'])
                boundary_record = boundary_matches.iloc[0] if boundary_date_order == 'earliest' else boundary_matches.iloc[-1]
                boundary_date_result = {
                    'md': boundary_record['DATE'].strftime('%m-%d'),
                    'detail': f"{boundary_record['DATE'].year}, {float(boundary_record['DATA_VALUE']):.1f}"
                }

        def get_val_and_dates(sub_df, method='min'):
            if sub_df.empty: return {'val': '-', 'dates': []}
            target_val = sub_df['DATA_VALUE'].min() if method == 'min' else sub_df['DATA_VALUE'].max()
            matches = sub_df[sub_df['DATA_VALUE'] == target_val]['DATE']
            return {'val': float(target_val), 'dates': matches.dt.strftime('%Y-%m-%d').tolist()}

        stats = {}
        def calc_global_stats(element_name, custom_avg_input):
            sub_df = df[df['ELEMENT'] == element_name]
            if sub_df.empty: return {'min': {'val': '-', 'dates':[]}, 'avg': '-', 'max': {'val': '-', 'dates':[]}, 'count_match': 0, 'explosive_power': '-'}
            natural_avg = sub_df['DATA_VALUE'].mean()
            target_mean = float(custom_avg_input) if (custom_avg_input is not None and custom_avg_input != "") else natural_avg
            variance = ((sub_df['DATA_VALUE'] - target_mean) ** 2).mean()
            explosive_power = float(round(np.sqrt(variance), 2))
            t_val = thresh_params[element_name]['val']
            t_dir = thresh_params[element_name]['dir']
            count_match = 0
            if t_val is not None and t_val != "":
                if t_dir == 'lte': count_match = int((sub_df['DATA_VALUE'] <= float(t_val)).sum())
                else: count_match = int((sub_df['DATA_VALUE'] >= float(t_val)).sum())
            return {'min': get_val_and_dates(sub_df, 'min'), 'avg': float(round(natural_avg, 2)), 'max': get_val_and_dates(sub_df, 'max'), 'count_match': count_match, 'explosive_power': explosive_power, 'total': int(len(sub_df))}

        stats['TMIN'] = calc_global_stats('TMIN', custom_avg_tmin)
        stats['TAVG'] = calc_global_stats('TAVG', custom_avg_tavg)
        stats['TMAX'] = calc_global_stats('TMAX', custom_avg_tmax)

        df['Season_Year'] = df['DATE'].dt.year
        if period_mode == 'p1': mask = (df['DATE'].dt.month < 7) | ((df['DATE'].dt.month == 7) & (df['DATE'].dt.day < 16)); df.loc[mask, 'Season_Year'] = df['Season_Year'] - 1
        else: mask = (df['DATE'].dt.month == 1) & (df['DATE'].dt.day < 16); df.loc[mask, 'Season_Year'] = df['Season_Year'] - 1

        period_stats = []
        list_min_tmin, list_min_tmax, list_max_tmin, list_max_tmax = [], [], [], []
        count_total, count_used_min_tmin, count_used_min_tmax, count_used_max_tmin, count_used_max_tmax = 0, 0, 0, 0, 0
        unique_seasons = sorted(df['Season_Year'].unique(), reverse=True)

        for year in unique_seasons:
            season_df = df[df['Season_Year'] == year]
            if season_df.empty: continue
            count_total += 1
            def get_thresh_count(elem):
                t_val = thresh_params[elem]['val']
                t_dir = thresh_params[elem]['dir']
                vals = season_df[season_df['ELEMENT'] == elem]['DATA_VALUE']
                if vals.empty or t_val is None or t_val == "": return 0
                if t_dir == 'lte': return int((vals <= float(t_val)).sum())
                else: return int((vals >= float(t_val)).sum())
            s_tmin_df = season_df[season_df['ELEMENT'] == 'TMIN']
            s_tmax_df = season_df[season_df['ELEMENT'] == 'TMAX']
            min_tmin_obj = get_val_and_dates(s_tmin_df, 'min')
            max_tmin_obj = get_val_and_dates(s_tmin_df, 'max')
            min_tmax_obj = get_val_and_dates(s_tmax_df, 'min')
            max_tmax_obj = get_val_and_dates(s_tmax_df, 'max')
            count_djf_tmin = season_df[(season_df['DATE'].dt.month.isin([12, 1, 2])) & (season_df['ELEMENT'] == 'TMIN')].shape[0]
            count_djf_tmax = season_df[(season_df['DATE'].dt.month.isin([12, 1, 2])) & (season_df['ELEMENT'] == 'TMAX')].shape[0]
            count_jja_tmin = season_df[(season_df['DATE'].dt.month.isin([6, 7, 8])) & (season_df['ELEMENT'] == 'TMIN')].shape[0]
            count_jja_tmax = season_df[(season_df['DATE'].dt.month.isin([6, 7, 8])) & (season_df['ELEMENT'] == 'TMAX')].shape[0]
            is_winter_period = get_period_season_name(period_mode, hemisphere) == 'winter'
            # p1 always contains the DJF core; p2 always contains the JJA core.
            core_tmin_count = count_djf_tmin if period_mode == 'p1' else count_jja_tmin
            core_tmax_count = count_djf_tmax if period_mode == 'p1' else count_jja_tmax

            if is_winter_period:
                if core_tmin_count >= min_valid_core_days and min_tmin_obj['val'] != '-':
                    list_min_tmin.append(min_tmin_obj['val']); count_used_min_tmin += 1
                if core_tmax_count >= min_valid_core_days and min_tmax_obj['val'] != '-':
                    list_min_tmax.append(min_tmax_obj['val']); count_used_min_tmax += 1
            else:
                if core_tmin_count >= min_valid_core_days and max_tmin_obj['val'] != '-':
                    list_max_tmin.append(max_tmin_obj['val']); count_used_max_tmin += 1
                if core_tmax_count >= min_valid_core_days and max_tmax_obj['val'] != '-':
                    list_max_tmax.append(max_tmax_obj['val']); count_used_max_tmax += 1
            
            # Calculate Counts
            count_actual = season_df['DATE'].nunique()
            count_expected = 0
            try:
                if period_mode == 'p1':
                    s_date = datetime(year, 7, 16)
                    e_date = datetime(year + 1, 7, 15)
                else: 
                    # Default p2 or others: Jan 16 Y to Jan 15 Y+1
                    s_date = datetime(year, 1, 16)
                    e_date = datetime(year + 1, 1, 15)
                count_expected = (e_date - s_date).days + 1
            except: pass

            period_stats.append({
                'range': f"{year}-{year+1}",
                'count_actual': count_actual,
                'count_expected': count_expected,
                'min_tmin': min_tmin_obj, 'max_tmin': max_tmin_obj, 'min_tmax': min_tmax_obj, 'max_tmax': max_tmax_obj,
                'cnt_tmin': get_thresh_count('TMIN'), 'cnt_tavg': get_thresh_count('TAVG'), 'cnt_tmax': get_thresh_count('TMAX')
            })

        def get_avg_data(lst, used_count):
            avg = float(round(sum(lst) / len(lst), 2)) if lst else '-'
            return {'val': avg, 'used': used_count, 'total': count_total}

        period_summary = {'avg_min_tmin': get_avg_data(list_min_tmin, count_used_min_tmin), 'avg_min_tmax': get_avg_data(list_min_tmax, count_used_min_tmax), 'avg_max_tmin': get_avg_data(list_max_tmin, count_used_max_tmin), 'avg_max_tmax': get_avg_data(list_max_tmax, count_used_max_tmax)}

        # This copy is taken before Month Focus filters `df`; the documented
        # helper therefore calculates every advanced item over the date range.
        advanced_stats = calculate_advanced_seasonal_stats(
            advanced_df, season_selection, hemisphere, period_mode,
            cold_hot_month, min_valid_core_days
        )

        running_mean = calculate_running_mean(
            advanced_df, season_selection,
            req.get('running_mean_days', 30),
            req.get('running_mean_what', 'avg')
        )

        # Refactor: Pivot for Record List (One row per Date)
        # We always fetch TMIN, TAVG, TMAX now for the list, ignoring separate element filters for display
        records_df = df[df['ELEMENT'].isin(['TMIN', 'TAVG', 'TMAX'])].copy()
        
        # Pivot: 
        # Index: DATE, Columns: ELEMENT, Values: DATA_VALUE
        if not records_df.empty:
            pivoted_df = records_df.pivot(index='DATE', columns='ELEMENT', values='DATA_VALUE')
        else:
            pivoted_df = pd.DataFrame(columns=['TMIN', 'TAVG', 'TMAX'])

        # Ensure all columns exist
        for col in ['TMIN', 'TAVG', 'TMAX']:
            if col not in pivoted_df.columns:
                pivoted_df[col] = np.nan

        # Reset index to make DATE a column again
        pivoted_df = pivoted_df.reset_index()

        # Sorting logic
        # sort_by can be DATE, TMIN, TAVG, TMAX
        target_col = sort_by
        if target_col == 'ID': target_col = 'DATE' # Fallback if someone tries to sort by ID which effectively doesn't change much for single station
        
        is_asc = (sort_dir == 'asc')
        
        # Sort
        if target_col in pivoted_df.columns:
            pivoted_df = pivoted_df.sort_values(by=target_col, ascending=is_asc, na_position='last')
        
        # Apply the row cap only when the user chose a finite record limit.
        if record_limit is not None:
            pivoted_df = pivoted_df.head(record_limit)
        
        # Format Date
        pivoted_df['DATE'] = pivoted_df['DATE'].dt.strftime('%Y-%m-%d')
        
        # Convert to records (list of dicts)
        # Result: [{'DATE': '...', 'TMIN': x, 'TAVG': y, 'TMAX': z}, ...]
        records_list = pivoted_df.to_dict(orient='records')

        multi_stations = []
        if has_advanced_access and source != 'xlsx' and req.get('include_multi_stations', True):
            center_mode = req.get('center_mode', 'station')
            center_lat_input = req.get('center_lat')
            center_lon_input = req.get('center_lon')
            max_dist = req.get('max_dist', 'no_limit')
            country_limit = req.get('country_limit', '').strip().upper()
            lat_min = req.get('lat_min')
            lat_max = req.get('lat_max')
            lon_min = req.get('lon_min')
            lon_max = req.get('lon_max')
            elev_min = req.get('elev_min')
            elev_max = req.get('elev_max')
            wban_limit = req.get('wban_limit', 'no')
            multi_sort_by = req.get('multi_sort_by', 'distance')
            multi_sort_dir = req.get('multi_sort_dir', 'asc')
            multi_limit = int(req.get('multi_limit', 5))

            st_df = get_station_catalog(source)
            if center_mode == 'coords':
                try: center_lat, center_lon = float(center_lat_input), float(center_lon_input)
                except: center_lat, center_lon = 0, 0
            else:
                station_row = st_df[st_df['ID'] == station_id]
                if not station_row.empty: center_lat, center_lon = station_row.iloc[0]['LAT'], station_row.iloc[0]['LON']
                else: center_lat, center_lon = 0, 0

            if st_df is not None and not pd.isna(center_lat) and not pd.isna(center_lon):
                temp_st_df = st_df.copy()
                include_opposite_lat = req.get('include_opposite_lat', False)
                
                if lat_min and lat_max:
                    if include_opposite_lat:
                         # Logic: (LAT >= lat_min & LAT <= lat_max) OR (LAT >= -lat_max & LAT <= -lat_min)
                         # Note: -lat_max is the smaller value in the negative range, -lat_min is the larger.
                         # Example: 30 to 45. Negative: -45 to -30.
                         l_min, l_max = float(lat_min), float(lat_max)
                         temp_st_df = temp_st_df[
                             ((temp_st_df['LAT'] >= l_min) & (temp_st_df['LAT'] <= l_max)) |
                             ((temp_st_df['LAT'] >= -l_max) & (temp_st_df['LAT'] <= -l_min))
                         ]
                    else:
                        temp_st_df = temp_st_df[(temp_st_df['LAT'] >= float(lat_min)) & (temp_st_df['LAT'] <= float(lat_max))]
                elif lat_min: temp_st_df = temp_st_df[temp_st_df['LAT'] >= float(lat_min)]
                elif lat_max: temp_st_df = temp_st_df[temp_st_df['LAT'] <= float(lat_max)]
                if lon_min: temp_st_df = temp_st_df[temp_st_df['LON'] >= float(lon_min)]
                if lon_max: temp_st_df = temp_st_df[temp_st_df['LON'] <= float(lon_max)]
                if elev_min: temp_st_df = temp_st_df[temp_st_df['ELEV'] >= float(elev_min)]
                if elev_max: temp_st_df = temp_st_df[temp_st_df['ELEV'] <= float(elev_max)]
                if country_limit:
                    if source == 'GHCND': temp_st_df = temp_st_df[temp_st_df['ID'].str[:2].str.upper() == country_limit]
                    else: temp_st_df = temp_st_df[temp_st_df['CTRY'].str.upper() == country_limit]
                if source == 'GSOD' and wban_limit == '99999': temp_st_df = temp_st_df[temp_st_df['WBAN'] == '99999']

                kml_content = req.get('kml_content', '')
                if kml_content:
                    kml_polygons = []
                    coords_texts = re.findall(r'<coordinates>(.*?)</coordinates>', kml_content, re.DOTALL)
                    for text in coords_texts:
                        points = []
                        # Split by space, newline, or carriage return
                        for coord_str in text.strip().split():
                            parts = coord_str.split(',')
                            if len(parts) >= 2:
                                try:
                                    points.append((float(parts[0]), float(parts[1])))
                                except ValueError:
                                    pass
                        if len(points) >= 3:
                            try:
                                poly = Polygon(points)
                                if not poly.is_valid:
                                    poly = shapely.make_valid(poly)
                                kml_polygons.append(poly)
                            except Exception:
                                pass
                    
                    if kml_polygons:
                        try:
                            merged_geom = unary_union(kml_polygons)
                            minx, miny, maxx, maxy = merged_geom.bounds
                        except Exception:
                            minx = min(p.bounds[0] for p in kml_polygons)
                            miny = min(p.bounds[1] for p in kml_polygons)
                            maxx = max(p.bounds[2] for p in kml_polygons)
                            maxy = max(p.bounds[3] for p in kml_polygons)
                            merged_geom = None

                        # Fast Bounding Box pre-filter (vectorized)
                        temp_st_df = temp_st_df[
                            temp_st_df['LON'].notna() & temp_st_df['LAT'].notna() &
                            (temp_st_df['LON'] >= minx) & (temp_st_df['LON'] <= maxx) &
                            (temp_st_df['LAT'] >= miny) & (temp_st_df['LAT'] <= maxy)
                        ]

                        # Exact point-in-polygon test on candidate stations
                        if not temp_st_df.empty:
                            if merged_geom is not None and hasattr(shapely, 'intersects_xy'):
                                lons = temp_st_df['LON'].to_numpy()
                                lats = temp_st_df['LAT'].to_numpy()
                                mask = shapely.intersects_xy(merged_geom, lons, lats)
                                temp_st_df = temp_st_df[mask]
                            else:
                                prep_geoms = [prep(p) for p in (kml_polygons if merged_geom is None else [merged_geom])]
                                def in_kml(row):
                                    pt = Point(row['LON'], row['LAT'])
                                    return any(pg.intersects(pt) for pg in prep_geoms)
                                temp_st_df = temp_st_df[temp_st_df.apply(in_kml, axis=1)]

                temp_st_df['DIST'] = haversine_vectorized(center_lat, center_lon, temp_st_df['LAT'], temp_st_df['LON'])
                if max_dist not in ['no_limit', '', None]:
                    try:
                        limit_km = float(max_dist)
                        if limit_km >= 0:
                            temp_st_df = temp_st_df[temp_st_df['DIST'] <= limit_km]
                    except (ValueError, TypeError):
                        pass
                
                ms_sort_asc = (multi_sort_dir == 'asc')
                
                # Add explicit COUNTRY column for sorting
                if source == 'GHCND':
                    temp_st_df['COUNTRY_CODE'] = temp_st_df['ID'].str[:2].str.upper()
                else:
                    temp_st_df['COUNTRY_CODE'] = temp_st_df['CTRY'].str.upper()

                sort_map = {'id': 'ID', 'lat': 'LAT', 'lon': 'LON', 'elev': 'ELEV', 'dist': 'DIST', 'country': 'COUNTRY_CODE', 'name': 'NAME'}
                sort_key = sort_map.get(multi_sort_by, 'DIST')
                
                # Sort with NaNs always at the bottom regardless of direction
                # We do this by splitting the dataframe into valid and invalid parts
                is_valid = temp_st_df[sort_key].notna()
                # If it's a string column, also check for truly empty values like '', ' ', 'None', '-'
                if temp_st_df[sort_key].dtype == object:
                    s_clean = temp_st_df[sort_key].astype(str).str.strip()
                    is_valid &= (s_clean != '') & (s_clean.str.lower() != 'none') & (s_clean != '-')
                    # For NAME column, must contain at least one English alphabet
                    if sort_key == 'NAME' and source != 'chinese':
                        is_valid &= s_clean.str.contains(r'[a-zA-Z]', regex=True)

                valid_df = temp_st_df[is_valid].sort_values(by=sort_key, ascending=ms_sort_asc)
                invalid_df = temp_st_df[~is_valid]
                
                temp_st_df = pd.concat([valid_df, invalid_df]).head(multi_limit)
                
                for _, row in temp_st_df.iterrows():
                    c_name = row['ID'][:2] if source == 'GHCND' else row['CTRY']
                    # Convert NaN values to None (which becomes null in JSON)
                    lat_val = float(row['LAT']) if pd.notna(row['LAT']) else None
                    lon_val = float(row['LON']) if pd.notna(row['LON']) else None
                    elev_val = float(row['ELEV']) if pd.notna(row['ELEV']) else None
                    dist_val = round(float(row['DIST']), 2) if pd.notna(row['DIST']) else None
                    multi_stations.append({
                        'id': str(row['ID']), 'name': str(row['NAME']) if pd.notna(row['NAME']) else '', 
                        'lat': lat_val, 'lon': lon_val, 'elev': elev_val,
                        'dist': dist_val, 'country': str(c_name) if pd.notna(c_name) else ''
                    })

        # --- SINGLE MONTH LIST ---
        monthly_dict = {}
        for elem_name in ['TMIN', 'TAVG', 'TMAX']:
            sub = df[df['ELEMENT'] == elem_name]
            if not sub.empty:
                sub = sub.copy()
                sub['YYYYMM'] = sub['DATE'].dt.to_period('M').astype(str)
                grouped = sub.groupby('YYYYMM')['DATA_VALUE']
                for ym, grp in grouped:
                    if ym not in monthly_dict:
                        monthly_dict[ym] = {
                            'ym': ym,
                            'min_tmin': '-', 'avg_tmin': '-', 'max_tmin': '-',
                            'min_tavg': '-', 'avg_tavg': '-', 'max_tavg': '-',
                            'min_tmax': '-', 'avg_tmax': '-', 'max_tmax': '-',
                            'cnt_min': 0, 'cnt_avg': 0, 'cnt_max': 0
                        }
                    entry = monthly_dict[ym]
                    vals = grp.values
                    elem_lower = elem_name.lower()
                    entry[f'min_{elem_lower}'] = float(round(vals.min(), 1))
                    entry[f'avg_{elem_lower}'] = float(round(vals.mean(), 2))
                    entry[f'max_{elem_lower}'] = float(round(vals.max(), 1))
                    cnt_key = 'cnt_min' if elem_name == 'TMIN' else ('cnt_avg' if elem_name == 'TAVG' else 'cnt_max')
                    entry[cnt_key] = int(len(vals))

        monthly_list = sorted(monthly_dict.values(), key=lambda x: x['ym'], reverse=True)

        response_data = {
            'status': 'success', 
            'stats': stats, 
            'period_stats': period_stats, 
            'period_summary': period_summary, 
            'records': records_list, 
            'monthly_list': monthly_list,
            'multi_stations': multi_stations,
            'boundary_date': boundary_date_result,
            'running_mean': running_mean,
            'advanced_stats': advanced_stats,
            'season': season_selection
        }
        # Clean NaN values before JSON serialization
        response_data = clean_nan_for_json(response_data)
        return jsonify(response_data)
    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({'status': 'error', 'message': str(e)})

@app.route('/get_multi_stats', methods=['POST'])
@advanced_permission_required
@csrf.exempt
def get_multi_stats():
    try:
        req = request.json or {}
        valid_temperature_range = get_valid_temperature_range()
        xlsx_dataset_id = session.get('xlsx_dataset_id')
        station_ids = req.get('station_ids', [])
        if not isinstance(station_ids, list):
            return jsonify({'status': 'error', 'message': 'station_ids must be a list'}), 400
        station_ids = [str(s).strip() for s in station_ids if str(s).strip()]
        if len(station_ids) > 10000:
            return jsonify({'status': 'error', 'message': 'Max 10000 stations allowed'}), 400

        metrics = [
            'min_tmin', 'min_tavg', 'min_tmax', 'max_tmin', 'max_tavg', 'max_tmax',
            'avg_tmin', 'avg_tavg', 'avg_tmax', 'period_avg_tmin', 'period_avg_tmax',
            'period_avg_tmin_threshold_days', 'period_avg_tmax_threshold_days',
            'ltfi_total', 'ltfi_avg', 'boundary_date', 'running_mean',
            'seasonal_score',
            'max_days_tmin', 'max_days_tavg', 'max_days_tmax',
            'consecutive_days_tmin', 'consecutive_days_tavg', 'consecutive_days_tmax',
            'total_days_tmin', 'total_days_tavg', 'total_days_tmax', 'valid_days_tmin', 'valid_days_tavg', 'valid_days_tmax',
            'min_monthly_avg_tmin', 'min_monthly_avg_tavg', 'min_monthly_avg_tmax',
            'max_monthly_avg_tmin', 'max_monthly_avg_tavg', 'max_monthly_avg_tmax',
            'min_single_month_avg_tmin', 'min_single_month_avg_tavg', 'min_single_month_avg_tmax',
            'max_single_month_avg_tmin', 'max_single_month_avg_tavg', 'max_single_month_avg_tmax',
        ]
        selected_metric = req.get('metric', metrics[0])
        if selected_metric not in metrics:
            selected_metric = metrics[0]
        calculate_all_options = req.get('calculate_all_options') is True
        metric_order = ([selected_metric] + [m for m in metrics if m != selected_metric]) if calculate_all_options else [selected_metric]
        source, start_date, end_date = req.get('source', 'GHCND'), req.get('start_date'), req.get('end_date')
        ssod_access_method = req.get('ssod_access_method', 'api')
        if ssod_access_method not in ('api', 'bulk'):
            ssod_access_method = 'api'
        gsod_access_method = req.get('gsod_access_method', 'api')
        if gsod_access_method not in ('api', 'local'):
            gsod_access_method = 'api'
        month_filter, day_filter, period_mode = req.get('month_filter'), req.get('day_filter', '0'), req.get('period')
        hemisphere = req.get('hemisphere', 'north')
        season_name = req.get('season') if req.get('season') in ('winter', 'summer') else get_period_season_name(period_mode, hemisphere)
        running_mean_days = req.get('running_mean_days', 30)
        running_mean_what = req.get('running_mean_what', 'avg')
        running_mean_to_str = get_translation('params.to')
        try:
            if not start_date or not end_date:
                raise ValueError('Both range boundaries are required for expected-day count')
            selected_start = pd.to_datetime(start_date).normalize()
            selected_end = pd.to_datetime(end_date).normalize()
            expected_range_days = (selected_end - selected_start).days + 1
            if expected_range_days < 1:
                expected_range_days = None
        except (TypeError, ValueError):
            expected_range_days = None

        def threshold(key):
            try:
                value = req.get(key)
                return None if value is None or str(value).strip() == '' else float(value)
            except (TypeError, ValueError):
                return None

        thresholds = {
            'TMIN': (threshold('tmin_val'), req.get('tmin_dir', 'lte')),
            'TAVG': (threshold('tavg_val'), req.get('tavg_dir', 'lte')),
            'TMAX': (threshold('tmax_val'), req.get('tmax_dir', 'lte')),
        }
        boundary_date_order = req.get('boundary_date_order', 'earliest')
        if boundary_date_order not in ('earliest', 'latest'):
            boundary_date_order = 'earliest'
        boundary_date_element = req.get('boundary_date_element', 'TMIN')
        if boundary_date_element not in ('TMIN', 'TMAX'):
            boundary_date_element = 'TMIN'
        boundary_date_operator = req.get('boundary_date_operator', 'lte')
        if boundary_date_operator not in ('lte', 'gte'):
            boundary_date_operator = 'lte'
        try:
            boundary_date_threshold = float(req.get('boundary_date_threshold', -40.0))
        except (TypeError, ValueError):
            boundary_date_threshold = -40.0
        try:
            cold_hot_month = int(req.get('cold_hot_month', 1 if season_name == 'winter' else 7))
            if not 1 <= cold_hot_month <= 12:
                cold_hot_month = 1 if season_name == 'winter' else 7
        except (TypeError, ValueError):
            cold_hot_month = 1 if season_name == 'winter' else 7
        try:
            min_valid_core_days = int(req.get('min_days', 60))
        except (TypeError, ValueError):
            min_valid_core_days = 60

        def normalize_station_frame(frame):
            """Enforce the common record schema before any metric uses dates."""
            required = ['DATE', 'ELEMENT', 'DATA_VALUE']
            if frame is None:
                return pd.DataFrame(columns=required)
            if not isinstance(frame, pd.DataFrame):
                raise TypeError('Station data is not a pandas DataFrame')
            frame = frame.copy()
            column_names = {str(column).strip().upper(): column for column in frame.columns}
            date_column = column_names.get('DATE')
            if date_column is None and str(frame.index.name or '').strip().upper() == 'DATE':
                frame = frame.reset_index()
                date_column = next(column for column in frame.columns if str(column).strip().upper() == 'DATE')
            if date_column is None:
                if frame.empty:
                    return pd.DataFrame(columns=required)
                raise ValueError('Station data is missing the DATE column')
            if date_column != 'DATE':
                frame = frame.rename(columns={date_column: 'DATE'})
            for column in ('ELEMENT', 'DATA_VALUE'):
                source_column = column_names.get(column)
                if source_column is None:
                    if frame.empty:
                        frame[column] = pd.Series(dtype='object')
                    else:
                        raise ValueError(f'Station data is missing the {column} column')
                elif source_column != column:
                    frame = frame.rename(columns={source_column: column})
            frame['DATE'] = pd.to_datetime(frame['DATE'], errors='coerce')
            return frame.dropna(subset=['DATE'])

        def get_total_period_count(data):
            date_series = [element_data['DATE'] for element_data in data.values() if not element_data.empty]
            if not date_series:
                return 0
            all_periods = pd.DataFrame({'DATE': pd.concat(date_series, ignore_index=True)})
            all_periods['Season_Year'] = all_periods['DATE'].dt.year
            if period_mode == 'p1':
                mask = (all_periods['DATE'].dt.month < 7) | ((all_periods['DATE'].dt.month == 7) & (all_periods['DATE'].dt.day < 16))
            else:
                mask = (all_periods['DATE'].dt.month == 1) & (all_periods['DATE'].dt.day < 16)
            all_periods.loc[mask, 'Season_Year'] -= 1
            return int(all_periods['Season_Year'].nunique())

        def calculate_metric(metric, data, boundary_data=None, score_data=None):
            val, dates = '-', []
            period_count = None
            boundary_detail = None
            if metric == 'seasonal_score':
                score_data = score_data or data
                full_frame = pd.concat([score_data[element] for element in ('TMIN', 'TAVG', 'TMAX')], ignore_index=True)
                valid_range_days = int(full_frame['DATE'].nunique()) if not full_frame.empty else 0
                if expected_range_days is not None:
                    period_count = {'used': valid_range_days, 'total': expected_range_days}
                advanced_stats = calculate_advanced_seasonal_stats(
                    full_frame, season_name, hemisphere, period_mode,
                    cold_hot_month, min_valid_core_days
                )
                val = advanced_stats['score']
            elif metric == 'running_mean':
                rm_data = score_data if score_data is not None else data
                full_frame = pd.concat([rm_data[element] for element in ('TMIN', 'TAVG', 'TMAX')], ignore_index=True)
                rm_result = calculate_running_mean(
                    full_frame, season_name,
                    running_mean_days, running_mean_what
                )
                return {
                    'val': rm_result['val'],
                    'dates': [
                        r['start'] if r['start'] == r['end'] else f"{r['start']} {running_mean_to_str} {r['end']}"
                        for r in rm_result['ranges']
                    ],
                    'ranges': rm_result['ranges'],
                }
            elif metric in ('ltfi_total', 'ltfi_avg'):
                sub = data['TMIN']
                period_ltfis = []
                complete_period_ltfis = []
                total_period_count = get_total_period_count(data)
                if not sub.empty:
                    periods = sub.copy()
                    periods['Season_Year'] = periods['DATE'].dt.year
                    if period_mode == 'p1':
                        mask = (periods['DATE'].dt.month < 7) | ((periods['DATE'].dt.month == 7) & (periods['DATE'].dt.day < 16))
                    else:
                        mask = (periods['DATE'].dt.month == 1) & (periods['DATE'].dt.day < 16)
                    periods.loc[mask, 'Season_Year'] -= 1
                    for season_year, season_df in periods.groupby('Season_Year'):
                        tmin_values = season_df['DATA_VALUE'].dropna()
                        if tmin_values.empty:
                            continue
                        coefficients = (tmin_values.abs() // 10 + 1).clip(upper=10).where(tmin_values <= 0, 0)
                        period_ltfi = round((tmin_values.abs() * coefficients).sum(), 1)
                        period_ltfis.append(period_ltfi)

                        if period_mode == 'p1':
                            expected_dates = pd.date_range(datetime(int(season_year), 7, 16), datetime(int(season_year) + 1, 7, 15))
                        else:
                            expected_dates = pd.date_range(datetime(int(season_year), 1, 16), datetime(int(season_year) + 1, 1, 15))
                        actual_dates = pd.DatetimeIndex(season_df['DATE'].dropna().dt.normalize().unique())
                        # LTFI-Avg uses only periods with a TMIN record for every calendar day.
                        if len(actual_dates) == len(expected_dates) and expected_dates.isin(actual_dates).all():
                            complete_period_ltfis.append(period_ltfi)
                if metric == 'ltfi_total' and period_ltfis:
                    val = round(sum(period_ltfis), 1)
                elif metric == 'ltfi_avg' and complete_period_ltfis:
                    val = round(sum(complete_period_ltfis) / len(complete_period_ltfis), 1)
                if metric == 'ltfi_avg':
                    period_count = {'used': len(complete_period_ltfis), 'total': total_period_count}
            elif metric == 'boundary_date':
                sub = data[boundary_date_element]
                if not sub.empty:
                    matches = sub[sub['DATA_VALUE'] <= boundary_date_threshold] if boundary_date_operator == 'lte' else sub[sub['DATA_VALUE'] >= boundary_date_threshold]
                    if not matches.empty:
                        # Order month/day within the selected season cycle, then use year to break ties.
                        matches = matches.assign(_boundary_md=matches['DATE'].dt.strftime('%m-%d'))
                        cycle_start_md = '07-16' if period_mode == 'p1' else '01-16'
                        matches = matches.assign(_boundary_cycle_group=(matches['_boundary_md'] < cycle_start_md).astype(int))
                        matches = matches.sort_values(['_boundary_cycle_group', '_boundary_md', 'DATE'])
                        record = matches.iloc[0] if boundary_date_order == 'earliest' else matches.iloc[-1]
                        val = record['DATE'].strftime('%m-%d')
                        boundary_detail = f"{record['DATE'].year}, {float(record['DATA_VALUE']):.1f}"
            elif metric in ('period_avg_tmin_threshold_days', 'period_avg_tmax_threshold_days'):
                elem = 'TMIN' if metric.endswith('_tmin_threshold_days') else 'TMAX'
                sub = data[elem]
                qualifying_counts = []
                if not sub.empty:
                    periods = sub.copy()
                    periods['Season_Year'] = periods['DATE'].dt.year
                    if period_mode == 'p1':
                        mask = (periods['DATE'].dt.month < 7) | ((periods['DATE'].dt.month == 7) & (periods['DATE'].dt.day < 16))
                    else:
                        mask = (periods['DATE'].dt.month == 1) & (periods['DATE'].dt.day < 16)
                    periods.loc[mask, 'Season_Year'] -= 1
                    core_months = [12, 1, 2] if period_mode == 'p1' else [6, 7, 8]
                    limit, direction = thresholds[elem]
                    for _, season_df in periods.groupby('Season_Year'):
                        core_count = int(season_df['DATE'].dt.month.isin(core_months).sum())
                        if core_count < 60:
                            continue
                        values = season_df['DATA_VALUE'].dropna()
                        if values.empty:
                            continue
                        if limit is None:
                            matching_days = 0
                        elif direction == 'lte':
                            matching_days = int((values <= limit).sum())
                        else:
                            matching_days = int((values >= limit).sum())
                        qualifying_counts.append(matching_days)
                if qualifying_counts:
                    val = float(round(sum(qualifying_counts) / len(qualifying_counts), 2))
                period_count = {'used': len(qualifying_counts), 'total': get_total_period_count(data)}
            elif metric.startswith('period_avg_'):
                elem = metric.rsplit('_', 1)[1].upper()
                sub = data[elem]
                qualifying_extremes = []
                if not sub.empty:
                    periods = sub.copy()
                    periods['Season_Year'] = periods['DATE'].dt.year
                    if period_mode == 'p1':
                        mask = (periods['DATE'].dt.month < 7) | ((periods['DATE'].dt.month == 7) & (periods['DATE'].dt.day < 16))
                    else:
                        mask = (periods['DATE'].dt.month == 1) & (periods['DATE'].dt.day < 16)
                    periods.loc[mask, 'Season_Year'] -= 1
                    core_months = [12, 1, 2] if period_mode == 'p1' else [6, 7, 8]
                    for season_year, season_df in periods.groupby('Season_Year'):
                        core_count = int(season_df['DATE'].dt.month.isin(core_months).sum())
                        if core_count < 60:
                            continue
                        target = season_df['DATA_VALUE'].min() if season_name == 'winter' else season_df['DATA_VALUE'].max()
                        qualifying_extremes.append((float(target), int(season_year)))
                if qualifying_extremes:
                    val = float(round(sum(value for value, _ in qualifying_extremes) / len(qualifying_extremes), 2))
                    dates = [f'{year}-{year + 1}' for _, year in qualifying_extremes]
            elif metric.startswith(('min_monthly_avg_', 'max_monthly_avg_')):
                is_min = metric.startswith('min_')
                elem = metric.split('_')[3].upper()
                sub = data[elem]
                if not sub.empty:
                    means = sub.groupby(sub['DATE'].dt.month)['DATA_VALUE'].mean()
                    if not means.empty:
                        target = means.min() if is_min else means.max()
                        val = float(round(target, 2))
                        month_names = {1:'Jan',2:'Feb',3:'Mar',4:'Apr',5:'May',6:'Jun',7:'Jul',8:'Aug',9:'Sep',10:'Oct',11:'Nov',12:'Dec'}
                        dates = [month_names[m] for m in sorted(means[np.isclose(means, target, atol=1e-5)].index.tolist())]
            elif metric.startswith(('min_single_month_avg_', 'max_single_month_avg_')):
                is_min = metric.startswith('min_')
                sub = data[metric.split('_')[4].upper()]
                if not sub.empty:
                    means = sub.groupby(sub['DATE'].dt.to_period('M').astype(str))['DATA_VALUE'].mean()
                    if not means.empty:
                        target = means.min() if is_min else means.max()
                        val = float(round(target, 2))
                        dates = sorted(means[np.isclose(means, target, atol=1e-5)].index.tolist())
            elif metric.startswith('avg_'):
                sub = data[metric.split('_')[1].upper()]
                if not sub.empty: val = float(round(sub['DATA_VALUE'].mean(), 2))
            elif metric.startswith('min_'):
                sub = data[metric.split('_')[1].upper()]
                if not sub.empty:
                    target = sub['DATA_VALUE'].min()
                    val = float(target)
                    dates = sub[sub['DATA_VALUE'] == target]['DATE'].dt.strftime('%Y-%m-%d').tolist()
            elif metric.startswith('max_days_'):
                elem = metric.split('_')[2].upper()
                sub = data[elem]
                if not sub.empty:
                    periods = sub.copy()
                    periods['Season_Year'] = periods['DATE'].dt.year
                    if period_mode == 'p1':
                        mask = (periods['DATE'].dt.month < 7) | ((periods['DATE'].dt.month == 7) & (periods['DATE'].dt.day < 16))
                    else:
                        mask = (periods['DATE'].dt.month == 1) & (periods['DATE'].dt.day < 16)
                    periods.loc[mask, 'Season_Year'] -= 1
                    limit, direction = thresholds[elem]
                    if limit is not None:
                        matches = periods['DATA_VALUE'] <= limit if direction == 'lte' else periods['DATA_VALUE'] >= limit
                        counts = periods[matches].groupby('Season_Year').size()
                        val = int(counts.max()) if not counts.empty else 0
                        if not counts.empty:
                            dates = [f'{int(y)}-{int(y)+1}' for y in counts[counts == counts.max()].index.tolist()]
                else: val = 0
            elif metric.startswith('consecutive_days_'):
                elem = metric.rsplit('_', 1)[1].upper()
                sub = data[elem]
                limit, direction = thresholds[elem]
                if limit is not None and not sub.empty:
                    matches = sub.loc[
                        sub['DATA_VALUE'].le(limit) if direction == 'lte' else sub['DATA_VALUE'].ge(limit),
                        'DATE'
                    ].drop_duplicates().sort_values()
                    if not matches.empty:
                        groups = matches.diff().ne(pd.Timedelta(days=1)).cumsum()
                        streaks = matches.groupby(groups).agg(['min', 'max', 'count'])
                        longest = streaks['count'].max()
                        longest_streaks = streaks[streaks['count'] == longest]
                        boundary_dates = set(
                            boundary_data[elem]['DATE'].dt.normalize()
                        ) if boundary_data and elem in boundary_data else set()
                        val = int(longest)
                        return {
                            'val': val,
                            'dates': [],
                            'streaks': [
                                {
                                    'start': row['min'].strftime('%Y-%m-%d'),
                                    'end': row['max'].strftime('%Y-%m-%d'),
                                    'count': val,
                                    'boundary_missing': (
                                        row['min'].normalize() - pd.Timedelta(days=1) not in boundary_dates or
                                        row['max'].normalize() + pd.Timedelta(days=1) not in boundary_dates
                                    ),
                                }
                                for _, row in longest_streaks.iterrows()
                            ],
                        }
                val = 0 if limit is not None else '-'
            elif metric.startswith('total_days_'):
                elem = metric.split('_')[2].upper()
                sub = data[elem]
                if not sub.empty:
                    limit, direction = thresholds[elem]
                    if limit is not None:
                        matches = sub['DATA_VALUE'] <= limit if direction == 'lte' else sub['DATA_VALUE'] >= limit
                        val = int(matches.sum())
                else: val = 0
            elif metric.startswith('valid_days_'):
                val = int(len(data[metric.split('_')[2].upper()]))
            elif metric.startswith('max_'):
                sub = data[metric.split('_')[1].upper()]
                if not sub.empty:
                    target = sub['DATA_VALUE'].max()
                    val = float(target)
                    dates = sub[sub['DATA_VALUE'] == target]['DATE'].dt.strftime('%Y-%m-%d').tolist()
            result = {'val': val, 'dates': dates}
            if period_count is not None:
                result['period_count'] = period_count
            if boundary_detail is not None:
                result['boundary_detail'] = boundary_detail
            return result

        def process_station(sid):
            name, lat, lon, elev = 'Unknown', '-', '-', '-'
            empty_stats = {m: {'val': '-', 'dates': []} for m in metric_order}
            if 'ltfi_avg' in empty_stats:
                empty_stats['ltfi_avg']['period_count'] = {'used': 0, 'total': 0}
            for threshold_metric in ('period_avg_tmin_threshold_days', 'period_avg_tmax_threshold_days'):
                if threshold_metric in empty_stats:
                    empty_stats[threshold_metric]['period_count'] = {'used': 0, 'total': 0}
            try:
                stations = get_station_catalog(source)
                row = stations[stations['ID'] == sid]
                if not row.empty:
                    name = row.iloc[0]['NAME']
                    lat, lon, elev = row.iloc[0]['LAT'], row.iloc[0]['LON'], row.iloc[0]['ELEV']

            # Fetch each station once and reuse its records for every statistic.
                fetch_start, fetch_end = start_date, end_date
                if start_date:
                    fetch_start = (pd.to_datetime(start_date) - pd.Timedelta(days=1)).strftime('%Y-%m-%d')
                if end_date:
                    fetch_end = (pd.to_datetime(end_date) + pd.Timedelta(days=1)).strftime('%Y-%m-%d')
                df = fetch_and_clean_data(
                    source, sid, fetch_start, fetch_end,
                    valid_temperature_range=valid_temperature_range,
                    xlsx_dataset_id=xlsx_dataset_id,
                    ssod_access_method=ssod_access_method,
                    gsod_access_method=gsod_access_method,
                    raise_fetch_errors=(source == 'GHCND')
                )
                df = normalize_station_frame(df)
                boundary_check_df = df.copy()
                if start_date:
                    df = df[df['DATE'] >= pd.to_datetime(start_date)]
                if end_date:
                    df = df[df['DATE'] <= pd.to_datetime(end_date)]
                # Retain the date-range-only frame for the shared score helper;
                # Month Focus below applies only to the other selected metrics.
                range_df = df.copy()
                if not df.empty and month_filter and month_filter != '0':
                    if month_filter == 'winter_3': df = df[df['DATE'].dt.month.isin([12, 1, 2])]
                    elif month_filter == 'summer_3': df = df[df['DATE'].dt.month.isin([6, 7, 8])]
                    else:
                        df = df[df['DATE'].dt.month == int(month_filter)]
                        if day_filter and day_filter != '0': df = df[df['DATE'].dt.day == int(day_filter)]
                if df.empty:
                    stats = empty_stats
                    if 'running_mean' in metric_order:
                        score_data = {elem: range_df[range_df['ELEMENT'] == elem] for elem in ('TMIN', 'TAVG', 'TMAX')}
                        stats['running_mean'] = calculate_metric('running_mean', {}, score_data=score_data)
                    if 'seasonal_score' in metric_order:
                        score_data = {elem: range_df[range_df['ELEMENT'] == elem] for elem in ('TMIN', 'TAVG', 'TMAX')}
                        stats['seasonal_score'] = calculate_metric('seasonal_score', {}, score_data=score_data)
                else:
                    data = {elem: df[df['ELEMENT'] == elem] for elem in ('TMIN', 'TAVG', 'TMAX')}
                    score_data = {elem: range_df[range_df['ELEMENT'] == elem] for elem in ('TMIN', 'TAVG', 'TMAX')}
                    boundary_data = {
                        elem: boundary_check_df[boundary_check_df['ELEMENT'] == elem]
                        for elem in ('TMIN', 'TAVG', 'TMAX')
                    }
                    stats = {m: calculate_metric(m, data, boundary_data, score_data) for m in metric_order}
                return {'id': sid, 'name': name, 'lat': lat, 'lon': lon, 'elev': elev, 'stats': stats}
            except Exception as exc:
                print(f'Multi Stats station {sid} error: {type(exc).__name__}: {exc}')
                return {
                    'id': sid, 'name': name, 'lat': lat, 'lon': lon, 'elev': elev,
                    'stats': empty_stats, 'error': f'{type(exc).__name__}: {exc}'
                }

        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
            results = list(executor.map(process_station, station_ids))
        return jsonify({'status': 'success', 'metric_order': metric_order, 'results': clean_nan_for_json(results)})
    except Exception as e:
        print('Multi Stats Error:', str(e))
        return jsonify({'status': 'error', 'message': str(e)})

@app.route('/clear_visitor_db', methods=['POST'])
@admin_required
def clear_visitor_db():
    try:
        db.session.query(Visitor).delete()
        db.session.commit()
        return redirect(url_for('visitor_stats'))
    except Exception as e:
        return f"Error clearing DB: {e}"

@app.route('/visitor_stats')
@admin_required
def visitor_stats():
    visits = Visitor.query.order_by(Visitor.timestamp.desc()).limit(50).all()
    total_visits = Visitor.query.count()
    def get_aggregated_stats(column):
        return db.session.query(column, func.count(Visitor.id).label('count')).group_by(column).order_by(func.count(Visitor.id).desc()).all()
    analytics = {
        'Users': get_aggregated_stats(Visitor.username), 'IPs': get_aggregated_stats(Visitor.ip_address),
        'Devices': get_aggregated_stats(Visitor.device_type), 'OS': get_aggregated_stats(Visitor.os),
        'Browsers': get_aggregated_stats(Visitor.browser), 'Locations': get_aggregated_stats(Visitor.country)
    }
    return render_template('stats.html', visits=visits, count=total_visits, analytics=analytics)

@app.route('/manage_users')
@admin_required
def manage_users():
    search_query = request.args.get('q', '').strip()
    if search_query:
        users = User.query.filter(User.username.contains(search_query)).all()
    else:
        users = User.query.all()
    return render_template('manage_users.html', users=users, search_query=search_query)

@app.route('/user/add', methods=['POST'])
@admin_required
def add_user():
    username = request.form.get('username')
    password = request.form.get('password')
    user_level = request.form.get('user_level')
    is_admin = True if request.form.get('is_admin') else False

    if User.query.filter_by(username=username).first():
        flash('Username already exists.')
    else:
        new_user = User(username=username, is_admin=is_admin, user_level=user_level)
        new_user.set_password(password)
        db.session.add(new_user)
        db.session.commit()
        flash(f'User {username} added successfully.')
    return redirect(url_for('manage_users'))

@app.route('/user/edit/<int:user_id>', methods=['GET', 'POST'])
@admin_required
def edit_user(user_id):
    user = User.query.get_or_404(user_id)
    if request.method == 'POST':
        new_username = request.form.get('username')
        new_password = request.form.get('password')
        user.user_level = request.form.get('user_level')
        user.is_admin = True if request.form.get('is_admin') else False
        
        if new_username != user.username and User.query.filter_by(username=new_username).first():
            flash('Username already exists.')
            return redirect(url_for('edit_user', user_id=user.id))
        
        user.username = new_username
        if new_password: user.set_password(new_password)
        db.session.commit()
        flash(f'User {user.username} updated.')
        return redirect(url_for('manage_users'))
    return render_template('edit_user.html', user=user)

@app.route('/user/delete/<int:user_id>', methods=['POST'])
@admin_required
def delete_user(user_id):
    user = User.query.get_or_404(user_id)
    if user.id == current_user.id:
        flash("You cannot delete your own account while logged in.")
        return redirect(url_for('manage_users'))
    db.session.delete(user)
    db.session.commit()
    flash(f'User {user.username} deleted.')
    return redirect(url_for('manage_users'))

@app.route('/calendar_months_stats')
@app.route('/year_stats')
@auth_or_visitor_required
def calendar_months_stats():
    station_id = request.args.get('station_id')
    source = request.args.get('source', 'GHCND')
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    
    # Thresholds
    tmin_val = request.args.get('tmin_val')
    tmin_dir = request.args.get('tmin_dir')
    tavg_val = request.args.get('tavg_val')
    tavg_dir = request.args.get('tavg_dir')
    tmax_val = request.args.get('tmax_val')
    tmax_dir = request.args.get('tmax_dir')
    
    thresh_params = {'TMIN': {'val': tmin_val, 'dir': tmin_dir}, 'TAVG': {'val': tavg_val, 'dir': tavg_dir}, 'TMAX': {'val': tmax_val, 'dir': tmax_dir}}
    
    custom_avg_tmin = request.args.get('custom_avg_tmin')
    custom_avg_tavg = request.args.get('custom_avg_tavg')
    custom_avg_tmax = request.args.get('custom_avg_tmax')
    
    station_name = station_id
    station_info = {'lat': '-', 'lon': '-', 'elev': '-'}
    try:
        st_df = get_station_catalog(source)
        if st_df is not None:
             row = st_df[st_df['ID'] == station_id]
             if not row.empty: 
                 station_name = f"{station_id} - {row.iloc[0]['NAME']}"
                 station_info['lat'] = row.iloc[0]['LAT']
                 station_info['lon'] = row.iloc[0]['LON']
                 station_info['elev'] = row.iloc[0]['ELEV']
    except: pass

    if source == 'xlsx': station_name, station_info = get_xlsx_station_metadata(station_id)
    df = fetch_and_clean_data(
        source, station_id, start_date, end_date,
        ssod_access_method=request.args.get('ssod_access_method', 'api'),
        gsod_access_method=request.args.get('gsod_access_method', 'api')
    )
    
    if df.empty:
        return render_template('calendar_months_stats.html', tables=[], station_name=station_name, station_info=station_info, error_msg=get_translation('messages.station_data_error'))

    month_names = {
        0: get_translation('months.full_year'),
        1: get_translation('months.january'), 2: get_translation('months.february'), 3: get_translation('months.march'),
        4: get_translation('months.april'), 5: get_translation('months.may'), 6: get_translation('months.june'),
        7: get_translation('months.july'), 8: get_translation('months.august'), 9: get_translation('months.september'),
        10: get_translation('months.october'), 11: get_translation('months.november'), 12: get_translation('months.december')
    }

    results = []

    def get_val_and_dates(sub_df, method='min'):
        if sub_df.empty: return {'val': '-', 'dates': []}
        target_val = sub_df['DATA_VALUE'].min() if method == 'min' else sub_df['DATA_VALUE'].max()
        matches = sub_df[sub_df['DATA_VALUE'] == target_val]['DATE']
        return {'val': float(target_val), 'dates': matches.dt.strftime('%Y-%m-%d').tolist()}

    month_order = list(range(1, 13)) + [0]
    for m in month_order:
        # Filter
        if m == 0:
            sub_df = df.copy()
        else:
            sub_df = df[df['DATE'].dt.month == m].copy()
            
        stats = {}
        # Calc stats for TMIN, TAVG, TMAX
        for elem, custom_avg in [('TMIN', custom_avg_tmin), ('TAVG', custom_avg_tavg), ('TMAX', custom_avg_tmax)]:
            elem_df = sub_df[sub_df['ELEMENT'] == elem]
            if elem_df.empty:
                stats[elem] = {'min': {'val': '-', 'dates':[]}, 'avg': '-', 'max': {'val': '-', 'dates':[]}, 'count_match': 0, 'explosive_power': '-', 'total': 0, 'total_valid': 0}
            else:
                natural_avg = elem_df['DATA_VALUE'].mean()
                target_mean = float(custom_avg) if (custom_avg is not None and custom_avg != "") else natural_avg
                variance = ((elem_df['DATA_VALUE'] - target_mean) ** 2).mean()
                explosive_power = float(round(np.sqrt(variance), 2))
                
                t_val = thresh_params[elem]['val']
                t_dir = thresh_params[elem]['dir']
                count_match = 0
                if t_val is not None and t_val != "":
                    if t_dir == 'lte': count_match = int((elem_df['DATA_VALUE'] <= float(t_val)).sum())
                    else: count_match = int((elem_df['DATA_VALUE'] >= float(t_val)).sum())
                
                stats[elem] = {
                    'min': get_val_and_dates(elem_df, 'min'),
                    'avg': float(round(natural_avg, 2)),
                    'max': get_val_and_dates(elem_df, 'max'),
                    'count_match': count_match,
                    'explosive_power': explosive_power,
                    'total': int(len(elem_df)),
                    'total_valid': int(len(elem_df))
                }
        
        results.append({'month_idx': m, 'month_name': month_names.get(m, str(m)), 'stats': stats})

    # Sorting Logic
    sort_row = request.args.get('sort_row')
    if not sort_row: sort_row = 'TAVG' # Default Row
    
    sort_col = request.args.get('sort_col')
    if not sort_col: sort_col = 'avg' # Default Col
    
    sort_order = request.args.get('sort_order', 'asc')

    if sort_row and sort_col:
        full_year_res = [r for r in results if r['month_idx'] == 0]
        monthly_res = [r for r in results if r['month_idx'] != 0]

        def get_val(item):
            try:
                elem_stats = item['stats'].get(sort_row)
                if not elem_stats: return None
                val = elem_stats[sort_col]['val'] if sort_col in ['min', 'max'] else elem_stats.get(sort_col)
                if val == '-' or val is None: return None
                return float(val)
            except: return None

        valid_res = []
        invalid_res = []
        
        for item in monthly_res:
            v = get_val(item)
            if v is not None: valid_res.append((v, item))
            else: invalid_res.append(item)
        
        valid_res.sort(key=lambda x: x[0], reverse=(sort_order == 'desc'))
        sorted_valid_items = [x[1] for x in valid_res]
        
        results = sorted_valid_items + invalid_res + full_year_res

    return render_template('calendar_months_stats.html', tables=results, station_name=station_name, station_info=station_info)

year_stats = calendar_months_stats

@app.route('/date_details')
@auth_or_visitor_required
def date_details():
    station_id = request.args.get('station_id')
    source = request.args.get('source', 'GHCND')
    query_type = request.args.get('type') # 'period' or 'list'
    value = request.args.get('value')
    period_mode = request.args.get('period_mode', 'p1')
    hemisphere = request.args.get('hemisphere', 'north')
    season_name = get_period_season_name(period_mode, hemisphere)
    
    # Optional: fetch station name for display
    station_name = station_id
    try:
        stations = get_station_catalog(source)
        if stations is not None:
            row = stations[stations['ID'] == station_id]
            if not row.empty: station_name = f"{station_id} - {row.iloc[0]['NAME']}"
    except: pass
    
    # NEW: Fetch Station Info (Lat, Lon, Elev)
    station_info = {'lat': '-', 'lon': '-', 'elev': '-'}
    try:
        stations = get_station_catalog(source)
        if stations is not None:
            row = stations[stations['ID'] == station_id]
            if not row.empty:
                station_info['lat'] = row.iloc[0]['LAT']
                station_info['lon'] = row.iloc[0]['LON']
                station_info['elev'] = row.iloc[0]['ELEV']
    except: pass
    
    # Thresholds
    thresholds = {
        'TMIN': {'val': request.args.get('tmin_val'), 'dir': request.args.get('tmin_dir')},
        'TAVG': {'val': request.args.get('tavg_val'), 'dir': request.args.get('tavg_dir')},
        'TMAX': {'val': request.args.get('tmax_val'), 'dir': request.args.get('tmax_dir')}
    }

    df = pd.DataFrame()
    
    # 1. Determine Start/End dates based on type
    req_start = None
    req_end = None
    target_dates = []

    if query_type == 'period':
        # value expected format "YYYY-YYYY" e.g. "1968-1969"
        try:
            year_part = int(value.split('-')[0])
            if period_mode == 'p1': # July 16 Y to July 15 Y+1
                req_start = f"{year_part}-07-16"
                req_end = f"{year_part+1}-07-15"
            else: # Jan 16 Y to Jan 15 Y+1
                req_start = f"{year_part}-01-16"
                req_end = f"{year_part+1}-01-15"
        except: pass
        
    elif query_type == 'year':
        # value expected: "YYYY" e.g. "2023"
        try:
            y = int(value)
            req_start = f"{y:04d}-01-01"
            req_end = f"{y:04d}-12-31"
        except: pass

    elif query_type == 'month':
        # value expected: "YYYY-MM" e.g. "1969-02"
        try:
            parts = value.split('-')
            y = int(parts[0])
            m = int(parts[1])
            last_day = calendar.monthrange(y, m)[1]
            req_start = f"{y:04d}-{m:02d}-01"
            req_end = f"{y:04d}-{m:02d}-{last_day:02d}"
        except: pass

    elif query_type == 'list':
        # value expected: "YYYY-MM-DD,YYYY-MM-DD..."
        try:
            target_dates = [d.strip() for d in value.split(',') if d.strip()]
            dt_objs = []
            for d in target_dates:
                if len(d) == 7:
                    dt_objs.append(datetime.strptime(d, '%Y-%m'))
                else:
                    dt_objs.append(datetime.strptime(d, '%Y-%m-%d'))
            if dt_objs:
                req_start = min(dt_objs).strftime('%Y-%m-%d')
                req_end = max(dt_objs).strftime('%Y-%m-%d')
        except: pass

    # 2. Fetch Data
    boundary_check_df = pd.DataFrame()
    if req_start and req_end:
        if source == 'xlsx': station_name, station_info = get_xlsx_station_metadata(station_id)
        fetch_start, fetch_end = req_start, req_end
        try:
            fetch_start = (pd.to_datetime(req_start) - pd.Timedelta(days=1)).strftime('%Y-%m-%d')
            fetch_end = (pd.to_datetime(req_end) + pd.Timedelta(days=1)).strftime('%Y-%m-%d')
        except (TypeError, ValueError):
            pass
        df = fetch_and_clean_data(
            source, station_id, fetch_start, fetch_end,
            ssod_access_method=request.args.get('ssod_access_method', 'api'),
            gsod_access_method=request.args.get('gsod_access_method', 'api')
        )
        boundary_check_df = df.copy()
        df = df[(df['DATE'] >= pd.to_datetime(req_start)) & (df['DATE'] <= pd.to_datetime(req_end))]
    
    if df.empty:
        return render_template('date_details.html', records=[], station_name=station_name, 
                               info_text=f"{query_type.capitalize()}: {value}",
                               error_msg=get_translation('messages.station_data_error'),
                               valid_record_counts={'TMIN': 0, 'TAVG': 0, 'TMAX': 0})

    # 3. Filter specific dates if 'list'
    if query_type == 'list' and not df.empty and target_dates:
        df['DATE_STR'] = df['DATE'].dt.strftime('%Y-%m-%d')
        df = df[df['DATE_STR'].isin(target_dates)].drop(columns=['DATE_STR'])

    # 4. Pivot (Date x Elements)
    records_list = []
    valid_record_counts = {'TMIN': 0, 'TAVG': 0, 'TMAX': 0}
    if not df.empty:
        df = df[df['ELEMENT'].isin(['TMIN', 'TAVG', 'TMAX'])].copy()
        pivot = df.pivot(index='DATE', columns='ELEMENT', values='DATA_VALUE')
        for col in ['TMIN', 'TAVG', 'TMAX']:
            if col not in pivot.columns: pivot[col] = np.nan
            valid_record_counts[col] = int(pivot[col].notna().sum())
        pivot = pivot.reset_index()
        pivot = pivot.sort_values('DATE')
        pivot['DATE'] = pivot['DATE'].dt.strftime('%Y-%m-%d')
        records_list = pivot.to_dict(orient='records')

    # 5. Calculate Consecutive Streaks
    streaks_data = {}
    expected_total = None

    if query_type in ['period', 'year'] and req_start and req_end:
        try:
            d1 = datetime.strptime(req_start, '%Y-%m-%d')
            d2 = datetime.strptime(req_end, '%Y-%m-%d')
            expected_total = (d2 - d1).days + 1
        except: pass

    if not df.empty:
        # Helper to find streaks
        def get_top_streaks(col, val_str, direction):
            if not val_str: return []
            try:
                thresh = float(val_str)
            except:
                return []
            
            # Filter
            # direction values are 'lte' (<=) or 'gte' (>=)
            if direction == 'lte':
                mask = (df['ELEMENT'] == col) & (df['DATA_VALUE'] <= thresh)
            elif direction == 'gte':
                mask = (df['ELEMENT'] == col) & (df['DATA_VALUE'] >= thresh)
            else:
                return []
            
            # Find consecutive groups
            matches = df[mask].sort_values('DATE')
            if matches.empty: return []
            
            # Calculate difference between consecutive dates
            matches['grp'] = (matches['DATE'] - pd.to_timedelta(matches['DATE'].groupby((matches['DATE'].diff() != pd.Timedelta('1 days')).cumsum()).cumcount(), unit='d'))
            
            streaks = matches.groupby('grp').agg(
                start_date=('DATE', 'min'),
                end_date=('DATE', 'max'),
                count=('DATE', 'count')
            ).reset_index(drop=True)
            
            # Sort by count desc
            streaks = streaks.sort_values('count', ascending=False).head(10)

            valid_metric_dates = set(
                boundary_check_df.loc[boundary_check_df['ELEMENT'] == col, 'DATE']
                .dt.normalize()
            )
            
            # Format
            result = []
            for _, row in streaks.iterrows():
                start_date = row['start_date'].normalize()
                end_date = row['end_date'].normalize()
                s = start_date.strftime('%Y-%m-%d')
                e = end_date.strftime('%Y-%m-%d')
                c = row['count']
                boundary_warning = '❓' if (
                    start_date - pd.Timedelta(days=1) not in valid_metric_dates or
                    end_date + pd.Timedelta(days=1) not in valid_metric_dates
                ) else ''
                
                to_str = get_translation('params.to')
                if s == e:
                    day_text = get_translation('details_page.day', count=int(c))
                    result.append(f"{s} ({day_text}{boundary_warning})")
                else:
                    days_text = get_translation('details_page.days', count=int(c))
                    result.append(f"{s} {to_str} {e} ({days_text}{boundary_warning})")
            return result

        streaks_data['TMIN'] = get_top_streaks('TMIN', thresholds['TMIN']['val'], thresholds['TMIN']['dir'])
        streaks_data['TAVG'] = get_top_streaks('TAVG', thresholds['TAVG']['val'], thresholds['TAVG']['dir'])
        streaks_data['TMAX'] = get_top_streaks('TMAX', thresholds['TMAX']['val'], thresholds['TMAX']['dir'])

    # Render template
    return render_template('date_details.html', 
                           records=records_list, 
                           station_name=station_name, 
                           query_type=query_type,
                           value=value,
                           streaks=streaks_data,
                           thresholds=thresholds,
                           expected_total=expected_total,
                           valid_record_counts=valid_record_counts,
                           station_info=station_info,
                           period_mode=period_mode, hemisphere=hemisphere, season_name=season_name)

@app.route('/period_stats')
@auth_or_visitor_required
def period_stats():
    try:
        station_id = request.args.get('station_id')
        source = request.args.get('source', 'GHCND')
        start_date = request.args.get('start_date')
        end_date = request.args.get('end_date')
        month_filter = request.args.get('month_filter')
        day_filter = request.args.get('day_filter', '0')
        period_mode = request.args.get('period', 'p1')
        hemisphere = request.args.get('hemisphere', 'north')
        season_name = get_period_season_name(period_mode, hemisphere)
        try:
            min_days = int(request.args.get('min_days', 60))
        except (ValueError, TypeError):
            min_days = 60
        
        thresh_params = {
            'TMIN': {'val': request.args.get('tmin_val'), 'dir': request.args.get('tmin_dir')},
            'TAVG': {'val': request.args.get('tavg_val'), 'dir': request.args.get('tavg_dir')},
            'TMAX': {'val': request.args.get('tmax_val'), 'dir': request.args.get('tmax_dir')}
        }

        # Station Name and Info
        station_name = station_id
        station_info = {'lat': '-', 'lon': '-', 'elev': '-'}
        st_df = get_station_catalog(source)
        if st_df is not None:
            row = st_df[st_df['ID'] == station_id]
            if not row.empty:
                station_name = f"{station_id} - {row.iloc[0]['NAME']}"
                station_info['lat'] = row.iloc[0]['LAT']
                station_info['lon'] = row.iloc[0]['LON']
                station_info['elev'] = row.iloc[0]['ELEV']

        if source == 'xlsx': station_name, station_info = get_xlsx_station_metadata(station_id)
        fetch_start_date, fetch_end_date = start_date, end_date
        try:
            if start_date:
                fetch_start_date = (pd.to_datetime(start_date) - pd.Timedelta(days=1)).strftime('%Y-%m-%d')
            if end_date:
                fetch_end_date = (pd.to_datetime(end_date) + pd.Timedelta(days=1)).strftime('%Y-%m-%d')
        except (TypeError, ValueError):
            fetch_start_date, fetch_end_date = start_date, end_date
        df = fetch_and_clean_data(
            source, station_id, fetch_start_date, fetch_end_date,
            ssod_access_method=request.args.get('ssod_access_method', 'api'),
            gsod_access_method=request.args.get('gsod_access_method', 'api')
        )
        if df.empty:
            return render_template('period_stats.html', station_name=station_name, station_info=station_info, 
                                   period_summary=None, period_stats=[], period_mode=period_mode,
                                   hemisphere=hemisphere, season_name=season_name,
                                   error_msg=get_translation('messages.station_data_error'))

        # Keep the complete fetched daily records for streak boundary checks.
        # Month/day filters affect which streaks are displayed, but must not
        # make a valid adjacent temperature look missing.
        boundary_check_df = df.copy()
        try:
            if start_date:
                df = df[df['DATE'] >= pd.to_datetime(start_date)]
            if end_date:
                df = df[df['DATE'] <= pd.to_datetime(end_date)]
        except (TypeError, ValueError):
            pass

        # Apply Month/Day filters if any (though usually we want the full range for period stats)
        if month_filter and month_filter != "0":
            if month_filter == "winter_3": df = df[df['DATE'].dt.month.isin([12, 1, 2])]
            elif month_filter == "summer_3": df = df[df['DATE'].dt.month.isin([6, 7, 8])]
            else: 
                df = df[df['DATE'].dt.month == int(month_filter)]
                if day_filter and day_filter != "0":
                    df = df[df['DATE'].dt.day == int(day_filter)]

        # Calculate streaks across the complete selected date range, before
        # grouping the data into individual winter/summer periods below.
        streaks_data = {}
        streaks_record_count = df['DATE'].nunique()

        def get_top_streaks(col, val_str, direction):
            if not val_str:
                return []
            try:
                threshold = float(val_str)
            except (TypeError, ValueError):
                return []

            if direction == 'lte':
                mask = (df['ELEMENT'] == col) & (df['DATA_VALUE'] <= threshold)
            elif direction == 'gte':
                mask = (df['ELEMENT'] == col) & (df['DATA_VALUE'] >= threshold)
            else:
                return []

            matches = df.loc[mask, ['DATE']].drop_duplicates().sort_values('DATE').copy()
            if matches.empty:
                return []

            matches['grp'] = (matches['DATE'].diff() != pd.Timedelta(days=1)).cumsum()
            streaks = matches.groupby('grp').agg(
                start_date=('DATE', 'min'),
                end_date=('DATE', 'max'),
                count=('DATE', 'count')
            ).sort_values('count', ascending=False).head(10)

            result = []
            to_str = get_translation('params.to')
            valid_metric_dates = set(
                boundary_check_df.loc[boundary_check_df['ELEMENT'] == col, 'DATE']
                .dt.normalize()
            )
            for _, row in streaks.iterrows():
                start_date = row['start_date'].normalize()
                end_date = row['end_date'].normalize()
                start = start_date.strftime('%Y-%m-%d')
                end = end_date.strftime('%Y-%m-%d')
                count = int(row['count'])
                boundary_warning = '❓' if (
                    start_date - pd.Timedelta(days=1) not in valid_metric_dates or
                    end_date + pd.Timedelta(days=1) not in valid_metric_dates
                ) else ''
                if start == end:
                    result.append(f"{start} ({get_translation('details_page.day', count=count)}{boundary_warning})")
                else:
                    days = get_translation('details_page.days', count=count)
                    result.append(f"{start} {to_str} {end} ({days}{boundary_warning})")
            return result

        for metric in ('TMIN', 'TAVG', 'TMAX'):
            streaks_data[metric] = get_top_streaks(
                metric, thresh_params[metric]['val'], thresh_params[metric]['dir'])

        def get_val_and_dates(sub_df, method='min'):
            if sub_df.empty: return {'val': '-', 'dates': []}
            target_val = sub_df['DATA_VALUE'].min() if method == 'min' else sub_df['DATA_VALUE'].max()
            matches = sub_df[sub_df['DATA_VALUE'] == target_val]['DATE']
            return {'val': float(target_val), 'dates': matches.dt.strftime('%Y-%m-%d').tolist()}

        # Period Stats Calculation (Adapted from get_data)
        df['Season_Year'] = df['DATE'].dt.year
        if period_mode == 'p1': 
            mask = (df['DATE'].dt.month < 7) | ((df['DATE'].dt.month == 7) & (df['DATE'].dt.day < 16))
            df.loc[mask, 'Season_Year'] = df['Season_Year'] - 1
        else: 
            mask = (df['DATE'].dt.month == 1) & (df['DATE'].dt.day < 16)
            df.loc[mask, 'Season_Year'] = df['Season_Year'] - 1

        period_stats_list = []
        ltfi_avg_values = []
        list_min_tmin, list_min_tmax, list_max_tmin, list_max_tmax = [], [], [], []
        list_avg_threshold_days_tmin, list_avg_threshold_days_tmax = [], []
        count_total, count_used_min_tmin, count_used_min_tmax, count_used_max_tmin, count_used_max_tmax = 0, 0, 0, 0, 0
        count_used_threshold_days_tmin, count_used_threshold_days_tmax = 0, 0
        unique_seasons = sorted(df['Season_Year'].unique(), reverse=True)

        for year in unique_seasons:
            season_df = df[df['Season_Year'] == year]
            if season_df.empty: continue
            count_total += 1
            def get_thresh_count(elem):
                t_val = thresh_params[elem]['val']
                t_dir = thresh_params[elem]['dir']
                vals = season_df[season_df['ELEMENT'] == elem]['DATA_VALUE']
                if vals.empty or t_val is None or t_val == "": return 0
                if t_dir == 'lte': return int((vals <= float(t_val)).sum())
                else: return int((vals >= float(t_val)).sum())
            s_tmin_df = season_df[season_df['ELEMENT'] == 'TMIN']
            s_tmax_df = season_df[season_df['ELEMENT'] == 'TMAX']
            s_tavg_df = season_df[season_df['ELEMENT'] == 'TAVG']
            tmin_values = s_tmin_df['DATA_VALUE'].dropna()
            tmin_coefficients = (tmin_values.abs() // 10 + 1).clip(upper=10).where(tmin_values <= 0, 0)
            ltfi = round((tmin_values.abs() * tmin_coefficients).sum(), 1) if not tmin_values.empty else '-'
            min_tmin_obj = get_val_and_dates(s_tmin_df, 'min')
            max_tmin_obj = get_val_and_dates(s_tmin_df, 'max')
            min_tmax_obj = get_val_and_dates(s_tmax_df, 'min')
            max_tmax_obj = get_val_and_dates(s_tmax_df, 'max')
            avg_tavg = float(round(s_tavg_df['DATA_VALUE'].mean(), 2)) if not s_tavg_df.empty else '-'
            
            count_djf_tmin = season_df[(season_df['DATE'].dt.month.isin([12, 1, 2])) & (season_df['ELEMENT'] == 'TMIN')].shape[0]
            count_djf_tmax = season_df[(season_df['DATE'].dt.month.isin([12, 1, 2])) & (season_df['ELEMENT'] == 'TMAX')].shape[0]
            count_jja_tmin = season_df[(season_df['DATE'].dt.month.isin([6, 7, 8])) & (season_df['ELEMENT'] == 'TMIN')].shape[0]
            count_jja_tmax = season_df[(season_df['DATE'].dt.month.isin([6, 7, 8])) & (season_df['ELEMENT'] == 'TMAX')].shape[0]
            
            is_winter_period = get_period_season_name(period_mode, hemisphere) == 'winter'
            # p1 always contains the DJF core; p2 always contains the JJA core.
            core_tmin_count = count_djf_tmin if period_mode == 'p1' else count_jja_tmin
            core_tmax_count = count_djf_tmax if period_mode == 'p1' else count_jja_tmax

            valid_tmin_period = core_tmin_count >= min_days
            valid_tmax_period = core_tmax_count >= min_days
            threshold_days_tmin = get_thresh_count('TMIN')
            threshold_days_tmax = get_thresh_count('TMAX')

            if is_winter_period:
                if valid_tmin_period and min_tmin_obj['val'] != '-':
                    list_min_tmin.append(min_tmin_obj['val']); count_used_min_tmin += 1
                    list_avg_threshold_days_tmin.append(threshold_days_tmin); count_used_threshold_days_tmin += 1
                if valid_tmax_period and min_tmax_obj['val'] != '-':
                    list_min_tmax.append(min_tmax_obj['val']); count_used_min_tmax += 1
                    list_avg_threshold_days_tmax.append(threshold_days_tmax); count_used_threshold_days_tmax += 1
            else:
                if valid_tmin_period and max_tmin_obj['val'] != '-':
                    list_max_tmin.append(max_tmin_obj['val']); count_used_max_tmin += 1
                    list_avg_threshold_days_tmin.append(threshold_days_tmin); count_used_threshold_days_tmin += 1
                if valid_tmax_period and max_tmax_obj['val'] != '-':
                    list_max_tmax.append(max_tmax_obj['val']); count_used_max_tmax += 1
                    list_avg_threshold_days_tmax.append(threshold_days_tmax); count_used_threshold_days_tmax += 1
            
            count_actual = season_df['DATE'].nunique()
            count_expected = 0
            tmin_period_complete = False
            try:
                if period_mode == 'p1': s_date, e_date = datetime(year, 7, 16), datetime(year + 1, 7, 15)
                else: s_date, e_date = datetime(year, 1, 16), datetime(year + 1, 1, 15)
                count_expected = (e_date - s_date).days + 1
                expected_tmin_dates = pd.date_range(s_date, e_date)
                actual_tmin_dates = pd.DatetimeIndex(s_tmin_df['DATE'].dropna().dt.normalize().unique())
                # A period with even one missing daily TMIN is excluded from LTFI-Avg.
                tmin_period_complete = (
                    len(actual_tmin_dates) == len(expected_tmin_dates) and
                    expected_tmin_dates.isin(actual_tmin_dates).all()
                )
            except: pass

            if tmin_period_complete and ltfi != '-':
                ltfi_avg_values.append(ltfi)

            period_stats_list.append({
                'range': f"{year}-{year+1}",
                'count_actual': count_actual,
                'count_expected': count_expected,
                'min_tmin': min_tmin_obj, 'max_tmin': max_tmin_obj, 'min_tmax': min_tmax_obj, 'max_tmax': max_tmax_obj,
                'avg_tavg': avg_tavg,
                'ltfi': ltfi,
                'cnt_tmin': get_thresh_count('TMIN'), 'cnt_tavg': get_thresh_count('TAVG'), 'cnt_tmax': get_thresh_count('TMAX'),
                'valid_tmin_period': valid_tmin_period, 'valid_tmax_period': valid_tmax_period
            })

        ltfi_values = [row['ltfi'] for row in period_stats_list if isinstance(row['ltfi'], (int, float))]
        ltfi_total = round(sum(ltfi_values), 1) if ltfi_values else '-'
        ltfi_avg = round(sum(ltfi_avg_values) / len(ltfi_avg_values), 1) if ltfi_avg_values else '-'
        ltfi_avg_used = len(ltfi_avg_values)

        def get_avg_data(lst, used_count):
            avg = float(round(sum(lst) / len(lst), 2)) if lst else '-'
            return {'val': avg, 'used': used_count, 'total': count_total}

        period_summary = {
            'avg_min_tmin': get_avg_data(list_min_tmin, count_used_min_tmin),
            'avg_min_tmax': get_avg_data(list_min_tmax, count_used_min_tmax),
            'avg_max_tmin': get_avg_data(list_max_tmin, count_used_max_tmin),
            'avg_max_tmax': get_avg_data(list_max_tmax, count_used_max_tmax),
            'avg_threshold_days_tmin': get_avg_data(list_avg_threshold_days_tmin, count_used_threshold_days_tmin),
            'avg_threshold_days_tmax': get_avg_data(list_avg_threshold_days_tmax, count_used_threshold_days_tmax)
        }

        return render_template('period_stats.html', station_name=station_name, station_info=station_info, 
                               period_summary=period_summary, period_stats=period_stats_list, source=source, station_id=station_id,
                               period_mode=period_mode, min_days=min_days, streaks=streaks_data,
                               streaks_record_count=streaks_record_count, thresholds=thresh_params,
                               ltfi_total=ltfi_total, ltfi_avg=ltfi_avg, ltfi_avg_used=ltfi_avg_used,
                               ltfi_period_total=count_total,
                               hemisphere=hemisphere, season_name=season_name)
    except Exception as e:
        import traceback; traceback.print_exc()
        return str(e), 500

@app.route('/year_by_year')
@auth_or_visitor_required
def year_by_year():
    try:
        station_id = request.args.get('station_id')
        source = request.args.get('source', 'GHCND')
        start_date = request.args.get('start_date')
        end_date = request.args.get('end_date')

        station_name = station_id
        station_info = {'lat': '-', 'lon': '-', 'elev': '-'}
        st_df = get_station_catalog(source)
        if st_df is not None:
            row = st_df[st_df['ID'] == station_id]
            if not row.empty:
                station_name = f"{station_id} - {row.iloc[0]['NAME']}"
                station_info['lat'] = row.iloc[0]['LAT']
                station_info['lon'] = row.iloc[0]['LON']
                station_info['elev'] = row.iloc[0]['ELEV']

        if source == 'xlsx': station_name, station_info = get_xlsx_station_metadata(station_id)
        df = fetch_and_clean_data(
            source, station_id, start_date, end_date,
            ssod_access_method=request.args.get('ssod_access_method', 'api'),
            gsod_access_method=request.args.get('gsod_access_method', 'api')
        )
        if df.empty:
            return render_template('year_by_year.html', station_name=station_name, station_info=station_info,
                                   year_stats=[], error_msg=get_translation('messages.station_data_error'))

        def get_val_and_dates(sub_df, method='min'):
            if sub_df.empty: return {'val': '-', 'dates': []}
            target_val = sub_df['DATA_VALUE'].min() if method == 'min' else sub_df['DATA_VALUE'].max()
            matches = sub_df[sub_df['DATA_VALUE'] == target_val]['DATE']
            return {'val': float(target_val), 'dates': matches.dt.strftime('%Y-%m-%d').tolist()}

        year_stats_list = []
        df['Year'] = df['DATE'].dt.year
        unique_years = sorted(df['Year'].unique(), reverse=True)

        for year in unique_years:
            year_df = df[df['Year'] == year]
            if year_df.empty: continue
            count_actual = year_df['DATE'].nunique()
            count_expected = 366 if calendar.isleap(year) else 365
            y_tmin_df = year_df[year_df['ELEMENT'] == 'TMIN']
            y_tmax_df = year_df[year_df['ELEMENT'] == 'TMAX']
            y_tavg_df = year_df[year_df['ELEMENT'] == 'TAVG']
            min_tmin_obj = get_val_and_dates(y_tmin_df, 'min')
            min_tmax_obj = get_val_and_dates(y_tmax_df, 'min')
            max_tmin_obj = get_val_and_dates(y_tmin_df, 'max')
            max_tmax_obj = get_val_and_dates(y_tmax_df, 'max')
            avg_tavg = float(round(y_tavg_df['DATA_VALUE'].mean(), 2)) if not y_tavg_df.empty else '-'
            year_stats_list.append({
                'year': year,
                'count_actual': count_actual,
                'count_expected': count_expected,
                'min_tmin': min_tmin_obj, 'min_tmax': min_tmax_obj,
                'max_tmin': max_tmin_obj, 'max_tmax': max_tmax_obj,
                'avg_tavg': avg_tavg
            })

        return render_template('year_by_year.html', station_name=station_name, station_info=station_info,
                               year_stats=year_stats_list)
    except Exception as e:
        import traceback; traceback.print_exc()
        return str(e), 500

@app.route('/extreme_temps')
@auth_or_visitor_required
def extreme_temps():
    station_id = request.args.get('station_id')
    source = request.args.get('source', 'GHCND')
    season = request.args.get('season', 'winter') # 'winter' or 'summer'
    
    # Station Name
    station_name = station_id
    try:
        stations = get_station_catalog(source)
        if stations is not None:
            row = stations[stations['ID'] == station_id]
            if not row.empty: station_name = f"{station_id} - {row.iloc[0]['NAME']}"
    except: pass

    # Fetch Station Info (Lat, Lon, Elev) - Same logic as before to pass to extreme_temps
    station_info = {'lat': '-', 'lon': '-', 'elev': '-'}
    try:
        stations = get_station_catalog(source)
        if stations is not None:
            row = stations[stations['ID'] == station_id]
            if not row.empty:
                station_info['lat'] = row.iloc[0]['LAT']
                station_info['lon'] = row.iloc[0]['LON']
                station_info['elev'] = row.iloc[0]['ELEV']
    except: pass

    # Fetch ALL data (start_date=None, end_date=None)
    if source == 'xlsx': station_name, station_info = get_xlsx_station_metadata(station_id)
    df = fetch_and_clean_data(
        source, station_id, None, None,
        ssod_access_method=request.args.get('ssod_access_method', 'api'),
        gsod_access_method=request.args.get('gsod_access_method', 'api')
    )
    
    results = []
    if not df.empty:
        df = df[df['ELEMENT'].isin(['TMIN', 'TMAX'])].copy()
        
        # FULL YEAR Logic - Do not filter by month
        # df = df[df['DATE'].dt.month.isin([12, 1, 2, 29])] # REMOVED
            
        # Add Month-Day column
        df['MD'] = df['DATE'].dt.strftime('%m-%d')
        
        # Generate all MDs for the FULL YEAR
        all_mds = []
        # Days per month (Leap year standard)
        # 1:31, 2:29, 3:31, 4:30, 5:31, 6:30, 7:31, 8:31, 9:30, 10:31, 11:30, 12:31
        days_in_month = {1:31, 2:29, 3:31, 4:30, 5:31, 6:30, 7:31, 8:31, 9:30, 10:31, 11:30, 12:31}
        for m in range(1, 13):
            for d in range(1, days_in_month[m] + 1):
                all_mds.append(f"{m:02d}-{d:02d}")
            
        grouped = df.groupby('MD')
        
        for md in all_mds:
            # Prepare empty entry even if no data exists (to ensure full calendar 366 rows)
            # User said "It should have 365 or 366 rows in good situation."
            # If no data, we should probably output the date with '-'
            
            entry = {'md': md}
            has_data = False
            
            sub = pd.DataFrame()
            if md in grouped.groups:
                sub = grouped.get_group(md)
            
            # Logic: Calculate ALL 4 Extremes
            sub_tmin = sub[sub['ELEMENT'] == 'TMIN'] if not sub.empty else pd.DataFrame()
            sub_tmax = sub[sub['ELEMENT'] == 'TMAX'] if not sub.empty else pd.DataFrame()
            
            # 1. Min TMIN (Record Low)
            if not sub_tmin.empty:
                val = sub_tmin['DATA_VALUE'].min()
                dates = sub_tmin[sub_tmin['DATA_VALUE'] == val]['DATE'].dt.year.tolist()
                entry['min_tmin_val'] = val
                entry['min_tmin_years'] = dates
            else:
                entry['min_tmin_val'] = '-'
                entry['min_tmin_years'] = []

            # 2. Min TMAX (Coldest Day)
            if not sub_tmax.empty:
                val = sub_tmax['DATA_VALUE'].min()
                dates = sub_tmax[sub_tmax['DATA_VALUE'] == val]['DATE'].dt.year.tolist()
                entry['min_tmax_val'] = val
                entry['min_tmax_years'] = dates
            else:
                entry['min_tmax_val'] = '-'
                entry['min_tmax_years'] = []

            # 3. Max TMIN (Warmest Night)
            if not sub_tmin.empty:
                val = sub_tmin['DATA_VALUE'].max()
                dates = sub_tmin[sub_tmin['DATA_VALUE'] == val]['DATE'].dt.year.tolist()
                entry['max_tmin_val'] = val
                entry['max_tmin_years'] = dates
            else:
                entry['max_tmin_val'] = '-'
                entry['max_tmin_years'] = []

            # 4. Max TMAX (Hottest Day)
            if not sub_tmax.empty:
                val = sub_tmax['DATA_VALUE'].max()
                dates = sub_tmax[sub_tmax['DATA_VALUE'] == val]['DATE'].dt.year.tolist()
                entry['max_tmax_val'] = val
                entry['max_tmax_years'] = dates
            else:
                entry['max_tmax_val'] = '-'
                entry['max_tmax_years'] = []
            
            entry['count_tmin_val'] = len(sub_tmin)
            entry['count_tmin_years'] = sub_tmin['DATE'].dt.year.tolist() if not sub_tmin.empty else []
            entry['count_tmax_val'] = len(sub_tmax)
            entry['count_tmax_years'] = sub_tmax['DATE'].dt.year.tolist() if not sub_tmax.empty else []
            
            results.append(entry)

    return render_template('extreme_temps.html', results=results, station_id=station_id, station_name=station_name, source=source, season=season, station_info=station_info)

if __name__ == '__main__':
    app.run(debug=True, port=1002)
