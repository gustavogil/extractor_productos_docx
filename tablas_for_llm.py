#!/usr/bin/env python3
# tables_for_llm_builder.py
# Programa independiente:
# - Lee un IR de DOCX (ir.json) con tablas y párrafos.
# - Une tablas en "continuación".
# - Detecta fila de encabezado (no necesariamente la primera).
# - Normaliza y deduplica headers.
# - Mapea al canon (idéntico al de map_headers.py).
# - Calcula señales de selección (estilo select_targets.py) y filtra candidatos.
# - Emite tables_for_llm.json listo para que un LLM decida tablas de producto.

import argparse
import json
import unicodedata
from pathlib import Path
from typing import List, Dict, Any, Tuple, Optional

# =========================
# Canon idéntico (copiado de map_headers.py v3.0)
# =========================
CANONICAL_SCHEMA: Dict[str, List[str]] = {
    "clave_compendio": [
        "gpo", "gen", "esp", "dif", "var", "cnis", "compendio", 
        "clave compendio", "clave del compendio", "clave cnis", "clave sai", "sai"
    ],
    "clave_cucop": [
        "cucop", "clave cucop", "cucup", "código", "codigo"
    ],
    "item_code": [
        "partida", "part", "part.", "no", "no.","numero", "número"
    ],
    "description": [
        "descripción", "descripcion", "descr.", "descr", "concepto", 
        "descripción del bien", "descripcion del bien", 
        "descripción del servicio", "descripcion del servicio",
        "especificaciones", "nombre del artículo", "nombre del articulo",
        "articulo", "artículo", "material", "insumo", "descripción del insumo", 
        "descripcion del insumo", "medicamento", "material de curación", 
        "dispositivo", "dispositivo médico", "dispositivo medico", 
        "producto", "prod","material de curacion", "material", "productos",
        "especificación requerida", "especificacion requerida", "especificaciones técnicas"
    ],
    "unit": [
        "unidad medida", "unidad de medida", "unidad", "unid.", "u.m.", "um", "u m",
        "presentacion", "presentación", "pza", "pzas"
    ],
    "quantity_single": [
        "cantidad", "piezas", "volumen", "cant.", "cant", "cantidad solicitada", "cantidad total", "total"
    ],
    "quantity_min": [
        "cantidad mínima", "cant. min.", "cant min", "minima", "mínima", 
        "cant sol min", "cantidad minima", "can min"
    ],
    "quantity_max": [
        "cantidad máxima", "cant. max.", "cant max", "maxima", "máxima", 
        "cant sol max", "cantidad maxima", "can max"
    ]
}

# =========================
# Utilidades de normalización
# =========================
def nfkc(s: str) -> str:
    s = "" if s is None else str(s)
    s = s.replace("\xa0", " ").replace("\t", " ")
    s = " ".join(s.split())
    return unicodedata.normalize("NFKC", s)

def normalize_text(text: str) -> str:
    """Minúsculas, sin acentos y sin espacios extra."""
    text = str(text).lower().strip()
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")

def deaccent_lower(s: str) -> str:
    return normalize_text(s)

def is_empty_cell(s: str) -> bool:
    s = nfkc(s)
    s_norm = deaccent_lower(s)
    return s_norm in ("", "-", "—")

def align_row(row: List[str], ncols: int) -> List[str]:
    row = [(nfkc(c) if c is not None else "") for c in row]
    if len(row) < ncols:
        row = row + [""] * (ncols - len(row))
    elif len(row) > ncols:
        row = row[:ncols]
    return row

# =========================
# Detección de header (no necesariamente primera fila)
# =========================
def build_keyword_set(canonical_schema: Dict[str, List[str]]) -> set:
    kws = set()
    for alts in canonical_schema.values():
        for a in alts:
            kws.add(deaccent_lower(a))
    return kws

def score_header_row(cells: List[str], keyword_set: set) -> float:
    non_empty = [c for c in cells if c and c.strip()]
    if not non_empty:
        return 0.0
    text = " ".join(deaccent_lower(c) for c in cells)
    hits = sum(1 for kw in keyword_set if kw and kw in text)
    return hits / max(1, len(non_empty))

def find_header_row_ir(data: List[List[str]], canonical_schema: Dict[str, List[str]]) -> Tuple[int, List[str]]:
    """
    Heurística basada en map_headers.encontrar_fila_header pero aplicada a IR (listas).
    Recorre solo primeras 3 filas y elige la de mayor score por palabras del canon.
    Si no hay, usa la primera fila no vacía entre las primeras 3.
    """
    if not data:
        return 0, []
    kws = build_keyword_set(canonical_schema)
    best_idx, best_score, best_cells = 0, 0.0, []
    top = min(3, len(data))
    for i in range(top):
        cells = [nfkc(c) for c in data[i]]
        if not any(cells):
            continue
        sc = score_header_row(cells, kws)
        if sc > best_score:
            best_idx, best_score, best_cells = i, sc, cells
    if best_score == 0.0:
        for i in range(top):
            cells = [nfkc(c) for c in data[i]]
            if any(cells):
                return i, cells
    return best_idx, best_cells

