# Document Extractor - DOCX IR Processing

Sistema para extraer y procesar tablas de documentos DOCX usando análisis LLM.

## Componentes

### 1. `ir.py`
Extrae párrafos y tablas de archivos DOCX, generando un archivo IR (Intermediate Representation) en JSON.

**Uso:**
```bash
python ir.py input_docs/documento.docx --output output/documento_ir.json
```

**Características:**
- Manejo robusto de celdas unidas (merged cells)
- Extracción de texto normalizado
- Generación de metadatos del documento

### 2. `tablas_for_llm.py`
Procesa las tablas del IR para preparar datos optimizados para análisis LLM.

**Uso:**
```bash
python tablas_for_llm.py --ir output/documento_ir.json --output output/documento_tables_for_llm.json
```

**Características:**
- Limpieza y normalización de headers
- Agrupación inteligente de tablas relacionadas
- Muestreo de las primeras 10 filas para análisis

### 3. `llm_select_tablas.py`
Utiliza LLM (GPT) para seleccionar tablas que contienen productos/servicios reales.

**Uso:**
```bash
python llm_select_tablas.py --tables output/documento_tables_for_llm.json --ir output/documento_ir.json --out-decisions output/documento_decisions.json --out-selected output/documento_selected.json
```

**Salidas:**
- `*_decisions.json`: Decisiones pass/fail por cada grupo de tablas
- `*_selected.json`: Tablas originales seleccionadas del IR

## Instalación

1. Crear entorno virtual:
```bash
python -m venv venv
source venv/bin/activate  # En Windows: venv\Scripts\activate
```

2. Instalar dependencias:
```bash
pip install python-docx openai
```

3. Configurar OpenAI API key:
```bash
export OPENAI_API_KEY="tu-api-key"
```

## Flujo de Trabajo

```bash
# 1. Extraer IR del DOCX
python ir.py input_docs/documento.docx --output output/documento_ir.json

# 2. Preparar tablas para LLM
python tablas_for_llm.py --ir output/documento_ir.json --output output/documento_tables_for_llm.json

# 3. Seleccionar tablas con LLM
python llm_select_tablas.py --tables output/documento_tables_for_llm.json --ir output/documento_ir.json --out-decisions output/documento_decisions.json --out-selected output/documento_selected.json
```

## Estructura de Directorios

```
extractor_productos_docx/
├── input_docs/          # Documentos DOCX de entrada
├── output/              # Archivos JSON generados
├── ir.py               # Extractor principal
├── tablas_for_llm.py   # Procesador de tablas
├── llm_select_tablas.py # Selector LLM
└── README.md           # Este archivo
```

## Configuración LLM

El sistema utiliza el modelo `gpt-5-nano` por defecto. Para cambiar el modelo, edita la variable `MODEL_NAME` en `llm_select_tablas.py`.
