# src/agentic/language_tutor/tools/scraping.py
import os
import re
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

from .file_management import save_markdown_document, _get_unified_references_path


def get_raw_html(url: str) -> str:
    """Fetches text payload streams out of external network web links, strictly decoded in UTF-8."""
    headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
    response = requests.get(url, headers=headers, timeout=10)
    response.raise_for_status()
    response.encoding = 'utf-8'
    return response.text


def extract_audio_url(html_content: str, base_url: str) -> str | None:
    """Scans HTML <audio>, <source>, and direct .mp3/.m4a anchor links for downloadable audio."""
    soup = BeautifulSoup(html_content, 'html.parser')

    audio_tag = soup.find('audio')
    if audio_tag:
        if audio_tag.get('src'):
            return urljoin(base_url, audio_tag['src'])
        source_tag = audio_tag.find('source')
        if source_tag and source_tag.get('src'):
            return urljoin(base_url, source_tag['src'])

    for link in soup.find_all('a', href=True):
        href = link['href']
        if re.search(r'\.(mp3|m4a|wav|ogg)(\?.*)?$', href, re.IGNORECASE):
            return urljoin(base_url, href)

    mp3_match = re.search(r'https?://[^\s"\'<>]+\.(?:mp3|m4a)(?:\?[^\s"\'<>]*)?', html_content, re.IGNORECASE)
    if mp3_match:
        return mp3_match.group(0)

    return None


def download_audio_asset(audio_url: str, filename: str, category_path: str) -> str:
    """Downloads an audio file into references/audio/<language>/ and returns its normalized path."""
    ref_dir_path = _get_unified_references_path()
    clean_category = category_path.replace('\\', '/').strip('/')
    base_name, _ = os.path.splitext(filename)
    ext = os.path.splitext(audio_url.split('?').at(0) if hasattr(audio_url.split('?'), 'at') else audio_url.split('?')[0])[1] or '.mp3'
    clean_filename = f"{base_name}{ext}"

    target_dir = os.path.normpath(os.path.join(ref_dir_path, clean_category))
    os.makedirs(target_dir, exist_ok=True)
    full_path = os.path.normpath(os.path.join(target_dir, clean_filename))

    headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
    with requests.get(audio_url, headers=headers, stream=True, timeout=60) as r:
        r.raise_for_status()
        with open(full_path, 'wb') as f:
            for chunk in r.iter_content(chunk_size=8192):
                if chunk:
                    f.write(chunk)

    return full_path


def _clean_element_text(element) -> str:
    """Extracts clean text from an HTML element while removing footnote markers and extra whitespace."""
    for junk in element.find_all(['sup', 'a'], class_=re.compile(r'(note-ref|para-mark|bookmark)', re.I)):
        junk.decompose()
    for sup in element.find_all('sup'):
        sup.decompose()
    raw = element.get_text(separator=' ', strip=True).replace('\xa0', ' ')
    return re.sub(r'\s+', ' ', raw).strip()


def process_and_save_document(html_content: str, filename: str, category_path: str, source_url: str = "") -> dict:
    """Saves raw text as cleanly structured markdown and returns clean string content."""
    soup = BeautifulSoup(html_content, 'html.parser')

    markdown_lines = []
    if source_url:
        markdown_lines.append(f"<!-- source_url: {source_url} -->")

    # Extract metadata FIRST while the complete HTML tag tree is intact
    title_element = soup.find('h1', id='title1') or soup.find('h1')
    author_element = (
        soup.find('p', class_='author-name')
        or soup.find('div', class_='author-name')
        or soup.find(id='author1')
    )
    role_element = (
        soup.find('p', class_='author-role')
        or soup.find('div', class_='author-role')
        or soup.find(id='author2')
    )

    if title_element:
        title_text = _clean_element_text(title_element)
        if title_text:
            markdown_lines.append(f"# {title_text}")

    if author_element:
        author_text = _clean_element_text(author_element)
        if author_text:
            if not author_text.lower().startswith('by'):
                author_text = f"By {author_text}"
            markdown_lines.append(f"### {author_text}")

    if role_element:
        role_text = _clean_element_text(role_element)
        if role_text:
            markdown_lines.append(f"### {role_text}")

    # Isolate the main body container BEFORE removing <header> so subheadings inside body-block survive
    body_container = soup.find('div', class_='body-block') or soup.find('article') or soup

    for noise in body_container.find_all(["script", "style", "nav", "footer", "aside", "form"]):
        noise.decompose()

    body_lines = []
    for element in body_container.find_all(['h1', 'h2', 'h3', 'h4', 'p', 'li', 'blockquote']):
        if element in (title_element, author_element, role_element):
            continue

        # Skip <p> tags nested inside <li> or <blockquote> to prevent duplicate extraction
        if element.name == 'p' and element.find_parent(['li', 'blockquote']):
            continue

        text_content = _clean_element_text(element)
        if not text_content:
            continue

        if element.name == 'h1':
            body_lines.append(f"# {text_content}")
        elif element.name == 'h2':
            body_lines.append(f"## {text_content}")
        elif element.name == 'h3':
            body_lines.append(f"### {text_content}")
        elif element.name == 'h4':
            body_lines.append(f"#### {text_content}")
        elif element.name == 'p':
            if 'verse' in (element.get('class') or []):
                body_lines.append(f"> *{text_content}*")
            else:
                body_lines.append(text_content)
        elif element.name == 'li':
            body_lines.append(f"* {text_content}")
        elif element.name == 'blockquote':
            body_lines.append(f"> {text_content}")

    if not body_lines:
        fallback_text = body_container.get_text(separator='\n\n', strip=True)
        markdown_lines.append(fallback_text)
    else:
        markdown_lines.extend(body_lines)

    clean_markdown = "\n\n".join(line.strip() for line in markdown_lines if line.strip()).strip()

    full_path = save_markdown_document(
        content=clean_markdown,
        filename=filename,
        category_path=category_path
    )

    return {"file_path": full_path, "clean_text": clean_markdown}