# =========================
# Continuación de tablas (agrupar)
# =========================
def header_similarity(h1: List[str], h2: List[str]) -> float:
    if not h1 or not h2 or len(h1) != len(h2):
        return 0.0
    matches = 0
    for a, b in zip(h1, h2):
        if normalize_text(a) == normalize_text(b):
            matches += 1
    return matches / len(h1)

def is_continuation(prev_header: List[str], curr_header: List[str], prev_cols: int, curr_cols: int,
                    prev_rows: int, curr_rows: int) -> bool:
    """
    Criterios (idénticos conceptualmente a map_headers.es_tabla_continuacion):
    1) Mismo # columnas.
    2) Headers casi idénticos (>=0.9)  -> continuación.
    3) O header actual vacío o trivial (<=3 chars por celda no vacía).
    """
    if prev_rows == 0 or curr_rows == 0:
        return False
    if prev_cols != curr_cols:
        return False
    # headers casi idénticos
    if prev_header and curr_header and header_similarity(prev_header, curr_header) >= 0.9:
        return True
    # tabla actual sin header o con header trivial
    if not curr_header or all(len(nfkc(h).strip()) <= 3 for h in curr_header):
        return True
    return False

# =========================
# Deduplicación de headers (manteniendo columnas separadas)
# =========================
def dedup_headers_norm(headers: List[str]) -> List[str]:
    """
    Devuelve headers normalizados (lower + sin acento) con sufijos _2, _3... cuando hay duplicados.
    No colapsa columnas; solo desambiguación de nombres.
    """
    out = []
    seen = {}
    for h in headers:
        base = deaccent_lower(nfkc(h)) or "col"
        cnt = seen.get(base, 0) + 1
        seen[base] = cnt
        out.append(base if cnt == 1 else f"{base}_{cnt}")
    return out

# =========================
# Mapeo canónico (idéntico al canon)
# =========================
def crear_mapeo_canonico(header_real: List[str]) -> Tuple[Dict[str, Optional[List[int]]], Dict[str, float]]:
    """
    Replica map_headers.crear_mapeo_canonico sobre listas IR.
    Coincidencia exacta (tras normalize_text) entre cada header y los sinónimos del canon.
    """
    canonical_map: Dict[str, Optional[List[int]]] = {key: [] for key in CANONICAL_SCHEMA.keys()}
    confidence_map: Dict[str, float] = {}
    for idx, col_text in enumerate(header_real):
        normalized_col = normalize_text(col_text)
        for canonical_key, synonyms in CANONICAL_SCHEMA.items():
            normalized_synonyms = [normalize_text(s) for s in synonyms]
            if normalized_col in normalized_synonyms:
                canonical_map[canonical_key].append(idx)
                confidence_map[canonical_key] = 1.0
                break
    for key, value in list(canonical_map.items()):
        if not value:
            canonical_map[key] = None
    return canonical_map, confidence_map

def canonical_map_first_index(cmap: Dict[str, Optional[List[int]]]) -> Dict[str, Optional[int]]:
    """Convierte listas de índices en primer índice o None (para JSON simple)."""
    first: Dict[str, Optional[int]] = {}
    for k in CANONICAL_SCHEMA.keys():
        v = cmap.get(k)
        if isinstance(v, list) and v:
            first[k] = int(v[0])
        elif isinstance(v, int):
            first[k] = int(v)
        else:
            first[k] = None
    return first

# =========================
# Señales y selección estilo select_targets.py
# =========================
SEL_KEYS = ("item_code", "description", "unit", "quantity_single", "quantity_min", "quantity_max")

def count_canonical_hits(cmap_first: Dict[str, Optional[int]]) -> int:
    return sum(1 for k in SEL_KEYS if cmap_first.get(k) is not None)

def compute_empty_ratio(rows_10: List[List[str]], cmap_first: Dict[str, Optional[int]], fallback_cols: int) -> float:
    idxs = [cmap_first[k] for k in SEL_KEYS if isinstance(cmap_first.get(k), int)]
    if not idxs:
        idxs = list(range(fallback_cols))
    total = len(rows_10) * max(1, len(idxs))
    if total == 0:
        return 1.0
    empties = 0
    for r in rows_10:
        for j in idxs:
            cell = r[j] if j < len(r) else ""
            if is_empty_cell(cell):
                empties += 1
    return empties / total

