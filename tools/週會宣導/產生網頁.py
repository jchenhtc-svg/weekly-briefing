#!/usr/bin/env python3
"""把一集週會宣導腳本（JSON）產生成一個可雙擊播放的單檔 HTML。

播放引擎不在這裡，而是在技能 .claude/skills/ai-dialogue-podcast-builder/assets/template.html。
這支程式只做一件事：把腳本資料塞進那個範本，其他一律不動。
所以每週出新的一集，只要新增一個 JSON，不需要改網頁或改這支程式。

用法：
    python3 產生網頁.py                      # 產生 腳本/ 和 腳本-AI素養/ 底下全部（公開版，網頁/，會進 git）
    python3 產生網頁.py 腳本/04-*.json        # 只產生指定的一集
    python3 產生網頁.py --cloud               # 額外產生連得到 Cloudflare 的「雲端版」到
                                              # 網頁-雲端版/（讀 cloudflare/local-config.json，
                                              # 這兩個都在 .gitignore 裡，絕不會進 git）
"""

import base64
import io
import json
import re
import sys
from pathlib import Path
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
TEMPLATE = REPO / ".claude" / "skills" / "ai-dialogue-podcast-builder" / "assets" / "template.html"
SCRIPT_DIR = HERE / "腳本"
# 獨立系列（例如月例會的 AI 素養四堂課）的腳本放這裡，輸出一樣進 網頁/，
# 檔名、集數標籤由腳本裡的 id／file_prefix 決定，不會跟 52 週系列撞名。
EXTRA_SCRIPT_DIRS = [HERE / "腳本-AI素養", HERE / "腳本-USB資安"]
OUT_DIR = HERE / "網頁"
CLOUD_OUT_DIR = HERE / "網頁-雲端版"  # .gitignore 排除，絕不進版控
CLOUD_CONFIG = HERE / "cloudflare" / "local-config.json"  # 同樣排除在外
DASHBOARD = HERE / "結果總覽.html"  # 主辦人看全部回應的頁面；只有雲端版填得進資料

# 範本裡「資料區」的頭尾，中間整段會被換掉；引擎與樣式維持原樣。
DATA_START = "const ROLES = {"
DATA_END = "// flatten SCRIPT into d[]"

WRAP_END = "\n</div>\n\n<script>\n"


def js(value):
    """轉成安全的 JS 字面值（中文不轉義，比較好讀也好除錯）。"""
    return json.dumps(value, ensure_ascii=False)


VOICE_DIR = HERE / "語音"  # 預錄語音（Azure 語音／BreezyVoice）：語音/<代號>/000.mp3…、quote.mp3、台詞.json


def voice_clips(ep):
    """有預錄語音就內嵌成 data URI（網頁還是單一檔案、雙擊即播）。只放「錄的台詞跟現在一樣」的句子，
    腳本改過的句子自動退回瀏覽器語音，不會出現字幕跟聲音對不上。沒有任何音檔就是 None。"""
    folder = VOICE_DIR / ep_key(ep)
    manifest = folder / "台詞.json"
    if not manifest.exists():
        return None
    recorded = json.loads(manifest.read_text(encoding="utf-8"))["lines"]
    uri = lambda name: "data:audio/mpeg;base64," + base64.b64encode((folder / f"{name}.mp3").read_bytes()).decode()
    lines = [l for sc in ep["scenes"] for l in sc["lines"]]
    clips = {str(n): uri(f"{n:03d}") for n, l in enumerate(lines)
             if recorded.get(f"{n:03d}") == l[1] and (folder / f"{n:03d}.mp3").exists()}
    quote = uri("quote") if recorded.get("quote") == ep["golden_quote"] and (folder / "quote.mp3").exists() else None
    if not clips and not quote:
        return None
    info = json.loads(manifest.read_text(encoding="utf-8"))
    # multi_voice：每個角色本來就是不同聲音（Azure），播放時不用再把男聲放慢降調
    return {"engine": info.get("engine", ""), "lines": clips, "quote": quote, **({"multiVoice": True} if info.get("multi_voice") else {})}


