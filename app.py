# app.py - 아이 주말·방학 스케줄 생성앱 Streamlit 화면 (SERVICE.md 3.11)
"""실습 레포(day1~day7)에는 Streamlit 화면 코드가 없어 Streamlit 기본 API로 직접 만듭니다
(Streamlit은 SERVICE.md 5장 근거로 추가한 패키지). 화면은 입력·표시만 맡고, 판단은 모두 기존 모듈이 합니다."""
import re
import sys
from datetime import date

import streamlit as st
from dotenv import load_dotenv

from config import DAY_END, DAY_START, DISCLAIMER, DOMAINS
from db import init_db
from profiles import age_at, age_label, default_routine, delete_child, get_family, list_children, save_child, save_family

load_dotenv()

# 서버 콘솔이 UTF-8이 아니어도 한글 로그(print)가 깨지거나 예외를 내지 않게 합니다
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

TRANSPORTS = ["자가용", "대중교통", "도보"]
PREFERENCES = ["상관없음", "실내 선호", "야외 선호"]
TIME_RANGE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d$")
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


# ---------- 1) 입력 변환 도우미 ----------
def ranges_to_text(ranges: list) -> str:
    """[["08:00", "08:30"], ...] → '08:00-08:30, ...' (일과 편집 칸 표시용)."""
    return ", ".join(f"{a}-{b}" for a, b in ranges)


def parse_ranges(text: str, label: str) -> tuple[list[list[str]], list[str]]:
    """'08:00-08:30, 12:00-12:30' → [["08:00", "08:30"], ...]. 형식이 틀리면 오류 문구를 돌려줍니다."""
    items = [t.strip() for t in text.split(",") if t.strip()]
    bad = [t for t in items if not TIME_RANGE.match(t) or t.split("-")[0] >= t.split("-")[1]]
    if bad:
        return [], [f"{label}: '{', '.join(bad)}' 형식이 틀렸습니다 (예: 12:00-12:30)."]
    return [t.split("-") for t in items], []


def check_birth_ym(birth_ym: str) -> list[str]:
    """생년월 형식과 0~10세 범위를 확인합니다 (SERVICE.md 3.1 대상 연령)."""
    if not re.match(r"^\d{4}-(0[1-9]|1[0-2])$", birth_ym):
        return ["생년월은 YYYY-MM 형식으로 써 주세요 (예: 2023-05)."]
    try:
        years, _ = age_at(birth_ym, date.today())
    except ValueError:
        return ["생년월이 오늘보다 늦습니다."]
    return [] if years <= 10 else ["0~10세 아이만 등록할 수 있습니다."]


def split_words(text: str) -> list[str]:
    return [w.strip() for w in text.split(",") if w.strip()]


# ---------- 2) 사이드바: 가족·아이 설정 ----------
def family_form() -> None:
    """가족 지역·이동 조건 (SERVICE.md 3.1). 지역은 생성할 때 Open-Meteo 지오코딩으로 좌표를 찾습니다."""
    fam = get_family() or {}
    with st.form("family_form"):
        region = st.text_input("집 지역 (시·구 단위)", fam.get("region", ""), placeholder="예: 성남시 분당구")
        transport = st.selectbox("이동 수단", TRANSPORTS,
                                 index=TRANSPORTS.index(fam["transport"]) if fam.get("transport") in TRANSPORTS else 0)
        max_travel = st.number_input("편도 최대 이동 시간(분)", 5, 180, int(fam.get("max_travel_min") or 30), step=5)
        pref = st.selectbox("실내·야외 선호", PREFERENCES,
                            index=PREFERENCES.index(fam["preference"]) if fam.get("preference") in PREFERENCES else 0)
        if st.form_submit_button("가족 설정 저장"):
            if not region.strip():
                st.error("집 지역을 입력해 주세요.")
            else:
                save_family(region.strip(), transport, int(max_travel), pref)
                st.success("저장했습니다.")


