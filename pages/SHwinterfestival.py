import streamlit as st
import random
import time

st.set_page_config(page_title="Random Snowball Fight", page_icon="⛄", layout="centered")

DAMAGES = [1, 3, 5, 9]
MY_MAX_HP = 20


def enemy_max_hp(level):
    # 레벨 1은 HP 10, 레벨이 오를 때마다 +5
    return 10 + (level - 1) * 5


# ---------- 상태 초기화 ----------
defaults = {
    'level': 1,
    'round': 1,
    'my_hp': MY_MAX_HP,
    'enemy_hp': enemy_max_hp(1),
    'phase': 'show',      # show -> shuffle -> pick -> fight -> round_end / win / lose
    'snowballs': None,
    'order': [],
    'player_pick': None,
    'ai_pick': None,
    'log': [],
}
for k, v in defaults.items():
    if k not in st.session_state:
        st.session_state[k] = v


def new_snowballs():
    return [random.choice(DAMAGES) for _ in range(3)]


if st.session_state.snowballs is None:
    st.session_state.snowballs = new_snowballs()


# ---------- 게임 진행 함수 ----------
def start_level(level):
    st.session_state.level = level
    st.session_state.round = 1
    st.session_state.my_hp = MY_MAX_HP
    st.session_state.enemy_hp = enemy_max_hp(level)
    start_round(reset_round_count=False)


def start_round(reset_round_count=True):
    if reset_round_count:
        st.session_state.round += 1
    st.session_state.snowballs = new_snowballs()
    st.session_state.order = []
    st.session_state.player_pick = None
    st.session_state.ai_pick = None
    st.session_state.log = []
    st.session_state.phase = 'show'


def go_shuffle():
    st.session_state.phase = 'shuffle'


def pick_snowball(i):
    st.session_state.player_pick = i
    remaining = [j for j in range(3) if j != i]
    st.session_state.ai_pick = random.choice(remaining)
    st.session_state.phase = 'fight'


# ---------- 화면 요소 ----------
def snowball_card(value=None, highlight=None):
    colors = {'me': '#FFF3B0', 'ai': '#FFD6D6', None: '#E8F4FD'}
    text = f"💥 {value}" if value is not None else "❓"
    st.markdown(
        f"<div style='background:{colors[highlight]}; border:2px solid #9CC9EE; "
        f"border-radius:12px; padding:18px 0; text-align:center; font-size:30px; "
        f"line-height:1.5;'>⛄<br>{text}</div>",
        unsafe_allow_html=True,
    )


def render_hp(box, enemy_hp, my_hp):
    e_max = enemy_max_hp(st.session_state.level)
    with box.container():
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("### 🤖 상대")
            st.markdown(f"## ❤️ {max(enemy_hp, 0)} / {e_max}")
            st.progress(min(max(enemy_hp / e_max, 0), 1))
        with c2:
            st.markdown("### 🧑 나")
            st.markdown(f"## ❤️ {max(my_hp, 0)} / {MY_MAX_HP}")
            st.progress(min(max(my_hp / MY_MAX_HP, 0), 1))


def animate_damage(box, target, amount):
    """HP를 1씩 순차적으로 깎는 연출"""
    key = 'enemy_hp' if target == 'enemy' else 'my_hp'
    for _ in range(amount):
        if st.session_state[key] <= 0:
            break
        st.session_state[key] -= 1
        render_hp(box, st.session_state.enemy_hp, st.session_state.my_hp)
        time.sleep(0.25)


# ---------- 메인 화면 ----------
st.title("⛄ Random Snowball Fight")
st.markdown(f"### 🎯 레벨 {st.session_state.level} · 라운드 {st.session_state.round}")

hp_box = st.empty()
render_hp(hp_box, st.session_state.enemy_hp, st.session_state.my_hp)
st.markdown("---")

phase = st.session_state.phase

# 1. 눈덩이 3개 공개
if phase == 'show':
    st.markdown("#### ❄️ 이번 라운드의 눈덩이를
