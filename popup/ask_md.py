"""ask_popup 창에 쓰는 작은 마크다운 → HTML 변환기 (외부 라이브러리 없음).

표, 제목, 목록(중첩), 인용, 코드 블록, 구분선, 굵게·기울임·취소선·인라인 코드·링크 글자를 다룬다.
창(WebBrowser, IE11 엔진)에서 채팅처럼 보이게 하려는 것이라 CommonMark를 다 따르지는 않는다.
"""
import base64
import html
import os
import re
import sys

_FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})\s*([\w+-]*)")
_HEAD = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
_HR = re.compile(r"^\s{0,3}([-*_])(\s*\1){2,}\s*$")
_LIST = re.compile(r"^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$")
_QUOTE = re.compile(r"^\s{0,3}>\s?(.*)$")
_SEP_CELL = re.compile(r"^\s*:?-{1,}:?\s*$")


def _cells(line):
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    out, cur, i = [], "", 0
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s) and s[i + 1] == "|":
            cur += "|"; i += 2; continue
        if s[i] == "|":
            out.append(cur.strip()); cur = ""
        else:
            cur += s[i]
        i += 1
    out.append(cur.strip())
    return out


def _is_sep(line):
    if "-" not in line or "|" not in line:
        return False
    c = _cells(line)
    return bool(c) and all(_SEP_CELL.match(x) for x in c)


# 눌러 열 수 있게 바꿀 글: 웹 주소, 드라이브 문자로 시작하는 파일 경로(끝의 문장부호는 뺌)
_END = r"(?=[.,;:!?)\]'\"]*(?:\s|$|<|&lt;|\x00))"
_URL = re.compile(r"https?://[^\s<>\"'`\x00]+?" + _END)
_BR = re.compile(r"<br\s*/?>", re.I)      # 표 한 칸 안에서 줄을 바꾸는 표시. 태그 가운데 이것만 받는다
_PATH = re.compile(r"(?<![\w/])[A-Za-z]:[\\/][^\s<>\"'`|*?\x00]+?" + _END)


def inline(t):
    """한 줄 안의 마크다운. 먼저 HTML을 이스케이프하고 코드 조각은 따로 보관한다."""
    keep = []

    def stash(s):
        keep.append(s)
        return f"\x00{len(keep) - 1}\x00"

    def link(target, inner):
        # 팝업 창에서 누르면 기본 브라우저·탐색기로 연다. 여는 곳은 ask_popup_wv.ps1 Open-Target
        tg = html.escape(html.unescape(target).strip(), quote=True)
        return stash('<a class="a" href="#" data-open="' + tg + '">' + inner + "</a>")

    def code(m):
        c = m.group(2).strip()
        h = "<code>" + html.escape(c) + "</code>"
        return link(c, h) if (_URL.fullmatch(c) or _PATH.fullmatch(c)) else stash(h)

    t = re.sub(r"(`+)(.+?)\1", code, t)
    t = "<br>".join(html.escape(x, quote=False) for x in _BR.split(t))
    t = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"[\1]", t)
    t = re.sub(r"\[([^\]]+)\]\(([^)\s]+)[^)]*\)", lambda m: link(m.group(2), m.group(1)), t)
    t = _URL.sub(lambda m: link(m.group(0), m.group(0)), t)
    t = _PATH.sub(lambda m: link(m.group(0), m.group(0)), t)
    t = re.sub(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"(?<![\w])__(?=\S)(.+?)(?<=\S)__(?![\w])", r"<b>\1</b>", t)
    t = re.sub(r"(?<!\*)\*(?=[^\s*])(.+?)(?<=[^\s*])\*(?!\*)", r"<i>\1</i>", t)
    t = re.sub(r"(?<![\w])_(?=\S)(.+?)(?<=\S)_(?![\w])", r"<i>\1</i>", t)
    t = re.sub(r"~~(?=\S)(.+?)(?<=\S)~~", r"<s>\1</s>", t)
    t = re.sub(r"\x00(\d+)\x00", lambda m: keep[int(m.group(1))], t)
    return t


def plain(t):
    """라벨처럼 HTML을 못 쓰는 곳: 마크다운 기호만 걷어낸다."""
    t = re.sub(r"(`+)(.+?)\1|" + _BR.pattern, lambda m: m.group(2) or " ", t, flags=re.I)
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", t)
    t = re.sub(r"(?<![\w])__(.+?)__(?![\w])", r"\1", t)
    t = re.sub(r"(?<!\*)\*(?=[^\s*])(.+?)(?<=[^\s*])\*(?!\*)", r"\1", t)
    t = re.sub(r"~~(.+?)~~", r"\1", t)
    return t


