"""Extract Class 8 NCERT PDFs into the local searchable textbook index.

Run: python ingest_books.py
"""
import re
import sqlite3
import sys
from pathlib import Path
from pypdf import PdfReader

ROOT = Path(__file__).parent
BOOK_DIR = ROOT.parent / "Dataset" / "Class 8 Study Material"
DB_PATH = ROOT / "edubot.db"
CLASS_NAME = "Class 8"
BOOKS = {
    "English NCERT.pdf": "English",
    "Hindi NCERT.pdf": "Hindi",
    "Maths Part 1 NCERT.pdf": "Mathematics",
    "Maths Part 2 NCERT.pdf": "Mathematics",
    "Sanskrit NCERT.pdf": "Sanskrit",
    "Science NCERT.pdf": "Science",
    "Social Science Part 1 NCERT.pdf": "Social Science",
    "Social Science Part 2 NCERT.pdf": "Social Science",
}


def chunks(text, size=900, overlap=160):
    text = re.sub(r"\s+", " ", text).strip()
    for start in range(0, len(text), size - overlap):
        part = text[start:start + size].strip()
        if len(part) >= 80:
            yield part


def main():
    if not DB_PATH.exists():
        raise SystemExit("Start the server once first: python server.py")
    selected = sys.argv[1:]
    unknown = set(selected) - set(BOOKS)
    if unknown:
        raise SystemExit(f"Unknown filename: {', '.join(unknown)}")
    selected_books = {name: BOOKS[name] for name in selected} if selected else BOOKS
    con = sqlite3.connect(DB_PATH)
    total = 0
    for filename, subject in selected_books.items():
        path = BOOK_DIR / filename
        if not path.exists():
            print(f"Skipped (not found): {filename}")
            continue
        print(f"Reading: {filename}")
        old_ids = [row[0] for row in con.execute(
            "SELECT id FROM books WHERE class_name=? AND filename=?", (CLASS_NAME, filename)
        )]
        for old_id in old_ids:
            con.execute("DELETE FROM textbook_chunks WHERE book_id=?", (old_id,))
        con.execute("DELETE FROM books WHERE class_name=? AND filename=?", (CLASS_NAME, filename))
        book_id = con.execute(
            "INSERT INTO books(class_name, subject, filename) VALUES(?,?,?)",
            (CLASS_NAME, subject, filename),
        ).lastrowid
        reader = PdfReader(str(path))
        for page_no, page in enumerate(reader.pages, start=1):
            try:
                text = page.extract_text() or ""
            except Exception:
                continue
            for part in chunks(text):
                con.execute(
                    "INSERT INTO textbook_chunks(book_id,class_name,subject,page_number,content) VALUES(?,?,?,?,?)",
                    (book_id, CLASS_NAME, subject, page_no, part),
                )
                total += 1
        con.commit()
    con.commit()
    con.close()
    print(f"Done. Indexed {total:,} searchable textbook sections.")


if __name__ == "__main__":
    main()
