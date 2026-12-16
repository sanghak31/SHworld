import random
import time

import streamlit as st

st.set_page_config(page_title="랜덤 눈싸움", page_icon="❄️")

s = st.session_state

DAMAGES = [1, 3, 5, 9]   # 눈덩이 피해는 1, 3, 5, 9 중 하나
BASE_MY_HP = 20          # 내 기본 최대 HP

# ---------------------------------------------------------------- 능력 목록
# kind: passive(상시) / pre(눈덩이 고르기 전) / post(눈덩이 고른 후)
# val: 1개(100%) 보유 시 효과 수치. n개 보유 시 val * n (n00%)
# cap: 효과 수치 상한 (확률 100%, 눈덩이 3개 등)
ABILITIES = {
    "padding": dict(name="패딩", icon="🧥", kind="post", cd=4, val=4,
                    desc="사용시 다음 눈덩이로부터 받는 피해가 {v} 감소합니다"),
    "pebble": dict(name="자갈돌 첨가", icon="🪨", kind="passive", cd=0, val=1,
                   desc="나의 눈덩이의 데미지가 {v} 증가합니다"),
    "rock": dict(name="짱돌 첨가", icon="🗿", kind="post", cd=4, val=5,
                 desc="사용시 다음 나의 눈덩이의 데미지가 {v} 증가합니다"),
    "agile": dict(name="민첩 훈련", icon="🤸", kind="passive", cd=0, val=10, cap=100,
                  desc="상대방의 눈덩이를 {v}% 확률로 피합니다"),
    "roll": dict(name="구르기", icon="🌀", kind="post", cd=6, val=50, cap=100,
                 desc="사용시 다음 상대방의 눈덩이를 {v}% 확률로 피합니다"),
    "radar": dict(name="감지 레이터", icon="🔍", kind="pre", cd=4, val=1, cap=3,
                  desc="사용시 선택한 눈덩이 {v}개의 데미지 정보를 알려줍니다"),
    "ambi": dict(name="양손잡이", icon="🙌", kind="pre", cd=7, val=1, cap=2,
                 desc="사용시 눈덩이를 {v}개 골라 던집니다"),
    "stamina": dict(name="체력 훈련", icon="💪", kind="passive", cd=0, val=10,
                    desc="나의 최대 체력이 {v} 증가합니다"),
}


def lv_of(k):
    """보유 개수(= 배율). 없으면 0"""
    return s.ab_lv.get(k, 0)


def ab_value(k, lv=None):
    """능력 효과 수치 = 기본 수치 x 보유 개수 (상한 적용)"""
    a = ABILITIES[k]
    lv = lv_of(k) if lv is None else lv
    v = min(a["val"] * lv, a.get("cap", 10 ** 9))
    if k == "ambi":          # 양손잡이: 기본 1개 + 추가 개수 (최대 3개 = 전부)
        v += 1
    return v


def ab_desc(k, lv=None):
    return ABILITIES[k]["desc"].format(v=ab_value(k, lv))


def kind_tag(a):
    """상시 능력은 [상시], 사용 능력은 쿨타임 정보만 보여줌 (사용 시점은 알려주지 않음)"""
    return "상시" if a["kind"] == "passive" else f"쿨타임 {a['cd']}라운드"


def opp_max_hp(level):
    # 레벨 1은 상대 HP 10, 레벨이 오를수록 5씩 증가
    return 10 + (level - 1) * 5


def tick(dmg):
    """피해가 클수록 HP가 더 빠르게 깎임 (1칸 줄어드는 간격, 초)"""
    if dmg <= 1:
        return 0.55
    if dmg <= 3:
        return 0.35
    if dmg <= 5:
        return 0.2
    if dmg <= 8:
        return 0.12
    return 0.08


# ---------------------------------------------------------------- 상태 관리
def new_round():
    s.balls = random.choices(DAMAGES, k=3)   # 랜덤 데미지 눈덩이 3개 (9 9 5처럼 겹칠 수 있음)
    s.phase = "show"                      # show -> pick -> throw
    s.my_idxs = []
    s.ai_idx = None
    s.mode = None                         # None / "detect" / "double"
    s.double_sel = []
    s.double_need = 0                     # 양손잡이로 골라야 하는 눈덩이 수
    s.detect_left = 0                     # 감지 레이더로 더 확인할 수 있는 눈덩이 수
    s.mode_idx = None                     # 지금 쓰는 '고르기 전' 능력(보유 슬롯 번호)
    s.detected = []
    s.active = set()                      # 이번 라운드에 켜 둔 '고른 후' 능력(보유 슬롯 번호)