def has_blocks(t):
    """줄바꿈·표·목록·제목·코드 블록이 있어 라벨로는 모양이 안 나오는 글인지."""
    lines = t.strip().splitlines()
    if len(lines) > 1 or _BR.search(t):
        return True
    return bool(lines and (_HEAD.match(lines[0]) or _LIST.match(lines[0]) or _QUOTE.match(lines[0]) or _VISUAL.match(lines[0])))


def _render_list(items):
    """items: [(indent, ordered, start, text)] → 중첩 목록 HTML."""
    out, stack = [], []          # stack: (indent, tag)
    for ind, ordered, start, text in items:
        tag = "ol" if ordered else "ul"
        while stack and ind < stack[-1][0]:
            out.append(f"</li></{stack.pop()[1]}>")
        if stack and ind == stack[-1][0]:
            if stack[-1][1] != tag:
                out.append(f"</li></{stack.pop()[1]}>")
            else:
                out.append("</li>")
        if not stack or ind > stack[-1][0]:
            st = f' start="{start}"' if ordered and start != 1 else ""
            out.append(f"<{tag}{st}>")
            stack.append((ind, tag))
        out.append("<li>" + inline(text))
    while stack:
        out.append(f"</li></{stack.pop()[1]}>")
    return "".join(out)


_VISUAL = re.compile(r"^\s*::orca-visual\{(.*)\}\s*$")
# What can name a picture: a tag's attributes and the page's CSS. Comments and scripts are matched to be left alone.
_PART = re.compile(r"""<!--.*?(?:-->|\Z)|<(script|style)\b[^<>]*>.*?(?:</\1|\Z)|<([a-z][\w:-]*)(?![\w:-])(?:[^<>"']|"[^"]*"|'[^']*')*>""",
                   re.I | re.S)
_ATTR = re.compile(r"""(?<![^\s"'/])(([^\s"'<>/=]+)\s*=\s*)("[^"]*"|'[^']*'|[^\s"'>]+)""")
_CSS_URL = re.compile(r"""(url\(\s*)("[^"]*"|'[^']*'|&quot;[^"'()]*?&quot;|[^\s"'()]+)(?=\s*\))""", re.I)
_IMAGE_TYPES = {"png": "png", "jpg": "jpeg", "jpeg": "jpeg", "gif": "gif", "webp": "webp", "avif": "avif", "bmp": "bmp",
                "svg": "svg+xml"}
MAX_IMAGES = 8_000_000  # Bytes of pictures in one visual.
# A page with local pictures gets nothing from outside and runs no scripts, so it can't send a picture anywhere.
_LOCAL_ONLY = ("<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; img-src data:; "
               "style-src 'unsafe-inline'; font-src data:\">")


def _image_path(src, folder):
    """The picture file src names: beside the page, or by a full path on this computer. "" if there is none."""
    from urllib.parse import unquote, urlsplit
    from urllib.request import url2pathname
    if src.lower().startswith("file:"):
        try:
            url = urlsplit(src)
            names = [url2pathname(url.path)] if url.netloc in ("", "localhost") else []
        except (ValueError, OSError):  # Python 3.14 raises OSError for another computer's file.
            return ""
    else:
        bare = re.split(r"[?#]", src)[0]
        names = [src, bare, unquote(bare)]
    for name in names:
        if name.replace("\\", "/").startswith("//") or name.rpartition(".")[2].lower() not in _IMAGE_TYPES:
            continue  # A network share, or not a picture.
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            return path
    return ""


def _fill_images(doc, folder):
    """The page with the picture files it names put in it, as Orca does: the popup's frame can't open files.
    Gives the page and whether any was filled in. Raises OSError when they are too big together."""
    urls, size = {}, [0]

    def value(match):
        text = match.group(match.lastindex)
        quote = text[0] if text[0] in "\"'" else ""
        src = html.unescape(text).strip("\"' \t\r\n")  # In a style attribute the quotes can be &quot;.
        if src not in urls:
            path = _image_path(src, folder)
            if not path:
                return match.group(0)
            with open(path, "rb") as file:
                data = file.read(MAX_IMAGES + 1)
            kind = _IMAGE_TYPES[path.rpartition(".")[2].lower()]
            urls[src] = "data:image/" + kind + ";base64," + base64.b64encode(data).decode()
        size[0] += len(urls[src]) * 3 // 4
        if size[0] > MAX_IMAGES:
            raise OSError("The visual's pictures exceed the size limit")
        return match.group(1) + quote + urls[src] + quote

    def part(match):
        block, tag = (match.group(1) or "").lower(), (match.group(2) or "").lower()

        def attribute(found):
            name = found.group(2).lower()
            if name == "style":
                return found.group(1) + _CSS_URL.sub(value, found.group(3))
            if name in ("src", "poster", "background") or tag == "image" and name in ("href", "xlink:href"):
                return value(found)
            return found.group(0)

        if block == "style":
            return _CSS_URL.sub(value, match.group(0))
        return _ATTR.sub(attribute, match.group(0)) if tag else match.group(0)

    doc = _PART.sub(part, doc)
    return (_LOCAL_ONLY + doc, True) if urls else (doc, False)


