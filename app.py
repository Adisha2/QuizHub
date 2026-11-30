import os, re, random, secrets, sqlite3, string
from datetime import datetime
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, flash, session, g, abort
from flask_socketio import SocketIO, join_room, emit
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

try:
    import fitz
except ImportError:
    fitz = None
try:
    from docx import Document
except ImportError:
    Document = None

ROOT=os.path.abspath(os.path.dirname(__file__)); DB=os.path.join(ROOT,'quizhub.db'); UP=os.path.join(ROOT,'uploads')
os.makedirs(UP,exist_ok=True)
app=Flask(__name__); app.config.update(SECRET_KEY=os.environ.get('QUIZHUB_SECRET','change-this-secret'),MAX_CONTENT_LENGTH=8*1024*1024,UPLOAD_FOLDER=UP)
socketio=SocketIO(app,cors_allowed_origins=None,async_mode='threading')
ROOMS={}

def conn():
    if 'db' not in g:
        g.db=sqlite3.connect(DB); g.db.row_factory=sqlite3.Row; g.db.execute('PRAGMA foreign_keys=ON')
    return g.db
@app.teardown_appcontext
def close_db(e=None):
    d=g.pop('db',None)
    if d: d.close()
def init_db():
    d=sqlite3.connect(DB); d.execute('PRAGMA foreign_keys=ON')
    d.executescript('''
    CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,username TEXT UNIQUE NOT NULL,email TEXT UNIQUE NOT NULL,password_hash TEXT NOT NULL,created_at TEXT);
    CREATE TABLE IF NOT EXISTS quizzes(id INTEGER PRIMARY KEY,owner_id INTEGER NOT NULL,title TEXT NOT NULL,description TEXT DEFAULT '',category TEXT DEFAULT 'General',visibility TEXT DEFAULT 'private',share_token TEXT UNIQUE,created_at TEXT,updated_at TEXT,FOREIGN KEY(owner_id) REFERENCES users(id) ON DELETE CASCADE);
    CREATE TABLE IF NOT EXISTS questions(id INTEGER PRIMARY KEY,quiz_id INTEGER NOT NULL,position INTEGER,prompt TEXT,option_a TEXT,option_b TEXT,option_c TEXT,option_d TEXT,correct_option TEXT,seconds INTEGER DEFAULT 30,FOREIGN KEY(quiz_id) REFERENCES quizzes(id) ON DELETE CASCADE);
    CREATE TABLE IF NOT EXISTS attempts(id INTEGER PRIMARY KEY,quiz_id INTEGER,user_id INTEGER,player_name TEXT,score INTEGER,total INTEGER,created_at TEXT,FOREIGN KEY(quiz_id) REFERENCES quizzes(id) ON DELETE CASCADE,FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE SET NULL);
    '''); d.commit(); d.close()
def user():
    if 'u' not in g:
        uid=session.get('uid'); g.u=conn().execute('SELECT id,username,email FROM users WHERE id=?',(uid,)).fetchone() if uid else None
    return g.u
@app.context_processor
def inject(): return {'current_user':user()}
def auth(f):
    @wraps(f)
    def w(*a,**k):
        if not user(): flash('Please log in first.','warning'); return redirect(url_for('login'))
        return f(*a,**k)
    return w
def quiz(qid): return conn().execute('SELECT q.*,u.username owner_name FROM quizzes q JOIN users u ON u.id=q.owner_id WHERE q.id=?',(qid,)).fetchone()
def qs(qid): return conn().execute('SELECT * FROM questions WHERE quiz_id=? ORDER BY position,id',(qid,)).fetchall()
def visible(q): return bool(q and (q['visibility']=='public' or (user() and user()['id']==q['owner_id']) or session.get('shared_quiz_id')==q['id']))
def save_q(qid,form):
    d=conn(); d.execute('DELETE FROM questions WHERE quiz_id=?',(qid,))
    prompts=form.getlist('prompt[]')
    for i,p in enumerate(prompts):
        if not p.strip(): continue
        def v(k,default=''):
            x=form.getlist(k+'[]'); return x[i].strip() if i<len(x) else default
        correct=v('correct','A').upper(); correct=correct if correct in 'ABCD' else 'A'
        try: sec=max(5,min(180,int(v('seconds','30') or 30)))
        except: sec=30
        d.execute('INSERT INTO questions(quiz_id,position,prompt,option_a,option_b,option_c,option_d,correct_option,seconds) VALUES(?,?,?,?,?,?,?,?,?)',(qid,i+1,p.strip(),v('option_a'),v('option_b'),v('option_c'),v('option_d'),correct,sec))
def pin_new():
    while True:
        p=''.join(random.choices(string.digits,k=6))
        if p not in ROOMS:return p

