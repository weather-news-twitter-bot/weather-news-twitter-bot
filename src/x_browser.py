"""ログイン済みのブラウザ（CDP）から X に投稿する。API もクレジットも使わない。

2026-09-11 に X API が従量課金になったので、投稿はブラウザ経由に移した。
繋ぐ先は環境変数 X_CDP（既定 http://127.0.0.1:9333）。窓は2種類ある:

  - Windows PC … @wnl_timetable でログイン済みのデバッグ用 Edge（クロストーク
    投稿と同じ窓）。居なければ隣の WeatherNewsCrosstalk/scripts/edge_up.py で起こす
  - NAS（DS220j）… Docker の chromedp/headless-shell（wnl-chrome）。cookie は
    /volume1/homes/ryo/wnl/chrome-data の profile に入れてある。起こし方・畳み方は
    環境変数 X_BROWSER_START / X_BROWSER_STOP のシェルコマンドで渡す

呼ぶ側は post() と pin() だけ見ればよい。ブラウザは最初の post() で起こし、
プロセス終了時（atexit）に、この回が起こした時に限り畳む。
"""

import atexit
import os
import re
import subprocess
import sys
from typing import Callable, Optional

CDP = os.getenv("X_CDP", "http://127.0.0.1:9333")
HANDLE = "wnl_timetable"
COMPOSE = "https://x.com/compose/post"
START_CMD = os.getenv("X_BROWSER_START")   # 例: sudo -n /usr/local/bin/docker start wnl-chrome
STOP_CMD = os.getenv("X_BROWSER_STOP")     # 例: sudo -n /usr/local/bin/docker stop -t 3 wnl-chrome

_log: Callable[[str], None] = print
_started_here = False


def set_logger(fn: Callable[[str], None]) -> None:
    global _log
    _log = fn


# ============================ ブラウザの起動・停止 ============================
def alive(timeout: float = 3) -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(CDP.rstrip("/") + "/json/version", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def _wait_alive(sec: int) -> bool:
    import time
    for _ in range(sec):
        if alive():
            return True
        time.sleep(1)
    return False


def ensure_browser() -> bool:
    """CDP の窓が居なければ起こす。Returns: この回が起こしたか（True なら後で畳む）。"""
    global _started_here
    if alive():
        return False
    if START_CMD:
        _log("ブラウザを起こします: " + START_CMD)
        subprocess.run(START_CMD, shell=True, check=False, timeout=60)
        if not _wait_alive(30):
            _log("ブラウザが上がりません")
            return False
        _started_here = True
        atexit.register(close_browser)
        return True
    # Windows PC: 隣のクロストーク側の edge_up.py に任せる（無い環境では何もしない）
    sib = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "WeatherNewsCrosstalk", "scripts")
    if not os.path.exists(os.path.join(sib, "edge_up.py")):
        return False
    sys.path.insert(0, sib)
    try:
        from edge_up import ensure_edge
        if ensure_edge(log=_log, headless=True):
            _started_here = True
            atexit.register(close_browser)
            return True
    except Exception as e:
        _log(f"Edge の起動確認に失敗（そのまま繋ぎに行く）: {str(e)[:120]}")
    return False


def close_browser() -> None:
    """ensure_browser が起こした窓を畳む（人が開いていた窓には使わない）。"""
    global _started_here
    if not _started_here:
        return
    _started_here = False
    try:
        if STOP_CMD:
            subprocess.run(STOP_CMD, shell=True, check=False, timeout=60)
            return
        from tabs import shutdown  # Windows PC（edge_up.py と同じ場所）
        shutdown(log=_log)
    except Exception as e:
        _log(f"ブラウザを畳めませんでした（続けます）: {str(e)[:120]}")


