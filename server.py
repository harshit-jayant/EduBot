"""EduBot local API. Run with: python server.py"""
import csv, io, json, os, re, secrets, sqlite3
from urllib.error import URLError
from urllib.request import Request, urlopen
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path
from flask import Flask, g, jsonify, request, send_file, send_from_directory
from prometheus_flask_exporter import PrometheusMetrics
from pypdf import PdfReader
from openpyxl import load_workbook
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

ROOT=Path(__file__).parent; DB_PATH=ROOT/"edubot.db"; UPLOAD_DIR=ROOT/"uploads"; MAX_BOOK_BYTES=250*1024*1024
OLLAMA_URL=os.environ.get("OLLAMA_URL","http://127.0.0.1:11434"); OLLAMA_MODEL=os.environ.get("OLLAMA_MODEL","llama3.2:3b")
app=Flask(__name__); app.config.update(SECRET_KEY=os.environ.get("EDUBOT_SECRET",secrets.token_hex(32)),MAX_CONTENT_LENGTH=MAX_BOOK_BYTES); TOKENS={}
PrometheusMetrics(app)
def db():
 if "db" not in g:
  g.db=sqlite3.connect(DB_PATH); g.db.row_factory=sqlite3.Row; g.db.execute("PRAGMA foreign_keys=ON")
 return g.db
@app.teardown_appcontext
def close_db(_): 
 con=g.pop("db",None)
 if con: con.close()
def rows(items): return [dict(x) for x in items]
def column(con,table,name,kind):
 if name not in {x[1] for x in con.execute(f"PRAGMA table_info({table})")}: con.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
