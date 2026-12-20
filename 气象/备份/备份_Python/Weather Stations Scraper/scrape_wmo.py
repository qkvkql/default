# ******** ******** ******** 保证各种语言、特殊符号解码正常 ******** ******** ********
import sys
sys.stdout.reconfigure(encoding='utf-8')

# ******** ******** ******** ******** 引入依赖包 ******** ******** ******** ********
import time
from datetime import datetime, timedelta, timezone
from timezonefinder import TimezoneFinder
from zoneinfo import ZoneInfo # Python 3.9+
import math
import re
from decimal import Decimal, ROUND_HALF_UP
import json
import openpyxl
import random
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
from bs4 import BeautifulSoup
from DrissionPage import ChromiumPage
import pandas as pd
from io import StringIO

# ******** ******** ******** ******** 读取配置文件 ******** ******** ******** ********
from project_config import load_project_config

config = load_project_config()

# ******** ******** ******** ******** 配置 ******** ******** ******** ********
max_for_compare = 10
station_list_path = config['station_list_path']
scraped_path = config['scraped_path']
rp5_stations = {
    '44224': {
        'en_name': 'Tsetsen-Uul',
        'cn_name': '车臣乌拉',
        'regiion': '蒙古 扎布汗省',
        'rp5_url_str': 'Tsetsen-Uul'
    }
}

source_alias_map = {
    "mn": {
        "orig_format": "MM/DD", 
        "parse_format": "%Y/%m/%d",
        "needs_year_prefix": True,
        "needs_year_suffix": False
    },
    "rp5": {
        "orig_format": "YYYY-Month-DD", 
        "parse_format": "%Y-%B-%d", # %B matches full English month name (e.g., November)
        "needs_year_prefix": False,
        "needs_year_suffix": False
    },
    "pogodaiklimat": {
        "orig_format": "DD.MM", 
        "parse_format": "%d.%m.%Y",
        "needs_year_prefix": False,
        "needs_year_suffix": True
    },
    "ogimet": {
        "orig_format": "DD/MM/YYYY", 
        "parse_format": "%d/%m/%Y",
        "needs_year_prefix": False,
        "needs_year_suffix": True
    }
}

# ******** ******** ******** ******** 获取、准备日期、时间字符串, 获取UTC时区数字 ******** ******** ******** ********
def get_utc_datetime_parts():
    now = datetime.now(timezone.utc)
    return {
        "YYYY": now.strftime("%Y"),
        "MM": now.strftime("%m"),
        "DD": now.strftime("%d"),
        "hh": now.strftime("%H"),
        # "mm": now.strftime("%M") 分钟
    }
dt = get_utc_datetime_parts()
# target_date = '2025-12-05'
target_date =dt['YYYY'] + '-' + dt['MM'] + '-' + dt['DD'] # 当前UTC时区日期
current_year_str = datetime.now().year # 获取当前年份，后面转换日期可能要用到

_timezone_finder = TimezoneFinder()

# Get time zone
def get_timezone_offset(lat, lng):
    # Step 1: Find the Timezone Name (e.g., "America/New_York")
    tz_name = _timezone_finder.timezone_at(lng=lng, lat=lat)
    
    if tz_name is None:
        print("Coordinates are likely in the ocean.")
        return None

    # Step 2: Get the current time in that timezone
    # We must check "now" because the offset changes with Daylight Saving Time
    zone = ZoneInfo(tz_name)
    current_time_in_zone = datetime.now(zone)

    # Step 3: Extract the offset
    # utcoffset() returns a timedelta (e.g., -1 day, 19:00:00)
    offset_timedelta = current_time_in_zone.utcoffset()
    
    # Convert timedelta to total hours (float)
    offset_hours = offset_timedelta.total_seconds() / 3600
    
    # Return as integer (if you want -5) or keep as float (for -5.5 like India)
    return int(offset_hours)

# ******** ******** ******** ******** ******** ******** 读取站点列表 ******** ******** ******** ******** ******** ********
def read_station_metadata(path):
    workbook = openpyxl.load_workbook(path, read_only=True)
    try:
        sheet = workbook['站点信息和记录']
        rows = list(sheet.values)
    finally:
        workbook.close()
    if not rows:
        print("The sheet of station list is empty.")
        return []
    headers = rows[0]
    stations = [dict(zip(headers, row)) for row in rows[1:]]
    return [station for station in stations if station['id'] is not None and station['cn_name'] is not None]


def refresh_station_metadata():
    """Reload the station list when the shared workbook path changes."""
    global station_list_path, station_list, accessible_list
    path = load_project_config()['station_list_path']
    if path == station_list_path:
        return
    stations = read_station_metadata(path)
    accessible = [station['USAF'] for station in stations if station['source'] is not None and station['use'] is not None]
    station_list = stations
    accessible_list = accessible
    station_list_path = path


station_list = read_station_metadata(station_list_path)
accessible_list = [station['USAF'] for station in station_list if station['source'] is not None and station['use'] is not None]