# ============================ 画面操作 ============================
# ★入力欄と投稿ボタンの目印★（2026-12-16）
# X の投稿画面から data-testid がほぼ消えた。入力欄は `div[data-testid=
# "tweetTextarea_0"]` から素の <textarea aria-label="いまどうしてる?"> に、投稿
# ボタンは `button[data-testid="tweetButton"]` から文字が「ポスト」だけの button
# になった。21:00〜22:20 の告知が5回続けて「入力欄が出ない」で落ちた。
# 投稿画面の裏にはホームの入力欄（同じ textarea・同じ「ポスト」ボタン）も
# 居るので、必ず窓（role=dialog）の中に絞る。古い形は控えに残す。
COMPOSE_BOX = ('[role="dialog"] textarea, '
               'div[data-testid="tweetTextarea_0"]')
SEND_TEXT = re.compile(r"^\s*(ポスト|ポストする|Post)\s*$")


def type_text(page, text: str) -> None:
    box = page.locator(COMPOSE_BOX).first
    # NAS（ARM）では投稿画面が描かれるまで 15〜20 秒かかるので長めに待つ
    box.wait_for(state="visible", timeout=60000)
    # ★入力欄はクリックしない。焦点を当てるだけ★（2026-12-18）
    # 投稿画面は出た後に同じ住所（compose/post）へもう一度移動する。その前に
    # click すると、Playwright がその移動の終わりを待って 60 秒で切れた
    # （21:20・21:40 の告知が落ちた。no_wait_after を付けても止まった）。
    # focus は移動を待たず、そのまま insert_text で全文が入り、投稿ボタンも
    # 押せるようになった（同日 NAS で確認）。2回目の移動で本文が消えても、
    # 下の照らし合わせで「合わない」と気づいて入れ直す。
    # ★本文は一度にまとめて入れ、押す前に中身を照らし合わせる★（2026-12-16）
    # 入力欄が素の textarea になった最初の回（23:00）、1文字ずつ打った本文が
    # 「08:00- 田辺真南葉」の行で切れたまま投稿され、固定までされた。NAS が重い間に
    # 打った分が落ちる。insert_text は IME の確定と同じ1回の入力で全文を送るので
    # 途中で欠けない（fill は値は入るが X が入力と受け取らず、投稿ボタンが押せる
    # ようにならなかった。同日 NAS で確認）。合わなければ
    # 入れ直し、それでも合わなければ投稿しない（切れた告知を出すより、落ちて
    # 20分後の回に回す方がよい）。
    # 末尾の空白1つ: 末尾がハッシュタグだと候補の吹き出しが出たままになり、投稿
    # ボタンが押せない。空白は X 側で落ちるので本文は変わらない。
    want = text + " "
    for attempt in range(3):
        if attempt:
            page.wait_for_timeout(3000)
            box.wait_for(state="visible", timeout=60000)
            box.focus(timeout=60000)
            page.keyboard.press("Control+A")
            page.keyboard.press("Delete")
        # 開いた直後は入力欄に焦点が無く、全文が入らない（0字）ことがあった
        box.focus(timeout=60000)
        page.keyboard.insert_text(text)
        # insert_text だけでは投稿ボタンが押せるようにならず、本物のキーを押すと
        # 押せるようになる。ページを開いた直後の1回目は空白キーでも足りないことが
        # あった（同日 NAS で5通り比べた）。押せるようになるまで「x を打って消す」
        # を繰り返す（中身は変わらない）。
        page.keyboard.type(" ")
        for _ in range(6):
            page.wait_for_timeout(1500)
            if _send_enabled(page):
                break
            page.keyboard.type("x")
            page.wait_for_timeout(500)
            page.keyboard.press("Backspace")
        got = _box_value(box)
        if got.strip() == text.strip():
            return
        _log(f"入力欄の中身が本文と合いません（{attempt + 1}回目・{len(got)}/{len(want)}字）")
    raise RuntimeError("入力欄に本文を入れられません（中身が合わないので投稿しません）")


def _send_enabled(page) -> bool:
    try:
        btn = page.locator('[role="dialog"] button', has_text=SEND_TEXT).last
        return bool(btn.count()) and btn.is_enabled(timeout=10000)
    except Exception:
        return False


def _box_value(box) -> str:
    """入力欄の中身。textarea は value、古い形（contenteditable の div）は文字。"""
    try:
        return box.input_value(timeout=30000)
    except Exception:
        return box.inner_text(timeout=30000)


