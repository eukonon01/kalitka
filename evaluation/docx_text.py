"""Извлечение текста DOCX стандартной библиотекой Python.

Абзацы соединяются через \\n, фрагменты (run) внутри абзаца склеиваются.
Читается только word/document.xml: свойства файла, колонтитулы и примечания
в текст не попадают.
"""

import zipfile
import xml.etree.ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def docx_text(path):
    with zipfile.ZipFile(path) as archive:
        root = ET.fromstring(archive.read("word/document.xml"))
    body = root.find(W + "body")
    if body is None:
        raise ValueError(f"{path}: в DOCX нет тела документа")
    lines = []
    for paragraph in body.iter(W + "p"):
        parts = []
        for node in paragraph.iter():
            if node.tag == W + "t":
                parts.append(node.text or "")
            elif node.tag == W + "tab":
                parts.append("\t")
            elif node.tag in (W + "br", W + "cr"):
                parts.append("\n")
        lines.append("".join(parts))
    return "\n".join(lines)
