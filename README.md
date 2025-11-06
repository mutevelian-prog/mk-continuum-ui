
MK Continuum Full Assessment package

Contents:
- index.html (paginated UI)
- loop_server.py (FastAPI backend)
- data/questions.json (85 placeholder questions - replace via admin upload)
- README: instructions to run and upload questions CSV via /admin/upload_questions

To run:
1. python -m venv .venv
2. source .venv/bin/activate
3. pip install -r requirements.txt
4. export MK_ADMIN_KEY='your_admin_key' (optional)
5. uvicorn loop_server:app --reload --port 8000
6. Open index.html via GitHub Pages or static host. Edit API_BASE in index.html to your backend URL.
7. (Optional) Replace questions by uploading CSV to /admin/upload_questions (form-data: file, admin_key)

CSV format for questions: header row with 'key' and 'text' columns.