@app.route('/')
def home():
    items=conn().execute("SELECT q.*,u.username owner_name,(SELECT COUNT(*) FROM questions WHERE quiz_id=q.id) n FROM quizzes q JOIN users u ON u.id=q.owner_id WHERE visibility='public' ORDER BY q.id DESC LIMIT 6").fetchall()
    return render_template('home.html',items=items)
@app.route('/register',methods=['GET','POST'])
def register():
    if request.method=='POST':
        name=request.form.get('username','').strip(); email=request.form.get('email','').strip().lower(); pw=request.form.get('password','')
        if len(name)<3 or '@' not in email or len(pw)<8: flash('Use a 3+ character username, valid email and password of at least 8 characters.','danger')
        else:
            try:
                c=conn().execute('INSERT INTO users(username,email,password_hash,created_at) VALUES(?,?,?,?)',(name,email,generate_password_hash(pw),datetime.utcnow().isoformat())); conn().commit(); session['uid']=c.lastrowid; return redirect(url_for('dashboard'))
            except sqlite3.IntegrityError: flash('Username or email is already registered.','danger')
    return render_template('auth.html',mode='register')
@app.route('/login',methods=['GET','POST'])
def login():
    if request.method=='POST':
        x=request.form.get('identity','').strip(); u=conn().execute('SELECT * FROM users WHERE username=? OR email=?',(x,x.lower())).fetchone()
        if u and check_password_hash(u['password_hash'],request.form.get('password','')): session.clear(); session['uid']=u['id']; return redirect(url_for('dashboard'))
        flash('Incorrect login details.','danger')
    return render_template('auth.html',mode='login')
@app.route('/logout')
def logout(): session.clear(); return redirect(url_for('home'))
@app.route('/dashboard')
@auth
def dashboard():
    items=conn().execute('SELECT q.*,(SELECT COUNT(*) FROM questions WHERE quiz_id=q.id) n FROM quizzes q WHERE owner_id=? ORDER BY updated_at DESC',(user()['id'],)).fetchall()
    stats=conn().execute('SELECT COUNT(*) attempts,COALESCE(AVG(100.0*score/NULLIF(total,0)),0) accuracy FROM attempts WHERE user_id=?',(user()['id'],)).fetchone()
    return render_template('dashboard.html',items=items,stats=stats)
@app.route('/explore')
def explore():
    term=request.args.get('q',''); items=conn().execute("SELECT q.*,u.username owner_name,(SELECT COUNT(*) FROM questions WHERE quiz_id=q.id) n FROM quizzes q JOIN users u ON u.id=q.owner_id WHERE visibility='public' AND (title LIKE ? OR description LIKE ? OR category LIKE ?) ORDER BY q.id DESC",('%'+term+'%','%'+term+'%','%'+term+'%')).fetchall()
    return render_template('explore.html',items=items,term=term)
@app.route('/create',methods=['GET','POST'])
@auth
def create():
    if request.method=='POST':
        title=request.form.get('title','').strip()
        if not title: flash('Quiz title is required.','danger'); return render_template('editor.html',quiz=None,questions=[])
        now=datetime.utcnow().isoformat(); c=conn().execute('INSERT INTO quizzes(owner_id,title,description,category,visibility,share_token,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)',(user()['id'],title,request.form.get('description',''),request.form.get('category','General'),'public' if request.form.get('visibility')=='public' else 'private',secrets.token_urlsafe(10),now,now)); qid=c.lastrowid; save_q(qid,request.form); conn().commit(); flash('Quiz created!','success'); return redirect(url_for('detail',qid=qid))
    return render_template('editor.html',quiz=None,questions=[])
@app.route('/quiz/<int:qid>')
def detail(qid):
    q=quiz(qid)
    if not visible(q): abort(404)
    return render_template('detail.html',quiz=q,questions=qs(qid))
@app.route('/quiz/<int:qid>/edit',methods=['GET','POST'])
@auth
def edit(qid):
    q=quiz(qid)
    if not q or q['owner_id']!=user()['id']: abort(404)
    if request.method=='POST':
        conn().execute('UPDATE quizzes SET title=?,description=?,category=?,visibility=?,updated_at=? WHERE id=?',(request.form.get('title','').strip(),request.form.get('description',''),request.form.get('category','General'),'public' if request.form.get('visibility')=='public' else 'private',datetime.utcnow().isoformat(),qid)); save_q(qid,request.form); conn().commit(); flash('Quiz updated.','success'); return redirect(url_for('detail',qid=qid))
    return render_template('editor.html',quiz=q,questions=qs(qid))
