import csv
import html
import io
import json
import re
import unicodedata
import zipfile
from xml.etree import ElementTree


MAX_SHEET_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_SHEET_ROWS = 1000
SUPPORTED_SHEET_EXTENSIONS = {'.csv', '.json', '.pdf', '.docx'}


class SheetImportError(ValueError):
    pass


def _normalize_row(row):
    columns = {}
    for key, value in row.items():
        role = _column_role(key)
        if role and value not in (None, '') and role not in columns:
            columns[role] = value

    url = _normalize_problem_url(columns.get('url'))
    if not url:
        url = next(
            (
                normalized_url
                for value in row.values()
                if re.search(r'leetcode\.(?:com|cn)/(?:problems|problemset)/', str(value), re.I)
                for normalized_url in [_normalize_problem_url(value)]
                if normalized_url
            ),
            '',
        )

    patterns = columns.get('patterns', '')
    if isinstance(patterns, str):
        patterns = [value.strip() for value in re.split(r'[,;|]', patterns) if value.strip()]
    elif not isinstance(patterns, list):
        patterns = []
    return {
        'title': _normalize_title(columns.get('title')),
        'description': str(columns.get('description') or '').strip(),
        'leetcode_id': _normalize_leetcode_id(columns.get('leetcode_id')),
        'url': url,
        'difficulty': _normalize_difficulty(columns.get('difficulty')),
        'patterns': [str(pattern).strip() for pattern in patterns if str(pattern).strip()],
        'category': str(columns.get('category') or '').strip(),
    }


def _normalize_title(value):
    title = re.sub(r'\s+', ' ', str(value or '')).strip()
    title = re.sub(r'^\s*#?\d{1,5}\s*(?:\||[.)])\s*', '', title)
    title = re.sub(r'\s*[|–-]\s*(?:Easy|Medium|Hard)\s*$', '', title, flags=re.I)
    return title.strip()


def _normalize_leetcode_id(value):
    text = unicodedata.normalize('NFKC', str(value or '')).strip()
    match = re.fullmatch(r'(?:(?:leetcode|leet\s*code|lc)\s*)?#?\s*(\d[\d,]*)(?:\.0+)?', text, re.I)
    return match.group(1).replace(',', '') if match else text


def _normalize_difficulty(value):
    text = re.sub(r'[^a-z]+', ' ', str(value or '').casefold()).strip()
    levels = {
        'easy': ('easy', 'beginner', 'e'),
        'medium': ('medium', 'intermediate', 'mid', 'm'),
        'hard': ('hard', 'difficult', 'advanced', 'h'),
    }
    matches = [
        level
        for level, aliases in levels.items()
        if any(re.search(rf'\b{re.escape(alias)}\b', text) for alias in aliases)
    ]
    return matches[0].title() if len(matches) == 1 else ''


def _normalize_problem_url(value):
    if not value:
        return ''
    text = html.unescape(str(value)).strip()
    if re.fullmatch(
        r'https?://(?:www\.)?leetcode\.(?:com|cn)/problemset/\?search=\d+',
        text,
        re.I,
    ):
        return text
    match = re.search(
        r'(?:https?://)?(?:www\.)?leetcode\.(?:com|cn)/problems/([a-z0-9-]+)(?:/description)?/?',
        text,
        re.I,
    )
    if match:
        return f'https://leetcode.com/problems/{match.group(1).lower()}/'
    if re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', text, re.I):
        return f'https://leetcode.com/problems/{text.lower()}/'
    return ''


def _normalized_header(value):
    text = str(value or '')
    text = re.sub(r'([A-Z]+)([A-Z][a-z])', r'\1 \2', text)
    text = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', text)
    text = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode()
    text = text.replace('#', ' number ')
    return ' '.join(re.findall(r'[a-z0-9]+', text.casefold()))


def _column_role(header):
    normalized = _normalized_header(header)
    if not normalized:
        return None
    tokens = set(normalized.split())

    if tokens & {'url', 'link', 'hyperlink', 'href'}:
        return 'url'
    if tokens & {'description', 'statement', 'content'}:
        return 'description'
    if tokens & {'difficulty', 'level'}:
        return 'difficulty'
    if tokens & {'pattern', 'patterns', 'topic', 'topics', 'tag', 'tags', 'approach'}:
        return 'patterns'
    if tokens & {'category', 'section', 'chapter', 'group'}:
        return 'category'
    if tokens & {'title', 'name', 'exercise', 'challenge', 'task'}:
        return 'title'
    if normalized in {'problem', 'question', 'exercise', 'challenge', 'task'}:
        return 'title'

    id_words = {'id', 'number', 'no', 'identifier'}
    id_context = {'leetcode', 'lc', 'problem', 'question', 'q'}
    has_leetcode_context = bool(tokens & {'leetcode', 'lc'}) or {'leet', 'code'} <= tokens
    if normalized == 'id' or (tokens & id_words and (tokens & id_context or has_leetcode_context)):
        return 'leetcode_id'
    return None


def _parse_structured_json(data):
    try:
        payload = json.loads(data.decode('utf-8-sig'))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise SheetImportError('The JSON file is not valid UTF-8 JSON.') from error
    if isinstance(payload, list):
        title, description, problems = 'Imported DSA Sheet', '', payload
    elif isinstance(payload, dict) and isinstance(payload.get('problems'), list):
        title = str(payload.get('title') or 'Imported DSA Sheet')
        description = str(payload.get('description') or '')
        problems = payload['problems']
    else:
        raise SheetImportError('JSON must contain a problems array.')
    return title, description, [_normalize_row(item) for item in problems if isinstance(item, dict)]