def click_send(page, timeout_ms: int = 60000) -> bool:
    """投稿ボタンが**押せるようになるまで待ってから**押す。

    2026-09-26 21:00、本文は入ったのに「投稿ボタンを押せませんでした」で告知が
    落ちた。前はその場で `is_enabled()` を1回見るだけだったので、NAS（ARM）で
    ボタンが有効になるのが遅れた回は素通りして False を返していた。
    入力欄・「…」・ページを開く待ちと同じで、ここも描かれる・効くまで待つ。
    """
    waited = 0
    while waited < timeout_ms:
        cands = (
            lambda: page.locator('[role="dialog"] button', has_text=SEND_TEXT).last,
            lambda: page.locator('button[data-testid="tweetButton"]').first,
            lambda: page.locator('button[data-testid="tweetButtonInline"]').first,
        )
        for make in cands:
            try:
                btn = make()
                if btn.count() and btn.is_enabled():
                    btn.click(timeout=15000)
                    return True
            except Exception:
                continue
        page.wait_for_timeout(500)
        waited += 500
    _log("投稿ボタンが押せるようになりません")
    return False


def tweet_id_in(body: str) -> Optional[str]:
    """CreateTweet の返事から**投稿の** id を取る。投稿者（User）の rest_id は採らない。

    2026-09-21 21:31、正規表現で最初の rest_id を採って**投稿者の id**
    （1936975151951908864 = @wnl_timetable）を投稿の id として記録し、固定も
    その id に打って「成功」と出ていた（固定は前日のまま）。返事の中で rest_id は
    投稿者の方が先に来ることがある。JSON として辿るのが正。控えは
    conversation_id_str（新しい投稿では自分の id と同じで、User 側には無い）。
    """
    import json
    try:
        r = json.loads(body)["data"]["create_tweet"]["tweet_results"]["result"]
        if r.get("__typename") == "TweetWithVisibilityResults":
            r = r["tweet"]
        rid = r.get("rest_id") or (r.get("legacy") or {}).get("id_str")
        if rid and str(rid).isdigit():
            return str(rid)
    except Exception:
        pass
    m = re.search(r'"conversation_id_str"\s*:\s*"(\d{15,})"', body)
    return m.group(1) if m else None


def watch_create_tweet(page) -> dict:
    """投稿ボタンを押す前に仕掛ける。投稿の返事（CreateTweet の JSON）から id を拾う。

    画面を読まない。NAS（ARM）では投稿直後のトーストもプロフィールも重く、
    トースト 20秒＋プロフィール 90秒 待っても「id を探せません」→ 固定見送り が
    続いた（2026-09-18・09-20）。返事は投稿と同時に届くので、描画を待たずに取れる。
    描画に落ちるのは、この返事が読めなかった時だけ。
    """
    found: dict = {}

    def on_response(resp):
        if "id" in found or "CreateTweet" not in resp.url:
            return
        try:
            body = resp.text()
        except Exception:
            return
        tid = tweet_id_in(body)
        if tid:
            found["id"] = tid

    page.on("response", on_response)
    return found


def wait_status_id(page, found: dict, timeout_ms: int = 30000) -> Optional[str]:
    """`watch_create_tweet` の入れ物に id が入るまで待つ（0.5秒刻み）。"""
    waited = 0
    while waited < timeout_ms:
        if "id" in found:
            return found["id"]
        page.wait_for_timeout(500)
        waited += 500
    return found.get("id")