# ogimet_1 = [{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"ogimet","USAF":44212,"rp5":"Ulaangom","timezone":12},{"source":"ogimet","USAF":44221,"rp5":"Gandan_Huryee","timezone":12},{"source":"ogimet","USAF":44224,"rp5":"Tsetsen-Uul","timezone":12},{"source":"ogimet","USAF":44225,"rp5":"Tosontsengel","timezone":12},{"source":"ogimet","USAF":44203,"rp5":"Rinchinlhumbe","timezone":12},{"source":"ogimet","USAF":44292,"rp5":"Ulan_Bator","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"ogimet","USAF":44291,"rp5":"Ulan_Bator,_Songiin_(airport)","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"ogimet","USAF":44275,"rp5":"Bayanbulag","timezone":12},{"source":"ogimet","USAF":44284,"rp5":"Galut","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"ogimet","USAF":44265,"rp5":"Baitag","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"ogimet","USAF":44277,"rp5":"Altai,_Mongolia","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"ogimet","USAF":44207,"rp5":"Hatgal","timezone":12},{"source":"ogimet","USAF":44231,"rp5":"Moron","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"ogimet","USAF":44215,"rp5":"Umnu-Gobi","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"ogimet","USAF":44213,"rp5":"Baruunturuun","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"ogimet","USAF":44263,"rp5":"Jargalant","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"ogimet","USAF":44229,"rp5":"Tariat","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"ogimet","USAF":31702,"rp5":"Obluchye","timezone":15},{"source":"ogimet","USAF":31532,"rp5":"Cekunda","timezone":15},{"source":"ogimet","USAF":31478,"rp5":"Sofiysk","timezone":15},{"source":"ogimet","USAF":31329,"rp5":"Ekimchan","timezone":12},{"source":"ogimet","USAF":31348,"rp5":"Burukan","timezone":15},{"source":"ogimet","USAF":30673,"rp5":"Mogocha","timezone":12},{"source":"rp5","USAF":30565,"rp5":"Ust-Karenga","timezone":12},{"source":"ogimet","USAF":30664,"rp5":"Tungokochen","timezone":12},{"source":"ogimet","USAF":30636,"rp5":"Barguzin","timezone":12},{"source":"ogimet","USAF":30622,"rp5":"Kachug","timezone":12},{"source":"ogimet","USAF":36104,"rp5":"Saryg-Sep","timezone":12},{"source":"ogimet","USAF":36096,"rp5":"Kyzyl","timezone":12},{"source":"ogimet","USAF":36307,"rp5":"Erzin","timezone":12},{"source":"ogimet","USAF":36259,"rp5":"Kosh-Agach","timezone":12},{"source":"ogimet","USAF":30781,"rp5":"Uryupino","timezone":12},{"source":"ogimet","USAF":36535,"rp5":"Kokpekty","timezone":12},{"source":"ogimet","USAF":36566,"rp5":"Markakol_Lake","timezone":12},{"source":"ogimet","USAF":47005,"rp5":"Samjiyon","timezone":12},{"source":"ogimet","USAF":54342,"rp5":"Shenyang","timezone":12},{"source":"","USAF":54252,"rp5":"","timezone":12},{"source":"ogimet","USAF":54161,"rp5":"Changchun_(airport)","timezone":12},{"source":"ogimet","USAF":54273,"rp5":"Huadian","timezone":12},{"source":"ogimet","USAF":50953,"rp5":"Harbin_(airport)","timezone":12},{"source":"","USAF":50673,"rp5":"","timezone":12},{"source":"ogimet","USAF":50353,"rp5":"Huma","timezone":12},{"source":"","USAF":50246,"rp5":"","timezone":12},{"source":"","USAF":50247,"rp5":"","timezone":12},{"source":"ogimet","USAF":50136,"rp5":"Xilinji","timezone":12},{"source":"","USAF":50137,"rp5":"","timezone":12},{"source":"","USAF":50431,"rp5":"","timezone":12},{"source":"ogimet","USAF":50434,"rp5":"Tulihe","timezone":12},{"source":"","USAF":50425,"rp5":"","timezone":12},{"source":"","USAF":50524,"rp5":"","timezone":12},{"source":"ogimet","USAF":50527,"rp5":"Zhengyang","timezone":12},{"source":"","USAF":50525,"rp5":"","timezone":12},{"source":"","USAF":50526,"rp5":"","timezone":12},{"source":"ogimet","USAF":50727,"rp5":"Arxan","timezone":12},{"source":"","USAF":53392,"rp5":"","timezone":12},{"source":"","USAF":55294,"rp5":"","timezone":12},{"source":"","USAF":56034,"rp5":"","timezone":12},{"source":"ogimet","USAF":52908,"rp5":"Udaolyan","timezone":12},{"source":"ogimet","USAF":52323,"rp5":"Mazong_Shan","timezone":12},{"source":"","USAF":52101,"rp5":"","timezone":12},{"source":"","USAF":51186,"rp5":"","timezone":12},{"source":"ogimet","USAF":51076,"rp5":"Aletai","timezone":12},{"source":"ogimet","USAF":51573,"rp5":"Turfan","timezone":12},{"source":"ogimet","USAF":51463,"rp5":"Urumqi","timezone":12},{"source":"ogimet","USAF":51542,"rp5":"Baianbulak","timezone":12},{"source":"","USAF":51437,"rp5":"","timezone":12},{"source":"ogimet","USAF":53463,"rp5":"Hohhot","timezone":12},{"source":"ogimet","USAF":54511,"rp5":"Beijing,_Peking","timezone":12},{"source":"","USAF":54517,"rp5":"","timezone":12},{"source":"ogimet","USAF":53614,"rp5":"Yinchuan","timezone":12},{"source":"ogimet","USAF":53698,"rp5":"Shijiazhuang","timezone":12},{"source":"ogimet","USAF":53772,"rp5":"Taiyuan_(airport)","timezone":12},{"source":"ogimet","USAF":52866,"rp5":"Xining","timezone":12},{"source":"ogimet","USAF":54823,"rp5":"Jinan","timezone":12},{"source":"ogimet","USAF":57083,"rp5":"Zhengzhou","timezone":12},{"source":"ogimet","USAF":57131,"rp5":"Xi'an","timezone":12},{"source":"ogimet","USAF":57245,"rp5":"Ankang","timezone":12},{"source":"ogimet","USAF":57687,"rp5":"Xingsha","timezone":12},{"source":"ogimet","USAF":58606,"rp5":"Liantang","timezone":12},{"source":"ogimet","USAF":57494,"rp5":"Wuhan_(airport)","timezone":12},{"source":"ogimet","USAF":58321,"rp5":"Hefei,_Liugang_(airport)","timezone":12},{"source":"ogimet","USAF":58238,"rp5":"Nanjing_(airport)","timezone":12},{"source":"ogimet","USAF":58457,"rp5":"Hangzhou_(airport)","timezone":12},{"source":"ogimet","USAF":58646,"rp5":"Lishui","timezone":12},{"source":"ogimet","USAF":58847,"rp5":"Fuzhou","timezone":12},{"source":"ogimet","USAF":59287,"rp5":"Guangzhou_(airport)","timezone":12},{"source":"ogimet","USAF":59758,"rp5":"Haikou","timezone":12},{"source":"ogimet","USAF":59948,"rp5":"Sanya_(weather_station)","timezone":12},{"source":"ogimet","USAF":59838,"rp5":"Dongfang","timezone":12},{"source":"ogimet","USAF":59431,"rp5":"Nanning_(airport)","timezone":12},{"source":"ogimet","USAF":56966,"rp5":"Lijiang","timezone":12},{"source":"ogimet","USAF":56778,"rp5":"Kunming","timezone":12},{"source":"ogimet","USAF":57816,"rp5":"Guiyang","timezone":12},{"source":"ogimet","USAF":57516,"rp5":"Chongqing,_Jiulongpo_(airport)","timezone":12},{"source":"","USAF":57413,"rp5":"","timezone":12},{"source":"ogimet","USAF":56187,"rp5":"Chengdu_(AWS)","timezone":12},{"source":"ogimet","USAF":55591,"rp5":"Lhasa","timezone":12},{"source":"","USAF":52267,"rp5":"","timezone":12},{"source":"","USAF":53478,"rp5":"","timezone":12},{"source":"","USAF":58367,"rp5":"","timezone":12},{"source":"","USAF":58826,"rp5":"","timezone":12},{"source":"","USAF":58623,"rp5":"","timezone":12},{"source":"","USAF":57778,"rp5":"","timezone":12},{"source":"","USAF":52889,"rp5":"","timezone":12},{"source":"","USAF":50341,"rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"ogimet","USAF":58437,"rp5":"Kuan_Shan","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":"","rp5":"","timezone":12},{"source":"","USAF":58968,"rp5":"Taipei","timezone":12},{"source":"","USAF":45007,"rp5":"Hong_Kong_(airport)","timezone":12},{"source":"","USAF":45011,"rp5":"Taipa_(airport)","timezone":12},{"source":"ogimet","USAF":31137,"rp5":"Toko","timezone":12},{"source":"ogimet","USAF":24688,"rp5":"Oymyakon","timezone":15},{"source":"ogimet","USAF":24585,"rp5":"Ust-Nera","timezone":15},{"source":"ogimet","USAF":24588,"rp5":"Yurty","timezone":15},{"source":"ogimet","USAF":24691,"rp5":"Delyankir","timezone":15},{"source":"ogimet","USAF":24266,"rp5":"Verkhoyansk","timezone":15},{"source":"ogimet","USAF":24684,"rp5":"Agayakan","timezone":15},{"source":"ogimet","USAF":24382,"rp5":"Ust-Moma","timezone":15},{"source":"ogimet","USAF":24959,"rp5":"Yakutsk","timezone":12},{"source":"ogimet","USAF":24477,"rp5":"Iema","timezone":15},{"source":"ogimet","USAF":25428,"rp5":"Omolon","timezone":15},{"source":"ogimet","USAF":25700,"rp5":"Taskan","timezone":15},{"source":"ogimet","USAF":24507,"rp5":"Tura","timezone":12}]

