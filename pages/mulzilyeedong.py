import base64
from html import escape
import streamlit as st

st.set_page_config(page_title="세포호흡 물질 이동 지도", page_icon="🧭", layout="wide")

LAYERS = ["세포 밖", "세포막", "세포질", "미토콘드리아 외막", "막 사이 공간", "미토콘드리아 내막", "기질"]
OUT, PM, CYT, OM, IMS, IM, MX = range(7)
FILL = ["#e8f4fb", "#f2d49b", "#fdf6e3", "#e9b8a7", "#f9e1da", "#d98e7a", "#dcefe3"]
COLOR = {"촉진 확산": "#1769aa", "단순 확산": "#27804b", "공동·교환 수송": "#c25e00",
         "능동 수송(H⁺ 펌프)": "#b3261e", "화학적 전환": "#6b3fa0", "전자 전달": "#8a6d00"}
FD, SD, CO, AT, CH, EL = COLOR

STAGES = ["① 해당과정", "② 피루브산 산화", "③ TCA 회로", "④ 전자 전달", "⑤ ATP 합성", "⑥ NADH 셔틀"]
INTRO = [
    "포도당이 세포 안으로 들어와 세포질에서 피루브산 2분자가 됩니다.",
    "피루브산이 두 겹의 막을 지나 기질에 도착한 뒤 아세틸-CoA가 됩니다.",
    "대부분 기질 안에서 일어나므로 막 통과보다 효소에 의한 전환이 중심입니다.",
    "전자는 복합체를 따라, H⁺는 기질에서 막 사이 공간으로 이동합니다.",
    "H⁺가 되돌아오며 ATP를 만들고, ADP·Pi·ATP는 운반체로 내막을 건넙니다.",
    "세포질의 NADH는 내막을 못 지나므로 전자만 다른 물질에 실어 보냅니다.",
]

def m(stage, name, a, b, method, helper, desc, tag):
    return dict(stage=stage, name=name, a=a, b=b, method=method, helper=helper, desc=desc, tag=tag)

