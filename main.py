
import requests
import re
import json
import html
import time
import xml.etree.ElementTree as ET

from bs4 import BeautifulSoup
from datetime import datetime, timezone
from email.utils import format_datetime
from urllib.parse import urljoin

SOURCE_URL = (
    "https://topics.smt.docomo.ne.jp/latestnews/keywords/"
    "83005898a37d7d68cfa12e52a094f4f636a6b6d2a896d47c0fadc6ba31631587"
)

FEED_FILE = "feed.xml"
MAX_ITEMS = 60

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
    ),
    "Accept-Language": "ja,en-US;q=0.9,en;q=0.8"
}

session = requests.Session()
session.headers.update(HEADERS)


def get_soup(url):
    for attempt in range(3):
        try:
            r = session.get(url, timeout=30)
            r.raise_for_status()
            r.encoding = r.apparent_encoding or "utf-8"
            return BeautifulSoup(r.text, "html.parser")
        except Exception as e:
            print(f"读取失败 {attempt + 1}/3: {e}")
            time.sleep(3)
    return None


def clean_text(value):
    if not value:
        return ""
    value = html.unescape(str(value))
    return re.sub(r"\s+", " ", value).strip()


def get_meta(soup, *names):
    for name in names:
        tag = (
            soup.find("meta", attrs={"property": name})
            or soup.find("meta", attrs={"name": name})
        )
        if tag and tag.get("content"):
            return clean_text(tag["content"])
    return ""


def extract_jsonld(soup):
    results = []

    for tag in soup.find_all(
        "script", type="application/ld+json"
    ):
        try:
            data = json.loads(tag.string or tag.get_text())
            if isinstance(data, list):
                results.extend(data)
            elif isinstance(data, dict):
                results.append(data)
        except Exception:
            continue

    return results


def find_article_links(soup):
    links = {}

    for a in soup.find_all("a", href=True):
        href = urljoin(SOURCE_URL, a["href"])
        title = clean_text(a.get_text(" ", strip=True))

        if not title:
            continue

        if not re.search(
            r"/article/|/news/",
            href
        ):
            continue

        if "topics.smt.docomo.ne.jp" not in href:
            continue

        if href not in links:
            links[href] = title

    # 同时检查 JSON-LD 中的文章链接
    for data in extract_jsonld(soup):
        if data.get("@type") in (
            "NewsArticle", "Article"
        ):
            url = data.get("url")
            title = clean_text(data.get("headline", ""))

            if url and title:
                links[urljoin(SOURCE_URL, url)] = title

    return links


def extract_article(url, fallback_title):
    soup = get_soup(url)

    if soup is None:
        return None

    title = (
        get_meta(soup, "og:title", "twitter:title")
        or clean_text(
            soup.find("h1").get_text(" ", strip=True)
            if soup.find("h1") else ""
        )
        or fallback_title
    )

    description = get_meta(
        soup,
        "og:description",
        "description",
        "twitter:description"
    )

    published = (
        get_meta(
            soup,
            "article:published_time",
            "date",
            "pubdate"
        )
    )

    body_parts = []

    for selector in [
        "article",
        "[itemprop='articleBody']",
        "main"
    ]:
        node = soup.select_one(selector)
        if node:
            for tag in node.select(
                "script,style,nav,footer,header"
            ):
                tag.decompose()

            text = clean_text(node.get_text(" ", strip=True))
            if len(text) > 100:
                body_parts.append(text)
                break

    body = body_parts[0] if body_parts else ""

    # 优先使用网页原有摘要
    if not description and body:
        description = summarize(body)

    if not description:
        description = title

    # JSON-LD 补充发布时间和摘要
    for data in extract_jsonld(soup):
        if data.get("@type") in (
            "NewsArticle", "Article"
        ):
            published = published or data.get(
                "datePublished", ""
            )
            description = (
                get_meta(soup, "og:description")
                or clean_text(data.get("description", ""))
                or description
            )
            break

    return {
        "title": title,
        "url": url,
        "description": description,
        "published": published
    }


def summarize(text):
    text = clean_text(text)

    if not text:
        return ""

    # 按日文句子分割，尽量概括多个主要信息点
    sentences = re.split(
        r"(?<=[。！？])\s*",
        text
    )

    selected = []

    for sentence in sentences:
        sentence = sentence.strip()
        if len(sentence) < 15:
            continue

        selected.append(sentence)

        if len("".join(selected)) >= 350:
            break

    result = "".join(selected)

    if not result:
        result = text[:350]

    if len(result) > 500:
        result = result[:500] + "…"

    return result


def parse_date(value):
    if not value:
        return datetime.now(timezone.utc)

    try:
        from dateutil.parser import parse
        dt = parse(value)

        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)

        return dt.astimezone(timezone.utc)
    except Exception:
        return datetime.now(timezone.utc)


def build_feed(items, feed_title):
    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")

    ET.SubElement(channel, "title").text = feed_title
    ET.SubElement(channel, "link").text = SOURCE_URL
    ET.SubElement(channel, "description").text = (
        "NTT Docomo dメニュー 指定キーワードニュース"
    )
    ET.SubElement(channel, "language").text = "ja"
    ET.SubElement(channel, "lastBuildDate").text = (
        format_datetime(datetime.now(timezone.utc))
    )

    for data in items:
        item = ET.SubElement(channel, "item")

        ET.SubElement(item, "title").text = data["title"]
        ET.SubElement(item, "link").text = data["url"]
        ET.SubElement(item, "guid", isPermaLink="true").text = (
            data["url"]
        )
        ET.SubElement(item, "description").text = (
            data["description"]
        )
        ET.SubElement(item, "pubDate").text = (
            format_datetime(parse_date(data["published"]))
        )

    ET.indent(rss, space="  ")

    ET.ElementTree(rss).write(
        FEED_FILE,
        encoding="utf-8",
        xml_declaration=True
    )


def main():
    print("=" * 55)
    print("NTT Docomo Keyword RSS")
    print("=" * 55)

    soup = get_soup(SOURCE_URL)

    if soup is None:
        raise RuntimeError("关键词新闻页面无法访问")

    page_title = (
        get_meta(soup, "og:title")
        or (
            clean_text(soup.title.get_text())
            if soup.title else "Docomo Keyword News"
        )
    )

    print("栏目:", page_title)

    links = find_article_links(soup)

    print("发现文章链接:", len(links))

    if not links:
        print("页面标题:", page_title)
        print("页面部分文本:", soup.get_text(" ", strip=True)[:1500])
        raise RuntimeError(
            "没有识别到新闻文章链接，可能需要调整页面接口解析"
        )

    items = []

    for index, (url, title) in enumerate(
        list(links.items())[:MAX_ITEMS], 1
    ):
        print(f"[{index}/{min(len(links), MAX_ITEMS)}] {title}")

        try:
            article = extract_article(url, title)

            if article:
                items.append(article)

        except Exception as e:
            print("文章处理失败:", e)

        time.sleep(0.3)

    if not items:
        raise RuntimeError("没有成功提取任何新闻")

    build_feed(items, page_title)

    print("=" * 55)
    print("RSS生成成功")
    print("成功新闻数量:", len(items))
    print("输出文件:", FEED_FILE)


if __name__ == "__main__":
    main()