# ******** ******** ******** ******** 自定义函数 ******** ******** ******** ********
def is_ogimet_date_format(date_str):
    
    try:
        datetime.strptime(date_str, "%d/%m/%Y")
        return True
    except ValueError:
        return False

def is_valid_time(time_str):
    try:
        datetime.strptime(time_str, "%H:%M")
        return True
    except ValueError:
        return False

def check_datetime(utc_date_str, utc_time_str, target_date_str, timezone_offset=12):
    if not (is_ogimet_date_format(utc_date_str) and is_valid_time(utc_time_str)):
        return {
        'in24': False,
        'in_half_2': False,
        'start': False,
        '03': False,
        '06': False,
        '09': False,
        'mid': False,
        '15': False,
        '18': False,
        '21': False,
        'end': False
    }

    utc_datetime_str = f"{utc_date_str} {utc_time_str}"
    utc_dt_naive = datetime.strptime(utc_datetime_str, "%d/%m/%Y %H:%M")
    utc_dt_aware = utc_dt_naive.replace(tzinfo=timezone.utc)
    datetimeOfA_timestamp = utc_dt_aware.timestamp()

    target_date_local = datetime.strptime(target_date_str, "%Y-%m-%d")
    local_start_dt = target_date_local
    local_03_dt = target_date_local + timedelta(hours=3)
    local_06_dt = target_date_local + timedelta(hours=6)
    local_09_dt = target_date_local + timedelta(hours=9)
    local_mid_dt = target_date_local + timedelta(hours=12)
    local_15_dt = target_date_local + timedelta(hours=15)
    local_18_dt = target_date_local + timedelta(hours=18)
    local_21_dt = target_date_local + timedelta(hours=21)
    local_end_dt = target_date_local + timedelta(days=1)

    offset_delta = timedelta(hours=timezone_offset)
    utc_start_boundary = local_start_dt - offset_delta
    utc_03_boundary = local_03_dt - offset_delta
    utc_06_boundary = local_06_dt - offset_delta
    utc_09_boundary = local_09_dt - offset_delta
    utc_mid_boundary = local_mid_dt - offset_delta
    utc_15_boundary = local_15_dt - offset_delta
    utc_18_boundary = local_18_dt - offset_delta
    utc_21_boundary = local_21_dt - offset_delta
    utc_end_boundary = local_end_dt - offset_delta

    utc_start_boundary = utc_start_boundary.replace(tzinfo=timezone.utc)
    utc_03_boundary = utc_03_boundary.replace(tzinfo=timezone.utc)
    utc_06_boundary = utc_06_boundary.replace(tzinfo=timezone.utc)
    utc_09_boundary = utc_09_boundary.replace(tzinfo=timezone.utc)
    utc_mid_boundary = utc_mid_boundary.replace(tzinfo=timezone.utc)
    utc_15_boundary = utc_15_boundary.replace(tzinfo=timezone.utc)
    utc_18_boundary = utc_18_boundary.replace(tzinfo=timezone.utc)
    utc_21_boundary = utc_21_boundary.replace(tzinfo=timezone.utc)
    utc_end_boundary = utc_end_boundary.replace(tzinfo=timezone.utc)
    
    startTimeStamp = utc_start_boundary.timestamp()
    timeStamp03 = utc_03_boundary.timestamp()
    timeStamp06 = utc_06_boundary.timestamp()
    timeStamp09 = utc_09_boundary.timestamp()
    midPointTimeStamp = utc_mid_boundary.timestamp()
    timeStamp15 = utc_15_boundary.timestamp()
    timeStamp18 = utc_18_boundary.timestamp()
    timeStamp21 = utc_21_boundary.timestamp()
    endTimeStamp = utc_end_boundary.timestamp()
    
    ckIn24 = (datetimeOfA_timestamp >= startTimeStamp) and (datetimeOfA_timestamp <= endTimeStamp)
    ckInHalf2 = (datetimeOfA_timestamp >= midPointTimeStamp) and (datetimeOfA_timestamp <= endTimeStamp)
    #整点情况
    ckStart = (datetimeOfA_timestamp == startTimeStamp) #计算均温应该排除的整点行(要排除的是晚8点对应的行)
    ck03 = (datetimeOfA_timestamp == timeStamp03)
    ck06 = (datetimeOfA_timestamp == timeStamp06)
    ck09 = (datetimeOfA_timestamp == timeStamp09)
    ckMidPoint = (datetimeOfA_timestamp == midPointTimeStamp)
    ck15 = (datetimeOfA_timestamp == timeStamp15)
    ck18 = (datetimeOfA_timestamp == timeStamp18)
    ck21 = (datetimeOfA_timestamp == timeStamp21)
    ckEnd = (datetimeOfA_timestamp == endTimeStamp) #国内站点日高低温所在的行

    return {
        'in24': ckIn24,
        'in_half_2': ckInHalf2,
        'start': ckStart,
        '03': ck03,
        '06': ck06,
        '09': ck09,
        'mid': ckMidPoint,
        '15': ck15,
        '18': ck18,
        '21': ck21,
        'end': ckEnd
    }

