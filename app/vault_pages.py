import html
import json
import os
import re
import urllib.parse

from vault import read_text

VAULT_CSP = "sandbox allow-scripts allow-forms allow-popups allow-popups-to-escape-sandbox allow-modals"


def frontmatter(text):
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    meta = {}
    for line in text[3:end].splitlines():
        key, sep, value = line.partition(":")
        if sep and not line.startswith(" "):
            meta[key.strip()] = value.strip()
    return meta


def html_title(path):
    m = re.search(r"<title>(.*?)</title>", read_text(path, 4096), re.S | re.I)
    return html.unescape(re.sub(r"\s+", " ", m.group(1)).strip()) if m else os.path.basename(path)


def listing(folder, exts):
    try:
        names = sorted(n for n in os.listdir(folder) if not n.startswith(".") and n.endswith(exts))
    except OSError:
        return []
    return names


def local_topic(vault, topic):
    """Facts computed from the topic folder, so counts can never drift from disk."""
    base = os.path.join(vault.root, topic["path"])
    rel = topic["path"]

    def item(sub, name):
        path = os.path.join(base, sub, name)
        return {"file": name, "title": html_title(path), "href": "/vault/%s/%s/%s" % (rel, sub, name)}

    probes = listing(os.path.join(base, "probes"), ".md")
    probes_done = 0
    for name in probes:
        status = frontmatter(read_text(os.path.join(base, "probes", name), 2048)).get("status", "open")
        if not status.startswith("open"):
            probes_done += 1
    glossary = read_text(os.path.join(base, "GLOSSARY.md"))
    return {
        "stats": {
            "lessons": len(listing(os.path.join(base, "lessons"), ".html")),
            "probes_done": probes_done,
            "probes_total": len(probes),
            "records": len(listing(os.path.join(base, "learning-records"), ".md")),
            "glossary": len(re.findall(r"^\*\*[^*\n]+\*\*:\s*$", glossary, re.M)),
        },
        "library": {
            "lessons": [item("lessons", n) for n in listing(os.path.join(base, "lessons"), ".html")],
            "reference": [item("reference", n) for n in listing(os.path.join(base, "reference"), ".html")],
        },
    }


def linked_topic(vault, link):
    """Read-only facts about a topic that lives outside this vault (e.g. an older course folder)."""
    root = link["root"]
    mission = read_text(os.path.join(root, "MISSION.md"))
    title = link.get("title")
    if not title:
        m = re.search(r"^#\s+(.+)$", mission, re.M)
        title = re.sub(r"^Mission:\s*", "", m.group(1)).strip() if m else os.path.basename(root)
    blurb = ""
    why = re.search(r"^##\s+Why\s*\n+(.+?)(?:\n\s*\n|\n##)", mission, re.S | re.M)
    if why:
        blurb = re.sub(r"\s+", " ", why.group(1)).strip()
        blurb = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", blurb)
        if len(blurb) > 240:
            blurb = blurb[:237].rsplit(" ", 1)[0] + "…"
    lessons = listing(os.path.join(root, "lessons"), (".html", ".md"))
    read = 0
    if link.get("read_state"):
        try:
            state = json.loads(read_text(link["read_state"]) or "{}")
            prefix = os.path.basename(root) + "/lessons/"
            read = sum(1 for k in state if k.startswith(prefix))
        except ValueError:
            pass
    return {
        "id": link["id"], "title": title, "blurb": blurb, "url": link["url"],
        "color": link.get("color"), "exists": os.path.isdir(root),
        "lessons": len(lessons), "read": min(read, len(lessons)),
        "records": len(listing(os.path.join(root, "learning-records"), ".md")),
    }


def with_back_bar(page, task):
    if not task:
        return page
    links = '<a href="/" target="_top">← Dashboard</a>'
    if "submit" in task:
        links += ' <a href="/#submit=%s" target="_top">Submit answers →</a>' % urllib.parse.quote(task["id"], safe="")
    snippet = ('<style>body{padding-bottom:48px}nav[data-edu-back]{font-family:system-ui,sans-serif;'
               "position:fixed;bottom:0;left:0;right:0;background:#ffffff;color:#1a1a1a;"
               "border-top:1px solid #d0d0d0;padding:8px 16px;font-size:14px;z-index:2147483647}"
               "nav[data-edu-back] a{color:#1a1a1a;text-decoration:underline}</style>"
               '<nav data-edu-back>' + links + "</nav>").encode("utf-8")
    i = page.lower().rfind(b"</body>")
    return page[:i] + snippet + page[i:] if i >= 0 else page + snippet