def init_db():
 UPLOAD_DIR.mkdir(exist_ok=True); con=sqlite3.connect(DB_PATH)
 con.executescript("""
 CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,name TEXT NOT NULL,email TEXT UNIQUE NOT NULL,password_hash TEXT NOT NULL,role TEXT NOT NULL,class_name TEXT,active INTEGER DEFAULT 1);
 CREATE TABLE IF NOT EXISTS user_classes(user_id INTEGER NOT NULL,class_name TEXT NOT NULL,PRIMARY KEY(user_id,class_name));
 CREATE TABLE IF NOT EXISTS password_reset_tokens(id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL,token TEXT UNIQUE NOT NULL,expires_at TEXT NOT NULL,used INTEGER DEFAULT 0);
 CREATE TABLE IF NOT EXISTS syllabus(id INTEGER PRIMARY KEY,subject TEXT NOT NULL,topics TEXT NOT NULL,created_by INTEGER,created_at TEXT DEFAULT CURRENT_TIMESTAMP);
 CREATE TABLE IF NOT EXISTS books(id INTEGER PRIMARY KEY,class_name TEXT NOT NULL,subject TEXT NOT NULL,filename TEXT NOT NULL,stored_filename TEXT,status TEXT DEFAULT 'ready',chunk_count INTEGER DEFAULT 0,uploaded_at TEXT DEFAULT CURRENT_TIMESTAMP);
 CREATE TABLE IF NOT EXISTS textbook_chunks(id INTEGER PRIMARY KEY,book_id INTEGER NOT NULL,class_name TEXT NOT NULL,subject TEXT NOT NULL,page_number INTEGER NOT NULL,content TEXT NOT NULL);
 CREATE VIRTUAL TABLE IF NOT EXISTS textbook_search USING fts5(content,content='textbook_chunks',content_rowid='id');
 CREATE TRIGGER IF NOT EXISTS textbook_chunks_ai AFTER INSERT ON textbook_chunks BEGIN INSERT INTO textbook_search(rowid,content) VALUES(new.id,new.content); END;
 CREATE TRIGGER IF NOT EXISTS textbook_chunks_ad AFTER DELETE ON textbook_chunks BEGIN INSERT INTO textbook_search(textbook_search,rowid,content) VALUES('delete',old.id,old.content); END;
 CREATE TABLE IF NOT EXISTS chat_history(id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL,class_name TEXT NOT NULL,question TEXT NOT NULL,answer TEXT NOT NULL,sources TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP);
 CREATE TABLE IF NOT EXISTS quizzes(id INTEGER PRIMARY KEY,title TEXT NOT NULL,class_name TEXT NOT NULL,subject TEXT NOT NULL,created_by INTEGER NOT NULL,assessment_type TEXT NOT NULL DEFAULT 'quiz',created_at TEXT DEFAULT CURRENT_TIMESTAMP);
 CREATE TABLE IF NOT EXISTS quiz_questions(id INTEGER PRIMARY KEY,quiz_id INTEGER NOT NULL,question_text TEXT NOT NULL,options TEXT NOT NULL,correct_option INTEGER NOT NULL,explanation TEXT,points INTEGER DEFAULT 1);
 CREATE TABLE IF NOT EXISTS quiz_submissions(id INTEGER PRIMARY KEY,quiz_id INTEGER NOT NULL,student_id INTEGER NOT NULL,score INTEGER NOT NULL DEFAULT 0,max_score INTEGER NOT NULL DEFAULT 0,answers TEXT NOT NULL,submitted_at TEXT DEFAULT CURRENT_TIMESTAMP);
 CREATE TABLE IF NOT EXISTS support_tickets(id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL,role TEXT NOT NULL,class_name TEXT,title TEXT NOT NULL,description TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'open',admin_response TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP,resolved_at TEXT);
 """)
 for n,k in [("active","INTEGER DEFAULT 1")]: column(con,"users",n,k)
 for n,k in [("stored_filename","TEXT"),("status","TEXT DEFAULT 'ready'"),("chunk_count","INTEGER DEFAULT 0"),("uploaded_at","TEXT")]: column(con,"books",n,k)
 column(con,"quizzes","assessment_type","TEXT NOT NULL DEFAULT 'quiz'")
 if not con.execute("SELECT 1 FROM users LIMIT 1").fetchone():
  seed=[("Maya Sharma","student@school.edu","student","Class 8"),("Aarav Sharma","aarav@school.edu","student","Class 8"),("Diya Patel","diya@school.edu","student","Class 8"),("Kabir Singh","kabir@school.edu","student","Class 8"),("Ananya Rao","ananya@school.edu","student","Class 8"),("Ms. Priya","teacher@school.edu","teacher","Class 8"),("School Admin","admin@school.edu","admin",None)]
  con.executemany("INSERT INTO users(name,email,password_hash,role,class_name) VALUES(?,?,?,?,?)",[(n,e,generate_password_hash("password123"),r,c) for n,e,r,c in seed])
 for u,c in con.execute("SELECT id,class_name FROM users WHERE role='teacher' AND class_name IS NOT NULL"): con.execute("INSERT OR IGNORE INTO user_classes VALUES(?,?)",(u,c))
 if not con.execute("SELECT 1 FROM quizzes LIMIT 1").fetchone():
  t_id=con.execute("SELECT id FROM users WHERE role='teacher' LIMIT 1").fetchone()
  tid=t_id[0] if t_id else 1
  q_cur=con.execute("INSERT INTO quizzes(title,class_name,subject,created_by) VALUES(?,?,?,?)",("Force & Pressure Conceptual Test","Class 8","Science",tid))
  qid=q_cur.lastrowid
  q_data=[
   ("What is force defined as in physical science?",json.dumps(["A change in state of energy","A push or pull acting upon an object","The internal temperature of an object","The total weight of an object"]),1,"Force is a push or pull on an object resulting from its interaction with another object (Science NCERT, Chapter 6).",1),
   ("What is the scientific formula for pressure?",json.dumps(["Pressure = Force × Area","Pressure = Force / Area","Pressure = Area / Force","Pressure = Mass × Acceleration"]),1,"Pressure is defined as the force acting per unit area: P = F / A (Science NCERT, Chapter 6, Page 101).",1),
   ("Why are the straps of school bags made broad and wide?",json.dumps(["To improve the aesthetic look","A larger surface area reduces the pressure on shoulders","A smaller area makes it easier to balance","To reduce the overall weight of the bag"]),1,"Because Pressure = Force / Area, increasing the surface area distributes the force and minimizes shoulder pressure.",1),
   ("Which force always opposes the relative motion between two surfaces in contact?",json.dumps(["Gravitational force","Electrostatic force","Friction","Magnetic force"]),2,"Friction is a contact force that acts parallel to contacting surfaces and opposes their relative motion.",1)
  ]
  for qtext,opts,c_opt,exp,pts in q_data:
   con.execute("INSERT INTO quiz_questions(quiz_id,question_text,options,correct_option,explanation,points) VALUES(?,?,?,?,?,?)",(qid,qtext,opts,c_opt,exp,pts))
  s_maya=con.execute("SELECT id FROM users WHERE email='student@school.edu'").fetchone()
  if s_maya:
   sub_ans=[
    {"question_id":1,"question_text":q_data[0][0],"options":json.loads(q_data[0][1]),"selected_option":1,"correct_option":1,"is_correct":True,"points_earned":1,"points":1,"explanation":q_data[0][3]},
    {"question_id":2,"question_text":q_data[1][0],"options":json.loads(q_data[1][1]),"selected_option":1,"correct_option":1,"is_correct":True,"points_earned":1,"points":1,"explanation":q_data[1][3]},
    {"question_id":3,"question_text":q_data[2][0],"options":json.loads(q_data[2][1]),"selected_option":1,"correct_option":1,"is_correct":True,"points_earned":1,"points":1,"explanation":q_data[2][3]},
    {"question_id":4,"question_text":q_data[3][0],"options":json.loads(q_data[3][1]),"selected_option":0,"correct_option":2,"is_correct":False,"points_earned":0,"points":1,"explanation":q_data[3][3]}
   ]
   con.execute("INSERT INTO quiz_submissions(quiz_id,student_id,score,max_score,answers) VALUES(?,?,?,?,?)",(qid,s_maya[0],3,4,json.dumps(sub_ans)))
 if not con.execute("SELECT 1 FROM chat_history LIMIT 1").fetchone():
  s_maya=con.execute("SELECT id,class_name FROM users WHERE email='student@school.edu'").fetchone()
  if s_maya:
   con.execute("INSERT INTO chat_history(user_id,class_name,question,answer,sources) VALUES(?,?,?,?,?)",(s_maya[0],s_maya[1],"What is friction?","Hey Maya! Great question! 🚀\n\nFriction is the contact force that opposes the relative motion between two surfaces in contact. Imagine sliding on a smooth polished floor with socks on versus running on rough gravel—the gravel stops you immediately because of higher friction!\n\n💡 **Did You Know?** Without friction, you wouldn't even be able to walk, write with a pencil, or stop your bicycle!","[{\"book\":\"Science NCERT.pdf\",\"chapter\":\"Chapter 6 — Pressure, Winds, Storms, and Cyclones\",\"page\":88,\"subject\":\"Science\"}]"))
 con.commit(); con.execute("INSERT INTO textbook_search(textbook_search) VALUES('rebuild')"); con.commit(); con.close()
