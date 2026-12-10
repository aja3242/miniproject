# weather.py - Open-Meteo 지오코딩·일별 예보·미세먼지 조회와 야외 → 실내 전환 판정
"""키 없는 Open-Meteo를 씁니다. 실패하면 더미로 채우지 않고 '정보 없음'을 돌려줍니다 (SERVICE.md 3.8).
실습 코드에는 외부 HTTP API 호출 예가 없어 httpx로 직접 호출합니다 (requirements의 httpx 사용)."""
from collections import defaultdict
from datetime import date, timedelta

import httpx
from dotenv import load_dotenv

from config import (EXTERNAL_TIMEOUT_SEC, FORECAST_MAX_DAYS, AIR_FORECAST_MAX_DAYS, RAIN_PROB_INDOOR,
                    HOT_TMAX_INDOOR, COLD_TMIN_INDOOR, PM10_BAD, PM25_BAD)
from safety import check_outbound, log_external
from schedule import Weather

load_dotenv()

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
AIR_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
TIMEZONE = "Asia/Seoul"


# ---------- 1) 날씨 코드 → 한글 요약 (WMO 코드) ----------
def code_summary(code: int | None) -> str:
    if code is None:
        return ""
    if code == 0:
        return "맑음"
    if code <= 3:
        return "구름 조금" if code < 3 else "흐림"
    if code in (45, 48):
        return "안개"
    if 51 <= code <= 67 or 80 <= code <= 82:
        return "비"
    if 71 <= code <= 77 or code in (85, 86):
        return "눈"
    if code >= 95:
        return "뇌우"
    return "흐림"


# ---------- 2) 지오코딩 ----------
def _get(url: str, params: dict, kind: str) -> dict:
    """외부 GET 한 번. 보낸 요청은 로그에 남깁니다 (지역명·좌표만 들어갑니다)."""
    log_external(kind, f"{url} {params}")
    resp = httpx.get(url, params=params, timeout=EXTERNAL_TIMEOUT_SEC)
    resp.raise_for_status()
    return resp.json()


def geocode(region: str, children: list[dict] | None = None) -> tuple[float, float, str] | None:
    """지역명 → (위도, 경도, 찾은 이름). 못 찾거나 실패하면 None.
    Open-Meteo는 '성남시 분당구' 같은 시·구 묶음이나 일부 구 이름을 못 찾으므로
    전체 → 뒤쪽 낱말(더 좁은 지역)부터 차례로 시도합니다."""
    blocked, _ = check_outbound(region, children or [])
    if blocked:
        return None
    words = region.split()
    candidates = [region] + list(reversed(words)) if len(words) > 1 else [region]
    for name in dict.fromkeys(candidates):
        try:
            data = _get(GEOCODE_URL, {"name": name, "count": 5, "language": "ko", "countryCode": "KR"}, "geocode")
        except Exception as e:
            # 외부 실패 정책: 다음 후보도 같은 서버라 바로 포기하고 '정보 없음'으로 갑니다
            print(f"[weather] 지오코딩 실패: {e}")
            return None
        results = data.get("results") or []
        # 이름이 정확히 같은 행정구역(PPL*)만 받습니다. 부분 일치 결과('강남구' → '강남구렁고개')는 버리고
        # 더 넓은 지역 낱말로 넘어갑니다 (시 단위면 날씨 판단에 충분)
        admin = [r for r in results if r["name"] == name and r.get("feature_code", "").startswith("PPL")]
        if admin:
            r = admin[0]
            admin1 = r.get("admin1", "")
            label = r["name"] if admin1 in ("", r["name"]) else f"{admin1} {r['name']}"
            return r["latitude"], r["longitude"], label
    return None


# ---------- 3) 일별 예보와 미세먼지 ----------
def _forecast(lat: float, lon: float, start: date, end: date) -> dict[str, dict]:
    data = _get(FORECAST_URL, {
        "latitude": lat, "longitude": lon, "timezone": TIMEZONE,
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
        "start_date": start.isoformat(), "end_date": end.isoformat(),
    }, "forecast")
    d = data["daily"]
    return {t: {"tmax": d["temperature_2m_max"][i], "tmin": d["temperature_2m_min"][i],
                "precip_prob": d["precipitation_probability_max"][i], "code": d["weather_code"][i]}
            for i, t in enumerate(d["time"])}


def _air(lat: float, lon: float, start: date, end: date) -> dict[str, dict]:
    """시간별 PM10·PM2.5를 날짜별 평균으로 묶습니다. 하루 12시간 미만만 있는 날은 '정보 없음'으로 봅니다."""
    data = _get(AIR_URL, {
        "latitude": lat, "longitude": lon, "timezone": TIMEZONE, "hourly": "pm10,pm2_5",
        "start_date": start.isoformat(), "end_date": end.isoformat(),
    }, "air_quality")
    h = data["hourly"]
    pm10, pm25 = defaultdict(list), defaultdict(list)
    for t, a, b in zip(h["time"], h["pm10"], h["pm2_5"]):
        if a is not None and b is not None:
            pm10[t[:10]].append(a)
            pm25[t[:10]].append(b)
    return {d: {"pm10": round(sum(pm10[d]) / len(pm10[d])), "pm25": round(sum(pm25[d]) / len(pm25[d]))}
            for d in pm10 if len(pm10[d]) >= 12}