def find_status_id(page, marker: str) -> Optional[str]:
    """
    投稿直後のトーストの「表示」リンクから status id を取る。取れなければ
    プロフィールを開いて、本文に marker（日付行）を含む最新の投稿を探す。
    プロフィールの先頭は固定ポスト（前回の同じ日付の通知かもしれない）なので飛ばす。
    """
    try:
        a = page.locator('[data-testid="toast"] a[href*="/status/"]').first
        a.wait_for(state="visible", timeout=20000)
        m = re.search(r"/status/(\d+)", a.get_attribute("href") or "")
        if m:
            return m.group(1)
    except Exception:
        pass
    try:
        # NAS（ARM）では投稿直後のプロフィールが重く、goto の既定 30 秒で切れて
        # 「id を探せません」→ 固定見送り になった（2026-09-18 21:02）。投稿画面や
        # 「…」と同じく、描かれるまで長く待つ。
        page.goto(f"https://x.com/{HANDLE}", wait_until="domcontentloaded", timeout=90000)
        page.locator("article").first.wait_for(state="visible", timeout=90000)
        page.wait_for_timeout(3000)
        arts = page.locator("article")
        for i in range(min(arts.count(), 8)):
            art = arts.nth(i)
            body = art.inner_text() or ""
            if marker not in body or art.locator('[data-testid="socialContext"]').count():
                continue
            links = art.locator('a[href*="/status/"]')
            for j in range(links.count()):
                m = re.search(r"/status/(\d+)", links.nth(j).get_attribute("href") or "")
                if m:
                    return m.group(1)
    except Exception as e:
        _log(f"投稿の id を探せません: {str(e)[:100]}")
    return None


def pin_in_browser(page, status_id: str) -> bool:
    """投稿ページの「…」→「プロフィールに固定する」→ 確認。前の固定は自動で外れる。"""
    try:
        page.goto(f"https://x.com/{HANDLE}/status/{status_id}", wait_until="domcontentloaded")
        # NAS（ARM）では投稿ページの「…」が出るまで 40 秒かかる（2026-09-16 実測:
        # article 36.5秒 / caret 40.6秒）。5秒＋10秒の待ちでは毎回落ちていた。
        # 投稿画面（type_text）と同じく、描かれるまで長く待つ。
        caret = page.locator('article [data-testid="caret"]').first
        caret.wait_for(state="visible", timeout=90000)
        caret.click(timeout=10000)
        item = page.locator('[role="menuitem"]', has_text=re.compile("固定|Pin")).first
        item.wait_for(state="visible", timeout=15000)
        if re.search("固定を解除|Unpin", item.inner_text() or ""):
            _log("既に固定済み")
            return True
        item.click()
        page.locator('[data-testid="confirmationSheetConfirm"]').first.click(timeout=8000)
        page.wait_for_timeout(2000)
        _log(f"固定ポストに設定: {status_id}")
        return True
    except Exception as e:
        _log(f"固定ポスト設定に失敗（投稿は成功扱い）: {str(e)[:150]}")
        return False


# ============================ 入口 ============================
def marker_of(text: str) -> str:
    """本文から「2026年06月21日 WNL番組表」の行を取る（プロフィールで探す時の目印）。"""
    m = re.search(r"\d{4}年\d{2}月\d{2}日 WNL番組表", text)
    return m.group(0) if m else text.split("\n")[0]


def _open(p):
    try:
        browser = p.chromium.connect_over_cdp(CDP, timeout=20000)
    except Exception as e:
        _log(f"ブラウザ({CDP})に繋がりません: {str(e)[:100]}")
        return None, None
    ctx = browser.contexts[0] if browser.contexts else browser.new_context()
    page = ctx.new_page()
    # NAS（DS220j, ARM 1.4GHz）は x.com の描画が重く、1280 幅＋画像ありだと
    # 1コマ 1 秒（Playwright の「見えた」判定が 1 分待ち）。700 幅で脇の欄を消し、
    # 画像・動画を読まなければ 60fps に戻る（2026-09-16 実測: 入力欄まで 26 秒）。
    page.set_viewport_size({"width": int(os.getenv("X_VIEWPORT_W", "700")), "height": 900})
    # ★ページを開く待ちは、この窓の全部に一度で掛ける★（2026-09-21）
    # goto の既定 30 秒は NAS では足りない。9/18 はプロフィール、9/21 は投稿画面
    # そのものが 30 秒で切れて告知が2回落ちた。1か所ずつ timeout= を足すと
    # 漏れるので（実際 3か所のうち1か所ずつ順に踏んだ）、既定値をここで変える。
    page.set_default_navigation_timeout(120000)
    page.set_default_timeout(90000)
    page.route(re.compile(r"\.(png|jpe?g|gif|webp|mp4|m3u8|ts)(\?|$)|/video/|pbs\.twimg\.com|video\.twimg\.com"),
               lambda r: r.abort())
    return browser, page