def _visual(attrs, missing):
    """Orca 채팅의 ::orca-visual{file=... title=...} 그림을 팝업에도 보이게 iframe으로 넣는다.
    파일은 ORCA_CHAT_SCRATCH_DIR, 없으면 orca/chat-scratch/* 중 가장 최근 같은 이름에서 찾는다."""
    import glob
    a = dict(re.findall(r'(\w+)="([^"]*)"', attrs))
    name, title = os.path.basename(a.get("file", "")), a.get("title", "") or a.get("file", "Visual")
    path = ""
    d = os.environ.get("ORCA_CHAT_SCRATCH_DIR", "")
    if name and d and os.path.isfile(os.path.join(d, name)):
        path = os.path.join(d, name)
    elif name:
        if os.name == "nt":
            root = os.path.join(os.environ.get("APPDATA", ""), "orca", "chat-scratch")
        elif sys.platform == "darwin":
            root = os.path.join(os.environ.get("ORCA_USER_DATA_PATH") or
                                os.path.join(os.path.expanduser("~"), "Library", "Application Support", "orca"),
                                "chat-scratch")
        else:
            root = os.path.join(os.environ.get("ORCA_USER_DATA_PATH") or
                                os.path.join(os.environ.get("XDG_CONFIG_HOME") or
                                             os.path.join(os.path.expanduser("~"), ".config"), "orca"),
                                "chat-scratch")
        hits = glob.glob(os.path.join(root, "*", glob.escape(name)))
        if hits:
            path = max(hits, key=os.path.getmtime)
    cap = '<div class="vis-cap">' + html.escape(title) + "</div>"
    if path and name.lower().endswith(('.html', '.htm')):
        try:
            with open(path, encoding="utf-8", errors="replace") as file:
                doc = file.read(1_500_001)
            if len(doc) > 1_500_000:
                raise OSError('Visual exceeds size limit')
            doc, filled = _fill_images(doc, os.path.dirname(path))
            return ('<div class="vis">' + cap + '<iframe sandbox="' + ("" if filled else "allow-scripts") + '" srcdoc="'
                    + html.escape(doc, quote=True) + '"></iframe></div>')
        except OSError:
            pass
    return '<div class="vis">' + cap + '<div class="vis-miss">' + html.escape(missing) + '</div></div>'


def to_html(md, missing_visual="Open the visual in Orca."):
    lines = md.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out, para, i, n = [], [], 0, len(lines)

    def flush():
        if para:
            out.append("<p>" + "<br>".join(inline(x.strip()).removesuffix("<br>") for x in para) + "</p>")
            para.clear()

    while i < n:
        ln = lines[i]
        m = _FENCE.match(ln)
        if m:
            flush()
            fence, buf = m.group(1), []
            i += 1
            while i < n and not lines[i].strip().startswith(fence[0] * len(fence)):
                buf.append(lines[i]); i += 1
            i += 1
            out.append("<pre><code>" + html.escape("\n".join(buf)) + "</code></pre>")
            continue
        m = _VISUAL.match(ln)
        if m:
            flush(); out.append(_visual(m.group(1), missing_visual)); i += 1; continue
        if not ln.strip():
            flush(); i += 1; continue
        m = _HEAD.match(ln)
        if m:
            flush()
            lv = min(len(m.group(1)) + 1, 6)       # 창이 작아서 한 단계 낮춘다
            out.append(f"<h{lv}>{inline(m.group(2))}</h{lv}>")
            i += 1; continue
        if _HR.match(ln) and not (para and set(ln.strip()) == {"-"}):
            flush(); out.append("<hr>"); i += 1; continue
        if "|" in ln and i + 1 < n and _is_sep(lines[i + 1]):
            flush()
            head = _cells(ln)
            aligns = []
            for c in _cells(lines[i + 1]):
                c = c.strip()
                aligns.append("center" if c.startswith(":") and c.endswith(":") else
                              "right" if c.endswith(":") else "left")
            i += 2
            rows = []
            while i < n and lines[i].strip() and "|" in lines[i]:
                rows.append(_cells(lines[i])); i += 1
            k = len(head)

            def tr(cells, tag):
                cells = (cells + [""] * k)[:k]
                return "<tr>" + "".join(
                    f'<{tag} style="text-align:{aligns[j] if j < len(aligns) else "left"}">{inline(c)}</{tag}>'
                    for j, c in enumerate(cells)) + "</tr>"
            out.append("<table><thead>" + tr(head, "th") + "</thead><tbody>" +
                       "".join(tr(r, "td") for r in rows) + "</tbody></table>")
            continue
        if _QUOTE.match(ln):
            flush()
            buf = []
            while i < n and _QUOTE.match(lines[i]):
                buf.append(_QUOTE.match(lines[i]).group(1)); i += 1
            out.append("<blockquote>" + to_html("\n".join(buf), missing_visual) + "</blockquote>")
            continue
        m = _LIST.match(ln)
        if m:
            flush()
            items = []
            while i < n:
                m = _LIST.match(lines[i])
                if m:
                    mk = m.group(2)
                    ordered = mk[0].isdigit()
                    items.append([len(m.group(1).expandtabs(4)), ordered,
                                  int(mk[:-1]) if ordered else 1, m.group(3)])
                    i += 1
                elif lines[i].strip() and items and (lines[i].startswith((" ", "\t"))):
                    items[-1][3] += " " + lines[i].strip(); i += 1     # 이어지는 줄
                else:
                    break
            out.append(_render_list(items))
            continue
        para.append(ln)
        i += 1
    flush()
    return "".join(out)