@app.route('/quiz/<int:qid>/delete',methods=['POST'])
@auth
def delete(qid): conn().execute('DELETE FROM quizzes WHERE id=? AND owner_id=?',(qid,user()['id'])); conn().commit(); return redirect(url_for('dashboard'))
@app.route('/s/<token>')
def share(token):
    q=conn().execute('SELECT id FROM quizzes WHERE share_token=?',(token,)).fetchone()
    if not q: abort(404)
    session['shared_quiz_id']=q['id']
    return redirect(url_for('detail',qid=q['id']))
@app.route('/quiz/<int:qid>/play',methods=['GET','POST'])
def play(qid):
    q=quiz(qid); questions=qs(qid)
    if not visible(q): abort(404)
    if not questions: flash('This quiz has no questions yet.','warning'); return redirect(url_for('detail',qid=qid))
    if request.method=='POST':
        name=request.form.get('player_name','').strip() or (user()['username'] if user() else 'Guest'); score=sum(request.form.get('q'+str(x['id']))==x['correct_option'] for x in questions)
        conn().execute('INSERT INTO attempts(quiz_id,user_id,player_name,score,total,created_at) VALUES(?,?,?,?,?,?)',(qid,user()['id'] if user() else None,name,score,len(questions),datetime.utcnow().isoformat())); conn().commit(); return render_template('result.html',quiz=q,score=score,total=len(questions),name=name)
    return render_template('play.html',quiz=q,questions=questions)

def extract(path,ext):
    if ext=='txt': return open(path,encoding='utf-8',errors='ignore').read()
    if ext=='pdf':
        if not fitz: raise ValueError('PyMuPDF is not installed.')
        d=fitz.open(path); return '\n'.join(p.get_text() for p in d)
    if ext=='docx':
        if not Document: raise ValueError('python-docx is not installed.')
        return '\n'.join(p.text for p in Document(path).paragraphs)
    raise ValueError('Unsupported file format.')