def user(): return TOKENS.get(request.headers.get("Authorization","").removeprefix("Bearer "))
def auth(*roles):
 def deco(fn):
  @wraps(fn)
  def wrapped(*a,**kw):
   u=user()
   if not u:return jsonify(error="Please sign in to continue."),401
   if roles and u["role"] not in roles:return jsonify(error="You do not have permission for this action."),403
   return fn(u,*a,**kw)
  return wrapped
 return deco
def chunks(text):
 text=re.sub(r"\s+"," ",text).strip()
 for start in range(0,len(text),740):
  piece=text[start:start+900].strip()
  if len(piece)>=80:yield piece
def reset_link(con,user_id):
 con.execute("UPDATE password_reset_tokens SET used=1 WHERE user_id=? AND used=0",(user_id,)); token=secrets.token_urlsafe(32); expiry=(datetime.now(timezone.utc)+timedelta(hours=24)).isoformat()
 con.execute("INSERT INTO password_reset_tokens(user_id,token,expires_at) VALUES(?,?,?)",(user_id,token,expiry))
 return f"http://127.0.0.1:5000/reset-password?token={token}"
def get_available_ollama_model():
 try:
  req=Request(f"{OLLAMA_URL}/api/tags")
  with urlopen(req,timeout=2) as resp:
   data=json.loads(resp.read().decode())
   names=[m.get("name","") for m in data.get("models",[])]
   for m in names:
    if m==OLLAMA_MODEL or m.startswith(OLLAMA_MODEL.split(":")[0]): return m
   if names: return names[0]
 except Exception: pass
 return None

def extract_chapter(content):
 if not content: return "Chapter Reference"
 m=re.search(r"(?:Chapter|Unit)\s+\d+(?:\s*[—–\-:]\s*[^\n\r\d]{3,50}|\s+[A-Z][^\n\r]{3,50})",content,re.IGNORECASE)
 if m:
  ch=re.sub(r"\s+"," ",m.group(0)).strip()
  ch=re.split(r"\s+\d+$",ch)[0]
  return ch[:65]
 return "Chapter Reference"

def build_adaptive_prompt(question, context, class_name="Class 8"):
 grade=8
 m=re.search(r"\d+",class_name or "")
 if m:
  try: grade=int(m.group(0))
  except Exception: grade=8
 if grade<=7:
  lvl="""- LEVEL (Classes 5-7): Use simple, friendly words. Break concepts down into fun, everyday metaphors (like toys, playgrounds, or cartoons). Avoid heavy math or confusing jargon. Keep explanations bite-sized and cheerful."""
 elif grade==8:
  lvl="""- LEVEL (Class 8): Provide clear conceptual definitions with relatable everyday examples (bicycles, sports, kitchen science). Introduce basic formulas (e.g. P = F/A) and explain clearly what each letter means."""
 elif grade<=10:
  lvl="""- LEVEL (Classes 9-10): Provide academic rigor with standard scientific terminology, governing laws, and SI units. Include key equations, formulas, and step-by-step logic. Use modern technology analogies (automobiles, smartphones, space)."""
 else:
  lvl="""- LEVEL (Classes 11-12): Provide advanced theoretical depth, equations, variables, and problem-solving concepts. Maintain an inspiring, intellectually mature tone suited for pre-college students."""

 return f"""You are EduBot, an engaging, creative, and friendly AI learning mentor for school students.
Your mission is to make learning memorable, fun, and crystal clear.

ACCURACY RULES:
1. Answer using ONLY the textbook context below. Do not make up outside facts.
2. If the context does not support an answer, say exactly: I could not find an answer in the approved textbook.
3. Reference the Chapter and Page number from the textbook in your answer so students can open their study material.

GRADE LEVEL GUIDELINES:
{lvl}

ENGAGING & CREATIVE STYLE:
- Open with a warm, energetic greeting.
- Include a "💡 Fun Analogy / Real-World Example" section using a creative, relatable comparison.
- Use bold highlights and clear bullet points for readability.
- Keep the tone enthusiastic, supportive, and conversational.

TEXTBOOK CONTEXT:
{context}

STUDENT CLASS: {class_name}
STUDENT QUESTION: {question}

ANSWER:"""

def extract_direct_answer(question, parts, class_name="Class 8"):
 if not parts: return "I could not find an answer in the approved textbook."
 top=parts[0]
 content=top["content"].strip()
 chapter=top.get("chapter") or extract_chapter(content)
 return f"**From your {top['subject']} Textbook ({chapter}, Page {top['page_number']}):**\n\n{content}\n\n💡 *Tip: Check {top['filename']}, Page {top['page_number']} in your study material for diagrams and chapter questions!*"

def generate_rag_answer(question, context, parts=None, class_name="Class 8"):
 model=get_available_ollama_model()
 if not model:
  if parts: return extract_direct_answer(question, parts, class_name), False
  raise RuntimeError("Local AI model is unavailable. Start Ollama and run: ollama pull llama3.2:3b")
 prompt=build_adaptive_prompt(question, context, class_name)
 payload=json.dumps({"model":model,"prompt":prompt,"stream":False,"options":{"temperature":0.3}}).encode()
 try:
  req=Request(f"{OLLAMA_URL}/api/generate",data=payload,headers={"Content-Type":"application/json"})
  with urlopen(req,timeout=90) as response: return json.loads(response.read().decode())["response"].strip(), True
 except (URLError, TimeoutError, KeyError, json.JSONDecodeError) as error:
  if parts: return extract_direct_answer(question, parts, class_name), False
  raise RuntimeError(f"Local AI model ({model}) error. Falling back to direct textbook retrieval.") from error