def post(text: str, pin: bool = False) -> Optional[str]:
    """本文を投稿して status id を返す（取れなければ 'posted'、失敗は None）。"""
    from playwright.sync_api import sync_playwright
    ensure_browser()
    marker = marker_of(text)
    with sync_playwright() as p:
        _, page = _open(p)
        if page is None:
            return None
        try:
            page.goto(COMPOSE, wait_until="domcontentloaded")
            page.wait_for_timeout(6000)
            if "login" in page.url or "i/flow" in page.url or "mode=login" in page.url:
                _log("X にログインしていません")
                return None
            type_text(page, text)
            page.wait_for_timeout(1500)
            found = watch_create_tweet(page)          # 押す前に仕掛ける
            pushed = click_send(page)
            if not pushed:
                # ★押せなかったと見えても、投稿は成立していることがある★
                # （2026-09-26 21:00）。`click` がクリックを送った後の待ちで例外に
                # なると「押せなかった」と返るが、X 側は受け取っている。そのまま
                # 失敗にすると次の回が同じ本文を打ちに行き、X に重複で弾かれて
                # 「投稿しました: …/status/?」という嘘のログだけが残る。
                # **返事が来ていないことを確かめてから**失敗にする。
                _log("投稿ボタンを押せませんでした。返事が来ていないか確かめます")
                if not wait_status_id(page, found, timeout_ms=20000):
                    return None
            # id の取り方の順番は docs/NAS運用.md「投稿の id の取り方」。
            # ① 投稿の返事（描画を待たない）→ ② cookie 直送で一覧を読む（ブラウザで
            # ページを開かない）→ ③ ブラウザでプロフィールを開く（最後の手。NAS では重い）
            sid = wait_status_id(page, found)
            if sid:
                _log(f"投稿の返事から id を取りました: {sid}")
            else:
                sid = find_id_http(marker)
            if not sid:
                page.wait_for_timeout(3000)
                sid = find_status_id(page, marker)
            _log(f"投稿しました: https://x.com/{HANDLE}/status/{sid or '?'}")
            if pin and sid:
                pin_in_browser(page, sid)
            elif pin:
                _log("id が取れなかったので固定は見送り")
            return sid or "posted"
        finally:
            try:
                page.close()
            except Exception:
                pass


# ============================ 固定（ブラウザ無し） ============================
# X の web 版が固定に使っている GraphQL。ブラウザの通信を記録して取った
# （2026-09-16。前は v1.1 account/pin_tweet.json を OAuth1 で叩いていたが、
# web の cookie では 404 になる）。queryId は web 版の更新で変わりうる →
# 通らなければ下のブラウザの道に落ちる。
PIN_QUERY_ID = "VIHsNu89pK-kW35JpHq7Xw"
WEB_BEARER = ("AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs%3D"
              "1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA")   # web 版の公開 bearer（誰でも同じ）
COOKIES = os.getenv("X_COOKIES")            # Playwright 形式の cookie の JSON（NAS: .local/x_cookies.json）


def _web_cookies() -> Optional[dict]:
    """auth_token と ct0。無ければ None（→ ブラウザで固定する）。"""
    if not COOKIES or not os.path.exists(COOKIES):
        return None
    try:
        import json
        ck = json.load(open(COOKIES, encoding="utf-8"))
        c = {x["name"]: x["value"] for x in ck if "x.com" in (x.get("domain") or "")}
        if "auth_token" in c and "ct0" in c:
            return c
    except Exception as e:
        _log(f"cookie が読めません（ブラウザで固定します）: {str(e)[:80]}")
    return None


