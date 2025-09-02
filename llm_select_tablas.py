#!/usr/bin/env python3
# llm_select_tablas.py
"""
Selector LLM para DOCX IR (programa nuevo).
- Entrada:
    --tables  -> tables_for_llm.json generado por tablas_for_llm.py
    --ir      -> ir.json original (para devolver tablas al cliente)
- Salidas:
    1) tables_llm_decisions.json   (pass/false por grupo elegible)
    2) tables_selected_client.json (tablas originales del IR para los grupos con pass=true)
"""

import argparse
import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional

from openai import OpenAI

# =========================
# Configuración LLM (igual que run_selector_all (2).py)
# =========================
client = OpenAI()
MODEL_NAME = "gpt-5-nano"  # usa el mismo modelo que ya configuraste (no enviar temperature si no lo soporta)

SYSTEM_PROMPT = (
    "Eres un verificador estricto de tablas de licitación. "
    "No inventas datos. Tu tarea es confirmar si en las primeras 10 filas hay al menos "
    "un producto/servicio REAL (descripción sustantiva). Ignora encabezados o lenguaje administrativo "
    "como criterio primario."
)

USER_PROMPT_TEMPLATE = (
    "Revisa SOLO las PRIMERAS 10 FILAS (o todas si hay menos).\n"
    "Decide si hay AL MENOS 1 fila que describa un producto/servicio REAL "
    "(descripción sustantiva, no una instrucción genérica). "
    "Ignora encabezados o lenguaje administrativo como criterio primario.\n"
    "Si aceptas pero no ves cantidades numéricas en estas filas, incluye warning=\"sin_cantidades\".\n\n"
    "Entrada (headers + filas de ejemplo):\n{preview_json}\n\n"
    "Responde SOLO en JSON (una línea): "
    "{{\"pass\": true/false, \"confidence\": 0.0-1.0, \"reason\": \"<12 palabras>\", \"warning\": \"opcional\"}}"
)

# =========================
# Utilidades (mismas ideas que el original)
# =========================
NEG_TOKENS = {"formato", "especificaciones", "evaluación", "evaluacion", "describir", "subtotal", "total", "iva"}
NUM_RE = re.compile(r"\d+([.,]\d+)?")

def lower_noacc(s: Optional[str]) -> str:
    s = (s or "")
    s = "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")
    return s.lower().strip()

def norm(s: Optional[str]) -> str:
    s = (s or "").replace("\xa0", " ").replace("\t", " ")
    return " ".join(s.split())

def llm_call(system_prompt: str, user_prompt: str) -> str:
    resp = client.chat.completions.create(
        model=MODEL_NAME,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user",   "content": user_prompt}
        ]
        # no enviar temperature si el modelo no lo soporta
    )
    return resp.choices[0].message.content