def indoor_reasons(w: Weather) -> list[str]:
    """야외 → 실내 전환 사유. 기준값은 config.py에만 있습니다."""
    reasons = []
    if w.available:
        if w.precip_prob is not None and w.precip_prob >= RAIN_PROB_INDOOR:
            reasons.append(f"강수확률 {w.precip_prob}%")
        if w.tmax is not None and w.tmax >= HOT_TMAX_INDOOR:
            reasons.append(f"폭염 최고 {w.tmax:.0f}°C")
        if w.tmin is not None and w.tmin <= COLD_TMIN_INDOOR:
            reasons.append(f"한파 최저 {w.tmin:.0f}°C")
    if w.air_available and ((w.pm10 or 0) >= PM10_BAD or (w.pm25 or 0) >= PM25_BAD):
        reasons.append(f"미세먼지 나쁨 (PM10 {w.pm10}, PM2.5 {w.pm25})")
    return reasons


def weather_summary(w: Weather) -> str:
    parts = []
    if w.available:
        parts.append(f"{code_summary(w.code)}, {w.tmin:.0f}~{w.tmax:.0f}°C, 강수확률 {w.precip_prob}%")
    else:
        parts.append(w.summary or "날씨 정보 없음")
    parts.append(f"미세먼지 PM10 {w.pm10}·PM2.5 {w.pm25}" if w.air_available else "미세먼지 정보 없음")
    return " / ".join(parts)


# ---------- 평가용 날씨 고정 (SERVICE.md 3-1, 앱 화면에서는 쓰지 않음) ----------
_fixed_weather: list[dict] | None = None


def set_fixed_weather(values: list[dict] | None) -> list[dict] | None:
    """평가 전용: 날짜 순서대로 돌려 쓸 날씨 값(code, precip_prob, tmax, tmin, pm10, pm25)을 고정합니다.
    실제 예보로는 악천후를 재현할 수 없어 둔 주입 지점입니다. None이면 해제하고, 이전 값을 돌려줍니다."""
    global _fixed_weather
    previous, _fixed_weather = _fixed_weather, values
    return previous


def _fixed_daily(dates: list[str]) -> dict[str, Weather]:
    out = {}
    for i, d in enumerate(dates):
        v = _fixed_weather[i % len(_fixed_weather)]
        w = Weather(available=True, tmax=v["tmax"], tmin=v["tmin"], precip_prob=v["precip_prob"], code=v["code"],
                    source="fixed", air_available=v.get("pm10") is not None, pm10=v.get("pm10"), pm25=v.get("pm25"))
        w.indoor_reasons = indoor_reasons(w)
        w.summary = weather_summary(w)
        out[d] = w
    return out


def get_daily_weather(lat: float, lon: float, dates: list[str], today: date | None = None) -> dict[str, Weather]:
    """날짜별 Weather. 예보 범위(날씨 16일, 미세먼지 약 5일) 밖이거나 실패하면 available=False."""
    if _fixed_weather:
        return _fixed_daily(dates)
    today = today or date.today()
    out = {d: Weather(summary="날씨 정보 없음(예보 범위 밖)") for d in dates}
    days = sorted(date.fromisoformat(d) for d in dates)
    in_range = [d for d in days if 0 <= (d - today).days < FORECAST_MAX_DAYS]
    if in_range:
        try:
            for d, v in _forecast(lat, lon, in_range[0], in_range[-1]).items():
                if d in out and v["tmax"] is not None:
                    out[d] = Weather(available=True, **v)
        except Exception as e:
            print(f"[weather] 예보 조회 실패: {e}")
            for d in in_range:
                out[d.isoformat()] = Weather(summary="날씨 정보 없음(조회 실패)")
    air_range = [d for d in days if 0 <= (d - today).days < AIR_FORECAST_MAX_DAYS]
    if air_range:
        try:
            for d, v in _air(lat, lon, air_range[0], air_range[-1]).items():
                if d in out:
                    out[d] = out[d].model_copy(update={"air_available": True, **v})
        except Exception as e:
            print(f"[weather] 미세먼지 조회 실패: {e}")
    for d, w in out.items():
        w.indoor_reasons = indoor_reasons(w)
        w.summary = weather_summary(w)
    return out


def weather_for_region(region: str, dates: list[str], children: list[dict] | None = None,
                       today: date | None = None) -> dict[str, Weather]:
    """지역명으로 날짜별 날씨를 조회합니다. 지역을 못 찾으면 모든 날짜가 '날씨 정보 없음'."""
    if _fixed_weather:
        return _fixed_daily(dates)
    loc = geocode(region, children)
    if loc is None:
        return {d: Weather(summary="날씨 정보 없음(지역을 찾지 못함) / 미세먼지 정보 없음") for d in dates}
    return get_daily_weather(loc[0], loc[1], dates, today)


if __name__ == "__main__":
    today = date.today()
    sat = today + timedelta(days=(5 - today.weekday()) % 7)
    dates = [sat.isoformat(), (sat + timedelta(days=1)).isoformat(), (today + timedelta(days=20)).isoformat()]
    print("지오코딩:", geocode("성남시 분당구"), geocode("서울특별시 강남구"), geocode("없는동네123"))
    for d, w in weather_for_region("성남시 분당구", dates).items():
        print(f"  {d}: {w.summary} | 실내 전환: {w.indoor_reasons or '-'}")
    print("미세먼지 나쁨 판정:", indoor_reasons(Weather(available=True, tmax=5, tmin=-2, precip_prob=10,
                                                     air_available=True, pm10=92, pm25=41)))
    print("개인정보 차단:", geocode("하늘 2023-05", [{"name": "하늘", "birth_ym": "2023-05"}]))