def _web_headers(c: dict) -> dict:
    """web 版と同じ見え方で GraphQL を叩くための見出し（固定と一覧の読みで共通）。"""
    return {"authorization": "Bearer " + WEB_BEARER, "x-csrf-token": c["ct0"],
            "cookie": f"auth_token={c['auth_token']}; ct0={c['ct0']}",
            "x-twitter-auth-type": "OAuth2Session", "x-twitter-active-user": "yes",
            "content-type": "application/json",
            "origin": "https://x.com", "referer": "https://x.com/",
            "user-agent": ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                           "(KHTML, like Gecko) Chrome/128.0 Safari/537.36")}


# 自分の投稿一覧（プロフィールの「ポスト」タブ）。2026-11-21 に web 版の通信から取った。
# queryId と features は web 版の更新で変わりうる → 通らなければブラウザの道に落ちる。
TIMELINE_QUERY_ID = "ZFKu1DFS63hgrkLzR3Hsdw"
MY_USER_ID = "1936975151951908864"           # @wnl_timetable
TIMELINE_FEATURES = {k: v for k, v in (
    kv.split("=") for kv in (
        "rweb_video_screen_enabled=0,rweb_cashtags_enabled=1,"
        "profile_label_improvements_pcf_label_in_post_enabled=1,"
        "responsive_web_profile_redirect_enabled=1,rweb_tipjar_consumption_enabled=0,"
        "verified_phone_label_enabled=0,creator_subscriptions_tweet_preview_api_enabled=1,"
        "responsive_web_graphql_timeline_navigation_enabled=1,premium_content_api_read_enabled=0,"
        "communities_web_enable_tweet_community_results_fetch=1,"
        "c9s_tweet_anatomy_moderator_badge_enabled=1,"
        "responsive_web_grok_analyze_button_fetch_trends_enabled=0,"
        "responsive_web_grok_analyze_post_followups_enabled=1,"
        "rweb_cashtags_composer_attachment_enabled=1,responsive_web_jetfuel_frame=1,"
        "rweb_sports_post_context_enabled=0,x_elections_post_context_enabled=1,"
        "responsive_web_grok_share_attachment_enabled=1,responsive_web_grok_annotations_enabled=1,"
        "articles_preview_enabled=1,responsive_web_edit_tweet_api_enabled=1,"
        "rweb_conversational_replies_downvote_enabled=0,"
        "graphql_is_translatable_rweb_tweet_is_translatable_enabled=1,"
        "view_counts_everywhere_api_enabled=1,longform_notetweets_consumption_enabled=1,"
        "responsive_web_twitter_article_tweet_consumption_enabled=1,"
        "content_disclosure_indicator_enabled=1,content_disclosure_ai_generated_indicator_enabled=1,"
        "responsive_web_grok_show_grok_translated_post=1,"
        "responsive_web_grok_analysis_button_from_backend=1,post_ctas_fetch_enabled=0,"
        "freedom_of_speech_not_reach_fetch_enabled=1,standardized_nudges_misinfo=1,"
        "tweet_with_visibility_results_prefer_gql_limited_actions_policy_enabled=1,"
        "longform_notetweets_rich_text_read_enabled=1,longform_notetweets_inline_media_enabled=0,"
        "responsive_web_nested_quote_preview_enabled=1,responsive_web_grok_image_annotation_enabled=1,"
        "responsive_web_grok_imagine_annotation_enabled=1,responsive_web_made_on_x_label_enabled=0,"
        "responsive_web_grok_community_note_auto_translation_is_enabled=1,"
        "responsive_web_enhance_cards_enabled=0").split(","))}
TIMELINE_FEATURES = {k: v == "1" for k, v in TIMELINE_FEATURES.items()}


def newest_id_with(body: str, marker: str) -> Optional[str]:
    """一覧の JSON から、本文に marker を含む投稿のうち id が一番大きいものを返す。

    固定ポスト（前日ぶん、または同じ日付の前の通知）も一覧に混ざる。id は新しいほど
    大きいので、一番大きいものが今の投稿。JSON の形が変わっても拾えるよう、
    `rest_id` と `full_text` を持つ所を木ごと辿る。
    """
    import json
    try:
        root = json.loads(body)
    except Exception:
        return None
    best = None
    stack = [root]
    while stack:
        x = stack.pop()
        if isinstance(x, dict):
            rid = x.get("rest_id")
            legacy = x.get("legacy")
            if (isinstance(rid, str) and rid.isdigit() and isinstance(legacy, dict)
                    and marker in (legacy.get("full_text") or "")):
                if best is None or int(rid) > int(best):
                    best = rid
            stack.extend(x.values())
        elif isinstance(x, list):
            stack.extend(x)
    return best