def start_level(level):
    s.level = level
    s.my_hp = s.my_max
    s.opp_hp = opp_max_hp(level)
    s.cd = [0] * len(s.abilities)         # 능력마다 쿨타임 (레벨 시작 시 초기화)
    s.log = []
    new_round()


def reset_game():
    s.abilities = []                      # 보유 능력 (종류별 1칸, 중복 없음)
    s.ab_lv = {}                          # 능력별 보유 개수 = 배율 (1개 100%, 2개 200% ...)
    s.my_max = BASE_MY_HP
    start_level(1)


def use_ability(idx):
    # 사용한 뒤 N라운드 동안 쓸 수 없음 (라운드가 끝날 때마다 1씩 감소)
    s.cd[idx] = ABILITIES[s.abilities[idx]]["cd"] + 1


def end_round():
    s.cd = [max(0, c - 1) for c in s.cd]
    new_round()


def clear_level():
    s.phase = "clear"
    s.offer = random.sample(list(ABILITIES), 3)   # 능력 3가지 중 하나 선택


# 이전 버전(같은 능력을 여러 칸 보유) 세션이면 새로 시작
if "level" not in s or "ab_lv" not in s:
    reset_game()

# ---------------------------------------------------------------- 화면 상단
st.title("❄️ 랜덤 눈싸움")
st.caption(f"레벨 {s.level}")