def same_best_position(ep):
    """情境卡的建議做法（分數總和最高、沒有平手）是不是全都在同一個位置；是的話回傳那個字母。"""
    cards = ep.get("scenario_cards", []) + [c for ch in ep.get("chapters", []) for c in ch.get("scenarios", [])]
    pos = set()
    for c in cards:
        totals = [sum(o.get("score", {}).values()) for o in c["options"]]
        if totals.count(max(totals)) == 1:
            pos.add(totals.index(max(totals)))
    return "ABCDE"[pos.pop()] if len(cards) >= 2 and len(pos) == 1 else ""


def build_data_block(ep):
    roles = ep["roles"]

    role_lines = []
    for r in roles:
        voice_pref = f', voicePref:{js(r["voicePref"].lower())}' if r.get("voicePref") else ""
        role_lines.append(
            '  {name}: {{key:"{key}", color:"{color}", basePitch:{pitch:.2f}, '
            'baseRate:{rate:.2f}, avatar:"{avatar}", side:"{side}"{voice_pref}}}'.format(
                name=js(r["name"]), key=r["key"], color=r["color"],
                pitch=r["pitch"], rate=r["rate"], avatar=r["avatar"], side=r["side"],
                voice_pref=voice_pref,
            )
        )

    scene_blocks = []
    for scene in ep["scenes"]:
        out = []
        for line in scene["lines"]:
            role, text = line[0], line[1]
            meta = line[2] if len(line) > 2 else None
            if meta:
                parts = ", ".join(f"{k}:{js(v)}" for k, v in meta.items())
                out.append(f"  [{js(role)}, {js(text)}, {{{parts}}}]")
            else:
                out.append(f"  [{js(role)}, {js(text)}]")
        scene_blocks.append(
            '{{bg:"{bg}", tag:{tag}, icon:"{icon}", lines:[\n{lines}\n]}}'.format(
                bg=scene["bg"], tag=js(scene["tag"]), icon=scene["icon"],
                lines=",\n".join(out),
            )
        )

    return (
        "const ROLES = {\n" + ",\n".join(role_lines) + "\n};\n"
        + "const ROLE_ORDER = " + js([r["name"] for r in roles]) + ";\n"
        + "const DEFAULT_EXPR = "
        + js({r["name"]: r["expr"] for r in roles}) + ";\n\n"
        + "const SCRIPT = [\n" + ",\n".join(scene_blocks) + "\n];\n\n"
        + "const GOLDEN_QUOTE = " + js(ep["golden_quote"]) + ";\n"
        + "const MANAGER_QUESTION = " + js(ep["manager_question"]) + ";\n"
        + "const EPISODE_LABEL = " + js(episode_label(ep)) + ";\n"
        + "const TAKEAWAYS = " + js(ep.get("takeaways", [])) + ";\n"
        + "const KEYWORDS = " + js(ep.get("keywords", [])) + ";\n"
        + "const SCENARIOS = " + js(ep.get("scenario_cards", [])) + ";\n"
        + "const SCENARIO_METRICS = " + js(ep.get("scenario_metrics", [])) + ";\n"
        + "const CHAPTERS = " + js(ep.get("chapters", [])) + ";\n"
        + "const EXAM = " + js(ep.get("exam")) + ";\n"
        + "const VOICE_CLIPS = " + js(voice_clips(ep)) + ";\n"
        + "const OPEN_QUESTION = " + js(ep.get("open_question")) + ";\n"
        + "const TAKEAWAY_KEYWORDS = " + js(ep.get("takeaway_keywords", [])) + ";\n"
        # 圖解模式：ep["figure"] 是 SVG 字串（呼叫端從 figure_file 讀進來），台詞 meta 的 fig 決定畫到第幾步
        + "const FIGURE = " + js(ep.get("figure")) + ";\n\n"
    )