MOVES = [
    m(0, "포도당", OUT, CYT, FD, "GLUT", "친수성이라 인지질 이중층을 통과하기 어려워 GLUT를 이용합니다. 농도가 높은 곳에서 낮은 곳으로 이동하며 ATP를 직접 쓰지 않습니다.", "탄소"),
    m(0, "포도당 → 피루브산", CYT, CYT, CH, "헥소키네이스, PFK-1, 알돌레이스 등", "장소 이동 없이 세포질에서 전환됩니다. 포도당 1분자에서 피루브산 2분자가 생기고 ATP와 NADH가 만들어집니다.", "탄소"),
    m(1, "피루브산(외막)", CYT, IMS, FD, "포린", "외막의 통로 단백질인 포린을 통해 작은 분자가 비교적 쉽게 통과합니다.", "탄소"),
    m(1, "피루브산(내막)", IMS, MX, CO, "MPC (미토콘드리아 피루브산 운반체)", "내막은 선택적 투과성이 강합니다. MPC가 H⁺와 함께 피루브산을 기질로 옮깁니다.", "탄소"),
    m(1, "피루브산 → 아세틸-CoA", MX, MX, CH, "PDH 복합체 (E1·E2·E3)", "탈탄산, 산화, CoA 결합이 이어집니다. 피루브산 1분자당 아세틸-CoA, CO₂, NADH가 1분자씩 생깁니다.", "탄소"),
    m(1, "CO₂", MX, OUT, SD, "운반체 불필요", "기질 → 내막 → 외막 → 세포질 → 세포 밖으로 확산하고, 혈액을 거쳐 폐로 배출됩니다.", "CO₂"),
    m(2, "아세틸-CoA + OAA → 시트르산", MX, MX, CH, "시트르산 합성효소", "아세틸-CoA는 이미 기질에 있어 막을 다시 지나지 않습니다. 2탄소가 4탄소 옥살로아세트산(OAA)과 결합합니다.", "탄소"),
    m(2, "시트르산 → … → OAA", MX, MX, CH, "아코니테이스, 탈수소효소, 푸마레이스 등", "회로를 한 번 돌 때 NADH 3, FADH₂ 1, GTP(ATP) 1, CO₂ 2분자가 생깁니다. 석시네이트 탈수소효소는 내막의 복합체 II이기도 합니다.", "탄소"),
    m(2, "CO₂", MX, OUT, SD, "운반체 불필요", "두 겹의 막을 확산으로 통과해 세포 밖으로 나갑니다.", "CO₂"),
    m(3, "NADH의 전자", MX, IM, EL, "복합체 I → Q → III → cyt c → IV", "NADH 분자는 막을 지나지 않고 전자만 넘깁니다. Q는 내막 속에서, 시토크롬 c는 막 사이 공간 쪽 표면에서 이동합니다.", "전자"),
    m(3, "FADH₂의 전자", MX, IM, EL, "복합체 II → Q → III → cyt c → IV", "복합체 II는 전자를 전달하지만 H⁺를 펌프하지 않습니다.", "전자"),
    m(3, "H⁺ 펌프", MX, IMS, AT, "복합체 I, III, IV", "전자가 방출한 에너지로 H⁺를 농도가 높은 막 사이 공간으로 내보내 전기화학적 기울기를 만듭니다.", "H⁺"),
    m(3, "O₂", OUT, IM, SD, "운반체 불필요", "혈액에서 온 O₂가 막을 확산해 복합체 IV에서 최종적으로 전자를 받고, 기질의 H⁺와 물이 됩니다.", "O₂"),
    m(4, "H⁺ 복귀", IMS, MX, FD, "ATP 합성효소 (F₀·F₁)", "H⁺가 F₀를 지나며 회전을 일으키고, F₁의 구조가 변해 ADP + Pi → ATP가 됩니다. 이 원리가 화학삼투입니다.", "H⁺"),
    m(4, "ADP", CYT, MX, CO, "ADP/ATP 전위효소 (ANT)", "외막을 지난 ADP가 내막에서 ATP와 맞교환되어 기질로 들어옵니다.", "ATP·ADP·Pi"),
    m(4, "ATP", MX, CYT, CO, "ADP/ATP 전위효소 (ANT)", "ADP가 들어올 때 ATP는 반대 방향으로 나갑니다(교환 수송).", "ATP·ADP·Pi"),
    m(4, "Pi", CYT, MX, CO, "인산 운반체", "H⁺와 무기 인산을 함께 기질로 옮깁니다.", "ATP·ADP·Pi"),
    m(5, "말산 (말산-아스파르트산)", CYT, MX, CO, "말산 탈수소효소, 말산/α-케토글루타르산 운반체", "세포질 NADH가 OAA를 말산으로 환원합니다. 말산이 기질로 들어가 다시 NADH를 만들고 복합체 I에 전달합니다. 주로 간, 심장.", "전자"),
    m(5, "아스파르트산 (되돌림)", MX, CYT, CO, "아미노기 전이효소, 아스파르트산/글루탐산 운반체", "OAA는 내막을 잘 지나지 못해 아스파르트산으로 바뀌어 세포질로 돌아간 뒤 다시 OAA가 됩니다.", "전자"),
    m(5, "전자 (글리세롤-3-인산)", CYT, IM, EL, "글리세롤-3-인산 탈수소효소", "DHAP가 글리세롤-3-인산이 되어 내막 바깥면의 효소에 전자를 줍니다. FAD를 거쳐 Q로 가므로 복합체 I을 건너뛰어 ATP 효율이 낮습니다. 주로 뇌, 골격근.", "전자"),
]

def diagram(moves, pick):
    W, H, LEFT = 900, 64, 150
    s = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H*7}" font-family="sans-serif">'
    for i, (label, fill) in enumerate(zip(LAYERS, FILL)):
        s += f'<rect y="{i*H}" width="{W}" height="{H}" fill="{fill}"/><text x="10" y="{i*H+37}" font-size="14" font-weight="bold" fill="#222">{label}</text>'
    col = (W - LEFT) / len(moves)
    for i, mv in enumerate(moves):
        x, c, on = LEFT + col*i + col/2, COLOR[mv["method"]], i == pick
        y1, y2 = mv["a"]*H + H/2, mv["b"]*H + H/2
        if y1 == y2:
            path, end = f"M{x-35},{y1} L{x+35},{y1}", f"M{x+44},{y1} l-12,-7 v14z"
        else:
            d = 1 if y2 > y1 else -1
            path, end = f"M{x},{y1} L{x},{y2-8*d}", f"M{x},{y2+3*d} l-7,{-12*d} h14z"
        s += f'<g opacity="{1 if on else .28}"><path d="{path}" stroke="{c}" stroke-width="{6 if on else 4}" fill="none"/><path d="{end}" fill="{c}"/>'
        if on:
            s += f'<circle r="10" fill="{c}" stroke="white" stroke-width="3"><animateMotion dur="2s" repeatCount="indefinite" path="{path}"/></circle>'
        s += f'<text x="{x}" y="{min(y1,y2)-14}" text-anchor="middle" font-size="14" font-weight="bold" fill="#111" stroke="white" stroke-width="4" paint-order="stroke">{i+1}</text></g>'
    b64 = base64.b64encode((s + "</svg>").encode()).decode()
    st.markdown(f'<img alt="물질 이동 지도" style="width:100%;border-radius:8px" src="data:image/svg+xml;base64,{b64}">', unsafe_allow_html=True)