def transfer_date_format(alias, date_string, year_string = current_year_str):
    temp_year = current_year_str if year_string == current_year_str else year_string
    if alias not in source_alias_map:
        return f"Error: Alias '{alias}' not recognized."
    
    temp_source = source_alias_map[alias]
    string_to_parse = date_string
    if temp_source["needs_year_prefix"]:
        string_to_parse = f"{temp_year}/{date_string}"
        
    elif temp_source["needs_year_suffix"]:
        string_to_parse = f"{date_string}.{temp_year}"
    try:
        dt_object = datetime.strptime(string_to_parse, temp_source["parse_format"])
        return dt_object.strftime("%d/%m/%Y")
    except ValueError as e:
        return f"Error parsing date '{date_string}': {e}"

# 需要根据经纬度确定所处时区。时区可能涉及拐弯的线，必须借助相关package来判断)
def transfer_datetime_to_utc_date(date_str, time_str, utc_offset): #目前只有rp5.ru需要用到这个函数
    try:
        full_str = f"{date_str} {time_str}"
        dt_local = datetime.strptime(full_str, "%d/%m/%Y %H:%M")
        tz_local = timezone(timedelta(hours=utc_offset))
        dt_local = dt_local.replace(tzinfo=tz_local)
        dt_utc = dt_local.astimezone(timezone.utc)
        return {
            'date': dt_utc.strftime("%d/%m/%Y"),
            'time': dt_utc.strftime("%H:%M")
        }
        # return dt_utc.strftime("%d/%m/%Y")
    except ValueError:
        return "Error: Invalid format. Expected 'DD/MM/YYYY' and 'HH:MM'."

def is_valid_simple_number(s):
    pattern = r'^[+-]?(\d+(\.\d*)?|\.\d+)$'
    return bool(re.match(pattern, s))

def is_valid_usaf(value):
    if isinstance(value, int):
        return True
    if isinstance(value, str):
        return value.strip().isdigit()
    return False

def safe_convert_to_float(text_num):
    try:
        return round(float(text_num), 1)
    except ValueError:
        print(f"Error: '{text_num}' is not a valid number.")
        return None

def get_min_max(arr):
    if not arr:  # Handle empty list
        return {"min": -999, "max": -999}
    return {
        "min": min(arr),
        "max": max(arr)
    }
def calculate_average(values):
    if not isinstance(values, list) or len(values) == 0:
        return 'error'
    total = Decimal('0')
    for v in values:
        # Temperatures are already normalized to tenths. Convert through str
        # so binary float representation cannot move an exact half across the
        # rounding boundary (e.g. -8.525 must become -8.53).
        total += Decimal(str(v))
    average = total / Decimal(len(values))
    return float(average.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))

def get_ogimet_hourly_url(str_of_USAF):
    return 'https://ogimet.com/cgi-bin/gsynres?ind=' + str_of_USAF + '&decoded=yes&ndays=7&ano=' + dt['YYYY'] + '&mes=' +dt['MM'] + '&day=' + dt['DD'] + '&hora=' + dt['hh']
def get_rp5_hourly_url(str_of_USAF):
    for o in station_list:
        temp_rp5 = ''
        has_the_station = False
        if str(o['USAF']) == str(str_of_USAF):
            temp_rp5 = o['rp5']
            has_the_station = True
            break
    if has_the_station:
        return 'https://rp5.ru/Weather_archive_in_' + temp_rp5
    else:
        print(f'{str_of_USAF}: Station not found')

# ******** ******** ******** ******** 爬取网页数据 ******** ******** ******** ********
# ======== 抓取频率与反爬间隔设置 (如遇到网站限制访问，可直接调大这里的秒数) ========
# 1. Ogimet 访问间隔设置 (使用 HTTP 会话并发抓取)
OGIMET_MAX_WORKERS = 2                 # Ogimet 最大并发数 (建议 1~3，过大易触发限制)
OGIMET_REQUEST_INTERVAL_RANGE = (0.6, 1.1)  # 两次 Ogimet 请求之间的最小间隔秒数 (最小, 最大)
OGIMET_TIMEOUT = 20                    # 单次请求超时时间(秒)
OGIMET_MAX_RETRIES = 2                 # 触发限流/网络异常时的重试次数

# 2. RP5 (rp5.ru) 访问间隔设置 (沿用原脚本稳定运行一年以上的间隔)
RP5_STATION_INTERVAL_RANGE = (4, 7)    # 两个 rp5 站点之间的等待间隔秒数 (原脚本为 3~4s + 1~3s)
# ==============================================================================