def build_masthead(ep):
    chips = "\n".join(
        '      <div class="chip"><span class="dot {key}">{avatar}</span>{chip}</div>'.format(
            key=r["key"], avatar=r["avatar"], chip=r["chip"]
        )
        for r in ep["roles"]
    )
    return (
        '  <div class="masthead">\n'
        f'    <div class="idplate">{ep.get("id") or "EP " + ep_num(ep)}</div>\n'
        f'    <div class="kicker"><span class="led"></span>《{ep["series"]}》{ep["episode_label"]}{ep.get("kicker", "晨會宣導")}</div>\n'
        f'    <h1>{ep["title"]}</h1>\n'
        f'    <div class="sub">{ep["subtitle"]}</div>\n'
        f'    <div class="cast">\n{chips}\n    </div>\n'
        '  </div>\n'
    )


def build_prep_card(ep):
    notes = ep.get("prep_notes")
    if not notes:
        return ""
    items = "\n".join(f"      <li>{n}</li>" for n in notes)
    return (
        '\n  <div class="card">\n'
        '    <div id="prepHead" class="panel-head" onclick="togglePrep()">\n'
        '      <h2>主管備課筆記（不會播出）</h2>\n'
        '      <span class="arrow">▾</span>\n'
        '    </div>\n'
        '    <div id="prepBody" class="panel-body">\n'
        '      <ul style="margin:0;padding-left:20px;line-height:1.85;'
        'font-size:13.5px;color:var(--sub);font-weight:500">\n'
        f'{items}\n'
        '      </ul>\n'
        '    </div>\n'
        '  </div>\n'
    )


PREP_TOGGLE_JS = """
function togglePrep(){
  document.getElementById("prepHead").classList.toggle("open");
  document.getElementById("prepBody").classList.toggle("open");
}
"""


def plain_text(html_fragment):
    """把 golden_quote/manager_question 裡的 <br> 等標籤去掉，跟播放器 JS 端的處理邏輯對齊。"""
    return re.sub(r"<[^>]+>", " ", html_fragment).strip()


def make_qr_data_uri(url):
    """用 qrcode 套件產生 SVG QR Code，回傳可以直接放進 <img src> 的 base64 data URI。
    刻意不在瀏覽器裡用 JS 即時產生 QR Code（手刻編碼演算法容易做出「像但掃不出來」的圖），
    改成這裡用成熟、驗證過的套件先產生好，包進雲端版網頁。"""
    try:
        import qrcode
        import qrcode.image.svg
    except ImportError:
        sys.exit(
            "--cloud 需要 qrcode 套件才能產生 QR Code：\n"
            "    pip install qrcode\n"
            "裝好之後重新執行一次 --cloud。"
        )
    img = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
    buf = io.BytesIO()
    img.save(buf)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/svg+xml;base64,{b64}"