EXPLAIN_TEMPLATE = (
    '<script data-edu-explain data-task="%s" data-topic="%s">(function(){'
    'if(window.parent===window)return;'
    'var button=null,box=null,pending=null,chosen=null;'
    'function trimmed(t){return (t||"").replace(/\\s+/g," ").trim()}'
    'function holds(el,node){return !!(el&&node&&el.contains(node))}'
    'function dropButton(){if(button){button.remove();button=null}}'
    'function dropBox(){if(box){box.remove();box=null}'
    'if(pending){window.removeEventListener("message",pending);pending=null}}'
    'function blockOf(node){var el=node&&node.nodeType===1?node:(node&&node.parentElement);'
    'while(el&&el!==document.body){if(/^(P|LI|PRE|BLOCKQUOTE|TABLE|H1|H2|H3|H4|H5|H6)$/.test(el.tagName))return el;'
    'el=el.parentElement}return null}'
    'function refused(node){var el=node&&node.nodeType===1?node:(node&&node.parentElement);'
    'return !!(el&&el.closest&&el.closest(".quiz,[data-edu-explain-box]"))}'
    'function placeButton(range,text){dropButton();var rect=range.getBoundingClientRect();'
    'if(!rect||(!rect.width&&!rect.height))return;'
    'var b=document.createElement("button");b.type="button";b.textContent="Explain";'
    'b.setAttribute("data-edu-explain-btn","1");'
    'b.style.cssText="position:fixed;z-index:2147483646;font:14px system-ui,-apple-system,\'Segoe UI\',sans-serif;'
    'padding:4px 10px;border:1px solid #b8b2a6;border-radius:8px;background:#ffffff;color:#1c1917;cursor:pointer;'
    'box-shadow:0 2px 6px rgba(0,0,0,.12)";'
    'var top=rect.bottom+6,left=rect.left;'
    'if(top+34>window.innerHeight)top=Math.max(6,rect.top-34);'
    'left=Math.max(6,Math.min(left,window.innerWidth-96));'
    'b.style.top=top+"px";b.style.left=left+"px";'
    'b.addEventListener("mousedown",function(e){e.preventDefault()});'
    'b.addEventListener("click",function(e){e.preventDefault();open(chosen)});'
    'document.body.appendChild(b);button=b}'
    'function boxAfter(block,text){dropBox();'
    'var wrap=document.createElement("div");wrap.setAttribute("data-edu-explain-box","1");'
    'wrap.style.cssText="margin:10px 0 18px;padding:12px 14px;border:1px solid #b8b2a6;border-radius:10px;'
    'background:#ffffff;color:#1c1917;font:15px/1.55 system-ui,-apple-system,\'Segoe UI\',sans-serif";'
    'var head=document.createElement("div");'
    'head.style.cssText="display:flex;gap:10px;align-items:flex-start;justify-content:space-between";'
    'var quote=document.createElement("p");quote.style.cssText="margin:0;color:#57534e;font-style:italic";'
    'quote.textContent="\\u201c"+text+"\\u201d";'
    'var close=document.createElement("button");close.type="button";close.textContent="Close";'
    'close.setAttribute("data-edu-explain-close","1");'
    'close.style.cssText="font:14px system-ui,sans-serif;padding:2px 9px;border:1px solid #b8b2a6;border-radius:7px;'
    'background:#ffffff;color:#1c1917;cursor:pointer;flex:none";'
    'head.appendChild(quote);head.appendChild(close);'
    'var body=document.createElement("p");body.style.cssText="margin:10px 0 0";'
    'body.textContent="Explaining\\u2026";wrap.appendChild(head);wrap.appendChild(body);'
    'if(block&&block.parentNode){block.parentNode.insertBefore(wrap,block.nextSibling)}else{document.body.appendChild(wrap)}'
    'box=wrap;close.addEventListener("click",dropBox);return body}'
    'function open(sel){if(!sel||!sel.text)return;dropButton();var out=boxAfter(sel.block,sel.text);'
    'function show(d){if(!box)return;'
    'if(d&&typeof d.text==="string"&&d.text){out.textContent=d.text}'
    'else{out.textContent=(d&&typeof d.error==="string"&&d.error)?d.error:"Explain did not work. Try again."}}'
    'function reply(e){if(e.source!==window.parent)return;var d=e.data;'
    'if(!d||d.type!=="edu-explain-result")return;'
    'window.removeEventListener("message",reply);pending=null;show(d)}'
    'window.addEventListener("message",reply);pending=reply;'
    'try{parent.postMessage({type:"edu-explain",selection:sel.text},"*")}'
    'catch(err){window.removeEventListener("message",reply);pending=null;show({error:"Explain did not work. Try again."})}}'
    'function fromSelection(){var sel=window.getSelection();'
    'if(!sel||sel.rangeCount===0||sel.isCollapsed)return null;'
    'var range=sel.getRangeAt(0);if(refused(range.startContainer))return null;'
    'var text=trimmed(sel.toString());if(text.length<2||text.length>1000)return null;'
    'return {text:text,block:blockOf(range.startContainer),range:range}}'
    'function refresh(){var found=fromSelection();chosen=found;if(!found){dropButton();return}'
    'placeButton(found.range,found.text)}'
    'document.addEventListener("mouseup",function(e){'
    'if(holds(button,e.target)||holds(box,e.target))return;setTimeout(refresh,0)});'
    'document.addEventListener("keyup",function(e){if(e.shiftKey||e.key==="Shift")setTimeout(refresh,0)});'
    'document.addEventListener("keydown",function(e){if(e.key==="Escape"){dropButton();dropBox()}});'
    'document.addEventListener("mousedown",function(e){'
    'if(holds(button,e.target)||holds(box,e.target))return;dropButton()});'
    '})()</script>'
)