@app.after_request
def cors(resp): resp.headers.update({"Access-Control-Allow-Origin":"*","Access-Control-Allow-Headers":"Content-Type, Authorization","Access-Control-Allow-Methods":"GET, POST, PATCH, DELETE, OPTIONS"});return resp
@app.errorhandler(413)
def large(_):return jsonify(error="PDF exceeds the 250 MB upload limit."),413
@app.route("/")
def home():return send_from_directory(ROOT,"index.html")
@app.route("/reset-password")
def reset_page():return send_from_directory(ROOT,"index.html")
@app.route("/<path:name>")
def assets(name):
 if name in {"app.js","style.css"} or name.endswith(".html"):return send_from_directory(ROOT,name)
 return jsonify(error="Not found"),404
@app.route("/api/login",methods=["POST"])
def login():
 b=request.get_json(silent=True) or {}; u=db().execute("SELECT * FROM users WHERE email=?",(b.get("email","").lower().strip(),)).fetchone()
 if not u or not u["active"] or not check_password_hash(u["password_hash"],b.get("password","")):return jsonify(error="Incorrect email or password."),401
 if b.get("role") and b["role"]!=u["role"]:return jsonify(error=f"This account is registered as a {u['role']} account."),403
 result={x:u[x] for x in ("id","name","email","role","class_name")}; token=secrets.token_urlsafe(32); TOKENS[token]=result; return jsonify(token=token,user=result)
@app.route("/api/logout",methods=["POST"])
@auth()
def logout(_):TOKENS.pop(request.headers.get("Authorization","").removeprefix("Bearer "),None);return jsonify(ok=True)
@app.route("/api/reset-password",methods=["POST"])
def password():
 b=request.get_json(silent=True) or {}; row=db().execute("SELECT * FROM password_reset_tokens WHERE token=? AND used=0",(b.get("token",""),)).fetchone()
 if not row or datetime.fromisoformat(row["expires_at"])<datetime.now(timezone.utc):return jsonify(error="This reset link is invalid or expired."),400
 if len(b.get("password",""))<8:return jsonify(error="Password must contain at least 8 characters."),400
 db().execute("UPDATE users SET password_hash=? WHERE id=?",(generate_password_hash(b["password"]),row["user_id"]));db().execute("UPDATE password_reset_tokens SET used=1 WHERE id=?",(row["id"],));db().commit();return jsonify(message="Password updated.")
@app.route("/api/syllabus")
@auth()
def syllabus(u):
 con=db()
 material=rows(con.execute("SELECT id,class_name,subject,filename,chunk_count AS topics FROM books WHERE status='ready' ORDER BY id DESC").fetchall())
 if material:
  return jsonify(material)
 return jsonify(rows(con.execute("SELECT id,NULL AS class_name,subject,topics,NULL AS filename FROM syllabus ORDER BY id DESC").fetchall()))
@app.route("/api/my-classes")
@auth()
def my_classes(u):
 con=db(); assigned=[]
 if u.get("class_name"): assigned.append(u["class_name"])
 assigned.extend(r[0] for r in con.execute("SELECT class_name FROM user_classes WHERE user_id=? ORDER BY class_name",(u["id"],)).fetchall())
 assigned.extend(r[0] for r in con.execute("SELECT DISTINCT class_name FROM books WHERE status='ready' ORDER BY class_name").fetchall())
 return jsonify(classes=list(dict.fromkeys(assigned)))
@app.route("/api/student/books")
@auth("student")
def student_books(_):
 return jsonify(rows(db().execute("SELECT id,class_name,subject,filename,chunk_count,uploaded_at FROM books WHERE status='ready' ORDER BY class_name,subject,filename").fetchall()))
@app.route("/api/student/books/<int:bid>/file")
@auth("student")
def student_book_file(_,bid):
 book=db().execute("SELECT stored_filename,filename FROM books WHERE id=? AND status='ready'",(bid,)).fetchone()
 if not book:return jsonify(error="Book not found or not ready."),404
 path=UPLOAD_DIR/book["stored_filename"]
 if not path.is_file():return jsonify(error="The stored PDF file is unavailable."),404
 return send_file(path, mimetype="application/pdf", as_attachment=False, download_name=book["filename"])
@app.route("/api/students")
@auth("teacher","admin")
def students(u):
 q="""SELECT s.id,s.name,s.email,s.class_name,s.active,
   COUNT(DISTINCT qs.id) AS completed_activities,
   (SELECT COUNT(*) FROM quizzes q2 WHERE q2.class_name=s.class_name) AS assigned_activities,
   COALESCE(ROUND(AVG(CASE WHEN qs.max_score > 0 THEN qs.score * 100.0 / qs.max_score END)),0) AS average_score
   FROM users s LEFT JOIN quiz_submissions qs ON qs.student_id=s.id
   WHERE s.role='student'""";p=[]
 if u["role"]=="teacher":q+=" AND class_name IN (SELECT class_name FROM user_classes WHERE user_id=?)";p=[u["id"]]
 q+=" GROUP BY s.id ORDER BY s.name"
 return jsonify([{**dict(r),"pending_activities":max(0,r["assigned_activities"]-r["completed_activities"]),"completion":f"{round((r['completed_activities']/r['assigned_activities'])*100) if r['assigned_activities'] else 0}%","status":"Excellent" if r["average_score"]>=80 else "Good" if r["average_score"]>=60 else "Needs support"} for r in db().execute(q,p)])