def render(ep, template, cloud_config=None):
    if cloud_config and cloud_config.get("pagesBase") and ep.get("chapters"):
        # 課程模式：每章各自一個 QR Code（?r=usb03 → 入口網站轉到課程頁並打開第 3 章的情境卡），
        # 現場停在哪一章，大家掃到的就是哪一章。
        ep = dict(ep, chapters=[
            dict(ch, qrUrl=(url := cloud_config["pagesBase"].rstrip("/") + f"/?r={ep_key(ep)}{n + 1:02d}"),
                 qrImg=make_qr_data_uri(url))
            for n, ch in enumerate(ep["chapters"])
        ])
        if ep.get("exam"):  # 結訓測驗也有自己的 QR（?r=usbexam），統計不跟第 10 章混在一起
            url = cloud_config["pagesBase"].rstrip("/") + f"/?r={ep_key(ep)}exam"
            ep = dict(ep, exam=dict(ep["exam"], qrUrl=url, qrImg=make_qr_data_uri(url)))
    start = template.index(DATA_START)
    end = template.index(DATA_END)
    html = template[:start] + build_data_block(ep) + template[end:]

    if cloud_config:
        html = re.sub(
            r'const RESPONSE_API_BASE = ".*?";',
            f'const RESPONSE_API_BASE = {js(cloud_config["apiBase"])};',
            html, count=1,
        )
        html = re.sub(
            r'const RESPONSE_SITE_KEY = ".*?";',
            f'const RESPONSE_SITE_KEY = {js(cloud_config["siteKey"])};',
            html, count=1,
        )
        episode_label_ = episode_label(ep)
        if cloud_config.get("pagesBase"):
            # 有公開網站時，QR 指向入口網站的短網址 ?r=09，入口網站再轉到這一集並直接
            # 打開結尾回饋畫面（手機上看得到「最有感的一點」選項＋大家的統計）。
            # 全 ASCII、不到 60 字元，QR 很稀疏，投影在螢幕上也好掃。
            respond_url = cloud_config["pagesBase"].rstrip("/") + f"/?r={ep_key(ep)}"
        else:
            # 只帶 ep（集數標籤），不帶完整問題文字：CJK 經過 URL 編碼會膨脹約 9 倍，
            # 問題全文塞進去會讓 QR Code 密度太高、印出來/顯示在小尺寸時掃不出來。
            respond_url = (
                cloud_config["apiBase"].rstrip("/") + "/respond"
                + f"?ep={quote(episode_label_)}"
            )
        html = re.sub(
            r'const RESPONSE_QR_IMG = ".*?";',
            f'const RESPONSE_QR_IMG = {js(make_qr_data_uri(respond_url))};',
            html, count=1,
        )
        html = re.sub(
            r'const RESPONSE_QR_URL = ".*?";',
            f'const RESPONSE_QR_URL = {js(respond_url)};',
            html, count=1,
        )

    # 標題列
    html = re.sub(
        r"<title>.*?</title>",
        f'<title>《{ep["series"]}》{ep["episode_label"]}｜{ep["title"]}</title>',
        html, count=1, flags=re.S,
    )
    html = re.sub(
        r'  <div class="masthead">.*?\n  </div>\n',
        lambda _: build_masthead(ep),
        html, count=1, flags=re.S,
    )

    # 說明文字
    html = re.sub(
        r'<div class="hint">.*?</div>',
        '<div class="hint">按「執行播放」會自動一段接一段唸完整集，'
        '字幕跟著唸到的地方變色。四個角色各有自己的聲音、音調與語速，'
        '可以在下面的「配音設定」逐一調整；RATE 是整體語速（0.75×～1.5×）。'
        '播完會停在今日金句，再按一次播放就從頭重播。</div>',
        html, count=1, flags=re.S,
    )

    prep = build_prep_card(ep)
    if prep:
        html = html.replace(WRAP_END, prep + WRAP_END, 1)
        html = html.replace("\nfunction togglePanel(){", PREP_TOGGLE_JS + "\nfunction togglePanel(){", 1)

    return html


def ep_num(ep):
    """集數編號可以是整數（04）或字串（像示範版的 '6b'），兩種都要能顯示。"""
    n = ep["episode"]
    return f'{n:02d}' if isinstance(n, int) else str(n)


def ep_key(ep):
    """入口網站卡片的 data-ep、QR 短網址 ?r= 用的代號：52 週系列是 09，獨立系列是 id 小寫（ai01）。"""
    return ep["id"].lower() if ep.get("id") else ep_num(ep)


def episode_label(ep):
    """存進雲端資料庫的集數標籤；獨立系列用 id 開頭（AI01_…），不會跟 52 週系列（01_…）混在一起。"""
    return f'{ep.get("id") or ep_num(ep)}_{ep["title"]}'


def out_name(ep):
    if ep.get("file_prefix"):
        return f'{ep["file_prefix"]}_{ep["title"]}.html'
    return f'第{ep_num(ep)}週_{ep["title"]}.html'