def make_drafts(text,count):
    lines=[re.sub(r'\s+',' ',s).strip(' -•\t') for s in re.split(r'(?<=[.!?])\s+|\n+',text)]
    lines=[s for s in lines if 45<=len(s)<=250 and len(s.split())>=7]; random.shuffle(lines); out=[]
    for s in lines[:count]:
        w=s.split(); answer=' '.join(w[:min(5,max(2,len(w)//5))]); prompt='Complete the statement based on the uploaded document: '+s.replace(answer,'__________',1)
        out.append(dict(prompt=prompt,a=answer,b='Not stated in the document',c='The opposite of the statement',d='None of these',correct='A'))
    return out
@app.route('/import',methods=['GET','POST'])
@auth
def import_doc():
    drafts=None
    if request.method=='POST':
        f=request.files.get('document')
        if not f or not f.filename or '.' not in f.filename or f.filename.rsplit('.',1)[1].lower() not in {'pdf','docx','txt'}: flash('Choose a PDF, DOCX or TXT file.','danger')
        else:
            name=secure_filename(f.filename); path=os.path.join(UP,secrets.token_hex(5)+'_'+name); f.save(path)
            try:
                drafts=make_drafts(extract(path,name.rsplit('.',1)[1].lower()),int(request.form.get('count',8))); session['drafts']=drafts; session['draft_title']=os.path.splitext(name)[0]
                if not drafts: flash('Could not find enough sentence-like text. Try another document or create questions manually.','warning')
            except Exception as e: flash(str(e),'danger')
            finally:
                try: os.remove(path)
                except OSError: pass
    return render_template('import.html',drafts=drafts)
@app.route('/import/save',methods=['POST'])
@auth
def import_save():
    drafts=session.get('drafts',[])
    if not drafts: return redirect(url_for('import_doc'))
    now=datetime.utcnow().isoformat(); title=request.form.get('title','').strip() or session.get('draft_title','Imported quiz')
    c=conn().execute('INSERT INTO quizzes(owner_id,title,description,category,visibility,share_token,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)',(user()['id'],title,'Draft questions generated from an uploaded document. Review before publishing.','Imported','private',secrets.token_urlsafe(10),now,now)); qid=c.lastrowid
    for i,x in enumerate(drafts): conn().execute('INSERT INTO questions(quiz_id,position,prompt,option_a,option_b,option_c,option_d,correct_option,seconds) VALUES(?,?,?,?,?,?,?,?,30)',(qid,i+1,x['prompt'],x['a'],x['b'],x['c'],x['d'],x['correct']))
    conn().commit(); session.pop('drafts',None); return redirect(url_for('edit',qid=qid))
@app.route('/quiz/<int:qid>/host')
@auth
def host(qid):
    q=quiz(qid)
    if not q or q['owner_id']!=user()['id']: abort(404)
    if not qs(qid): flash('Add questions before hosting.','warning'); return redirect(url_for('edit',qid=qid))
    pin=pin_new(); ROOMS[pin]=dict(qid=qid,host=user()['id'],host_sid=None,players={},idx=-1,state='lobby',started=0)
    return render_template('host.html',quiz=q,pin=pin)
@app.route('/join')
def join(): return render_template('join.html',pin=request.args.get('pin',''))
@app.route('/live/<pin>')
def live(pin):
    if pin not in ROOMS: flash('Room not found or already closed.','warning'); return redirect(url_for('join'))
    return render_template('live.html',pin=pin)
def board(r): return sorted([{'name':p['name'],'score':p['score']} for p in r['players'].values()],key=lambda x:(-x['score'],x['name'].lower()))
def pubq(q): return {'prompt':q['prompt'],'options':{'A':q['option_a'],'B':q['option_b'],'C':q['option_c'],'D':q['option_d']},'seconds':q['seconds']}
@socketio.on('host_room')
def sock_host(d):
    pin=str(d.get('pin','')); r=ROOMS.get(pin); u=user()
    if not r or not u or r['host']!=u['id']: emit('room_error',{'message':'Host authorization failed.'}); return
    r['host_sid']=request.sid; join_room(pin)
    payload={'players':board(r),'state':r['state']}
    if r['state']=='playing':
        qlist=qs(r['qid']); payload.update({'question':pubq(qlist[r['idx']]),'number':r['idx']+1,'total':len(qlist)})
    emit('host_ready',payload)
@socketio.on('join_game')
def sock_join(d):
    pin=str(d.get('pin','')); name=re.sub(r'[^A-Za-z0-9 _.-]','',str(d.get('name','Player')))[:20].strip() or 'Player'; r=ROOMS.get(pin)
    if not r or r['state']!='lobby': emit('room_error',{'message':'Room unavailable or game already started.'}); return
    r['players'][request.sid]={'name':name,'score':0,'answered':False}; join_room(pin); emit('joined_game',{'name':name}); socketio.emit('players_update',{'players':board(r)},to=pin)
@socketio.on('start_game')
def sock_start(d):
    pin=str(d.get('pin','')); r=ROOMS.get(pin); u=user()
    if not r or not u or r['host']!=u['id'] or r['state']!='lobby': emit('room_error',{'message':'Only the host can start.'}); return
    qlist=qs(r['qid']); r['state']='playing'; r['idx']=0; r['started']=datetime.utcnow().timestamp(); socketio.emit('game_started',{'question':pubq(qlist[0]),'number':1,'total':len(qlist)},to=pin)
@socketio.on('submit_answer')
def sock_answer(d):
    pin=str(d.get('pin','')); r=ROOMS.get(pin)
    if not r or r['state']!='playing' or request.sid not in r['players']: emit('room_error',{'message':'You cannot answer in this room.'}); return
    p=r['players'][request.sid]
    if p['answered']: emit('answer_feedback',{'message':'Answer already submitted.','points':0}); return
    q=qs(r['qid'])[r['idx']]; choice=str(d.get('choice','')).upper()
    if choice not in 'ABCD': return
    elapsed=datetime.utcnow().timestamp()-r['started']; pts=(1000+max(0,int((q['seconds']-elapsed)*20))) if choice==q['correct_option'] else 0
    p['score']+=pts; p['answered']=True; emit('answer_feedback',{'message':'Correct!' if pts else 'Not quite!','points':pts}); socketio.emit('players_update',{'players':board(r)},to=pin)
@socketio.on('next_question')
def sock_next(d):
    pin=str(d.get('pin','')); r=ROOMS.get(pin); u=user()
    if not r or not u or r['host']!=u['id'] or r['state']!='playing': emit('room_error',{'message':'Only the host can advance.'}); return
    qlist=qs(r['qid']); r['idx']+=1
    if r['idx']>=len(qlist): r['state']='finished'; socketio.emit('game_finished',{'leaderboard':board(r)},to=pin); return
    for p in r['players'].values(): p['answered']=False
    r['started']=datetime.utcnow().timestamp(); socketio.emit('next_question_data',{'question':pubq(qlist[r['idx']]),'number':r['idx']+1,'total':len(qlist)},to=pin)
@socketio.on('disconnect')
def sock_disconnect():
    for pin,r in list(ROOMS.items()):
        if request.sid in r['players']: r['players'].pop(request.sid,None); socketio.emit('players_update',{'players':board(r)},to=pin)

if __name__=='__main__':
    init_db(); socketio.run(app,host='127.0.0.1',port=5000,debug=True,allow_unsafe_werkzeug=True)