with st.sidebar:
    st.header("내 능력")
    st.caption("같은 능력을 여러 번 얻으면 효과 배율이 올라가요. (1개 100%, 2개 200%, 3개 300% ...)")
    if not s.abilities:
        st.write("아직 능력이 없어요.")
    for idx, k in enumerate(s.abilities):
        a = ABILITIES[k]
        lv = lv_of(k)
        tag = " `상시`" if a["kind"] == "passive" else ""
        line = f"{a['icon']} **{a['name']}** `{lv * 100}%`{tag}  \n{ab_desc(k)}"
        if a["kind"] != "passive":
            line += f"  \n쿨타임 {a['cd']}라운드" + (
                f" · 남은 {s.cd[idx]}라운드" if s.cd[idx] else " · 사용 가능")
        st.markdown(line)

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
.ab-card {
    min-height: 250px; border-radius: 14px; border: 5px solid #b0bec5;
    background: #fff; display: flex; flex-direction: column;
    align-items: center; justify-content: center; text-align: center;
    padding: 12px; animation: sbflip 0.8s ease; margin-bottom: 8px;
}
.ab-card .icon { font-size: 2.6rem; line-height: 1.1; }
.ab-card .name { font-size: 1.4rem; font-weight: 800; color: #000; margin-top: 6px; }
.ab-card .tag { font-size: 0.95rem; font-weight: 700; margin: 4px 0 8px; }
.ab-card .desc { font-size: 1rem; font-weight: 600; color: #000; }
.ab-card .own { font-size: 0.85rem; font-weight: 700; color: #78909c; margin-top: 8px; }
.ab-card.passive { border-color: #43a047; } .ab-card.passive .tag { color: #43a047; }
.ab-card.act { border-color: #fb8c00; } .ab-card.act .tag { color: #fb8c00; }
.ab-card.dim { opacity: 0.45; }
/* 사용 가능: 초록 / 적용중: 진한 초록 / 쿨타임: 회색 */
.ab-card.s-ready { border-color: #43a047; } .ab-card.s-ready .tag { color: #43a047; }
.ab-card.s-active { border-color: #1b5e20; background: #e8f5e9; }
.ab-card.s-active .tag { color: #1b5e20; }
.ab-card.s-cool { border-color: #b0bec5; } .ab-card.s-cool .tag { color: #78909c; }
/* 카드 전체가 버튼: 투명한 버튼을 카드 위에 덮어 씌움
   (Streamlit이 버튼 영역을 fit-content 폭으로 잡아서 강제로 카드 크기에 맞춤) */
[class*="st-key-abcard_"] { position: relative; gap: 0; }
[class*="st-key-abcard_"] [data-testid="stElementContainer"]:has(button) {
    position: absolute !important; inset: 0 !important; margin: 0 !important;
    width: 100% !important; height: 100% !important; max-width: none !important;
    z-index: 2;
}
[class*="st-key-abcard_"] [data-testid="stButton"],
[class*="st-key-abcard_"] button {
    width: 100% !important; height: 100% !important; min-height: 0 !important;
}
[class*="st-key-abcard_"] button { opacity: 0; cursor: pointer; }
[class*="st-key-abcard_"] button:disabled { cursor: default; }
[class*="st-key-abcard_"]:has(button:not(:disabled)):hover .ab-card {
    transform: translateY(-3px); transition: transform 0.15s;
}
.ab-card.still { animation: none; min-height: 210px; }
.sb-card.show .tag { color: #78909c; }
@keyframes sbflip {
    0%   { transform: rotateY(90deg) scale(0.9); }
    100% { transform: rotateY(0deg) scale(1); }
}
</style>
"""
st.markdown(CARD_CSS, unsafe_allow_html=True)


def card_html(i, value=None, who=None):
    """value가 있으면 뒤집힌(숫자 공개) 카드, who는 'mine' / 'opp' / 'rest'"""
    if value is None:
        return (f'<div class="sb-card"><div class="big">❄️</div>'
                f'<div class="tag">눈덩이 {i + 1}</div></div>')
    tag = {"mine": "내가 고른 눈덩이", "opp": "상대가 고른 눈덩이",
           "show": f"눈덩이 {i + 1}"}.get(who, "아무도 안 고른 눈덩이")
    return (f'<div class="sb-card flip {who}"><div class="big">{value}</div>'
            f'<div class="tag">{tag}</div></div>')


def ability_card(k, lv=1, owned=0, state=None, cd_left=0, still=False):
    """state: None(선택 화면) / 'active'(적용중) / 'ready'(사용 가능) / 'cool'(쿨타임 중)
    lv: 카드에 표시할 효과 배율(보유 개수), owned: 선택 화면에서 현재 보유 개수"""
    a = ABILITIES[k]
    cls = "passive" if a["kind"] == "passive" else "act"
    if state:
        cls += f" s-{state}"
    cls += " still" if still else ""
    tag = {"active": "적용중", "ready": "사용 가능",
           "cool": f"남은 쿨타임 : {cd_left}"}.get(state) or kind_tag(a)
    extra = ""
    if owned:
        extra = (f'<div class="own">현재 {owned * 100}% → 선택 시 {(owned + 1) * 100}%'
                 f'<br>(지금: {ab_desc(k, owned)})</div>')
    elif state and lv > 1:
        extra = f'<div class="own">효과 {lv * 100}%</div>'
    return (f'<div class="ab-card {cls}"><div class="icon">{a["icon"]}</div>'
            f'<div class="name">{a["name"]}</div>'
            f'<div class="tag">[{tag}]</div>'
            f'<div class="desc">{ab_desc(k, lv)}</div>{extra}</div>')


def ability_use_cards(idxs, extra_disabled=False):
    """능력 카드를 그린다. 카드 자체를 누르면 사용. 눌린 능력의 번호를 돌려준다."""
    clicked = None
    for row in range(0, len(idxs), 3):
        cols = st.columns(3)
        for c, idx in zip(cols, idxs[row:row + 3]):
            k = s.abilities[idx]
            used = idx in s.active or idx == s.mode_idx   # 고르기 전 능력은 선택 중일 때 적용중
            ready = s.cd[idx] == 0 and not used
            state = "active" if used else ("ready" if ready else "cool")
            with c.container(key=f"abcard_{idx}"):
                st.markdown(ability_card(k, lv=lv_of(k), state=state,
                                         cd_left=s.cd[idx], still=True),
                            unsafe_allow_html=True)
                if st.button(" ", key=f"use_{idx}",
                             disabled=(not ready) or extra_disabled):
                    clicked = idx
    return clicked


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
        hp_row("내 HP", s.my_hp, s.my_max, "#e53935", "#ffcdd2")
        + hp_row("상대 HP", s.opp_hp, opp_max_hp(s.level), "#1e88e5", "#bbdefb"),
        unsafe_allow_html=True,
    )


def drain(key, dmg):
    """HP가 1씩 순차적으로 줄어드는 연출 (피해가 클수록 빠르게)"""
    for _ in range(dmg):
        if s[key] <= 0:
            break
        s[key] -= 1
        draw_hp()
        time.sleep(tick(dmg))


draw_hp()
st.divider()

# ---------------------------------------------------------------- 레벨 클리어: 능력 선택
if s.phase == "clear":
    st.success(f"🎉 레벨 {s.level} 클리어!")
    st.subheader("능력을 하나 고르세요 (3가지 중 1)")
    cols = st.columns(3)
    for c, k in zip(cols, s.offer):
        owned = lv_of(k)
        # 이미 가진 능력이면 선택 후(배율 +100%) 효과를 보여줌
        c.markdown(ability_card(k, lv=owned + 1, owned=owned), unsafe_allow_html=True)
        if c.button("선택", key=f"ab_{k}", use_container_width=True):
            if k in s.ab_lv:
                s.ab_lv[k] += 1           # 같은 능력: 칸을 늘리지 않고 배율만 올림
            else:
                s.abilities.append(k)
                s.ab_lv[k] = 1
            if k == "stamina":
                s.my_max += ABILITIES["stamina"]["val"]
            start_level(s.level + 1)
            st.rerun()
    st.stop()

if s.phase == "lose":
    st.error("💀 눈덩이에 맞아 쓰러졌어요... 능력을 모두 잃었어요.")
    if st.button("레벨 1부터 다시 시작"):
        reset_game()
        st.rerun()
    st.stop()

if s.log:
    st.caption("지난 라운드: " + " / ".join(s.log))

# ---------------------------------------------------------------- 1단계: 눈덩이 3개 보여주기
if s.phase == "show":
    st.subheader("이번 라운드의 눈덩이")
    cols = st.columns(3)
    for i, c in enumerate(cols):
        c.markdown(card_html(i, s.balls[i], "show"), unsafe_allow_html=True)
    st.write("잘 기억해두세요! 곧 섞습니다.")
    if st.button("🔀 섞기!"):
        random.shuffle(s.balls)
        s.phase = "pick"
        st.rerun()

# ---------------------------------------------------------------- 2단계: 하나 고르기
elif s.phase == "pick":
    st.subheader("눈덩이를 하나 고르세요")
    st.markdown(
        "<style>.st-key-ballrow button {height: 150px; font-size: 1.4rem; "
        "font-weight: 700; border-radius: 14px;}</style>",
        unsafe_allow_html=True,
    )

    if s.mode == "detect":
        st.info(f"🔍 데미지를 확인할 눈덩이를 선택하세요. (남은 {s.detect_left}개)")
    elif s.mode == "double":
        st.info(f"🙌 던질 눈덩이를 {s.double_need}개 고르세요. "
                f"({len(s.double_sel)}/{s.double_need})")
    if s.mode:
        if st.button("능력 사용 취소"):
            s.mode = None
            s.mode_idx = None
            s.double_sel = []
            s.detect_left = 0
            st.rerun()

    with st.container(key="ballrow"):
        cols = st.columns(3)
        for i, c in enumerate(cols):
            label = f"❄️ 눈덩이 {i + 1}"
            if i in s.detected:
                label += f" · 피해 {s.balls[i]}"
            if i in s.double_sel:
                label += " ✅"
            if c.button(label, key=f"pick{i}", use_container_width=True,
                        disabled=(i in s.double_sel) or (i in s.detected and s.mode == "detect")):
                if s.mode == "detect":
                    s.detected.append(i)
                    use_ability(s.mode_idx)
                    s.detect_left -= 1
                    if s.detect_left <= 0 or len(s.detected) == 3:
                        s.mode = None
                        s.mode_idx = None
                        s.detect_left = 0
                elif s.mode == "double":
                    s.double_sel.append(i)
                    if len(s.double_sel) == s.double_need:
                        use_ability(s.mode_idx)
                        s.mode_idx = None
                        s.my_idxs = list(s.double_sel)
                        rest = [j for j in range(3) if j not in s.my_idxs]
                        s.ai_idx = rest[0] if rest else None   # 3개 다 가져가면 상대는 못 던짐
                        s.mode = None
                        s.phase = "throw"
                else:
                    s.my_idxs = [i]
                    s.ai_idx = random.choice([j for j in range(3) if j != i])
                    s.phase = "throw"
                st.rerun()

    # 눈덩이 선택 아래에 능력 카드
    pre = [i for i, k in enumerate(s.abilities) if ABILITIES[k]["kind"] == "pre"]
    if pre:
        st.markdown("**능력**")
        clicked = ability_use_cards(pre, extra_disabled=s.mode is not None)
        if clicked is not None:
            k = s.abilities[clicked]
            s.mode_idx = clicked
            s.double_sel = []
            if k == "radar":
                s.mode = "detect"
                s.detect_left = min(ab_value(k), 3 - len(s.detected))
                if s.detect_left <= 0:            # 이미 다 확인한 경우
                    s.mode = None
                    s.mode_idx = None
            else:
                s.mode = "double"
                s.double_need = ab_value(k)
            st.rerun()

# ---------------------------------------------------------------- 3단계: 능력 사용 + 던지기
elif s.phase == "throw":
    my_ds = [s.balls[i] for i in s.my_idxs]
    ai_d = s.balls[s.ai_idx] if s.ai_idx is not None else None

    # 피해 계산 (배율 적용): 추가/감소량은 합쳐서 하나로 표시 (예: 9+6, 9-8)
    act = {s.abilities[i] for i in s.active}
    pebble = ab_value("pebble")                                # 상시
    rock = ab_value("rock") if "rock" in act else 0            # 첫 번째 눈덩이에만
    padding = ab_value("padding") if "padding" in act else 0

    my_final, my_formula = [], []
    for n, d in enumerate(my_ds):
        plus = pebble + (rock if n == 0 else 0)
        my_final.append(d + plus)
        my_formula.append(f"{d}+{plus}" if plus else f"{d}")

    if ai_d is not None:
        ai_final = max(0, ai_d - padding)
        ai_formula = f"{ai_d}-{padding}" if padding else f"{ai_d}"
    else:
        ai_final, ai_formula = 0, "없음"

    agile_p = ab_value("agile") / 100
    roll_p = ab_value("roll") / 100 if "roll" in act else 0
    dodge_p = 1 - (1 - agile_p) * (1 - roll_p)

    st.subheader("준비 완료!")
    cols = st.columns(3)
    for i, c in enumerate(cols):
        if i in s.my_idxs:
            c.markdown(card_html(i, my_formula[s.my_idxs.index(i)], "mine"),
                       unsafe_allow_html=True)
        elif i == s.ai_idx:
            c.markdown(card_html(i, ai_formula, "opp"), unsafe_allow_html=True)
        else:
            c.markdown(card_html(i, s.balls[i], "rest"), unsafe_allow_html=True)
    st.markdown("🟥 빨간 테두리: 내 눈덩이 &nbsp;·&nbsp; 🟦 파란 테두리: 상대 눈덩이")

    # 눈덩이 카드 아래에 능력 카드
    post = [i for i, k in enumerate(s.abilities) if ABILITIES[k]["kind"] == "post"]
    if post:
        st.markdown("**능력**")
        clicked = ability_use_cards(post)
        if clicked is not None:
            s.active.add(clicked)
            use_ability(clicked)
            st.rerun()

    st.write("내 눈덩이 피해: " + " / ".join(f"**{f}**" for f in my_formula))
    if ai_d is None:
        st.write("상대는 던질 눈덩이가 없어요!")
    else:
        st.write(f"상대 눈덩이 피해: **{ai_formula}**"
                 + (f" · 회피 확률 **{round(dodge_p * 100)}%**" if dodge_p > 0 else ""))

    if st.button("🎯 던지기!"):
        log = []
        for n, d in enumerate(my_final):
            name = f"내 눈덩이 {n + 1}" if len(my_final) > 1 else "내 눈덩이"
            st.write(f"{name}! 피해 **{my_formula[n]}**")
            drain("opp_hp", d)
            log.append(f"{name} {my_formula[n]}")
            if s.opp_hp <= 0:
                clear_level()
                st.rerun()

        if ai_d is not None:
            time.sleep(0.4)
            if random.random() < dodge_p:
                st.write("🌀 상대의 눈덩이를 피했다!")
                log.append("상대 눈덩이 회피")
            else:
                st.write(f"상대의 눈덩이! 피해 **{ai_formula}**")
                drain("my_hp", ai_final)
                log.append(f"상대 눈덩이 {ai_formula}")
                if s.my_hp <= 0:
                    s.phase = "lose"
                    st.rerun()
        else:
            log.append("상대 눈덩이 없음")

        end_round()
        s.log = log
        st.rerun()