def explore(moves, key):
    left, right = st.columns([3, 2])
    with right:
        pick = st.radio("따라갈 물질", range(len(moves)), key=key,
                        format_func=lambda i: f"{i+1}. {moves[i]['name']}")
        mv = moves[pick]
        path = f"{LAYERS[mv['a']]}에서 전환" if mv["a"] == mv["b"] and mv["method"] == CH else f"{LAYERS[mv['a']]} → {LAYERS[mv['b']]}"
        st.markdown(f'<span style="background:{COLOR[mv["method"]]};color:white;padding:3px 10px;border-radius:12px">{escape(mv["method"])}</span>', unsafe_allow_html=True)
        st.markdown(f"**경로** : {path}  \n**도우미** : {mv['helper']}")
        st.info(mv["desc"])
    with left:
        diagram(moves, pick)

def go(step):
    st.session_state.stage = STAGES[(STAGES.index(st.session_state.stage) + step) % len(STAGES)]

st.title("🧭 세포호흡 물질 이동 지도")
st.caption("어디에서 어디로, 어떤 방식으로, 누구의 도움을 받아 이동할까? (막과 공간의 크기는 실제 비율이 아닙니다)")
tab1, tab2, tab3 = st.tabs(["단계별 탐색", "물질별 추적", "효소·운반 단백질"])

with tab1:
    st.radio("단계", STAGES, key="stage", horizontal=True)
    n = STAGES.index(st.session_state.stage)
    a, b, _ = st.columns([1, 1, 4])
    a.button("이전 단계", on_click=go, args=(-1,), disabled=n == 0)
    b.button("다음 단계", on_click=go, args=(1,), disabled=n == len(STAGES)-1)
    st.subheader(INTRO[n])
    explore([x for x in MOVES if x["stage"] == n], f"s{n}")
    if n == 4 and st.toggle("내막의 H⁺ 장벽이 사라진다면?"):
        st.warning("H⁺ 농도 기울기가 유지되지 않아 ATP 합성효소를 통한 ATP 생성이 크게 감소합니다.")

with tab2:
    tag = st.selectbox("추적할 대상", ["탄소", "전자", "H⁺", "O₂", "CO₂", "ATP·ADP·Pi"])
    st.caption("번호 순서대로 따라가 보세요. 탄소는 포도당에서 TCA 회로까지의 흐름입니다.")
    found, seen = [], set()
    for x in MOVES:
        if x["tag"] == tag and x["name"] not in seen:
            found.append(x); seen.add(x["name"])
    explore(found, f"t{tag}")

with tab3:
    st.table([{"단백질·효소": p, "위치": w, "역할": r} for p, w, r in [
        ("GLUT", "세포막", "포도당 촉진 확산"), ("포린", "외막", "작은 분자 통과"),
        ("MPC", "내막", "피루브산 운반"), ("PDH 복합체", "기질", "아세틸-CoA 생성"),
        ("시트르산 합성효소", "기질", "아세틸-CoA와 OAA 결합"), ("아코니테이스", "기질", "시트르산 이성질화"),
        ("이소시트르산 탈수소효소", "기질", "CO₂, NADH 생성"), ("α-케토글루타르산 탈수소효소", "기질", "CO₂, NADH 생성"),
        ("석시닐-CoA 합성효소", "기질", "GTP 또는 ATP 생성"), ("석시네이트 탈수소효소", "내막", "FADH₂ 생성, 복합체 II"),
        ("푸마레이스", "기질", "푸마르산에 물 첨가"), ("말산 탈수소효소", "세포질·기질", "말산과 OAA 전환"),
        ("복합체 I·III·IV", "내막", "전자 전달, H⁺ 펌프"), ("ATP 합성효소", "내막", "H⁺ 흐름으로 ATP 합성"),
        ("ADP/ATP 전위효소", "내막", "ADP와 ATP 교환"), ("인산 운반체", "내막", "Pi와 H⁺ 공동 수송")]])