def all_script_paths():
    return [p for d in [SCRIPT_DIR, *EXTRA_SCRIPT_DIRS] if d.exists() for p in sorted(d.glob("*.json"))]


# 學習歷程的「認列下限」：內容用 1.5 倍速播完要多久（使用者指定 1.5 倍速）。
# 中文 TTS 1 倍速約每秒 4.5 字；每句之間約停 0.3 秒；每張情境卡讀題＋作答抓 30 秒；結訓測驗每題 30 秒
SPEECH_CHARS_PER_SEC = 4.5
PLAYBACK_SPEED = 1.5
LINE_GAP_SEC = 0.3
CARD_SEC = 30
EXAM_Q_SEC = 30


def talk_minutes(lines, n_cards):
    """一段對談（lines 是 [角色, 台詞, …]）加上情境卡，用 1.5 倍速估算要幾分鐘。"""
    chars = sum(len(re.sub(r"<[^>]+>", "", str(l[1]))) for l in lines)
    sec = chars / (SPEECH_CHARS_PER_SEC * PLAYBACK_SPEED) + len(lines) * LINE_GAP_SEC + n_cards * CARD_SEC
    return round(sec / 60, 1)


def build_dashboard(cloud_config):
    """結果總覽：填入雲端設定和所有集數的標題／選項（資料庫只存 A/B/C，要靠這份對回選項文字）。"""
    eps = []
    for path in all_script_paths():
        ep = json.loads(path.read_text(encoding="utf-8"))
        lines = [l for sc in ep["scenes"] for l in sc["lines"]]
        timing = ({"chapterMins": [talk_minutes(lines[ch["start"]:ch["end"] + 1], len(ch.get("scenarios", [])))
                                   for ch in ep["chapters"]]}
                  if ep.get("chapters") else
                  {"mins": talk_minutes(lines, len(ep.get("scenario_cards", [])) or 1)})  # 沒情境卡的集數：「最有感的一點」算一張
        if ep.get("exam"):
            timing["examMins"] = round(len(ep["exam"]["questions"]) * EXAM_Q_SEC / 60, 1)
        eps.append({
            **timing,
            "label": episode_label(ep),
            "key": ep_key(ep),
            "series": ("usb" if ep["id"].upper().startswith("USB") else "ai") if ep.get("id") else "52",
            "tag": ("USB" if ep["id"].upper().startswith("USB") else ep["id"][:2] + " " + ep["id"][2:])
                   if ep.get("id") else "EP " + ep_num(ep),
            "title": ep["title"],
            "takeaways": ep.get("takeaways", []),
            **({"openQ": "最有感的一句",
                # 後台 R 分析用的候選台詞：每句對白＋金句（跟播放頁 openCandidates() 一樣）
                "openLines": [{"who": l[0], "text": l[1]} for l in lines]
                             + [{"who": "金句", "text": re.sub(r"<[^>]+>", "", ep["golden_quote"])}]}
               if ep.get("open_question") else {}),
            "chapters": [ch.get("short") or ch["title"] for ch in ep.get("chapters", [])],
            "scenarios": [
                {"situation": c["situation"], "options": [o["text"] for o in c["options"]]}
                for c in ep.get("scenario_cards", [])
            ] + [
                # 課程模式：各章的情境卡攤平，題目代號跟播放器送出的一樣（第3章情境1）
                {"situation": f"第{n + 1}章｜{c['situation']}", "options": [o["text"] for o in c["options"]],
                 "q": f"第{n + 1}章情境{k + 1}", **({"require_name": True} if c.get("require_name") else {})}
                for n, ch in enumerate(ep.get("chapters", [])) for k, c in enumerate(ch.get("scenarios", []))
            ],
        })
    html = DASHBOARD.read_text(encoding="utf-8")
    for name, value in (("API_BASE", cloud_config["apiBase"]), ("SITE_KEY", cloud_config["siteKey"])):
        html = re.sub(rf'const {name} = ".*?";', lambda _: f"const {name} = {js(value)};", html, count=1)
    html = html.replace("const EPISODES = [];", f"const EPISODES = {js(eps)};", 1)
    # 開放題的 R 分析程式：直接用播放引擎裡那一份，兩邊算法才會一致
    r_code = re.search(r"^const R_ANALYZE = (.*);$", TEMPLATE.read_text(encoding="utf-8"), re.M).group(1)
    html = html.replace('const R_ANALYZE = "";', f"const R_ANALYZE = {r_code};", 1)
    return html