_HEADERS = {
    'User-Agent': (
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
        'AppleWebKit/537.36 (KHTML, like Gecko) '
        'Chrome/131.0.0.0 Safari/537.36'
    ),
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    'Accept-Language': 'en-US,en;q=0.9',
}

_thread_local = threading.local()
_ogimet_rate_lock = threading.Lock()
_ogimet_next_allowed_time = 0.0
_rp5_page = None
_rp5_lock = threading.Lock()


def _get_http_session():
    session = getattr(_thread_local, 'session', None)
    if session is None:
        session = requests.Session()
        session.headers.update(_HEADERS)
        _thread_local.session = session
    return session


def _wait_for_ogimet_slot():
    """Enforce polite staggered pacing across workers so Ogimet never sees request bursts."""
    global _ogimet_next_allowed_time
    with _ogimet_rate_lock:
        now = time.monotonic()
        wait_seconds = _ogimet_next_allowed_time - now
        if wait_seconds > 0:
            scheduled = _ogimet_next_allowed_time
        else:
            scheduled = now
        _ogimet_next_allowed_time = scheduled + random.uniform(*OGIMET_REQUEST_INTERVAL_RANGE)
    if wait_seconds > 0:
        time.sleep(wait_seconds)


def _bump_ogimet_cooldown(seconds):
    global _ogimet_next_allowed_time
    with _ogimet_rate_lock:
        target = time.monotonic() + seconds
        if target > _ogimet_next_allowed_time:
            _ogimet_next_allowed_time = target


def _is_ogimet_blocked_html(html_text):
    lower = html_text.lower()
    block_markers = (
        'too many requests',
        'quota exceeded',
        'your query cannot be processed',
        'access denied',
    )
    return any(marker in lower for marker in block_markers)


def _fetch_ogimet_html(url):
    session = _get_http_session()
    for attempt in range(OGIMET_MAX_RETRIES + 1):
        _wait_for_ogimet_slot()
        try:
            resp = session.get(url, timeout=OGIMET_TIMEOUT)
            if resp.status_code in (429, 502, 503, 504):
                backoff = (3 * (attempt + 1)) + random.uniform(0.5, 1.5)
                _bump_ogimet_cooldown(backoff)
                if attempt < OGIMET_MAX_RETRIES:
                    time.sleep(backoff)
                    continue
                resp.raise_for_status()
            resp.raise_for_status()
            if not resp.encoding or resp.encoding.lower() == 'iso-8859-1':
                resp.encoding = resp.apparent_encoding or 'utf-8'
            html_text = resp.text
            if _is_ogimet_blocked_html(html_text):
                backoff = (5 * (attempt + 1)) + random.uniform(1.0, 2.0)
                _bump_ogimet_cooldown(backoff)
                if attempt < OGIMET_MAX_RETRIES:
                    time.sleep(backoff)
                    continue
                raise RuntimeError('Ogimet returned a rate-limit/block page')
            return html_text
        except requests.RequestException:
            if attempt < OGIMET_MAX_RETRIES:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise


def _extract_ogimet_rows(html_text):
    soup = BeautifulSoup(html_text, 'lxml')
    thead = soup.find('thead')
    if thead is None:
        soup = BeautifulSoup(html_text, 'html5lib')
        thead = soup.find('thead')
    if thead is None:
        return []
    return thead.find_all('tr')


def _get_rp5_page():
    global _rp5_page
    if _rp5_page is not None:
        try:
            _ = _rp5_page.url
            return _rp5_page
        except Exception:
            _rp5_page = None
    _rp5_page = ChromiumPage()
    return _rp5_page


#从ogimet最新逐时页面为【一个】交换站获取数据
def get_daily_temperature_ogimet(wmo, tz): #中国和蒙古20-20时区是12，不是8！，东西伯利亚很多站是15，哈萨克斯坦统一为12
    min = -999
    max = -999
    avg = -999

    temperature_dict = {
        'temperature_of_HHmm_arr': [],
        'temperature_of_HHmm_3h_arr': [],
        'temperature_of_max_arr': [],
        'temperature_of_min_arr': []
    }

    try:
        url = get_ogimet_hourly_url(wmo)
        html_text = _fetch_ogimet_html(url)
        rows = _extract_ogimet_rows(html_text)
        if not rows:
            raise ValueError('No thead rows found')

        is_perfect_data_like_china_station = False
        count_3h_valid_value_for_avg = 0
        for row in rows:
            cols = row.find_all('td')
            if len(cols) >= 8:
                c1 = cols[0].get_text().strip()
                c2 = cols[1].get_text().strip()
                c3 = cols[2].get_text().strip()
                c6 = cols[6].get_text().strip() #ogimet网站今天(260218)多加了一列，原来的六七列对应新的七八列
                c7 = cols[7].get_text().strip()

                dt_flags = check_datetime(c1, c2, target_date, tz)
                if dt_flags['in24']:
                    if is_valid_simple_number(c3) and float(c3) > -100 and float(c3) < 60:
                        temp_c3 = safe_convert_to_float(c3)
                        temperature_dict['temperature_of_HHmm_arr'].append(temp_c3)
                        for slot in ('03', '06', '09', 'mid', '15', '18', '21', 'end'):
                            if dt_flags[slot]: #均温从23:00开始考虑
                                temperature_dict['temperature_of_HHmm_3h_arr'].append(temp_c3)
                                count_3h_valid_value_for_avg += 1
                    if dt_flags['in_half_2']:
                        if not is_perfect_data_like_china_station:
                            if dt_flags['end'] and is_valid_simple_number(c6) and is_valid_simple_number(c7):
                                is_perfect_data_like_china_station = True
                                max = round(float(c6), 1)
                                min = round(float(c7), 1)
                            if is_valid_simple_number(c6):
                                temperature_dict['temperature_of_max_arr'].append(safe_convert_to_float(c6))
                            if is_valid_simple_number(c7):
                                temperature_dict['temperature_of_min_arr'].append(safe_convert_to_float(c7))
        
        # print(type(temperature_dict['temperature_of_HHmm_arr'][0]), len(temperature_dict['temperature_of_HHmm_arr']), temperature_dict['temperature_of_HHmm_arr'])
        if not is_perfect_data_like_china_station:
            temp_combined_arr = temperature_dict['temperature_of_max_arr'] + temperature_dict['temperature_of_min_arr'] + temperature_dict['temperature_of_HHmm_arr']
            if not temperature_dict['temperature_of_min_arr']:
                min = get_min_max(temp_combined_arr)['min']
            else:
                if abs(get_min_max(temperature_dict['temperature_of_min_arr'])['min'] - get_min_max(temperature_dict['temperature_of_HHmm_arr'])['min']) >= max_for_compare:
                    min = -999
                else:
                    min = get_min_max(temp_combined_arr)['min']
            
            if not temperature_dict['temperature_of_max_arr']:
                max = get_min_max(temp_combined_arr)['max']
            else:
                if abs(get_min_max(temperature_dict['temperature_of_max_arr'])['max'] - get_min_max(temperature_dict['temperature_of_HHmm_arr'])['max']) >= max_for_compare:
                    max = -999
                else:
                    max = get_min_max(temp_combined_arr)['max']

        #这一步一定要在已经得到min和max之后执行，因为有一个pop()改变了原数组
        #print(temperature_dict['temperature_of_HHmm_arr'])
        if count_3h_valid_value_for_avg == 8: #有8个严格datetime的整点气温(对应23,2,5,8,11,14,17,20整点都有正常气温值)
            # temperature_dict['temperature_of_HHmm_arr'].pop() #去掉那日开始datetime对应的3h整点气温，因为计算均温从23:00开始(20-20)
            #print(temperature_dict['temperature_of_HHmm_arr'])
            avg = calculate_average(temperature_dict['temperature_of_HHmm_3h_arr'])
        # print(f'{wmo}\t{min}\t{max}\t{avg}')
        return {'wmo': wmo, 'min': min, 'max': max, 'avg': avg}

    except Exception as e:
        print(f'{wmo}\tPage No Data')
        return {'wmo': '', 'min': '', 'max': '', 'avg': ''}
    #finally:
        # Close the browser
        #driver.quit()