@app.route("/api/admin/users",methods=["GET","POST"])
@auth("admin")
def manage_users(_):
 con=db()
 if request.method=="GET":
  result=[]
  for record in con.execute("SELECT id,name,email,role,class_name,active FROM users WHERE role=? ORDER BY name",(request.args.get("role","student"),)).fetchall():
   item=dict(record); item["classes"]=[r[0] for r in con.execute("SELECT class_name FROM user_classes WHERE user_id=? ORDER BY class_name",(record["id"],)).fetchall()]
   if not item["classes"] and item["class_name"]: item["classes"]=[item["class_name"]]
   result.append(item)
  return jsonify(result)
 b=request.get_json(silent=True) or {}; name=b.get("name","").strip();email=b.get("email","").lower().strip();role=b.get("role");classes=[x.strip() for x in b.get("classes",[]) if x.strip()]
 if role not in {"student","teacher"} or not name or not email or (role=="student" and len(classes)!=1):return jsonify(error="Name, email, role, and the correct class assignment are required."),400
 try:
  cur=con.execute("INSERT INTO users(name,email,password_hash,role,class_name) VALUES(?,?,?,?,?)",(name,email,generate_password_hash(secrets.token_urlsafe(12)),role,classes[0] if classes else None));con.executemany("INSERT INTO user_classes VALUES(?,?)",[(cur.lastrowid,x) for x in classes]);link=reset_link(con,cur.lastrowid);con.commit()
 except sqlite3.IntegrityError:return jsonify(error="An account with this email already exists."),409
 return jsonify(id=cur.lastrowid,reset_link=link),201
@app.route("/api/admin/users/<int:uid>",methods=["PATCH"])
@auth("admin")
def update_user(_,uid):
 b=request.get_json(silent=True) or {}; target=db().execute("SELECT * FROM users WHERE id=? AND role!='admin'",(uid,)).fetchone()
 if not target:return jsonify(error="User not found."),404
 email=b.get("email",target["email"]).strip().lower()
 if not email:return jsonify(error="Email address is required."),400
 classes=[x.strip() for x in b["classes"] if x.strip()] if "classes" in b else [x[0] for x in db().execute("SELECT class_name FROM user_classes WHERE user_id=?",(uid,))]
 if target["role"]=="student" and len(classes)!=1:return jsonify(error="Assign exactly one class to a student."),400
 try:
  con=db();con.execute("UPDATE users SET name=?,email=?,active=?,class_name=? WHERE id=?",(b.get("name",target["name"]).strip(),email,int(bool(b.get("active",target["active"]))),classes[0] if classes else None,uid));con.execute("DELETE FROM user_classes WHERE user_id=?",(uid,));con.executemany("INSERT INTO user_classes VALUES(?,?)",[(uid,x) for x in classes]);con.commit()
 except sqlite3.IntegrityError:return jsonify(error="An account with this email already exists."),409
 return jsonify(ok=True)
@app.route("/api/admin/users/<int:uid>/reset",methods=["POST"])
@auth("admin")
def reset(_,uid):
 if not db().execute("SELECT 1 FROM users WHERE id=? AND role!='admin'",(uid,)).fetchone():return jsonify(error="User not found."),404
 link=reset_link(db(),uid);db().commit();return jsonify(reset_link=link)
@app.route("/api/admin/users/import",methods=["POST"])
@auth("admin")
def import_users(_):
 file=request.files.get("file");role=request.form.get("role")
 if not file or role not in {"student","teacher"}:return jsonify(error="Upload a CSV file and select student or teacher."),400
 try:
  if file.filename.lower().endswith(".xlsx"):
   sheet=load_workbook(file.stream,read_only=True,data_only=True).active; values=list(sheet.values); keys=[str(x or "").strip().lower() for x in values[0]]; records=[dict(zip(keys,row)) for row in values[1:]]
  else: records=list(csv.DictReader(io.TextIOWrapper(file.stream,encoding="utf-8-sig")))
 except Exception:return jsonify(error="Use CSV or Excel with name,email,classes headers."),400
 created=[];errors=[];con=db()
 for n,x in enumerate(records,2):
  name=(x.get("name") or "").strip();email=(x.get("email") or "").lower().strip();classes=[v.strip() for v in (x.get("classes") or x.get("class") or "").split(",") if v.strip()]
  if not name or not email or (role=="student" and len(classes)!=1):errors.append(f"Row {n}: name, email, and class are required.");continue
  try:
   cur=con.execute("INSERT INTO users(name,email,password_hash,role,class_name) VALUES(?,?,?,?,?)",(name,email,generate_password_hash(secrets.token_urlsafe(12)),role,classes[0] if classes else None));con.executemany("INSERT INTO user_classes VALUES(?,?)",[(cur.lastrowid,v) for v in classes]);created.append({"email":email,"reset_link":reset_link(con,cur.lastrowid)})
  except sqlite3.IntegrityError:errors.append(f"Row {n}: email already exists.")
 con.commit();return jsonify(created=created,errors=errors)
