import os, json, sqlite3, uuid, datetime, csv, io
from fastapi import FastAPI, HTTPException, UploadFile, File, Form, Query
from fastapi.responses import FileResponse, StreamingResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("MK_DB_PATH", os.path.join(BASE_DIR, "data", "mk_continuum.db"))
QUESTIONS_PATH = os.path.join(BASE_DIR, "data", "questions.json")
REPORTS_DIR = os.path.join(BASE_DIR, "reports")
ADMIN_KEY = os.environ.get("MK_ADMIN_KEY", "loop-admin-2025")

os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
os.makedirs(REPORTS_DIR, exist_ok=True)

app = FastAPI(title="MK Continuum Full Assessment Backend")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

def init_db():
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute("""CREATE TABLE IF NOT EXISTS participants (
        id TEXT PRIMARY KEY,
        code TEXT,
        started_at TEXT,
        completed_at TEXT
    )""")
    cur.execute("""CREATE TABLE IF NOT EXISTS responses (
        id TEXT PRIMARY KEY,
        participant_id TEXT,
        question_key TEXT,
        answer TEXT,
        created_at TEXT
    )""")
    cur.execute("""CREATE TABLE IF NOT EXISTS summaries (
        id TEXT PRIMARY KEY,
        participant_id TEXT,
        summary_json TEXT,
        created_at TEXT
    )""")
    con.commit()
    con.close()

init_db()

def load_questions():
    with open(QUESTIONS_PATH, 'r', encoding='utf-8') as f:
        return json.load(f)

class StartReq(BaseModel):
    participant_code: str = None

class SubmitReq(BaseModel):
    participant_id: str
    question_key: str
    answer: str

class CompleteReq(BaseModel):
    participant_id: str

@app.get("/questions")
async def get_questions():
    return load_questions()

@app.post("/start_loop")
async def start_loop(req: StartReq):
    pid = str(uuid.uuid4())
    code = req.participant_code or pid[:8]
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute("INSERT INTO participants (id, code, started_at) VALUES (?,?,?)", (pid, code, datetime.datetime.utcnow().isoformat()+'Z'))
    con.commit(); con.close()
    return {"participant_id": pid, "participant_code": code}

@app.post("/submit_response")
async def submit_response(req: SubmitReq):
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute("SELECT id FROM participants WHERE id = ?", (req.participant_id,))
    if not cur.fetchone():
        con.close()
        raise HTTPException(status_code=404, detail="participant not found")
    rid = str(uuid.uuid4())
    cur.execute("INSERT INTO responses (id, participant_id, question_key, answer, created_at) VALUES (?,?,?,?,?)",
                (rid, req.participant_id, req.question_key, req.answer, datetime.datetime.utcnow().isoformat()+'Z'))
    con.commit(); con.close()
    return {"status":"ok", "response_id": rid}

@app.post("/complete_loop")
async def complete_loop(req: CompleteReq):
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute("SELECT id FROM participants WHERE id = ?", (req.participant_id,))
    if not cur.fetchone():
        con.close()
        raise HTTPException(status_code=404, detail="participant not found")
    cur.execute("UPDATE participants SET completed_at = ? WHERE id = ?", (datetime.datetime.utcnow().isoformat()+'Z', req.participant_id))
    # compute simple summary
    cur.execute("SELECT question_key, answer FROM responses WHERE participant_id = ?", (req.participant_id,))
    rows = cur.fetchall()
    answers = {r[0]: r[1] for r in rows}
    total_words = sum(len(a.split()) for a in answers.values()) if answers else 0
    reflection_hits = sum(1 for a in answers.values() if any(k in a.lower() for k in ['learn','surpris','resonat','realiz','golden'])) 
    summary = {
        "participant_id": req.participant_id,
        "total_answers": len(answers),
        "total_words": total_words,
        "reflection_hits": reflection_hits,
        "answers": answers
    }
    sid = str(uuid.uuid4())
    cur.execute("INSERT INTO summaries (id, participant_id, summary_json, created_at) VALUES (?,?,?,?)",
                (sid, req.participant_id, json.dumps(summary, ensure_ascii=False), datetime.datetime.utcnow().isoformat()+'Z'))
    con.commit(); con.close()
    return {"status":"completed", "participant_summary": summary}

@app.post("/admin/upload_questions")
async def upload_questions(file: UploadFile = File(...), admin_key: str = Form(...)):
    if admin_key != ADMIN_KEY:
        raise HTTPException(status_code=401, detail="invalid admin key")
    content = await file.read()
    # Expect CSV with columns key,text
    try:
        text = content.decode('utf-8').splitlines()
        reader = csv.DictReader(text)
        qs = []
        for row in reader:
            if 'key' in row and 'text' in row:
                qs.append({"key": row['key'], "text": row['text']})
        if not qs:
            raise Exception("no questions found in CSV - need columns 'key' and 'text'")
        with open(QUESTIONS_PATH, 'w', encoding='utf-8') as f:
            json.dump(qs, f, ensure_ascii=False, indent=2)
        return {"status":"ok", "count": len(qs)}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/group_report")
async def group_report(format: str = Query('pdf'), admin_key: str = Query(None)):
    if admin_key != ADMIN_KEY:
        raise HTTPException(status_code=401, detail="invalid admin key")
    # aggregate
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute("SELECT id FROM participants WHERE completed_at IS NOT NULL")
    parts = [r[0] for r in cur.fetchall()]
    per = []
    for pid in parts:
        cur.execute("SELECT question_key, answer FROM responses WHERE participant_id = ?", (pid,))
        rows = cur.fetchall()
        answers = {r[0]: r[1] for r in rows}
        per.append({"participant_id": pid, "answers": answers, "total_answers": len(answers)})
    con.close()
    # CSV
    if format == 'csv':
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(['participant_id','total_answers','answers_json'])
        for p in per:
            writer.writerow([p['participant_id'], p['total_answers'], json.dumps(p['answers'], ensure_ascii=False)])
        output.seek(0)
        return StreamingResponse(io.BytesIO(output.getvalue().encode('utf-8')), media_type='text/csv',
                                 headers={'Content-Disposition':'attachment; filename=group_report.csv'})
    # PDF
    pdf_path = os.path.join(REPORTS_DIR, f'group_report_{datetime.datetime.utcnow().isoformat().replace(':','-')}.pdf')
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=letter)
    y = 750
    c.setFont('Helvetica', 12)
    c.drawString(40, y, 'MK Continuum — Group Report')
    y -= 24
    for p in per:
        if y < 120:
            c.showPage(); y = 750
        c.drawString(40, y, f"Participant: {p['participant_id']} Answers: {p['total_answers']}")
        y -= 16
        for k,v in p['answers'].items():
            short = (v[:120] + '...') if len(v)>120 else v
            c.drawString(60, y, f"{k}: {short}")
            y -= 12
        y -= 8
    c.save()
    buffer.seek(0)
    with open(pdf_path, 'wb') as f:
        f.write(buffer.getvalue())
    return FileResponse(pdf_path, media_type='application/pdf', filename=os.path.basename(pdf_path))
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse

# Serve the static files (frontend)
frontend_dir = os.path.join(BASE_DIR, "static")
if os.path.exists(frontend_dir):
    app.mount("/", StaticFiles(directory=frontend_dir, html=True), name="static")
else:
    @app.get("/", response_class=HTMLResponse)
    async def root():
        return "<h2>Frontend not found — make sure your static/index.html is uploaded.</h2>"

