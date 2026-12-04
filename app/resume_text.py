"""Turn an uploaded resume (PDF, Word or text) into plain text.

Only the text is stored, in the database. The file itself is never saved.
"""

import io


class ResumeError(Exception):
    pass


def extract_text(filename: str, data: bytes) -> str:
    name = filename.lower()
    try:
        if name.endswith(".pdf"):
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(data))
            text = "\n\n".join((page.extract_text() or "") for page in reader.pages)
        elif name.endswith(".docx"):
            from docx import Document

            doc = Document(io.BytesIO(data))
            parts = [p.text for p in doc.paragraphs]
            for table in doc.tables:
                for row in table.rows:
                    parts.append("  ".join(cell.text for cell in row.cells))
            text = "\n".join(parts)
        elif name.endswith((".txt", ".md")):
            text = data.decode("utf-8", errors="replace")
        else:
            raise ResumeError("Upload a PDF, Word (.docx) or text file.")
    except ResumeError:
        raise
    except Exception:
        raise ResumeError("Couldn't read that file. Try pasting the resume text instead.")
    text = text.strip()
    if not text:
        raise ResumeError("No text found in that file (it may be a scanned image). Paste the text instead.")
    return text
