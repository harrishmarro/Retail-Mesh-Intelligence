@echo off
rem Retail-Mesh quickstart for Windows: environment, reviewed database,
rem knowledge graph validation + reproducible demo, then both servers.
rem Usage: quickstart.bat [--semantic-only]
setlocal
cd /d "%~dp0"
if not defined VIRTUAL_ENV (
  if not exist .venv\Scripts\python.exe py -3 -m venv .venv || goto :error
  call .venv\Scripts\activate.bat
)
python -m pip install --quiet --disable-pip-version-check -r requirements.txt || goto :error
if /i not "%~1"=="--semantic-only" (
  if not exist data\preprocessed\retail_mesh.db (
    python src\main.py --init-only || goto :error
  ) else (
    python scripts\check_database.py data\preprocessed\retail_mesh.db || echo WARNING: data\preprocessed\retail_mesh.db is an old fixture database. Rename it and rerun quickstart.bat to rebuild.
  )
)
if not exist data\knowledge_graph\retail-mesh-kg.ttl (
  python src\semantic_main.py build || goto :error
) else (
  python src\semantic_main.py validate || goto :error
)
python src\semantic_main.py demo || goto :error
python src\semantic_main.py demo --check || goto :error
if /i "%~1"=="--semantic-only" (
  python src\semantic_main.py serve --port 8001
  goto :eof
)
start "Retail-Mesh knowledge graph" python src\semantic_main.py serve --port 8001
python src\main.py --port 8000
goto :eof
:error
echo Quickstart failed.
exit /b 1