def with_explain(page, task_id, topic):
    if not task_id:
        return page
    script = (EXPLAIN_TEMPLATE % (html.escape(str(task_id), True),
                                  html.escape(str(topic or ""), True))).encode("utf-8")
    i = page.lower().rfind(b"</body>")
    return page[:i] + script + page[i:] if i >= 0 else page + script


MD_PAGE_CSS = (
    "body{margin:0;background:#f8f7f4;color:#1c1917;"
    'font-family:"Inter","Segoe UI",system-ui,-apple-system,sans-serif;'
    "font-size:1rem;line-height:1.6;-webkit-font-smoothing:antialiased}"
    ".wrap{max-width:72ch;margin:0 auto;padding:48px 24px 64px}"
    "h1,h2,h3{margin:1.6em 0 .6em;color:#1c1917;font-weight:600;line-height:1.2;letter-spacing:-.01em;"
    'font-family:"Iowan Old Style","Palatino Linotype",Palatino,Georgia,serif}'
    "h1{font-size:2rem}h2{font-size:1.5rem}h3{font-size:1.25rem}"
    "p{margin:0 0 1rem}"
    "a{color:#2563eb;text-decoration:none}a:hover{text-decoration:underline}"
    'code{font-family:ui-monospace,"SFMono-Regular","Cascadia Code",Menlo,monospace;'
    "font-size:.92em;background:#f2f0eb;padding:.1em .35em;border-radius:6px}"
    "pre{overflow-x:auto;margin:0 0 1rem;padding:1rem;border-radius:9px;background:#f2f0eb;"
    'font-family:ui-monospace,"SFMono-Regular","Cascadia Code",Menlo,monospace;'
    "font-size:.875rem;line-height:1.6}"
    "pre code{background:none;padding:0;font-size:inherit}"
    "ul,ol{margin:0 0 1rem;padding-left:1.4em}li{margin:.25em 0}"
)


HEIGHT_REPORT = (b"<script>(function(){var r=document.documentElement;function s(){parent.postMessage("
                 b"{edu4selfHeight:r.scrollHeight},'*')}new ResizeObserver(s).observe(r);addEventListener('load',s);s()})()</script>")


def with_height_report(page):
    i = page.rfind(b"</body>")
    return page[:i] + HEIGHT_REPORT + page[i:] if i >= 0 else page + HEIGHT_REPORT