def find_id_http(marker: str, tries: int = 3, gap_sec: int = 5) -> Optional[str]:
    """cookie だけで自分の投稿一覧を読み、marker を含む一番新しい投稿の id を返す。

    ブラウザでプロフィールを開くと NAS では 90 秒でも開かないことがある（2026-11-20）。
    一覧の読みは 1〜2 秒。投稿直後は一覧に載るのが遅れうるので、間を空けて読み直す。
    """
    c = _web_cookies()
    if not c:
        return None
    import json
    import time
    import urllib.parse
    import urllib.request
    q = urllib.parse.urlencode({
        "variables": json.dumps({"userId": MY_USER_ID, "count": 20,
                                 "includePromotedContent": False, "withVoice": True},
                                separators=(",", ":")),
        "features": json.dumps(TIMELINE_FEATURES, separators=(",", ":")),
        "fieldToggles": json.dumps({"withArticlePlainText": False}, separators=(",", ":")),
    })
    url = f"https://x.com/i/api/graphql/{TIMELINE_QUERY_ID}/UserOriginalsTimeline?{q}"
    for i in range(tries):
        if i:
            time.sleep(gap_sec)
        try:
            req = urllib.request.Request(url, headers=_web_headers(c))
            with urllib.request.urlopen(req, timeout=20) as r:
                body = r.read().decode("utf-8", "replace")
        except Exception as e:
            _log(f"一覧から id を引けません（{i + 1}回目）: {str(e)[:120]}")
            continue
        sid = newest_id_with(body, marker)
        if sid:
            _log(f"一覧から id を引きました（cookie 直送）: {sid}")
            return sid
        _log(f"一覧に目印の投稿がまだありません（{i + 1}回目）")
    return None


def pin_http(status_id: str) -> bool:
    """cookie だけで固定する。ブラウザを起こさないので 1 秒で終わる（NAS で実測 200）。

    ブラウザ経由は NAS（ARM）で「…」が出るまで 40 秒＋Docker の起動が要る。
    固定は投稿と違って本文の入力が無いので、web 版と同じ要求を直に送れば足りる。
    """
    c = _web_cookies()
    if not c:
        return False
    import json
    import urllib.error
    import urllib.request
    body = json.dumps({"variables": {"tweet_id": status_id},
                       "queryId": PIN_QUERY_ID}).encode()
    req = urllib.request.Request(
        f"https://x.com/i/api/graphql/{PIN_QUERY_ID}/PinTweet", data=body, method="POST",
        headers=_web_headers(c))
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            msg = r.read().decode("utf-8", "replace")
        if "pinned successfully" in msg or '"pin_tweet"' in msg:
            _log(f"固定ポストに設定（cookie 直送）: {status_id}")
            return True
        _log(f"固定の返事が想定外（ブラウザで固定します）: {msg[:120]}")
    except urllib.error.HTTPError as e:
        _log(f"固定 HTTP {e.code}（ブラウザで固定します）: {e.read()[:120]!r}")
    except Exception as e:
        _log(f"固定に失敗（ブラウザで固定します）: {str(e)[:120]}")
    return False


def pin(status_id: str) -> bool:
    """既にある投稿を固定ポストにする。cookie 直送 → 駄目ならブラウザ。"""
    if not status_id or not status_id.isdigit():
        _log("id が無いので固定は見送り")
        return False
    if pin_http(status_id):
        return True
    from playwright.sync_api import sync_playwright
    ensure_browser()
    with sync_playwright() as p:
        _, page = _open(p)
        if page is None:
            return False
        try:
            return pin_in_browser(page, status_id)
        finally:
            try:
                page.close()
            except Exception:
                pass