def child_form(child: dict | None) -> None:
    """아이 프로필 추가(child=None)·수정 폼. 기본 일과는 비워 두면 연령대 기본값이 들어갑니다."""
    # 추가 폼은 저장에 성공할 때마다 키를 바꿔 빈 칸으로 다시 그립니다 (오류 때는 입력값 유지)
    key = child["id"] if child else f"new{st.session_state.setdefault('new_child_form', 0)}"
    routine = (child or {}).get("routine") or {}
    # 폼 안의 체크박스는 제출 전까지 화면을 다시 그리지 않아, 일과 칸을 펼치는 체크박스는 폼 밖에 둡니다
    edit_routine = child is not None and st.checkbox("기본 일과 고치기", key=f"rt_{key}")
    with st.form(f"child_form_{key}"):
        name = st.text_input("이름 (화면 표시용, 외부로 보내지 않음)", (child or {}).get("name", ""), key=f"name_{key}")
        birth_ym = st.text_input("생년월 (YYYY-MM)", (child or {}).get("birth_ym", ""), key=f"birth_{key}")
        interests = st.text_input("관심사 (쉼표로 구분)", ", ".join((child or {}).get("interests", [])),
                                  key=f"int_{key}", placeholder="예: 공룡, 그림")
        goals = st.multiselect("키우고 싶은 발달 영역", DOMAINS, (child or {}).get("goal_domains", []), key=f"goal_{key}")
        if edit_routine:
            c1, c2 = st.columns(2)
            wake = c1.text_input("기상", routine.get("wake", "07:30"), key=f"wake_{key}")
            bedtime = c2.text_input("취침", routine.get("bedtime", "21:00"), key=f"bed_{key}")
            meals = st.text_input("식사 (시작-끝, 쉼표로 구분)", ranges_to_text(routine.get("meals", [])), key=f"meal_{key}")
            naps = st.text_input("낮잠 (없으면 비움)", ranges_to_text(routine.get("naps", [])), key=f"nap_{key}")
        if not st.form_submit_button("저장" if child else "아이 추가"):
            return
    errors = [] if name.strip() else ["이름을 입력해 주세요."]
    errors += check_birth_ym(birth_ym.strip())
    new_routine = routine or None
    if edit_routine:
        meal_list, e1 = parse_ranges(meals, "식사")
        nap_list, e2 = parse_ranges(naps, "낮잠")
        e3 = [] if HHMM.match(wake) and HHMM.match(bedtime) else ["기상·취침은 HH:MM 형식으로 써 주세요."]
        errors += e1 + e2 + e3
        new_routine = {**routine, "wake": wake, "bedtime": bedtime, "meals": meal_list, "naps": nap_list}
    if errors:
        for e in errors:
            st.error(e)
        return
    if child and not edit_routine and child.get("birth_ym") != birth_ym.strip():
        # 생년월이 바뀌면 연령대가 달라질 수 있어 일과를 새 기본값으로 바꿉니다
        new_routine = default_routine(age_at(birth_ym.strip(), date.today())[0])
    save_child(name.strip(), birth_ym.strip(), split_words(interests), goals, new_routine,
               child_id=child["id"] if child else None)
    if child is None:
        st.session_state["new_child_form"] += 1
    st.rerun()


def sidebar() -> None:
    with st.sidebar:
        st.header("가족·아이 설정")
        family_form()
        st.subheader("아이 프로필")
        for child in list_children():
            label = f"{child['name']} ({age_label(child['birth_ym'], date.today())})"
            with st.expander(label):
                child_form(child)
                r = child["routine"]
                st.caption(f"일과: 기상 {r.get('wake')} · 식사 {ranges_to_text(r.get('meals', []))} · "
                           f"낮잠 {ranges_to_text(r.get('naps', [])) or '없음'} · 취침 {r.get('bedtime')}")
                # 삭제는 후기까지 함께 지워 되돌릴 수 없으므로 한 번 더 확인합니다
                if st.checkbox("삭제 확인 (후기도 함께 지워짐)", key=f"del_ok_{child['id']}"):
                    if st.button("이 아이 삭제", key=f"del_{child['id']}", type="primary"):
                        delete_child(child["id"])
                        st.rerun()
        with st.expander("➕ 아이 추가", expanded=not list_children()):
            child_form(None)
        st.caption(f"하루 시간 범위 {DAY_START}~{DAY_END}")
        st.caption(DISCLAIMER)


# ---------- 9) 화면 조립 ----------
def main() -> None:
    st.set_page_config(page_title="아이 주말·방학 스케줄", page_icon="🗓️", layout="wide")
    init_db()
    sidebar()
    st.title("아이 주말·방학 스케줄")
    if not list_children() or not get_family():
        st.info("왼쪽에서 가족 설정과 아이 프로필을 먼저 저장해 주세요.")
    st.divider()
    st.caption(DISCLAIMER)


if __name__ == "__main__":
    main()
