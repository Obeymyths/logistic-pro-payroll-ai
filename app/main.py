from __future__ import annotations
import os, sqlite3, secrets, json, uuid, hashlib
from datetime import datetime, date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Optional
import httpx
from fastapi import FastAPI, HTTPException, Depends, Header, UploadFile, File
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ConfigDict

ROOT = Path(__file__).resolve().parent
DB_PATH = os.getenv("DATABASE_PATH", "payroll.db")
ADMIN_TOKEN = os.getenv("APP_ADMIN_TOKEN", "")
PAYMENTS_ENABLED = os.getenv("PAYMENTS_ENABLED", "false").lower() == "true"
app = FastAPI(title="Logistic Pro Payroll AI", version="0.1.0", docs_url="/api/docs")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

# Demo calculation only. Tax law, withholding tables, benefit plans, garnishments,
# state/local rules and wage-hour rules require a certified payroll provider/review.
def money(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn
def init_db():
    with db() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS employees(id INTEGER PRIMARY KEY, employee_code TEXT UNIQUE NOT NULL, first_name TEXT NOT NULL, last_name TEXT NOT NULL, email TEXT, department TEXT, pay_type TEXT NOT NULL DEFAULT 'hourly', hourly_rate REAL NOT NULL DEFAULT 0, annual_salary REAL NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS payruns(id INTEGER PRIMARY KEY, period_start TEXT NOT NULL, period_end TEXT NOT NULL, pay_date TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'draft', created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS payslips(id INTEGER PRIMARY KEY, payrun_id INTEGER NOT NULL REFERENCES payruns(id), employee_id INTEGER NOT NULL REFERENCES employees(id), regular_hours REAL NOT NULL, overtime_hours REAL NOT NULL, gross REAL NOT NULL, tax_estimate REAL NOT NULL, other_deductions REAL NOT NULL, net_estimate REAL NOT NULL, created_at TEXT NOT NULL, UNIQUE(payrun_id,employee_id));
        CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, event TEXT NOT NULL, detail TEXT NOT NULL, created_at TEXT NOT NULL);
        ''')

def audit(event, detail):
    with db() as c: c.execute("INSERT INTO audit(event,detail,created_at) VALUES(?,?,?)", (event, detail[:1000], datetime.utcnow().isoformat()))

def auth(authorization: Optional[str] = Header(default=None)):
    if not ADMIN_TOKEN or len(ADMIN_TOKEN) < 24:
        raise HTTPException(503, "Set APP_ADMIN_TOKEN to a unique secret of at least 24 characters before using the API.")
    token = authorization.removeprefix("Bearer ") if authorization else ""
    if not secrets.compare_digest(token, ADMIN_TOKEN): raise HTTPException(401, "Unauthorized")
    return True

class EmployeeIn(BaseModel):
    employee_code: str = Field(min_length=1, max_length=40)
    first_name: str = Field(min_length=1, max_length=80)
    last_name: str = Field(min_length=1, max_length=80)
    email: Optional[str] = None
    department: Optional[str] = None
    pay_type: str = "hourly"
    hourly_rate: float = Field(default=0, ge=0)
    annual_salary: float = Field(default=0, ge=0)
class RunIn(BaseModel):
    period_start: date
    period_end: date
    pay_date: date
    regular_hours: float = Field(default=80, ge=0, le=500)
    overtime_hours: float = Field(default=0, ge=0, le=300)
    withholding_percent: float = Field(default=20, ge=0, le=60)
    other_deductions: float = Field(default=0, ge=0)
class StatusIn(BaseModel): status: str
class AIIn(BaseModel): provider: str; message: str = Field(min_length=1, max_length=4000)

@app.on_event("startup")
def startup(): init_db()

@app.get("/", response_class=HTMLResponse)
def home(): return (ROOT / "static/index.html").read_text()
@app.get("/api/health")
def health(): return {"ok": True, "payments_enabled": PAYMENTS_ENABLED, "mode": "development"}

@app.get("/api/summary")
def summary(_: bool=Depends(auth)):
    with db() as c:
        employees=c.execute("SELECT COUNT(*) n FROM employees WHERE active=1").fetchone()["n"]
        runs=c.execute("SELECT COUNT(*) n FROM payruns").fetchone()["n"]
        latest=c.execute("SELECT COALESCE(SUM(net_estimate),0) n FROM payslips WHERE payrun_id=(SELECT MAX(id) FROM payruns)").fetchone()["n"]
    return {"active_employees":employees,"payruns":runs,"latest_net_estimate":round(latest,2),"payments_enabled":PAYMENTS_ENABLED}

@app.get("/api/employees")
def employees(_: bool=Depends(auth)):
    with db() as c: rows=c.execute("SELECT * FROM employees ORDER BY last_name,first_name").fetchall()
    return [dict(r) for r in rows]
@app.post("/api/employees")
def add_employee(x: EmployeeIn, _: bool=Depends(auth)):
    if x.pay_type not in ("hourly","salary"): raise HTTPException(400,"pay_type must be hourly or salary")
    try:
        with db() as c:
            cur=c.execute("INSERT INTO employees(employee_code,first_name,last_name,email,department,pay_type,hourly_rate,annual_salary,created_at) VALUES(?,?,?,?,?,?,?,?,?)",(x.employee_code,x.first_name,x.last_name,x.email,x.department,x.pay_type,x.hourly_rate,x.annual_salary,datetime.utcnow().isoformat()))
            eid=cur.lastrowid
    except sqlite3.IntegrityError: raise HTTPException(409,"Employee code already exists")
    audit("employee.created",f"employee_id={eid}; code={x.employee_code}")
    return {"id":eid,"created":True}
@app.patch("/api/employees/{eid}/deactivate")
def deactivate(eid:int, _:bool=Depends(auth)):
    with db() as c: cur=c.execute("UPDATE employees SET active=0 WHERE id=?",(eid,))
    if not cur.rowcount: raise HTTPException(404,"Employee not found")
    audit("employee.deactivated",f"employee_id={eid}"); return {"ok":True}

@app.post("/api/payruns")
def create_payrun(x:RunIn, _:bool=Depends(auth)):
    if x.period_end < x.period_start: raise HTTPException(400,"Period end must not precede start")
    with db() as c:
        cur=c.execute("INSERT INTO payruns(period_start,period_end,pay_date,status,created_at) VALUES(?,?,?,'draft',?)",(str(x.period_start),str(x.period_end),str(x.pay_date),datetime.utcnow().isoformat()))
        rid=cur.lastrowid
        emps=c.execute("SELECT * FROM employees WHERE active=1").fetchall()
        for e in emps:
            regular = money((e['annual_salary']/26) if e['pay_type']=='salary' else x.regular_hours*e['hourly_rate'])
            ot = money(0 if e['pay_type']=='salary' else x.overtime_hours*e['hourly_rate']*1.5)
            gross=money(regular+ot); tax=money(gross*Decimal(str(x.withholding_percent))/100); ded=money(x.other_deductions); net=money(gross-tax-ded)
            c.execute("INSERT INTO payslips(payrun_id,employee_id,regular_hours,overtime_hours,gross,tax_estimate,other_deductions,net_estimate,created_at) VALUES(?,?,?,?,?,?,?,?,?)",(rid,e['id'],x.regular_hours,x.overtime_hours,float(gross),float(tax),float(ded),float(net),datetime.utcnow().isoformat()))
    audit("payrun.created",f"payrun_id={rid}; employee_count={len(emps)}; status=draft")
    return {"id":rid,"status":"draft","employee_count":len(emps),"warning":"All tax and net figures are estimates, not filing-ready payroll calculations."}

@app.get("/api/payruns")
def list_runs(_:bool=Depends(auth)):
    with db() as c: rows=c.execute("SELECT p.*,COUNT(s.id) employee_count,COALESCE(SUM(s.gross),0) gross_total,COALESCE(SUM(s.net_estimate),0) net_total FROM payruns p LEFT JOIN payslips s ON s.payrun_id=p.id GROUP BY p.id ORDER BY p.id DESC").fetchall()
    return [dict(r) for r in rows]
@app.get("/api/payruns/{rid}")
def run_detail(rid:int, _:bool=Depends(auth)):
    with db() as c:
        run=c.execute("SELECT * FROM payruns WHERE id=?",(rid,)).fetchone()
        if not run: raise HTTPException(404,"Payrun not found")
        slips=c.execute("SELECT s.*,e.employee_code,e.first_name,e.last_name,e.department FROM payslips s JOIN employees e ON e.id=s.employee_id WHERE s.payrun_id=? ORDER BY e.last_name,e.first_name",(rid,)).fetchall()
    return {"run":dict(run),"payslips":[dict(s) for s in slips]}
@app.post("/api/payruns/{rid}/status")
def update_status(rid:int,x:StatusIn, _:bool=Depends(auth)):
    allowed={"draft","reviewed","approved"}
    if x.status not in allowed: raise HTTPException(400,"Allowed statuses: draft, reviewed, approved")
    with db() as c:
        r=c.execute("SELECT status FROM payruns WHERE id=?",(rid,)).fetchone()
        if not r: raise HTTPException(404,"Payrun not found")
        # Prevent jumping straight from draft to approved.
        if x.status=="approved" and r['status']!="reviewed": raise HTTPException(409,"A payrun must be marked reviewed before approval")
        c.execute("UPDATE payruns SET status=? WHERE id=?",(x.status,rid))
    audit("payrun.status_changed",f"payrun_id={rid}; status={x.status}")
    return {"ok":True,"status":x.status,"note":"Approval records intent only. No money is moved by this application."}

@app.get("/api/audit")
def audit_log(_:bool=Depends(auth)):
    with db() as c: rows=c.execute("SELECT * FROM audit ORDER BY id DESC LIMIT 100").fetchall()
    return [dict(r) for r in rows]

@app.post("/api/reference-image")
async def reference_image(file:UploadFile=File(...), _:bool=Depends(auth)):
    if file.content_type not in ("image/png","image/jpeg","image/webp"): raise HTTPException(415,"Upload PNG, JPEG, or WebP only")
    data=await file.read(8*1024*1024+1)
    if len(data)>8*1024*1024: raise HTTPException(413,"Image must be 8 MB or smaller")
    # Stored locally as a development reference; production should use private object storage and retention policy.
    folder=ROOT/"uploads"; folder.mkdir(exist_ok=True)
    ext={"image/png":".png","image/jpeg":".jpg","image/webp":".webp"}[file.content_type]
    name=secrets.token_hex(16)+ext; (folder/name).write_bytes(data)
    audit("reference_image.uploaded",f"file={name}; bytes={len(data)}")
    return {"ok":True,"filename":name,"note":"Reference image stored privately for UI review; not used to create or alter negotiable instruments."}

async def ask_openai_compatible(base_url, key, model, message):
    if not key or not model: raise HTTPException(400,"This provider is not configured. Add its server-side API key and model in .env.")
    async with httpx.AsyncClient(timeout=45) as client:
        r=await client.post(base_url+"/chat/completions",headers={"Authorization":f"Bearer {key}"},json={"model":model,"messages":[{"role":"system","content":"You are Logistic Pro Payroll AI, an administrative assistant. You may explain payroll records and prepare draft workflows. Never invent payroll, tax, employee, bank, or payment facts. Never claim a payment was sent. Tax figures in this app are estimates until verified by a qualified payroll provider."},{"role":"user","content":message}]})
        if r.status_code>=400: raise HTTPException(502,f"AI provider error ({r.status_code})")
        return r.json()["choices"][0]["message"]["content"]
@app.post("/api/ai")
async def ai_chat(x:AIIn, _:bool=Depends(auth)):
    p=x.provider.lower()
    if p=="openai": answer=await ask_openai_compatible("https://api.openai.com/v1",os.getenv("OPENAI_API_KEY"),os.getenv("OPENAI_MODEL"),x.message)
    elif p=="deepseek": answer=await ask_openai_compatible("https://api.deepseek.com/v1",os.getenv("DEEPSEEK_API_KEY"),os.getenv("DEEPSEEK_MODEL"),x.message)
    elif p=="anthropic":
        key=os.getenv("ANTHROPIC_API_KEY"); model=os.getenv("ANTHROPIC_MODEL")
        if not key or not model: raise HTTPException(400,"Claude is not configured. Add ANTHROPIC_API_KEY and ANTHROPIC_MODEL in .env.")
        async with httpx.AsyncClient(timeout=45) as client:
            r=await client.post("https://api.anthropic.com/v1/messages",headers={"x-api-key":key,"anthropic-version":"2023-06-01","content-type":"application/json"},json={"model":model,"max_tokens":1200,"system":"You are Logistic Pro Payroll AI. Never invent payroll facts or claim to send payments. Tax values in the app are estimates until verified by a qualified provider.","messages":[{"role":"user","content":x.message}]})
            if r.status_code>=400: raise HTTPException(502,f"Anthropic error ({r.status_code})")
            answer="\n".join(z.get("text","") for z in r.json().get("content",[]))
    else: raise HTTPException(400,"provider must be openai, anthropic, or deepseek")
    audit("ai.query",f"provider={p}")
    return {"provider":p,"answer":answer}

@app.post("/api/payments/submit")
def submit_payment(_:bool=Depends(auth)):
    if not PAYMENTS_ENABLED: raise HTTPException(503,"Payments are disabled. Connect and certify a payroll/payment provider adapter before enabling disbursements.")
    raise HTTPException(501,"No payment provider adapter is installed. This endpoint intentionally fails closed.")