# =========================
# Pipeline principal
# =========================
def build_tables_for_llm(ir_path: Path, out_path: Path, max_rows: int = 10, min_content: float = 0.75, verbose: bool = False):
    # 1) Cargar IR
    ir = json.loads(ir_path.read_text(encoding="utf-8"))
    doc_id = ir.get("doc_id", "unknown")
    tables = ir.get("document", {}).get("tables", []) or []

    # 2) Preprocesar cada tabla: header y filas posteriores
    per_table: Dict[str, Dict[str, Any]] = {}

    def t_idx(tid: str) -> int:
        tid = (tid or "").lower()
        if tid.startswith("t") and tid[1:].isdigit():
            return int(tid[1:])
        return 10**9

    sorted_tables = sorted(tables, key=lambda t: t_idx(t.get("table_id", "")))

    for t in sorted_tables:
        tid = t.get("table_id")
        data = [[nfkc(c) for c in row] for row in t.get("data", [])]
        header_idx, header_cells = find_header_row_ir(data, CANONICAL_SCHEMA)
        header_cols = len(header_cells) if header_cells else (t.get("cols") or 0)
        if header_cols == 0 and data:
            header_cols = max(len(r) for r in data)
        content_rows = [align_row(r, header_cols) for r in data[header_idx + 1:]] if header_cells else [align_row(r, header_cols) for r in data]
        per_table[tid] = {
            "table_id": tid,
            "rows": t.get("rows") or len(data),
            "cols": header_cols,
            "header_idx": header_idx,
            "header_raw": header_cells,
            "content_rows": content_rows,
        }

    # 3) Agrupar continuaciones
    groups: List[Dict[str, Any]] = []
    current = None
    gid_counter = 0

    for t in sorted_tables:
        tid = t.get("table_id")
        info = per_table[tid]
        if current is None:
            current = {
                "group_id": f"g{gid_counter}",
                "source_table_ids": [tid],
                "header_raw": info["header_raw"],
                "header_cols": info["cols"],
                "header_idx_first": info["header_idx"],
                "rows_all": list(info["content_rows"]),
            }
            gid_counter += 1
            continue

        cont = is_continuation(
            current["header_raw"] or [],
            info["header_raw"] or [],
            current["header_cols"],
            info["cols"],
            len(current["rows_all"]) + 1,
            info["rows"],
        )
        if cont:
            current["source_table_ids"].append(tid)
            current["rows_all"].extend(info["content_rows"])
        else:
            groups.append(current)
            current = {
                "group_id": f"g{gid_counter}",
                "source_table_ids": [tid],
                "header_raw": info["header_raw"],
                "header_cols": info["cols"],
                "header_idx_first": info["header_idx"],
                "rows_all": list(info["content_rows"]),
            }
            gid_counter += 1
    if current is not None:
        groups.append(current)

    # 4) Construir salida (y filtrar candidatos)
    out_groups = []
    rejected = []

    for g in groups:
        raw_header = g["header_raw"] or []
        header_clean = dedup_headers_norm(raw_header) if raw_header else []
        cmap_list, _conf = crear_mapeo_canonico(raw_header) if raw_header else ({k: None for k in CANONICAL_SCHEMA.keys()}, {})
        cmap_first = canonical_map_first_index(cmap_list)
        rows_10 = g["rows_all"][:max_rows]
        hits = count_canonical_hits(cmap_first)
        empty_ratio = compute_empty_ratio(rows_10, cmap_first, g["header_cols"])

        # Reglas de selección por defecto (puedes ajustar con --min-content):
        #   1) ≥ 2 canónicos presentes en SEL_KEYS
        #   2) ratio de vacíos en primeras N filas ≤ (1 - min_content)
        keep = (hits >= 2) and (empty_ratio <= (1.0 - float(min_content)))

        if keep:
            out_groups.append({
                "group_id": g["group_id"],
                "source_table_ids": g["source_table_ids"],
                "header_row_index": int(g["header_idx_first"]),
                "headers_clean": header_clean,
                "canonical_map": {k: (int(v) if isinstance(v, int) else None) for k, v in cmap_first.items()},
                "rows_10": rows_10
            })
        else:
            rejected.append({
                "group_id": g["group_id"],
                "source_table_ids": g["source_table_ids"],
                "reason": f"hits={hits} (<2) o empty_ratio={empty_ratio:.2f} (> {(1.0-float(min_content)):.2f})"
            })
        if verbose:
            print(f"[{g['group_id']}] hits={hits} empty_ratio={empty_ratio:.2f} keep={keep}")

    result = {
        "doc_id": doc_id,
        "ir_version": ir.get("ir_version", ""),
        "tables_for_llm": out_groups,
        "summary": {
            "groups_total": len(groups),
            "eligible": len(out_groups),
            "rejected": len(rejected)
        },
        "debug_rejected": rejected
    }

    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if verbose:
        print(f"Escribí {out_path} con {len(out_groups)} grupos elegibles de {len(groups)} grupos.")

def main():
    p = argparse.ArgumentParser(description="Genera tables_for_llm.json a partir de ir.json (DOCX IR). Programa independiente.")
    p.add_argument("--ir", type=Path, default=Path("output_ir.json"), help="Ruta al IR (.json).")
    p.add_argument("--out", type=Path, default=Path("tables_for_llm.json"), help="Ruta de salida.")
    p.add_argument("--max-rows", type=int, default=10, help="Filas por grupo para el LLM.")
    p.add_argument("--min-content", type=float, default=0.75, help="Fracción mínima de celdas NO vacías en primeras N filas.")
    p.add_argument("--verbose", action="store_true")
    args = p.parse_args()
    build_tables_for_llm(args.ir, args.out, args.max_rows, args.min_content, args.verbose)

if __name__ == "__main__":
    main()