def _parse_csv(data):
    try:
        text = data.decode('utf-8-sig')
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=',;\t|')
        except csv.Error:
            dialect = csv.excel
        reader = csv.DictReader(io.StringIO(text), dialect=dialect)
        if not reader.fieldnames or not any(name and name.strip() for name in reader.fieldnames):
            raise SheetImportError('The CSV needs a header row with problem columns.')
        rows = [_normalize_row(row) for row in reader]
    except UnicodeDecodeError as error:
        raise SheetImportError('The CSV must be encoded as UTF-8.') from error
    return 'Imported DSA Sheet', '', rows


def _extract_docx_text(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            xml_content = archive.read('word/document.xml')
    except (zipfile.BadZipFile, KeyError) as error:
        raise SheetImportError('This DOCX file is malformed or missing its document body.') from error
    try:
        root = ElementTree.fromstring(xml_content)
    except ElementTree.ParseError as error:
        raise SheetImportError('The DOCX document content is malformed.') from error
    namespace = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
    paragraphs = []
    for paragraph in root.findall('.//w:p', namespace):
        text = ''.join(node.text or '' for node in paragraph.findall('.//w:t', namespace)).strip()
        if text:
            paragraphs.append(text)
    return '\n'.join(paragraphs)


def _extract_pdf_text(data):
    try:
        from pypdf import PdfReader
    except ImportError as error:
        raise SheetImportError('PDF import requires the pypdf package on the backend.') from error
    try:
        reader = PdfReader(io.BytesIO(data), strict=True)
        text = '\n'.join(page.extract_text() or '' for page in reader.pages)
    except Exception as error:
        raise SheetImportError('The PDF could not be read. Verify that it is a valid, unencrypted PDF.') from error
    if not text.strip():
        raise SheetImportError('No selectable text was found in the PDF. Scanned PDFs require OCR and were not imported.')
    return text


def _rows_from_text(text):
    rows = []
    for line in text.splitlines():
        line = re.sub(r'\s+', ' ', line).strip()
        if not line or len(line) > 400:
            continue
        url_match = re.search(r'https?://(?:www\.)?leetcode\.com/problems/[\w-]+/?', line, re.I)
        id_match = re.search(r'(?:leetcode\s*)?#?\s*(\d{1,7})\s*[.):\-]\s*', line, re.I)
        if url_match:
            title = line[:url_match.start()].strip(' #:-') or url_match.group(0).rstrip('/').split('/')[-1].replace('-', ' ').title()
            rows.append(_normalize_row({
                'title': title,
                'leetcode_id': id_match.group(1) if id_match else '',
                'url': url_match.group(0),
                'difficulty': next((level for level in ('Easy', 'Medium', 'Hard') if re.search(rf'\b{level}\b', line, re.I)), ''),
            }))
            continue
        if re.match(r'^(?:easy|medium|hard|leetcode|problems?|questions?|patterns?|topics?)\s*:?\s*$', line, re.I):
            continue
        title = re.sub(r'^\s*\d{1,5}\s*\|\s*', '', line)
        title = re.sub(r'^\s*(?:leetcode\s*)?#?\d{1,7}\s*[.):\-]\s*', '', title, flags=re.I)
        title = re.sub(r'\s*[|–-]\s*(?:easy|medium|hard)\s*$', '', title, flags=re.I).strip()
        if title and re.search(r'[A-Za-z]', title):
            rows.append(_normalize_row({
                'title': title,
                'leetcode_id': id_match.group(1) if id_match else '',
                'difficulty': next((level for level in ('Easy', 'Medium', 'Hard') if re.search(rf'\b{level}\b', line, re.I)), ''),
            }))
    return rows


def parse_sheet_upload(upload):
    extension = '.' + upload.name.rsplit('.', 1)[-1].lower() if '.' in upload.name else ''
    if extension not in SUPPORTED_SHEET_EXTENSIONS:
        raise SheetImportError('Choose a CSV, JSON, PDF, or DOCX file.')
    if upload.size > MAX_SHEET_UPLOAD_BYTES:
        raise SheetImportError('The file is larger than the 10 MB import limit.')
    data = upload.read(MAX_SHEET_UPLOAD_BYTES + 1)
    if len(data) > MAX_SHEET_UPLOAD_BYTES:
        raise SheetImportError('The file is larger than the 10 MB import limit.')
    if extension == '.json':
        title, description, rows = _parse_structured_json(data)
    elif extension == '.csv':
        title, description, rows = _parse_csv(data)
    elif extension == '.pdf':
        title, description = upload.name.rsplit('.', 1)[0], ''
        rows = _rows_from_text(_extract_pdf_text(data))
    else:
        title, description = upload.name.rsplit('.', 1)[0], ''
        rows = _rows_from_text(_extract_docx_text(data))
    if not rows:
        raise SheetImportError('No problem rows could be extracted from this file.')
    if len(rows) > MAX_SHEET_ROWS:
        raise SheetImportError(f'The import has {len(rows)} rows; the maximum is {MAX_SHEET_ROWS}.')
    return title, description, rows
