import random
import time

import streamlit as st

st.set_page_config(page_title="랜덤 눈싸움", page_icon="❄️")

DAMAGES = [1, 3, 5, 9]   # 눈덩이 피해는 1, 3, 5, 9 중 하나
MY_MAX_HP = 20           # 내 HP


def opp_max_hp(level):
    # 레벨 1은 상대 HP 10, 레벨이 오를수록 5씩 증가
    return 10 + (level - 1) * 5


def new_round():
    s = st.session_state
    s.balls = random.sample(DAMAGES, 3)   # 랜덤 데미지 눈덩이 3개
    s.phase = "show"                      # show -> pick -> throw
    s.my_idx = None
    s.ai_idx = None


def start_level(level):
    s = st.session_state
    s.level = level
    s.my_hp = MY_MAX_HP
    s.opp_hp = opp_max_hp(level)
    s.log = []
    new_round()


if "level" not in st.session_state:
    start_level(1)

s = st.session_state

st.title("❄️ 랜덤 눈싸움")
st.caption(f"레벨 {s.level}")

hp_ph = st.empty()


def hp_row(label, hp, max_hp, color, track):
    pct = max(hp, 0) / max_hp * 100
    return (
        '<div style="display:flex;align-items:center;margin-bottom:10px;">'
        f'<div style="width:90px;font-weight:700;font-size:1.05rem;color:{color};">{label}</div>'
        f'<div style="flex:1;position:relative;height:34px;border-radius:17px;background:{track};overflow:hidden;">'
        f'<div style="width:{pct}%;height:100%;background:{color};transition:width 0.2s;"></div>'
        '<div style="position:absolute;inset:0;display:flex;align-items:center;'
        'justify-content:center;font-weight:800;font-size:1.15rem;color:#000;">'
        f'{max(hp, 0)} / {max_hp}</div></div></div>'
    )


def draw_hp():
    # 첫째 줄: 내 HP(빨강), 둘째 줄: 상대 HP(파랑)
    hp_ph.markdown(
        hp_row("내 HP", s.my_hp, MY_MAX_HP, "#e53935", "#ffcdd2")
        + hp_row("상대 HP", s.opp_hp, opp_max_hp(s.level), "#1e88e5", "#bbdefb"),
        unsafe_allow_html=True,
    )


# 피해가 클수록 HP가 더 빠르게 깎임 (1칸 줄어드는 간격, 초)
TICK = {1: 0.55, 3: 0.35, 5: 0.2, 9: 0.08}


def drain(key, dmg):
    """HP가 1씩 순차적으로 줄어드는 연출 (피해가 클수록 빠르게)"""
    for _ in range(dmg):
        if s[key] <= 0:
            break
        s[key] -= 1
        draw_hp()
        time.sleep(TICK[dmg])


CARD_CSS = """
<style>
.sb-card {
    height: 150px; border-radius: 14px; border: 5px solid #b0bec5;
    background: #eceff1; display: flex; flex-direction: column;
    align-items: center; justify-content: center; position: relative;
}
.sb-card .big { font-size: 2.6rem; font-weight: 800; line-height: 1.1; color: #000; }
.sb-card .tag { font-size: 0.95rem; font-weight: 700; margin-top: 4px; }
.sb-card.flip { animation: sbflip 0.8s ease; background: #fff; }
.sb-card.mine { border-color: #e53935; }
.sb-card.mine .tag { color: #e53935; }
.sb-card.opp { border-color: #1e88e5; }
.sb-card.opp .tag { color: #1e88e5; }
.sb-card.rest .tag { color: #78909c; }
@keyframes sbflip {
    0%   { transform: rotateY(90deg) scale(0.9); }
    100% { transform: rotateY(0deg) scale(1); }
}
</style>
"""
st.markdown(CARD_CSS, unsafe_allow_html=True)


def card_html(i, value=None, who=None):
    """value가 있으면 뒤집힌(숫자 공개) 카드, who는 'mine' / 'opp'"""
    if value is None:
        return (f'<div class="sb-card"><div class="big">❄️</div>'
                f'<div class="tag">눈덩이 {i + 1}</div></div>')
    tag = {"mine": "내가 고른 눈덩이", "opp": "상대가 고른 눈덩이"}.get(who, "아무도 안 고른 눈덩이")
    return (f'<div class="sb-card flip {who}"><div class="big">{value}</div>'
            f'<div class="tag">{tag}</div></div>')


draw_hp()
st.divider()

# ---------- 게임 종료 화면 ----------
if s.phase == "win":
    st.success(f"🎉 레벨 {s.level} 클리어!")
    if st.button("다음 레벨로 ▶"):
        start_level(s.level + 1)
        st.rerun()
    st.stop()

if s.phase == "lose":
    st.error("💀 눈덩이에 맞아 쓰러졌어요...")
    if st.button("레벨 1부터 다시 시작"):
        start_level(1)
        st.rerun()
    st.stop()

# ---------- 1단계: 눈덩이 3개 보여주기 ----------
if s.phase == "show":
    st.subheader("이번 라운드의 눈덩이")
    cols = st.columns(3)
    for c, d in zip(cols, s.balls):
        c.metric("⛄ 피해량", d)
    st.write("잘 기억해두세요! 곧 섞습니다.")
    if st.button("🔀 섞기!"):
        random.shuffle(s.balls)
        s.phase = "pick"
        st.rerun()

# ---------- 2단계: 하나 고르기 ----------
elif s.phase == "pick":
    st.subheader("눈덩이를 하나 고르세요")
    st.markdown(
        "<style>div[data-testid='stButton'] button {height: 150px; "
        "font-size: 1.4rem; font-weight: 700; border-radius: 14px;}</style>",
        unsafe_allow_html=True,
    )
    cols = st.columns(3)
    for i, c in enumerate(cols):
        if c.button(f"❄️ 눈덩이 {i + 1}", key=f"pick{i}", use_container_width=True):
            s.my_idx = i
            s.ai_idx = random.choice([j for j in range(3) if j != i])
            s.phase = "throw"
            st.rerun()

# ---------- 3단계: 던지기 (플레이어 먼저, 그다음 AI) ----------
elif s.phase == "throw":
    my_d = s.balls[s.my_idx]
    ai_d = s.balls[s.ai_idx]
    st.subheader("준비 완료!")
    cols = st.columns(3)
    for i, c in enumerate(cols):
        if i == s.my_idx:
            c.markdown(card_html(i, my_d, "mine"), unsafe_allow_html=True)
        elif i == s.ai_idx:
            c.markdown(card_html(i, ai_d, "opp"), unsafe_allow_html=True)
        else:
            c.markdown(card_html(i, s.balls[i], "rest"), unsafe_allow_html=True)
    st.markdown("🟥 빨간 테두리: 내 눈덩이 &nbsp;·&nbsp; 🟦 파란 테두리: 상대 눈덩이")

    if st.button("🎯 던지기!"):
        st.write(f"내 눈덩이! 피해 **{my_d}**")
        drain("opp_hp", my_d)
        if s.opp_hp <= 0:
            s.phase = "win"
            st.rerun()

        time.sleep(0.4)
        st.write(f"상대의 눈덩이! 피해 **{ai_d}**")
        drain("my_hp", ai_d)
        if s.my_hp <= 0:
            s.phase = "lose"
            st.rerun()

        new_round()
        st.rerun()