@app.route("/api/admin/books",methods=["GET","POST"])
@auth("admin")
def books(_):
 con=db()
 if request.method=="GET":return jsonify(rows(con.execute("SELECT id,class_name,subject,filename,status,chunk_count,uploaded_at FROM books ORDER BY id DESC").fetchall()))
 f=request.files.get("book");clazz=request.form.get("class_name","").strip();subject=request.form.get("subject","").strip()
 if not f or not clazz or not subject:return jsonify(error="PDF, class, and subject are required."),400
 if not f.filename.lower().endswith(".pdf"):return jsonify(error="Only PDF books can be uploaded."),400
 name=secure_filename(f.filename);stored=f"{secrets.token_hex(8)}_{name}";path=UPLOAD_DIR/stored;f.save(path);cur=con.execute("INSERT INTO books(class_name,subject,filename,stored_filename,status) VALUES(?,?,?,?,?)",(clazz,subject,name,stored,"indexing"));con.commit()
 try:
  count=0
  for page_no,page in enumerate(PdfReader(str(path)).pages,1):
   try:text=page.extract_text() or ""
   except Exception:continue
   for text in chunks(text):con.execute("INSERT INTO textbook_chunks(book_id,class_name,subject,page_number,content) VALUES(?,?,?,?,?)",(cur.lastrowid,clazz,subject,page_no,text));count+=1
  con.execute("UPDATE books SET status='ready',chunk_count=? WHERE id=?",(count,cur.lastrowid));con.commit();return jsonify(id=cur.lastrowid,status="ready",chunk_count=count),201
 except Exception as e:
  con.execute("UPDATE books SET status='failed' WHERE id=?",(cur.lastrowid,));con.commit();path.unlink(missing_ok=True);return jsonify(error=f"Could not index PDF: {e}"),400
@app.route("/api/admin/books/<int:bid>",methods=["DELETE"])
@auth("admin")
def remove_book(_,bid):
 con=db();book=con.execute("SELECT stored_filename FROM books WHERE id=?",(bid,)).fetchone()
 if not book:return jsonify(error="Book not found."),404
 con.execute("DELETE FROM textbook_chunks WHERE book_id=?",(bid,));con.execute("DELETE FROM books WHERE id=?",(bid,));con.commit()
 if book["stored_filename"]:(UPLOAD_DIR/book["stored_filename"]).unlink(missing_ok=True)
 return jsonify(ok=True)
STOP_WORDS={"what","which","when","where","who","why","how","does","did","do","this","that","with","from","about","have","has","had","been","would","could","should","tell","please","explain","define","describe","and","the","are","for","is","its","their","can","you","give","some","any","all","our","your","they","them","into","onto","upon","over","after","before","between","under","above","meaning","means"}
def find_textbook_chunks(q,clazz):
 terms=[x for x in re.findall(r"[\w'-]{3,}",q.lower()) if x not in STOP_WORDS][:8]
 if not terms: return []
 parts=[]
 search_and=" AND ".join(f'"{x}"' for x in terms)
 try:
  parts=rows(db().execute("SELECT c.subject,b.filename,c.page_number,c.content FROM textbook_search s JOIN textbook_chunks c ON c.id=s.rowid JOIN books b ON b.id=c.book_id WHERE textbook_search MATCH ? AND c.class_name=? ORDER BY bm25(textbook_search) LIMIT 3",(search_and,clazz)).fetchall())
 except sqlite3.OperationalError: pass
 if not parts and len(terms)>1:
  search_or=" OR ".join(f'"{x}"' for x in terms)
  try:
   parts=rows(db().execute("SELECT c.subject,b.filename,c.page_number,c.content FROM textbook_search s JOIN textbook_chunks c ON c.id=s.rowid JOIN books b ON b.id=c.book_id WHERE textbook_search MATCH ? AND c.class_name=? ORDER BY bm25(textbook_search) LIMIT 3",(search_or,clazz)).fetchall())
  except sqlite3.OperationalError: pass
 return parts
@app.route("/api/chat",methods=["POST"])
@auth()
def chat(u):
 body=request.get_json(silent=True) or {}; q=body.get("question","").strip()
 if not q:return jsonify(error="Please enter a question."),400
 clazz=(body.get("class_name") or u.get("class_name") or "Class 8").strip()
 if u["role"]=="student":
  allowed={u.get("class_name")}|{r[0] for r in db().execute("SELECT class_name FROM user_classes WHERE user_id=?",(u["id"],)).fetchall()}
  allowed.update(r[0] for r in db().execute("SELECT DISTINCT class_name FROM books WHERE status='ready'").fetchall())
  if clazz not in allowed:return jsonify(error="You can only ask questions for an assigned class or a class with approved study material."),403
 parts=find_textbook_chunks(q,clazz)
 if not parts:return jsonify(answer=f"I couldn't find that in the approved {clazz} textbooks. Please ask a syllabus-based question.",allowed=False)
 for x in parts: x["chapter"]=extract_chapter(x.get("content",""))
 context="\n\n".join(f"[Source {i+1}: {x['filename']}, {x['chapter']}, page {x['page_number']}]\n{x['content']}" for i,x in enumerate(parts))
 try: answer,is_llm=generate_rag_answer(q,context,parts,clazz)
 except RuntimeError as error:return jsonify(error=str(error),allowed=False),503
 sources=[{"subject":x["subject"],"book":x["filename"],"chapter":x["chapter"],"page":x["page_number"]} for x in parts]
 try:
  con=db(); con.execute("INSERT INTO chat_history(user_id,class_name,question,answer,sources) VALUES(?,?,?,?,?)",(u["id"],clazz,q,answer,json.dumps(sources))); con.commit()
 except Exception: pass
 return jsonify(answer=answer,allowed=True,rag=is_llm,sources=sources)