def get_table_list_rp5(wmo):
    url = get_rp5_hourly_url(wmo)
    # url = "https://rp5.ru/Weather_archive_in_Tsetsen-U"
    
    # print(f"Initializing DrissionPage for: {url}")
    # print("Prerequisites: pip install DrissionPage pandas lxml html5lib")
    
    try:
        with _rp5_lock:
            page = _get_rp5_page()
            page.get(url)
            # print("Page loaded.")

            # ---------------------------------------------------------
            # AUTOMATION STEP: Select '7 days' and click 'Select'
            # ---------------------------------------------------------
            
            days_radio = page.ele('css:input[name="pe"][value="7"]')
            time.sleep(3)
            if days_radio:
                days_radio.click(by_js=True)
                # print("Selected '7 days' range.")
            else:
                print("Warning: '7 days' radio button not found.")
            
            select_btn = page.ele('.archButton')
            time.sleep(2)
            if select_btn:
                select_btn.click()
                # print("Clicked 'Select' button. Waiting for data to load...")
                time.sleep(5) # Wait for table reload
            else:
                print("Warning: 'Select' button not found.")

            # ---------------------------------------------------------
            # PARSING
            # ---------------------------------------------------------
            
            table_ele = page.ele('#archiveTable')
            if not table_ele:
                print("Error: Table #archiveTable not found.")
                return []
            table_html = table_ele.html

        # Read HTML
        # wrap in StringIO to avoid pandas warning
        dfs = pd.read_html(StringIO(table_html), header=0)
        if not dfs:
            print("No table found.")
            return []
            
        df = dfs[0]
        
        # ---------------------------------------------------------
        # DATA CLEANING & TRANSFORMATION
        # ---------------------------------------------------------
        
        # 1. Normalize Header Names
        new_cols = []
        for col in df.columns:
            if isinstance(col, tuple):
                new_cols.append(str(col[0])) 
            else:
                new_cols.append(str(col))
        df.columns = new_cols
        
        # 2. Rename Columns by Index
        #    Col 0 -> Date
        #    Col 1 -> Time (Requirement: Column 2 is Time)
        col_mapper = {df.columns[0]: 'Date'}
        if len(df.columns) > 1:
            col_mapper[df.columns[1]] = 'Time'
        
        df = df.rename(columns=col_mapper)
        
        # 3. Handle Rowspans (Date is often spanned in HTML)
        #    Forward fill the Date column to populate empty cells from rowspan
        df['Date'] = df['Date'].ffill()
        
        # 4. Construct Final DataFrame
        final_df = pd.DataFrame()
        final_df['Date'] = df['Date']
        
        # Add Time column if it exists, otherwise empty
        if 'Time' in df.columns:
            final_df['Time'] = df['Time']
        else:
            final_df['Time'] = ""
        
        # Helper to find column ignoring case or extra symbols
        def get_col_data(source_df, name):
            # 1. Try exact match
            if name in source_df.columns:
                return source_df[name]
            # 2. Try match with suffix (e.g. "T, °C" matches "T")
            for c in source_df.columns:
                if c.startswith(name + ",") or c == name:
                    return source_df[c]
            return None

        # Add T, Tn, Tx
        for col_name in ['T', 'Tn', 'Tx']:
            col_data = get_col_data(df, col_name)
            if col_data is not None:
                final_df[col_name] = col_data
            else:
                final_df[col_name] = ""

        # 5. Advanced Date Formatting
        # Handles "YYYY-Month-DD" and "Month DD, Weekday" formats
        # Infers year for rows where it is missing (assuming descending time order)
        
        dates = []
        current_year = None
        last_month = None
        
        # Iterate to process dates contextually
        for idx, row in final_df.iterrows():
            raw_date = str(row['Date']).strip()
            # Clean non-breaking spaces and extra whitespace
            raw_date = re.sub(r'\s+', ' ', raw_date)
            
            if not raw_date or raw_date.lower() == 'nan':
                dates.append("")
                continue
                
            dt = None
            
            # Strategy 1: Check if date contains a 4-digit year (e.g. "08.12.2025")
            year_match = re.search(r'\b(20\d{2})\b', raw_date)
            
            if year_match:
                try:
                    # Try parsing with dayfirst=True (common in RP5)
                    dt = pd.to_datetime(raw_date, dayfirst=True)
                    current_year = dt.year
                    last_month = dt.month
                except:
                    # If pandas fails, force the regex year
                    current_year = int(year_match.group(1))
                    pass
            
            # Strategy 2: If no year found, it's likely "Month DD, Weekday" (e.g. "December 7, Sunday")
            if dt is None:
                if current_year is None:
                    # Fallback: Use current system year if we haven't seen a year yet
                    current_year = pd.Timestamp.now().year
                    
                try:
                    # Clean string: remove weekday part if present
                    # "December 7, Sunday" -> "December 7"
                    date_part = raw_date.split(',')[0].strip()
                    
                    # Parse using the known current_year
                    # %B = Full month name (December), %d = Day
                    dt = pd.to_datetime(f"{date_part} {current_year}", format='%B %d %Y')
                    
                    # Detect Year Rollover (New Year's Eve)
                    # If we are going backwards in time (descending rows):
                    # If previous row was Jan (1) and current is Dec (12), we went back a year.
                    if last_month is not None:
                        # Logic: If month jumped "forward" significantly in a descending list, it's a year wrap
                        # e.g. from Jan (1) -> Dec (12)
                        if last_month < dt.month and (dt.month - last_month) > 6:
                            current_year -= 1
                            dt = dt.replace(year=current_year)
                    
                    last_month = dt.month
                except Exception:
                    # If parsing fails, just keep original
                    pass
            
            if dt is not None:
                dates.append(dt.strftime('%d/%m/%Y'))
            else:
                dates.append(raw_date)

        final_df['Date'] = dates

        # 6. Time Format: "HH" -> "HH:MM"
        def format_time_custom(val):
            try:
                s_val = str(val).strip()
                if not s_val or s_val.lower() == 'nan':
                    return ""
                # If it looks like a number (e.g. 17 or 17.0), convert to int and append :00
                num = float(s_val)
                return f"{int(num):02d}:00"
            except Exception:
                # Fallback for non-numeric values
                return str(val)

        final_df['Time'] = final_df['Time'].apply(format_time_custom)

        # 7. Fill NaNs with empty string
        final_df = final_df.fillna("")

        # 8. Convert to List of Objects
        result_list = final_df.to_dict('records')
        
        # print(f"Processing complete. Extracted {len(result_list)} rows.")
        
        # Print sample to demonstrate format
        # print("\nSample Output (First 2 rows):")
        # print(json.dumps(result_list[:2], indent=2))
        
        # Return the list
        return result_list

    except Exception as e:
        print(f"An error occurred: {e}")
        return []

