"""Build shareable exports on demand from a single, consistent project revision."""

import html
import json
import re
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from project_store import ValidationError, _export_document, _timestamp

FORMATS = ('txt', 'speakers', 'docx', 'pdf', 'xlsx', 'srt', 'vtt', 'json', 'qwenproj')


def safe_stem(name):
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', str(name)).strip(' .')[:80].strip(' .')
    if not value or re.match(r'^(?:con|prn|aux|nul|com\d|lpt\d)(?:\.|$)', value, re.I):
        return 'Transcript'
    return value


def heading(zh, title, revision):
    return title or ('轉寫稿' if zh else 'Transcript'), ('修訂版本 ' if zh else 'Revision ') + str(revision)


def paragraphs(data, speakers, times):
    if not (speakers or times) or not data['segments']:
        yield '', data['text']
        return
    for s in data['segments']:
        if not s['text'].strip():
            continue
        meta = []
        if times:
            prefix = '≈ ' if s.get('timing') == 'approximate' else ''
            meta.append(prefix + _timestamp(s['start']) + ' – ' + _timestamp(s['end']))
        if speakers:
            meta.append(s['speaker_name'])
        yield '   ·   '.join(meta), s['text']


def word(path, data, zh, title, speakers, times):
    from docx import Document
    from docx.shared import Pt, RGBColor, Cm
    from docx.oxml.ns import qn

    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.left_margin = section.right_margin = Cm(2.2)
    for name in ('Normal', 'Title', 'Heading 2'):
        style = doc.styles[name]
        style.font.name = 'Calibri'
        style.element.rPr.rFonts.set(qn('w:eastAsia'), 'Microsoft JhengHei')
    doc.styles['Normal'].font.size = Pt(11.5)
    doc.styles['Normal'].paragraph_format.line_spacing = 1.35
    name, revision = heading(zh, title, data['revision'])
    doc.core_properties.title = name
    doc.core_properties.author = 'Qwen Transcriber'
    doc.add_heading(name, 0)
    section.footer.paragraphs[0].add_run('Qwen Transcriber     /     ' + revision)
    for label, body in paragraphs(data, speakers, times):
        if label:
            p = doc.add_paragraph()
            p.paragraph_format.keep_with_next = True
            p.paragraph_format.space_after = Pt(3)
            r = p.add_run(label)
            r.font.color.rgb = RGBColor.from_string('164E9D')
            r.font.size, r.bold = Pt(10), True
        doc.add_paragraph(body)
    doc.save(path)


def pdf(path, data, zh, title, speakers, times):
    from fpdf import FPDF
    from pdf_font import FONT

    if not FONT.is_file():
        raise ValidationError('Install the Noto Sans HK font using pdf_font.py.', 'font_missing')
    name, revision = heading(zh, title, data['revision'])

    class Transcript(FPDF):
        def footer(self):
            self.set_y(-16)
            self.set_font('HK', size=9)
            self.set_text_color(73, 93, 120)
            self.cell(
                0,
                6,
                f'Qwen Transcriber    /    {revision}                                      {self.page_no()}',
                align='R',
            )

    doc = Transcript()
    doc.set_margins(18, 19, 18)
    doc.set_auto_page_break(True, 22)
    doc.set_title(name)
    doc.set_creator('Qwen Transcriber')
    doc.add_font('HK', fname=str(FONT), variations={'wght': 400})
    doc.add_page()

    def block(value, size, height, rgb):
        doc.set_font('HK', size=size)
        doc.set_text_color(*rgb)
        doc.multi_cell(0, height, value, new_x='LMARGIN', new_y='NEXT', wrapmode='CHAR')

    block(name, 22, 11, (16, 43, 74))
    doc.ln(5)
    for label, body in paragraphs(data, speakers, times):
        if label:
            if doc.will_page_break(16):
                doc.add_page()
            block(label, 10, 6, (24, 80, 152))
        block(body, 11.5, 6.7, (25, 38, 55))
        doc.ln(3)
    if getattr(doc.current_font, 'missing_glyphs', []):
        raise ValidationError('The PDF font lacks a character. Export DOCX to retain all text.', 'pdf_glyph')
    doc.output(path)