def main(argv):
    if not TEMPLATE.exists():
        sys.exit(f"找不到播放器範本：{TEMPLATE}\n請確認技能 ai-dialogue-podcast-builder 已在 .claude/skills/ 底下。")

    cloud_mode = "--cloud" in argv
    argv = [a for a in argv if a != "--cloud"]

    targets = [Path(a) for a in argv] or all_script_paths()
    if not targets:
        sys.exit(f"{SCRIPT_DIR} 底下沒有腳本 JSON。")

    template = TEMPLATE.read_text(encoding="utf-8")
    OUT_DIR.mkdir(exist_ok=True)

    for path in targets:
        ep = json.loads(path.read_text(encoding="utf-8"))
        dest = OUT_DIR / out_name(ep)
        dest.write_text(render(ep, template), encoding="utf-8")
        n = sum(len(s["lines"]) for s in ep["scenes"])
        print(f"✅ {path.name} → 網頁/{dest.name}（{len(ep['scenes'])} 幕 / {n} 段對話）")
        warn = same_best_position(ep)
        if warn:
            print(f"   ⚠️ 這集情境卡的建議做法都在 {warn}，學員會猜到；還沒有人作答的話，跑 python3 打亂情境卡選項.py {path.parent.name}/{path.name}")

    print("\n產生完成。雙擊「網頁」資料夾裡的 .html 就能播放，不需要安裝任何東西。")

    if cloud_mode:
        if not CLOUD_CONFIG.exists():
            sys.exit(
                f"\n--cloud 需要 {CLOUD_CONFIG} 這個檔案（不進版控），"
                "裡面放 apiBase 跟 siteKey。"
            )
        cloud_config = json.loads(CLOUD_CONFIG.read_text(encoding="utf-8"))
        CLOUD_OUT_DIR.mkdir(exist_ok=True)
        print(f"\n另外產生連得到雲端的版本（{CLOUD_OUT_DIR.name}/，不會進 git）：")
        for path in targets:
            ep = json.loads(path.read_text(encoding="utf-8"))
            dest = CLOUD_OUT_DIR / out_name(ep)
            dest.write_text(render(ep, template, cloud_config), encoding="utf-8")
            print(f"☁️  {path.name} → {CLOUD_OUT_DIR.name}/{dest.name}")
        # 主題頁的雲端版：填入 Worker 網址，讓後台「開放管理」的手動開關生效（CI 部署這一份，不是原始的主題頁）
        for topic in ("value", "ai", "usb"):
            src = HERE / topic / "index.html"
            if src.exists():
                dest = CLOUD_OUT_DIR / "主題頁" / topic / "index.html"
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(src.read_text(encoding="utf-8").replace(
                    'const OPEN_API = "";', f"const OPEN_API = {js(cloud_config['apiBase'])};", 1), encoding="utf-8")
        print(f"🗂  主題頁（含開放管理）→ {CLOUD_OUT_DIR.name}/主題頁/")
        if DASHBOARD.exists():
            (CLOUD_OUT_DIR / DASHBOARD.name).write_text(build_dashboard(cloud_config), encoding="utf-8")
            print(f"📊 結果總覽 → {CLOUD_OUT_DIR.name}/{DASHBOARD.name}（不放在入口網站上，網址只給主辦人）")


if __name__ == "__main__":
    main(sys.argv[1:])