@app.route("/api/chat/history",methods=["GET"])
@auth()
def chat_history_api(u):
 con=db()
 if u["role"]=="student":
  data=rows(con.execute("SELECT id,question,answer,sources,created_at FROM chat_history WHERE user_id=? ORDER BY id DESC LIMIT 60",(u["id"],)).fetchall())
  return jsonify([{**r,"sources":json.loads(r["sources"] or "[]")} for r in data])
 q="SELECT h.id,h.user_id,u.name as student_name,u.email as student_email,h.class_name,h.question,h.answer,h.sources,h.created_at FROM chat_history h JOIN users u ON u.id=h.user_id WHERE 1=1"; p=[]
 if u["role"]=="teacher":
  q+=" AND h.class_name IN (SELECT class_name FROM user_classes WHERE user_id=?)"; p.append(u["id"])
 sid=request.args.get("student_id")
 if sid:
  q+=" AND h.user_id=?"; p.append(sid)
 q+=" ORDER BY h.id DESC LIMIT 100"
 data=rows(con.execute(q,p).fetchall())
 return jsonify([{**r,"sources":json.loads(r["sources"] or "[]")} for r in data])

@app.route("/api/tickets",methods=["GET","POST"])
@auth("student","teacher")
def tickets_api(u):
 con=db()
 if request.method=="POST":
  b=request.get_json(silent=True) or {}; title=b.get("title","").strip(); description=b.get("description","").strip()
  if not title or not description:return jsonify(error="A title and description are required."),400
  cur=con.execute("INSERT INTO support_tickets(user_id,role,class_name,title,description) VALUES(?,?,?,?,?)",(u["id"],u["role"],u.get("class_name"),title,description));con.commit()
  return jsonify(id=cur.lastrowid,message="Support ticket submitted."),201
 data=rows(con.execute("SELECT id,title,description,status,admin_response,created_at,resolved_at FROM support_tickets WHERE user_id=? ORDER BY id DESC",(u["id"],)).fetchall())
 return jsonify(data)

@app.route("/api/admin/tickets",methods=["GET","PATCH"])
@auth("admin")
def admin_tickets(_):
 con=db()
 if request.method=="PATCH":
  b=request.get_json(silent=True) or {}; ticket_id=b.get("id"); status=b.get("status","resolved").strip(); response=b.get("admin_response","").strip()
  if status not in {"open","in_progress","resolved"}:return jsonify(error="Invalid ticket status."),400
  if not ticket_id:return jsonify(error="Ticket id is required."),400
  resolved_at=datetime.now(timezone.utc).isoformat() if status=="resolved" else None
  cur=con.execute("UPDATE support_tickets SET status=?,admin_response=?,resolved_at=? WHERE id=?",(status,response,resolved_at,ticket_id));con.commit()
  if not cur.rowcount:return jsonify(error="Ticket not found."),404
  return jsonify(ok=True)
 data=rows(con.execute("""SELECT t.id,t.user_id,t.role,t.class_name,t.title,t.description,t.status,t.admin_response,t.created_at,t.resolved_at,u.name as reporter_name,u.email as reporter_email
   FROM support_tickets t JOIN users u ON u.id=t.user_id ORDER BY CASE t.status WHEN 'open' THEN 0 WHEN 'in_progress' THEN 1 ELSE 2 END,t.id DESC""").fetchall())
 return jsonify(data)

@app.route("/api/quizzes",methods=["GET","POST"])
@auth()
def quizzes_api(u):
 con=db()
 if request.method=="POST":
  if u["role"] not in {"teacher","admin"}: return jsonify(error="Only teachers and admins can create quizzes."),403
  b=request.get_json(silent=True) or {}
  title=b.get("title","").strip(); clazz=b.get("class_name","").strip(); subject=b.get("subject","").strip(); assessment_type=b.get("assessment_type","quiz").strip(); questions=b.get("questions",[])
  if assessment_type not in {"quiz","question_paper"}: return jsonify(error="Assessment type must be quiz or question paper."),400
  if not title or not clazz or not subject or not questions: return jsonify(error="Title, class, subject, and at least one question are required."),400
  cur=con.execute("INSERT INTO quizzes(title,class_name,subject,created_by,assessment_type) VALUES(?,?,?,?,?)",(title,clazz,subject,u["id"],assessment_type))
  qid=cur.lastrowid
  for q in questions:
   con.execute("INSERT INTO quiz_questions(quiz_id,question_text,options,correct_option,explanation,points) VALUES(?,?,?,?,?,?)",(qid,q.get("text","").strip(),json.dumps(q.get("options",[])),int(q.get("correct_option",0)),q.get("explanation","").strip(),int(q.get("points",1))))
  con.commit()
  return jsonify(id=qid,message="Quiz created successfully."),201
 if u["role"]=="student":
  clazz=u.get("class_name") or "Class 8"
  data=rows(con.execute("""
  SELECT q.id,q.title,q.class_name,q.subject,q.assessment_type,q.created_at,COUNT(qq.id) as question_count,
   (SELECT s.id FROM quiz_submissions s WHERE s.quiz_id=q.id AND s.student_id=?) as submission_id,
   (SELECT s.score FROM quiz_submissions s WHERE s.quiz_id=q.id AND s.student_id=?) as student_score,
   (SELECT s.max_score FROM quiz_submissions s WHERE s.quiz_id=q.id AND s.student_id=?) as max_score
   FROM quizzes q LEFT JOIN quiz_questions qq ON qq.quiz_id=q.id
   WHERE q.class_name=? GROUP BY q.id ORDER BY q.id DESC
  """,(u["id"],u["id"],u["id"],clazz)).fetchall())
  return jsonify(data)
 q="SELECT q.id,q.title,q.class_name,q.subject,q.assessment_type,q.created_at,COUNT(DISTINCT qq.id) as question_count,COUNT(DISTINCT qs.id) as submission_count FROM quizzes q LEFT JOIN quiz_questions qq ON qq.quiz_id=q.id LEFT JOIN quiz_submissions qs ON qs.quiz_id=q.id WHERE 1=1"; p=[]
 if u["role"]=="teacher":
  q+=" AND q.class_name IN (SELECT class_name FROM user_classes WHERE user_id=?)"; p.append(u["id"])
 q+=" GROUP BY q.id ORDER BY q.id DESC"
 return jsonify(rows(con.execute(q,p).fetchall()))