def excel(path, data, zh, title, speakers, times):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    book = Workbook()
    sheet = book.active
    sheet.title = '轉寫稿' if zh else 'Transcript'
    book.properties.title = heading(zh, title, data['revision'])[0]
    headers = (
        ('段落 ID', '開始', '結束', '講者', '文字', '時間狀態')
        if zh
        else ('Section ID', 'Start', 'End', 'Speaker', 'Transcript', 'Timing')
    )
    columns = [i for i in range(6) if (times or i not in (1, 2)) and (speakers or i != 3)]
    for j, i in enumerate(columns, 1):
        sheet.column_dimensions[get_column_letter(j)].width = [21, 17, 17, 23, 80, 20][i]

    def write(fields):
        row = sheet.max_row + 1 if sheet['A1'].value is not None else 1
        for j, i in enumerate(columns, 1):
            v = fields[i]
            if isinstance(v, str) and len(v) > 32767:
                raise ValidationError(
                    'A spreadsheet cell is too long. Use DOCX or split the section.', 'cell_size'
                )
            c = sheet.cell(row, j, v)
            if isinstance(v, str):
                c.data_type = 's'  # Literal text, even when it begins with "=".
            elif i in (1, 2) and v is not None:
                c.number_format = '[h]:mm:ss.000'
            c.alignment = Alignment(vertical='top', wrap_text=True)
            c.fill = PatternFill(
                'solid', fgColor='123D70' if row == 1 else 'EDF4FB' if row % 2 == 0 else 'FFFFFF'
            )
            c.font = Font(
                name='Microsoft JhengHei', size=11, bold=row == 1, color='FFFFFF' if row == 1 else '152C48'
            )
        sheet.row_dimensions[row].height = 25 if row == 1 else min(400, 20 * (2 + len(str(fields[4])) // 38))

    write(headers)
    statuses = {
        'needs_realign': '待重新對齊',
        'aligned': '已對齊',
        'approximate': '約略時間',
        'unaligned': '無時間',
    }
    for s in data['segments']:
        status = 'needs_realign' if s['id'] in data['needs_realign'] else s.get('timing', 'aligned')
        write(
            (
                s['id'],
                s['start'] / 86400,
                s['end'] / 86400,
                s['speaker_name'],
                s['text'],
                statuses.get(status, status) if zh else status,
            )
        )
    if not data['segments']:
        value = data['text']
        for pos in range(0, len(value), 30000):
            write(
                ('', None, None, '', value[pos : pos + 30000], statuses['unaligned'] if zh else 'unaligned')
            )
    sheet.freeze_panes = 'B2'
    sheet.auto_filter.ref = sheet.dimensions
    book.save(path)


def subtitles(data, vtt, speakers):
    if (
        not data['segments']
        or data.get('alignment_status') == 'approximate'
        or any(s.get('timing') == 'approximate' for s in data['segments'])
    ):
        raise ValidationError('Subtitles need confirmed section timings.', 'untimed')
    lines = ['WEBVTT', ''] if vtt else []
    count = 0
    for s in data['segments']:
        if not s['text'].strip():
            continue
        count += 1
        if not vtt:
            lines.append(str(count))
        start, end = [_timestamp(s[k], True).replace(',', '.' if vtt else ',') for k in ('start', 'end')]
        text = (s['speaker_name'] + ': ' if speakers else '') + s['text'].strip()
        text = re.sub(r'\n\s*\n', '\n', text.replace('\r', ''))
        lines.extend([f'{start} --> {end}', html.escape(text, quote=False) if vtt else text, ''])
    return '\n'.join(lines) + '\n'


def export(
    store,
    pid,
    revision,
    formats,
    directory,
    *,
    title='',
    filename='',
    locale='en',
    speakers=True,
    times=True,
    audio=False,
    hints=False,
    glossary=False,
):
    """Render into a private staging area and publish with exclusive file creation."""
    if not isinstance(formats, list) or not formats or any(f not in FORMATS for f in formats):
        raise ValidationError('Select an export format.', 'bad_format')
    formats = list(dict.fromkeys(formats))
    with store._lock(pid):
        project = store._load(pid)
        store._check_revision(project, revision)
        store._check_editable(project)
        data = _export_document(project)
        if 'qwenproj' in formats:
            original = json.loads(
                (store.project_dir(pid) / 'original' / 'transcript.json').read_text('utf-8-sig')
            )
    data.pop('source', None)
    if type(audio) is not bool or type(hints) is not bool or type(glossary) is not bool:
        raise ValidationError('Choose which private data to include.', 'invalid_request')
    if not hints:
        data['options'].pop('context', None)
    if not glossary:
        data['options'].pop('glossary', None)
    title = str(title or project['name'])[:300]
    base = safe_stem(filename or title)
    directory = Path(directory)
    directory.mkdir(exist_ok=True, parents=True)
    zh = locale == 'zh-Hant'
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        files = []
        for fmt in formats:
            dest = Path(tmp) / (base + ('-speakers.txt' if fmt == 'speakers' else '.' + fmt))
            if fmt in ('docx', 'pdf', 'xlsx'):
                {'docx': word, 'xlsx': excel, 'pdf': pdf}[fmt](dest, data, zh, title, speakers, times)
            elif fmt == 'qwenproj':
                from portable import pack

                pack(dest, project, original, audio=audio, hints=hints, glossary=glossary)
            else:
                if fmt == 'txt':
                    text = data['text'] + '\n'
                elif fmt == 'speakers':
                    text = (
                        '\n'.join(
                            f'{label}    {body}' if label else body
                            for label, body in paragraphs(data, True, times)
                        )
                        + '\n'
                    )
                elif fmt == 'json':
                    text = json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2)
                else:
                    text = subtitles(data, fmt == 'vtt', speakers)
                dest.write_text(text, encoding='utf-8-sig' if fmt in ('txt', 'speakers', 'srt') else 'utf-8')
            files.append(dest)
        output = files[0]
        if len(files) > 1:
            output = Path(tmp) / (base + '.zip')
            with ZipFile(output, 'w', compression=ZIP_DEFLATED) as archive:
                for path in files:
                    archive.write(path, path.name)
        with store._lock(pid):
            store._check_revision(store._load(pid), revision)
            for i in range(10000):
                candidate = directory / (output.stem + (f' ({i})' if i else '') + output.suffix)
                try:
                    candidate.touch(exist_ok=False)
                except FileExistsError:
                    continue
                try:
                    output.replace(candidate)
                except BaseException:
                    candidate.unlink(missing_ok=True)
                    raise
                return candidate
    raise FileExistsError('Choose a different export name.')