#从rp5最新逐时页面为【一个】交换站获取数据
def get_daily_temperature_rp5(wmo, tz):
    min = -999
    max = -999
    avg = -999

    # 这个可能是没用的，但是先留着
    current_local_dt = None
    
    #这些是有用的
    rp5_local_date_str = ''
    start = 0
    is_first_date = True
    future_year = ''
    future_month_en = ''
    rp5_lat = 91.0
    rp5_lng = 361.0
    for o in station_list:
        if str(o['USAF']) == wmo:
            rp5_lat = o['latitude']
            rp5_lng = o['longitude']
            break  # Stop looping once found lat and lng
    rp5_offset = get_timezone_offset(rp5_lat, rp5_lng)

    rp5_table = get_table_list_rp5(wmo)
    if not rp5_table:
        print(f'{wmo}\t页面异常(连接失败，加载失败，被目标站点屏蔽等)')
        return {'wmo': '', 'min': '', 'max': '', 'avg': ''}
    # print(rp5_table)
    for o in rp5_table:
        temp_dt = transfer_datetime_to_utc_date(o['Date'], o['Time'], rp5_offset)
        o['Date'] = temp_dt['date']
        o['Time'] = temp_dt['time']
    
    """
    for o in rp5_table:
        print(o['Date'], o['Time'], o['T'], o['Tn'], o['Tx'])
    """

    temperature_dict = {
        'temperature_of_HHmm_arr': [],
        'temperature_of_HHmm_3h_arr': [],
        'temperature_of_max_arr': [],
        'temperature_of_min_arr': []
    }

    try:
        is_perfect_data_like_china_station = False
        count_3h_valid_value_for_avg = 0
        for o in rp5_table:
            c1 = o['Date'] # date str
            c2 = o['Time'] # time str
            c3 = str(o['T']) # hm value
            c6 = str(o['Tx']) # max
            c7 = str(o['Tn']) # min

            dt_flags = check_datetime(c1, c2, target_date, tz)
            if dt_flags['in24']:
                if is_valid_simple_number(c3) and float(c3) > -100 and float(c3) < 60:
                    temp_c3 = safe_convert_to_float(c3)
                    temperature_dict['temperature_of_HHmm_arr'].append(temp_c3)
                    for slot in ('03', '06', '09', 'mid', '15', '18', '21', 'end'):
                        if dt_flags[slot]: #均温从23:00开始考虑
                            temperature_dict['temperature_of_HHmm_3h_arr'].append(temp_c3)
                            count_3h_valid_value_for_avg += 1
                if dt_flags['in_half_2']:
                    if not is_perfect_data_like_china_station:
                        if dt_flags['end'] and is_valid_simple_number(c6) and is_valid_simple_number(c7):
                            is_perfect_data_like_china_station = True
                            max = round(float(c6), 1)
                            min = round(float(c7), 1)
                        if is_valid_simple_number(c6):
                            temperature_dict['temperature_of_max_arr'].append(safe_convert_to_float(c6))
                        if is_valid_simple_number(c7):
                            temperature_dict['temperature_of_min_arr'].append(safe_convert_to_float(c7))
            
        if not is_perfect_data_like_china_station:
            temp_combined_arr = temperature_dict['temperature_of_max_arr'] + temperature_dict['temperature_of_min_arr'] + temperature_dict['temperature_of_HHmm_arr']
            if not temperature_dict['temperature_of_min_arr']:
                min = get_min_max(temp_combined_arr)['min']
            else:
                if abs(get_min_max(temperature_dict['temperature_of_min_arr'])['min'] - get_min_max(temperature_dict['temperature_of_HHmm_arr'])['min']) >= max_for_compare:
                    min = -999
                else:
                    min = get_min_max(temp_combined_arr)['min']
            
            if not temperature_dict['temperature_of_max_arr']:
                max = get_min_max(temp_combined_arr)['max']
            else:
                if abs(get_min_max(temperature_dict['temperature_of_max_arr'])['max'] - get_min_max(temperature_dict['temperature_of_HHmm_arr'])['max']) >= max_for_compare:
                    max = -999
                else:
                    max = get_min_max(temp_combined_arr)['max']

        #这一步一定要在已经得到min和max之后执行，因为有一个pop()改变了原数组
        #print(temperature_dict['temperature_of_HHmm_arr'])
        if count_3h_valid_value_for_avg == 8: #有8个严格datetime的整点气温(对应23,2,5,8,11,14,17,20整点都有正常气温值)
            # temperature_dict['temperature_of_HHmm_arr'].pop() #去掉那日开始datetime对应的3h整点气温，因为计算均温从23:00开始(20-20)
            #print(temperature_dict['temperature_of_HHmm_arr'])
            avg = calculate_average(temperature_dict['temperature_of_HHmm_3h_arr'])
        # print(f'{wmo}\t{min}\t{max}\t{avg}')
        return {'wmo': wmo, 'min': min, 'max': max, 'avg': avg}

    except Exception as e:
        print(f'{wmo}\tPage No Data')
        return {'wmo': '', 'min': '', 'max': '', 'avg': ''}
    #finally:
        # Close the browser
        #driver.quit()