@app.route("/api/quizzes/<int:qid>",methods=["GET"])
@auth()
def get_quiz_detail(u,qid):
 con=db(); quiz=con.execute("SELECT * FROM quizzes WHERE id=?",(qid,)).fetchone()
 if not quiz: return jsonify(error="Quiz not found."),404
 quiz_dict=dict(quiz); questions=rows(con.execute("SELECT * FROM quiz_questions WHERE quiz_id=? ORDER BY id",(qid,)).fetchall())
 submission=None
 if u["role"]=="student":
  sub=con.execute("SELECT * FROM quiz_submissions WHERE quiz_id=? AND student_id=?",(qid,u["id"])).fetchone()
  if sub: submission={**dict(sub),"answers":json.loads(sub["answers"] or "[]")}
 cleaned=[]
 for q in questions:
  item={"id":q["id"],"question_text":q["question_text"],"options":json.loads(q["options"] or "[]"),"points":q["points"]}
  if u["role"] in {"teacher","admin"} or submission:
   item["correct_option"]=q["correct_option"]; item["explanation"]=q["explanation"]
  cleaned.append(item)
 quiz_dict["questions"]=cleaned; quiz_dict["submission"]=submission
 return jsonify(quiz_dict)

@app.route("/api/quizzes/<int:qid>/submit",methods=["POST"])
@auth("student")
def submit_quiz(u,qid):
 con=db(); quiz=con.execute("SELECT * FROM quizzes WHERE id=?",(qid,)).fetchone()
 if not quiz: return jsonify(error="Quiz not found."),404
 if con.execute("SELECT id FROM quiz_submissions WHERE quiz_id=? AND student_id=?",(qid,u["id"])).fetchone():
  return jsonify(error="You have already submitted this quiz."),400
 b=request.get_json(silent=True) or {}; student_answers=b.get("answers",{})
 questions=rows(con.execute("SELECT * FROM quiz_questions WHERE quiz_id=?",(qid,)).fetchall())
 total_score=0; max_score=0; breakdown=[]
 for q in questions:
  qid_str=str(q["id"]); max_score+=q["points"]; sel=student_answers.get(qid_str)
  is_correct=(sel is not None and int(sel)==int(q["correct_option"]))
  earned=q["points"] if is_correct else 0; total_score+=earned
  breakdown.append({
   "question_id":q["id"],"question_text":q["question_text"],"options":json.loads(q["options"] or "[]"),
   "selected_option":sel,"correct_option":q["correct_option"],"is_correct":is_correct,
   "points_earned":earned,"points":q["points"],"explanation":q["explanation"]
  })
 cur=con.execute("INSERT INTO quiz_submissions(quiz_id,student_id,score,max_score,answers) VALUES(?,?,?,?,?)",(qid,u["id"],total_score,max_score,json.dumps(breakdown)))
 con.commit()
 return jsonify(submission_id=cur.lastrowid,score=total_score,max_score=max_score,percentage=round((total_score/max_score*100) if max_score>0 else 0,1),answers=breakdown),201

@app.route("/api/teacher/submissions",methods=["GET"])
@auth("teacher","admin")
def teacher_submissions(u):
 con=db(); qid=request.args.get("quiz_id")
 q="""SELECT s.id as submission_id,s.quiz_id,q.title as quiz_title,q.subject,q.class_name,u.id as student_id,u.name as student_name,u.email as student_email,s.score,s.max_score,s.answers,s.submitted_at FROM quiz_submissions s JOIN quizzes q ON q.id=s.quiz_id JOIN users u ON u.id=s.student_id WHERE 1=1"""
 p=[]
 if u["role"]=="teacher":
  q+=" AND q.class_name IN (SELECT class_name FROM user_classes WHERE user_id=?)"; p.append(u["id"])
 if qid:
  q+=" AND s.quiz_id=?"; p.append(qid)
 q+=" ORDER BY s.id DESC"; data=rows(con.execute(q,p).fetchall()); result=[]
 for s in data:
  s["answers"]=json.loads(s["answers"] or "[]")
  s["percentage"]=round((s["score"]/s["max_score"]*100) if s["max_score"]>0 else 0,1)
  result.append(s)
 return jsonify(result)

@app.route("/api/rag-status")
@auth()
def rag_status(_):
 active=get_available_ollama_model()
 try:
  with urlopen(f"{OLLAMA_URL}/api/tags",timeout=3) as response:
   models=[item.get("name") for item in json.loads(response.read().decode()).get("models",[])]; return jsonify(available=bool(active),model=active or OLLAMA_MODEL,configured_model=OLLAMA_MODEL,models=models)
 except (URLError,TimeoutError): return jsonify(available=False,model=None,configured_model=OLLAMA_MODEL,models=[])
init_db()

if __name__=="__main__":app.run(debug=False, host="0.0.0.0", port=5000)
