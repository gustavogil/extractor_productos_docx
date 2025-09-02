#!/usr/bin/env python3
# docx_to_ir.py
# Convierte un .docx a ir.json (texto y tablas crudas)

import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
from typing import Dict, Any, List
from docx.oxml.ns import qn
from docx import Document


def sha1_of_file(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def normalize_space(s: str) -> str:
    if s is None:
        return ""
    s = s.replace("\xa0", " ").replace("\t", " ")
    return " ".join(s.split())


def cell_text(cell) -> str:
    parts = []
    for p in cell.paragraphs:
        parts.append(p.text or "")
    return normalize_space("\n".join(parts))


def extract_paragraphs(doc: Document) -> List[Dict[str, Any]]:
    out = []
    for i, p in enumerate(doc.paragraphs):
        txt = normalize_space(p.text or "")
        if not txt:
            continue
        out.append({"index": i, "text": txt})
    return out


def extract_tables(doc: Document) -> List[Dict[str, Any]]:
    # --- Helpers sobre XML para casos con celdas unidas ---
    def _tc_text(tc) -> str:
        parts = []
        for p in tc.iter(qn('w:p')):
            texts = [t.text for t in p.iter(qn('w:t')) if t.text]
            if texts:
                parts.append(''.join(texts))
        return '\n'.join(parts).strip()

    def _gridspan(tc) -> int:
        span = 1
        tcPr = tc.find(qn('w:tcPr'))
        if tcPr is not None:
            gs = tcPr.find(qn('w:gridSpan'))
            if gs is not None:
                val = gs.get(qn('w:val'))
                try:
                    span = max(1, int(val))
                except (TypeError, ValueError):
                    pass
        return span

    def _vmerge(tc) -> str | None:
        tcPr = tc.find(qn('w:tcPr'))
        if tcPr is not None:
            vm = tcPr.find(qn('w:vMerge'))
            if vm is not None:
                # si no hay w:val, Word interpreta "continue"
                return vm.get(qn('w:val')) or 'continue'
        return None

    def _rows_via_xml(t) -> List[List[str]]:
        rows_xml: List[List[str]] = []
        for tr in t._tbl.findall(qn('w:tr')):
            row: List[str] = []
            for tc in tr.findall(qn('w:tc')):
                txt = _tc_text(tc)
                # en merges verticales, las filas de "continuación" quedan vacías
                if _vmerge(tc) == 'continue':
                    txt = ''
                span = _gridspan(tc)
                row.extend([txt] * span)  # replica en merges horizontales
            rows_xml.append(row)
        return rows_xml
    # -------------------------------------------------------

    tables_out: List[Dict[str, Any]] = []
    for idx, t in enumerate(doc.tables):
        # Camino rápido: API de python-docx
        try:
            rows = [[cell_text(c) for c in r.cells] for r in t.rows]
        except IndexError:
            # Fallback robusto: leer directamente del XML
            rows = _rows_via_xml(t)

        max_cols = max((len(r) for r in rows), default=0)
        rows = [r + [''] * (max_cols - len(r)) for r in rows]  # normaliza longitudes

        tables_out.append({
            "table_id": f"t{idx}",
            "rows": len(rows),
            "cols": max_cols,
            "data": rows
        })
    return tables_out

def build_ir(input_path: Path) -> Dict[str, Any]:
    doc = Document(str(input_path))
    paragraphs = extract_paragraphs(doc)
    tables = extract_tables(doc)
    file_sha1 = sha1_of_file(input_path)
    ir = {
        "ir_version": "1.0",
        "created_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "source": {
            "path": str(input_path.resolve()),
            "filename": input_path.name,
            "sha1": file_sha1,
            "mimetype": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        },
        "doc_id": file_sha1[:12],
        "document": {
            "paragraphs": paragraphs,
            "tables": tables,
        },
        "stats": {
            "paragraph_count": len(paragraphs),
            "table_count": len(tables),
        },
    }
    return ir


def main():
    ap = argparse.ArgumentParser(description="Convierte .docx a ir.json")
    ap.add_argument("input_docx", type=str, help="Ruta al archivo .docx de entrada")
    ap.add_argument("-o", "--output", type=str, default=None, help="Ruta del JSON de salida")
    args = ap.parse_args()

    in_path = Path(args.input_docx)
    if not in_path.exists():
        raise FileNotFoundError(f"No existe el archivo: {in_path}")

    ir = build_ir(in_path)
    out_path = Path(args.output) if args.output else in_path.with_name("ir.json")

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(ir, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()