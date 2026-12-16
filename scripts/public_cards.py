"""公開一覧のHTMLのみを読む。画像・プレーヤー・個人詳細は取得しない。"""
import hashlib
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

VOID = set("area base br col embed hr img input link meta param source track wbr".split())
ASSET = re.compile(r"^/(?:uploads/(?:webp/)?girl-|uploads/(?:webp/)?news/|video/girl-)[^/?#]+", re.I)
AGE = re.compile(r"(?:たった今|[0-9０-９]+\s*(?:秒|分|時間|日|週間?|[ヶかカ]月|年)前)")
DATE = re.compile(r"20\d{2}[-/.]\d{1,2}[-/.]\d{1,2}[T ]\d\d?:\d\d(?::\d\d)?")
STATES = ("出勤終了", "待機中", "接客中", "予約満了", "出勤予定", "受付終了")
VERSION = "cards-1"


def fingerprint(value):
    return hashlib.sha256(value.encode()).hexdigest()[:20] if value else ""


def asset(attrs):
    for field in ("data-src", "src", "data-original", "poster", "srcset"):
        ref = (attrs.get(field) or "").strip()
        if not ref:
            continue
        path = urlsplit(ref.split()[0]).path
        if ASSET.match(path):
            # キャッシュ用クエリと WebP 代替を同じ「表示素材候補」にまとめる。
            return re.sub(r"\.(webp|jpe?g|png)$", "", path.replace("/webp/", "/"), flags=re.I)
    return ""


class Node:
    def __init__(self, tag, attrs, parent=None):
        self.tag, self.a, self.parent = tag, attrs, parent
        self.children, self.parts = [], []
        self.key = ""
        self.groups = set()
        self.img = asset(attrs) if tag in ("img", "source", "video") else ""

    def walk(self):
        yield self
        for child in self.children:
            yield from child.walk()

    def text(self):
        return " ".join(x for n in self.walk() for x in n.parts)


class PublicPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.root = self.ptr = Node("root", {})

    def handle_starttag(self, tag, attrs):
        node = Node(tag, {k: v or "" for k, v in attrs}, self.ptr)
        self.ptr.children.append(node)
        if tag not in VOID:
            self.ptr = node

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        p = self.ptr
        while p.parent and p.tag != tag:
            p = p.parent
        if p.parent:
            self.ptr = p.parent

    def handle_data(self, data):
        if self.ptr.tag not in ("script", "style", "noscript") and data.strip():
            self.ptr.parts.append(" ".join(data.split()))


def shop_card(nodes, shop):
    # 店舗トップの公開掲載状態。ページ外共通の画像は在籍写真として数えない。
    if not any(shop in n.a.get("href", "") and "/therapist/" in n.a.get("href", "") for n in nodes):
        return []
    keys = set()
    for n in nodes:
        if n.tag != "img":
            continue
        src = urlsplit(n.a.get("data-src") or n.a.get("src", "")).path
        if re.match(r"^/uploads/(?:webp/)?(?:shop-|shop/)", src):
            keys.add(fingerprint(src.replace("/webp/", "/")))
    return [dict(item_key=fingerprint(shop), position=1, image_keys="|".join(sorted(keys)),
                 display_time="", display_age="", schedule_label="")]


def parse_cards(page, html, shop):
    """返却順はDOMでの初出順。複数カードにまたがる領域の情報は割り当てない。"""
    doc = PublicPage()
    doc.feed(html)
    doc.close()
    nodes = list(doc.root.walk())
    if page == "shop":
        return shop_card(nodes, shop)
    targets = []
    for n in nodes:
        if page == "therapist":
            key = n.a.get("data-code", "")
            style = n.a.get("class", "") + " " + n.a.get("data-ctype", "")
            if not key.isdecimal() or "schedule-cc" in style:
                continue
            if "therapist-cc" not in style and not any(
                    c.img.startswith("/uploads/girl-") for c in n.walk()):
                continue
        elif page == "video" and n.img.startswith("/video/girl-"):
            key = n.img
        elif page == "news" and n.img.startswith("/uploads/news/"):
            key = n.img
        else:
            continue
        n.key = key
        targets.append(n)
        p = n
        while p is not None:
            p.groups.add(key)
            p = p.parent

    result = {}
    for node in targets:
        key = fingerprint(shop + ":" + node.key)
        if key in result:
            continue
        p = node
        while p.parent and p.parent.tag not in ("root", "body", "html", "main") and len(p.parent.groups) == 1:
            if p.tag in ("li", "article"):
                break
            p = p.parent
        group = list(p.walk())
        label = p.text() if len(targets) > 1 or p.tag in ("article", "li", "a") else ""
        # 動画・ニュースの横に人物アイコンがあっても、そのカードの画像に数えない。
        images = ([node.img] if page in ("video", "news") else
                  sorted({n.img for n in group if n.img.startswith("/uploads/girl-")}))
        times = [n.a.get("datetime", "") for n in group if n.tag == "time"]
        stamp = DATE.search(" ".join(times) + " " + label)
        age = AGE.search(label)
        status = next((s for s in STATES if s in label), "") if page == "therapist" else ""
        result[key] = dict(position=len(result)+1, item_key=key,
                           image_keys="|".join(fingerprint(i) for i in images),
                           display_time=stamp.group() if stamp else "",
                           display_age=age.group() if age else "", schedule_label=status)
    return list(result.values())