def md_page(text, name=""):
    m = re.match(r"\A---\r?\n.*?\r?\n---\r?\n?", text, re.S)
    if m:
        text = text[m.end():]

    def inline(s):
        s = html.escape(s)
        s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
        return re.sub(r"`([^`]+)`", r"<code>\1</code>", s)

    out, para, items, kind = [], [], [], None
    title = ""
    in_fence = False
    fence = []

    def flush():
        nonlocal para, items, kind
        if para:
            out.append("<p>" + " ".join(para) + "</p>")
        if items:
            tag = "ol" if kind == "ol" else "ul"
            out.append("<%s>%s</%s>" % (tag, "".join(items), tag))
        para, items, kind = [], [], None

    for line in text.splitlines():
        if line.startswith("```"):
            if in_fence:
                out.append("<pre><code>" + "\n".join(fence) + "</code></pre>")
                fence = []
            else:
                flush()
            in_fence = not in_fence
            continue
        if in_fence:
            fence.append(html.escape(line))
            continue
        line = line.strip()
        if not line:
            flush()
            continue
        hm = re.match(r"^(#{1,3})\s+(.*)$", line)
        if hm:
            flush()
            level = len(hm.group(1))
            if level == 1 and not title:
                title = html.escape(hm.group(2))
            out.append("<h%d>%s</h%d>" % (level, inline(hm.group(2)), level))
            continue
        om = re.match(r"^\d+\.\s+(.*)$", line)
        if om:
            if kind != "ol":
                flush()
                kind = "ol"
            items.append("<li>" + inline(om.group(1)) + "</li>")
            continue
        um = re.match(r"^[-*]\s+(.*)$", line)
        if um:
            if kind != "ul":
                flush()
                kind = "ul"
            items.append("<li>" + inline(um.group(1)) + "</li>")
            continue
        if kind:
            flush()
        para.append(inline(line))
    if in_fence and fence:
        out.append("<pre><code>" + "\n".join(fence) + "</code></pre>")
    flush()
    page = ('<!doctype html><html><head><meta charset="utf-8"><title>' + (title or html.escape(name) or "Markdown") +
            "</title><style>" + MD_PAGE_CSS + '</style></head><body><div class="wrap">' +
            "".join(out) + "</div></body></html>")
    return page.encode("utf-8")


QUIZ_SHUFFLE = (b'<script data-edu-shuffle>document.addEventListener("DOMContentLoaded",function(){'
                b'[].forEach.call(document.querySelectorAll(".quiz:not([data-fixed])"),function(q){'
                b'var o=[].slice.call(q.querySelectorAll("button.opt"));if(o.length<2)return;'
                b'var s=o.map(function(b){var m=document.createComment("");b.parentNode.insertBefore(m,b);return m});'
                b'for(var i=o.length-1;i>0;i--){var j=Math.floor(Math.random()*(i+1)),t=o[i];o[i]=o[j];o[j]=t}'
                b's.forEach(function(m,k){m.parentNode.replaceChild(o[k],m)})})})</script>')


def with_quiz_shuffle(page):
    i = page.lower().find(b"</head>")
    return page[:i] + QUIZ_SHUFFLE + page[i:] if i >= 0 else QUIZ_SHUFFLE + page


_STEP_TRACE_ASSETS = None


def _step_trace_assets():
    global _STEP_TRACE_ASSETS
    if _STEP_TRACE_ASSETS is None:
        base = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(base, "step_trace.css"), encoding="utf-8") as fh:
            css = fh.read()
        with open(os.path.join(base, "step_trace.js"), encoding="utf-8") as fh:
            js = fh.read()
        _STEP_TRACE_ASSETS = ('<style data-edu-step-trace>' + css + "</style>",
                              '<script data-edu-step-trace>' + js + "</script>")
    return _STEP_TRACE_ASSETS


def with_traces(page):
    import step_trace as step_trace_module
    text = page.decode("utf-8", "surrogateescape")
    items = step_trace_module.page_traces(text)
    if not items:
        return page
    for _index, start, end, trace, problems in reversed(items):
        if start is None or end is None:
            continue
        value = {"error": problems}
        if trace is not None:
            try:
                value = step_trace_module.compile_ops(trace)
            except ValueError:
                value = {"error": problems or ["Trace: it could not be compiled"]}
        text = text[:start] + step_trace_module.dumps(value) + text[end:]
    style, script = _step_trace_assets()
    injection = (style + script).encode("utf-8")
    i = text.lower().find("</head>")
    if i >= 0:
        text = text[:i] + injection.decode("utf-8") + text[i:]
    else:
        text = injection.decode("utf-8") + text
    return text.encode("utf-8", "surrogateescape")