CSS = """
html,body{margin:0;padding:0;background:%(bg)s;color:#f2f2f2;overflow-x:hidden}
body{font-family:'Pretendard','Malgun Gothic','맑은 고딕',sans-serif;font-size:%(fs)spx;line-height:1.6;
 padding:%(pad)s;word-wrap:break-word;overflow-wrap:break-word;}
p{margin:0 0 .6em}
h2,h3,h4,h5,h6{margin:.7em 0 .35em;line-height:1.35;color:#fff}
h2{font-size:1.25em}h3{font-size:1.12em}h4,h5,h6{font-size:1em}
body>*:first-child{margin-top:0}
ul,ol{margin:0 0 .6em;padding-left:1.5em}
li{margin:.15em 0}
li>ul,li>ol{margin:.15em 0 0}
b{color:#fff;font-weight:bold}
code{font-family:Consolas,'D2Coding','Pretendard','Malgun Gothic',monospace;font-size:.92em;
 background:#3a3a3a;color:#ffd23f;padding:.05em .35em;border-radius:.2em}
pre{background:#161616;border:1px solid #3a3a3a;padding:.6em .8em;margin:0 0 .7em;
 white-space:pre-wrap;word-wrap:break-word;border-radius:4px}
pre code{background:none;color:#e6e6e6;padding:0;font-size:.9em}
table{border-collapse:collapse;margin:0 0 .8em;max-width:100%%}
th,td{border:1px solid #4a4a4a;padding:.3em .6em;vertical-align:top}
th{background:#333;color:#fff;font-weight:bold}
tbody tr:nth-child(even) td{background:#2a2a2a}
blockquote{margin:0 0 .6em;padding:.1em 0 .1em .8em;border-left:3px solid #ffd23f;color:#cfcfcf}
hr{border:0;border-top:1px solid #444;margin:.8em 0}
.a{color:#8ab4ff;text-decoration:underline}
"""


def page(md, bg="#252525", font_px=16, pad=".6em .75em", bold=False, missing_visual="Open the visual in Orca."):
    """WebBrowser.DocumentText에 넣을 완성 페이지. IE11 모드로 띄우게 X-UA-Compatible을 둔다.
    font_px는 배율 100% 기준이다. 창(ask_popup_ui.ps1)이 meta fs를 읽어 화면 배율을 곱한 크기로 덮어쓴다
    (WebBrowser는 화면 배율을 따라가지 않는다). 다른 크기·여백은 전부 em이라 같이 커진다.
    bold: 질문 글처럼 맨 바깥 문단을 굵게."""
    extra = "body>p{font-weight:bold;color:#fff}" if bold else ""
    # IE11 has no srcdoc and draws a visual as an empty box over the text, so say where to see it instead.
    body = re.sub(r'<iframe sandbox="[^"]*" srcdoc="[^"]*"></iframe>',
                  lambda _: '<div class="vis-miss">' + html.escape(missing_visual) + "</div>", to_html(md, missing_visual))
    return ('<!DOCTYPE html><html><head><meta charset="utf-8">'
            '<meta http-equiv="X-UA-Compatible" content="IE=edge">'
            f'<meta name="fs" content="{font_px}">'
            "<style>" + CSS % {"bg": bg, "fs": font_px, "pad": pad} + extra + "</style></head>"
            "<body>" + body + "</body></html>")