# =========================
# Núcleo para este programa
# =========================
def run_selector(ir_path: Path,
                 tables_for_llm_path: Path,
                 out_decisions: Path,
                 out_selected: Path,
                 verbose: bool = True) -> None:
    # Cargar insumos
    tables_payload = json.loads(tables_for_llm_path.read_text(encoding="utf-8"))
    ir_payload = json.loads(ir_path.read_text(encoding="utf-8"))

    doc_id = tables_payload.get("doc_id") or ir_payload.get("doc_id") or "unknown_doc"
    groups: List[Dict[str, Any]] = tables_payload.get("tables_for_llm", [])

    # Para extraer las tablas originales del IR (entregable)
    ir_tables = (ir_payload.get("document") or {}).get("tables", []) or []
    by_id = {}
    for t in ir_tables:
        tid = t.get("table_id") or t.get("id")
        if tid:
            by_id[str(tid)] = t

    results: List[Dict[str, Any]] = []

    for g in groups:
        group_id = g.get("group_id")
        src_ids = g.get("source_table_ids", [])
        headers = g.get("headers_clean", [])
        rows_10 = g.get("rows_10", []) or []

        # Métricas (solo auditoría; NO descartan en C)
        total_cells = sum(len(r) for r in rows_10)
        empty_cells = 0
        qty_rows = 0
        neg_hits = set()

        for row in rows_10:
            vals = [norm(v) for v in row]
            empty_cells += sum(1 for v in vals if v == "")
            if any(NUM_RE.search(v.replace(" ", "")) for v in vals):
                qty_rows += 1
            flat = lower_noacc(" ".join(vals))
            for tok in NEG_TOKENS:
                if tok in flat:
                    neg_hits.add(tok)

        empty_ratio = (empty_cells / total_cells) if total_cells else 1.0
        qty_present_ratio = (qty_rows / len(rows_10)) if rows_10 else 0.0

        # Construir preview EXACTO en forma/espíritu del original
        # (Usamos la clave "table_id" en el preview para mantener máxima similitud)
        preview = {
            "doc_id": doc_id,
            "table_id": group_id,
            "headers": headers,
            "row_examples": [
                {"row_number": i + 1, "cells": list(r)} for i, r in enumerate(rows_10)
            ]
        }

        user_prompt = USER_PROMPT_TEMPLATE.format(preview_json=json.dumps(preview, ensure_ascii=False))

        # Llamada LLM
        resp_text = llm_call(SYSTEM_PROMPT, user_prompt)
        try:
            llm_dec = json.loads(resp_text)
        except Exception:
            llm_dec = {"pass": False, "confidence": 0.0, "reason": "json_parse_error"}

        results.append({
            "group_id": group_id,
            "source_table_ids": src_ids,
            "decision": llm_dec,
            "metrics": {
                "empty_cell_ratio_first10": round(empty_ratio, 3),
                "qty_present_first10": round(qty_present_ratio, 3),
                "neg_hits_first10": sorted(list(neg_hits)),
                "sampled_rows": len(rows_10)
            },
            "preview": preview
        })

        if verbose:
            status = "PASS" if llm_dec.get("pass") else "FAIL"
            print(f"[C] {group_id} -> {status} | conf={llm_dec.get('confidence')} | reason={llm_dec.get('reason')}")

    # 1) JSON de decisiones (true/false) por cada grupo elegible
    decisions_obj = {
        "doc_id": doc_id,
        "results": results
    }
    out_decisions.write_text(json.dumps(decisions_obj, ensure_ascii=False, indent=2), encoding="utf-8")
    if verbose:
        print(f"[C] Escrito {out_decisions}")

    # 2) JSON de tablas seleccionadas (solo pass=true) EXTRAÍDAS DIRECTO DEL IR
    pass_groups = [r for r in results if bool(r.get("decision", {}).get("pass"))]
    selected_groups: List[Dict[str, Any]] = []

    for r in pass_groups:
        gids = r.get("source_table_ids", [])
        tables_orig = []
        missing = []
        for tid in gids:
            t = by_id.get(str(tid))
            if t is not None:
                # Copia directa tal cual del IR
                tables_orig.append(t)
            else:
                missing.append(tid)

        selected_groups.append({
            "group_id": r.get("group_id"),
            "source_table_ids": gids,
            "tables": tables_orig,
            "missing_table_ids": missing  # por auditoría si faltara alguna
        })

    selected_obj = {
        "doc_id": doc_id,
        "selected_count": len(selected_groups),
        "groups": selected_groups
    }
    out_selected.write_text(json.dumps(selected_obj, ensure_ascii=False, indent=2), encoding="utf-8")
    if verbose:
        print(f"[C] Escrito {out_selected}")

# =========================
# CLI
# =========================
def main():
    ap = argparse.ArgumentParser(description="Selector LLM (C) para tables_for_llm.json + ir.json (DOCX IR).")
    ap.add_argument("--tables", type=Path, required=True, help="Ruta a tables_for_llm.json (salida de tablas_for_llm.py).")
    ap.add_argument("--ir", type=Path, required=True, help="Ruta a ir.json original.")
    ap.add_argument("--out-decisions", type=Path, default=Path("tables_llm_decisions.json"),
                    help="Archivo JSON de decisiones pass/false por grupo elegible.")
    ap.add_argument("--out-selected", type=Path, default=Path("tables_selected_client.json"),
                    help="Archivo JSON con tablas originales del IR para pass=true.")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    run_selector(args.ir, args.tables, args.out_decisions, args.out_selected, args.verbose)

if __name__ == "__main__":
    main()