#循环爬取，爬取多个ogimet/rp5站点数据
def scrape_by_usaf(usaf_list):
    empty_row = {'wmo': '', 'min': '', 'max': '', 'avg': ''}
    results = [None] * len(station_list)
    bad_list = []
    ogimet_tasks = []
    rp5_tasks = []
    print(f"Starting scrape maximum reach {len(usaf_list)} URLs...")

    for idx, ele in enumerate(station_list):
        if not is_valid_usaf(ele['USAF']):
            results[idx] = dict(empty_row)
            print(f"{ele['cn_name']}\t不是WMO交换站")
            continue
        elif ele['source'] != 'ogimet' and ele['source'] != 'rp5': # 有站号但是 ogimet 不提供数据(页面无数据)
            results[idx] = dict(empty_row)
            print(f"{ele['USAF']}\t{ele['cn_name']}\t无数据")
            continue
        elif ele['use'] is None:
            results[idx] = dict(empty_row)
            print(f"{ele['USAF']}\t{ele['cn_name']}\t被主动排除")
            continue

        if ele['source'] == 'ogimet':
            ogimet_tasks.append((idx, ele))
        elif ele['source'] == 'rp5':
            rp5_tasks.append((idx, ele))

    # Fetch Ogimet stations concurrently with polite staggered pacing
    if ogimet_tasks:
        total_ogimet = len(ogimet_tasks)
        completed_ogimet = 0
        with ThreadPoolExecutor(max_workers=OGIMET_MAX_WORKERS) as executor:
            future_map = {
                executor.submit(get_daily_temperature_ogimet, str(ele['USAF']), ele['timezone']): (idx, ele)
                for idx, ele in ogimet_tasks
            }
            for future in as_completed(future_map):
                idx, ele = future_map[future]
                completed_ogimet += 1
                try:
                    results[idx] = future.result()
                except Exception as e:
                    print(f"XX Error scraping {ele['USAF']}: {e}")
                    results[idx] = dict(empty_row)
                if completed_ogimet % 10 == 0 or completed_ogimet == total_ogimet:
                    print(f"[ogimet {completed_ogimet}/{total_ogimet}] done")

    # Fetch rp5 stations sequentially using the shared browser session with friendly delay
    for pos, (idx, ele) in enumerate(rp5_tasks):
        try:
            results[idx] = get_daily_temperature_rp5(str(ele['USAF']), ele['timezone'])
        except Exception as e:
            print(f"XX Error scraping {ele['USAF']}: {e}")
            results[idx] = dict(empty_row)
        if pos < len(rp5_tasks) - 1:
            time.sleep(random.uniform(*RP5_STATION_INTERVAL_RANGE))

    for idx, e in enumerate(results):
        if e is None:
            results[idx] = dict(empty_row)
            e = results[idx]
        if (e['min'] == -999) or (e['max'] == -999) or (e['avg'] == -999):
            bad_list.append(e['wmo'])

    for e in results:
        print(f"{e['wmo']}\t{e['min']}\t{e['max']}\t{e['avg']}")
    dict_results = {e['wmo']: {'min': e['min'], 'max': e['max'], 'avg': e['avg']} for e in results if e['wmo']}
    return {'scrapedArr': dict_results, 'bad_list': bad_list} #返回对象数组，后面写入文件要用到

# ******** ******** ******** ******** 结果导出 ******** ******** ******** ********
def exportJSON(resultArr, bad_list): # 导出为JSON
    result_json = json.dumps(resultArr, indent=4)
    bad_json = json.dumps(bad_list, indent=4)
    json_out = f'{{"scraped_data": {result_json}, "bad_list": {bad_json}}}'
    # js_all_stations = f'export const array_of_stations_by_different_filters = {{\n"汇总": {json_all_stations}, \n"东亚": {json_ea_stations}}};'
    with open(scraped_path, "w", encoding="utf-8") as f:
        f.write(json_out)
    print(f"Successfully export scraped data to .json")

# ******** ******** ******** ******** 执行 ******** ******** ******** ********
if __name__ == "__main__":
    # print(len(station_list))
    # get_daily_temperature_rp5('44221', 12) #爬取单站 ********************************
    # scrape_by_usaf(accessible_list) #循环爬取
    
    resultObj = scrape_by_usaf(accessible_list)
    exportJSON( resultObj['scrapedArr'], resultObj['bad_list'] )
