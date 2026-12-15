"""Turno Vivo - turnos, escalas e presenças. Flask + PostgreSQL (SQLite em teste local).
Todos os ficheiros ficam na raiz do repositório (sem pastas)."""
import os, csv, io, secrets, time, logging
from datetime import datetime, timedelta, timezone, date
from functools import wraps
from urllib.parse import quote
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.middleware.proxy_fix import ProxyFix
from flask import (Flask, render_template, request, redirect, url_for, session,
                   flash, abort, Response, send_from_directory, g, has_request_context)

BASE = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__, template_folder=BASE, static_folder=None)
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)  # Render: https correto no sitemap
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE") == "1",
                  PERMANENT_SESSION_LIFETIME=timedelta(days=30))
TZ = timezone(timedelta(hours=float(os.environ.get("TZ_HORAS", "1"))))  # Angola = +1
TOL = int(os.environ.get("TOLERANCIA_MIN", "10"))
URL = os.environ.get("DATABASE_URL") or os.environ.get("NEON_DATABASE_URL") or ""  # armazenamento externo (Neon)
PG = URL.startswith("postgres")
DONO = os.environ.get("DONO_EMAIL", "").strip().lower()
CTX = dict(whatsapp=os.environ.get("WHATSAPP", ""), contacto=os.environ.get("CONTACTO", ""), google_meta=os.environ.get("GOOGLE_META", ""),
           pag_titular=os.environ.get("PAG_TITULAR", ""), pag_banco=os.environ.get("PAG_BANCO", ""),
           pag_iban=os.environ.get("PAG_IBAN", ""), pag_express=os.environ.get("PAG_EXPRESS", ""))

# ---------- base de dados ----------
def _ligar():
    if PG:
        import psycopg
        from psycopg.rows import dict_row
        return psycopg.connect(URL, row_factory=dict_row, connect_timeout=6)
    import sqlite3
    c = sqlite3.connect(os.environ.get("SQLITE_PATH", os.path.join(BASE, "turnovivo.db")))
    c.row_factory = sqlite3.Row
    return c

def _conn():
    """Dentro de um pedido a ligação é aberta uma só vez e reutilizada (muito mais rápido com o Neon)."""
    if has_request_context():
        if g.get("_dbfalhou"): raise RuntimeError("Base de dados indisponível")
        c = g.get("_db")
        if c is None:
            try: c = g._db = _ligar()
            except Exception:
                g._dbfalhou = True; raise
        return c, False
    return _ligar(), True

def q(sql, args=()):
    c, propria = _conn()
    if PG: sql = sql.replace("?", "%s")
    try:
        cur = c.cursor()
        cur.execute(sql, args)
        rows = [dict(r) for r in cur.fetchall()] if cur.description else []
        c.commit()
        return rows
    except Exception:
        try: c.rollback()
        except Exception: pass
        raise
    finally:
        if propria: c.close()

@app.teardown_appcontext
def _fechar_db(_exc):
    c = g.pop("_db", None)
    if c is not None:
        try: c.close()
        except Exception: pass

PK = "SERIAL PRIMARY KEY" if PG else "INTEGER PRIMARY KEY AUTOINCREMENT"
SCHEMA = [
 f"CREATE TABLE IF NOT EXISTS businesses (id {PK}, name TEXT NOT NULL, code TEXT UNIQUE NOT NULL, created_at TEXT, plano TEXT, plano_ate TEXT, limite_func INTEGER)",
 f"CREATE TABLE IF NOT EXISTS users (id {PK}, business_id INTEGER NOT NULL, name TEXT NOT NULL, email TEXT, pw TEXT, pin TEXT, papel TEXT NOT NULL, ativo INTEGER NOT NULL DEFAULT 1)",
 f"CREATE TABLE IF NOT EXISTS shifts (id {PK}, business_id INTEGER NOT NULL, user_id INTEGER NOT NULL, dia TEXT NOT NULL, inicio TEXT NOT NULL, fim TEXT NOT NULL, nota TEXT)",
 f"CREATE TABLE IF NOT EXISTS punches (id {PK}, business_id INTEGER NOT NULL, user_id INTEGER NOT NULL, tipo TEXT NOT NULL, quando TEXT NOT NULL, origem TEXT, ip TEXT)",
 f"CREATE TABLE IF NOT EXISTS pagamentos (id {PK}, business_id INTEGER NOT NULL, plano TEXT NOT NULL, meses INTEGER NOT NULL, valor INTEGER NOT NULL, estado TEXT NOT NULL, criado TEXT, ref TEXT, prev_plano TEXT, prev_ate TEXT)",
 "CREATE INDEX IF NOT EXISTS ix_punch_user ON punches (user_id, quando)",
 "CREATE INDEX IF NOT EXISTS ix_shift_dia ON shifts (business_id, dia)",
]
_ready = False
def ensure_db():
    global _ready
    if not _ready:
        for s in SCHEMA:
            q(s)
        ine = "IF NOT EXISTS " if PG else ""
        for col in ("plano TEXT", "plano_ate TEXT", "limite_func INTEGER"):  # bases criadas antes dos pacotes
            try: q("ALTER TABLE businesses ADD COLUMN " + ine + col)
            except Exception: pass
        for col in ("prev_plano TEXT", "prev_ate TEXT"):
            try: q("ALTER TABLE pagamentos ADD COLUMN " + ine + col)
            except Exception: pass
        _ready = True

# ---------- tempo (guardado em UTC, mostrado na hora local) ----------
def now(): return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
def iso(d): return d.strftime("%Y-%m-%dT%H:%M:%S")
def parse(s): return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S")
def tolocal(s): return parse(s).replace(tzinfo=timezone.utc).astimezone(TZ).replace(tzinfo=None)
def toutc(d): return d.replace(tzinfo=TZ).astimezone(timezone.utc).replace(tzinfo=None)
def today(): return tolocal(iso(now())).date()
def vdate(s):
    try: return datetime.strptime(s or "", "%Y-%m-%d").date()
    except ValueError: return None
def vhm(s):
    try: return datetime.strptime(s or "", "%H:%M").strftime("%H:%M")
    except ValueError: return None

@app.template_filter("hm")
def f_hm(sec): return f"{int(sec)//3600}h{(int(sec)%3600)//60:02d}"
@app.template_filter("hora")
def f_hora(s): return tolocal(s).strftime("%H:%M")
@app.template_filter("dh")
def f_dh(s): return tolocal(s).strftime("%d/%m %H:%M")

NOMES = {"in": "Entrada", "out": "Saída", "pausa_ini": "Início de pausa", "pausa_fim": "Fim de pausa"}
BOTOES = {"in": "Entrar ao serviço", "out": "Terminar turno", "pausa_ini": "Iniciar pausa", "pausa_fim": "Voltar da pausa"}
ACOES = {"fora": ["in"], "servico": ["pausa_ini", "out"], "pausa": ["pausa_fim", "out"]}
EST = {"fora": "Fora de serviço", "servico": "Em serviço", "pausa": "Em pausa"}
app.jinja_env.globals.update(NOMES=NOMES, BOTOES=BOTOES, EST=EST, csrf=lambda: session.get("t", ""), **CTX)

def estado(uid):
    r = q("SELECT tipo, quando FROM punches WHERE user_id=? ORDER BY quando DESC, id DESC LIMIT 1", (uid,))
    if not r: return "fora", None
    return {"in": "servico", "pausa_fim": "servico", "pausa_ini": "pausa", "out": "fora"}[r[0]["tipo"]], r[0]["quando"]

def atraso(uid, quando):
    """None = sem escala nesse dia; senão minutos de atraso (0 = a horas)."""
    l = tolocal(quando)
    sh = q("SELECT inicio FROM shifts WHERE user_id=? AND dia=? ORDER BY inicio", (uid, l.date().isoformat()))
    if not sh: return None
    ini = datetime.combine(l.date(), datetime.strptime(sh[0]["inicio"], "%H:%M").time())
    return max(0, int((l - ini).total_seconds() // 60))

def calc(ps):
    """Horas trabalhadas por dia a partir dos registos ordenados. Devolve (dias, aberto, primeira_entrada_por_dia)."""
    dias, desde, aberto, entradas = {}, None, False, {}
    for p in ps:
        t, k = tolocal(p["quando"]), p["tipo"]
        if k == "in": entradas.setdefault(t.date(), t)
        if k in ("in", "pausa_fim"): desde = t
        elif k in ("pausa_ini", "out") and desde:
            dias[desde.date()] = dias.get(desde.date(), 0) + max(0, (t - desde).total_seconds())
            desde = None
    if desde:
        aberto = True
        dias[desde.date()] = dias.get(desde.date(), 0) + max(0, (tolocal(iso(now())) - desde).total_seconds())
    return dias, aberto, entradas

# ---------- pacotes (os limites vêm daqui; nada para configurar à mão) ----------
TESTE_DIAS = 14
MAX_POR_VERIFICAR = 1  # quantos pagamentos liberados e ainda por confirmar um negócio pode ter ao mesmo tempo
APAGAR_APOS_DIAS = 90  # contas que nunca pagaram e expiraram há mais de 90 dias são apagadas (poupa armazenamento)
PLANOS = {
    "minimo": dict(nome="Mínimo", preco=5000, func=30, hist=3, csv=False, alertas=False),
    "max": dict(nome="Max", preco=10000, func=60, hist=12, csv=True, alertas=True),
    "pro": dict(nome="Pro", preco=20000, func=160, hist=0, csv=True, alertas=True),  # hist 0 = histórico completo
}
EMPRESA = dict(nome="Empresarial", preco=0, func=1000, hist=0, csv=True, alertas=True)  # limite definido pelo dono em /dono
def valor(k, meses):
    p = PLANOS[k]["preco"] * meses
    return int(round(p * 0.9 / 100.0) * 100) if meses >= 3 else p
def plano(b):
    r = q("SELECT plano, plano_ate, limite_func FROM businesses WHERE id=?", (b,))[0]
    emp = r["plano"] == "empresa"
    teste = r["plano"] not in PLANOS and not emp
    cfg = EMPRESA if emp else PLANOS["minimo"] if teste else PLANOS[r["plano"]]
    if emp: cfg = dict(cfg, func=int(r["limite_func"] or 1000))
    ate = parse(r["plano_ate"]) if r["plano_ate"] else now()
    return dict(cfg=cfg, nome="Teste grátis" if teste else cfg["nome"], ate=ate, ativo=ate > now(),
                dias=max(0, (ate - now()).days), vencido_dias=max(0, (now() - ate).days))
_limpeza = [None]
def limpar():
    """Uma vez por dia apaga os dados de negócios que nunca pagaram e expiraram há mais de 90 dias."""
    if _limpeza[0] == today(): return
    _limpeza[0] = today()
    corte = iso(now() - timedelta(days=APAGAR_APOS_DIAS))
    for r in q("SELECT id FROM businesses WHERE plano_ate IS NOT NULL AND plano_ate < ? AND id NOT IN (SELECT business_id FROM pagamentos WHERE estado IN ('ativo','verificar')) AND id NOT IN (SELECT business_id FROM users WHERE LOWER(email)=?)", (corte, DONO)):
        for t in ("punches", "shifts", "pagamentos", "users"):
            q(f"DELETE FROM {t} WHERE business_id=?", (r["id"],))
        q("DELETE FROM businesses WHERE id=?", (r["id"],))
def is_dono(): return bool(DONO and g.get("me") and (g.me.get("email") or "").lower() == DONO)
app.jinja_env.filters["kz"] = lambda v: f"{int(v):,}".replace(",", " ") + " Kz"
app.jinja_env.globals.update(PLANOS=PLANOS, valor=valor, TESTE_DIAS=TESTE_DIAS)

# ---------- sessão, CSRF, limite de tentativas ----------
FALHAS = {}
def bloqueado(ip): return len([t for t in FALHAS.get(ip, []) if t > time.time() - 600]) >= 8
def falha(ip):
    agora = time.time()
    FALHAS[ip] = [t for t in FALHAS.get(ip, []) if t > agora - 600] + [agora]
    if len(FALHAS) > 2000:
        for k in [k for k, v in FALHAS.items() if not v or v[-1] < agora - 600]: FALHAS.pop(k, None)

RAPIDAS = {"robots", "sitemap", "ping", "favicon", "favicon_ico", "google_ficheiro", "static"}  # nunca dependem da base de dados

@app.before_request
def guard():
    g.me = None; g.plano = None
    if request.endpoint in RAPIDAS: return
    try:
        ensure_db()
        limpar()
    except Exception:
        logging.exception("Base de dados indisponível")
    if "t" not in session: session["t"] = secrets.token_hex(16)
    if request.method == "POST" and not secrets.compare_digest(request.form.get("_t", ""), session["t"]):
        abort(400)
    if session.get("uid"):
        try:
            r = q("SELECT u.id, u.name, u.email, u.business_id, b.name AS biz, b.code FROM users u JOIN businesses b ON b.id=u.business_id WHERE u.id=? AND u.papel='gestor' AND u.ativo=1", (session["uid"],))
            g.me = r[0] if r else None
            g.plano = plano(g.me["business_id"]) if g.me else None
        except Exception:
            logging.exception("Não foi possível ler a sessão")

@app.after_request
def cabecalhos(r):
    r.headers.setdefault("X-Content-Type-Options", "nosniff")
    r.headers.setdefault("X-Frame-Options", "DENY")
    r.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    r.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if g.get("me") or request.endpoint == "ponto":  # páginas com dados da equipa não ficam guardadas no telemóvel
        r.headers["Cache-Control"] = "private, no-store"
    return r

@app.context_processor
def inject(): return {"eu": g.get("me"), "pl": g.get("plano"), "dono": is_dono()}

def need(f):
    @wraps(f)
    def w(*a, **k):
        if not g.me: return redirect(url_for("entrar"))
        return f(*a, **k)
    return w

@app.route("/static/<path:filename>", endpoint="static")
def static_files(filename):
    if filename != "style.css": abort(404)
    return send_from_directory(BASE, "style.css", max_age=3600)

# ---------- páginas públicas ----------
@app.route("/")
def landing(): return render_template("landing.html")

@app.route("/ping")
def ping(): return Response("ok", mimetype="text/plain")  # sem base de dados: serve para o serviço de "acordar" (UptimeRobot)

FAVICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="16" fill="#0b1220"/>'
           '<circle cx="32" cy="32" r="18" fill="none" stroke="#2b3a55" stroke-width="7"/>'
           '<path d="M32 14a18 18 0 0 1 17 12" fill="none" stroke="#ffc233" stroke-width="7" stroke-linecap="round"/>'
           '<circle cx="32" cy="32" r="5" fill="#34d399"/></svg>')
@app.route("/favicon.svg")
def favicon(): return Response(FAVICON, mimetype="image/svg+xml", headers={"Cache-Control": "public, max-age=86400"})
@app.route("/favicon.ico")
def favicon_ico(): return redirect(url_for("favicon"), code=301)

@app.route("/saude")
def saude():
    try: q("SELECT 1"); db = "ok"
    except Exception: db = "erro"
    return {"app": "ok", "db": db, "motor": "postgres" if PG else "sqlite"}

@app.route("/<nome>.html")
def google_ficheiro(nome):
    # Verificação do Google Search Console: GOOGLE_FICHEIRO = nome do ficheiro (ex. google1234abcd.html)
    f = os.environ.get("GOOGLE_FICHEIRO", "").strip()
    if f and f == nome + ".html":
        return Response("google-site-verification: " + f, mimetype="text/html")
    abort(404)

@app.route("/privacidade")
def privacidade(): return render_template("legal.html", tipo="privacidade")
@app.route("/termos")
def termos(): return render_template("legal.html", tipo="termos")

@app.route("/robots.txt")
def robots():
    return Response("User-agent: *\nAllow: /\nDisallow: /painel\nDisallow: /equipa\nDisallow: /escala\nDisallow: /registos\nDisallow: /relatorio\nDisallow: /pagar\nDisallow: /dono\nDisallow: /conta\n"
                    f"Sitemap: {request.url_root}sitemap.xml\n", mimetype="text/plain")

@app.route("/sitemap.xml")
def sitemap():
    u = "".join(f"<url><loc>{request.url_root.rstrip('/')}{p}</loc></url>" for p in ["/", "/planos", "/registar", "/privacidade", "/termos"])
    return Response(f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{u}</urlset>', mimetype="application/xml")

@app.route("/registar", methods=["GET", "POST"])
def registar():
    if request.method == "POST":
        f = request.form
        biz, nome, email, pw = f.get("biz", "").strip(), f.get("name", "").strip(), f.get("email", "").strip().lower(), f.get("pw", "")
        if not (biz and nome and "@" in email) or len(pw) < 8:
            flash("Preenche todos os campos. A palavra-passe precisa de 8 ou mais caracteres.")
        elif q("SELECT 1 FROM users WHERE email=?", (email,)):
            flash("Este email já está registado. Entra na tua conta.")
        else:
            while True:
                code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(6))
                if not q("SELECT 1 FROM businesses WHERE code=?", (code,)): break
            bid = q("INSERT INTO businesses (name, code, created_at, plano, plano_ate) VALUES (?,?,?,?,?) RETURNING id", (biz, code, iso(now()), "teste", iso(now() + timedelta(days=TESTE_DIAS))))[0]["id"]
            uid = q("INSERT INTO users (business_id, name, email, pw, papel) VALUES (?,?,?,?, 'gestor') RETURNING id", (bid, nome, email, generate_password_hash(pw)))[0]["id"]
            session.clear(); session["uid"] = uid; session.permanent = True
            return redirect(url_for("equipa"))
    return render_template("auth.html", modo="registar")

@app.route("/entrar", methods=["GET", "POST"])
def entrar():
    if request.method == "POST":
        email, pw = request.form.get("email", "").strip().lower(), request.form.get("pw", "")
        ip = request.headers.get("X-Forwarded-For", request.remote_addr or "").split(",")[0].strip()
        r = q("SELECT id, pw FROM users WHERE email=? AND papel='gestor' AND ativo=1", (email,))
        if bloqueado(ip): flash("Demasiadas tentativas. Espera 10 minutos.")
        elif r and check_password_hash(r[0]["pw"], pw):
            session.clear(); session["uid"] = r[0]["id"]; session.permanent = True
            return redirect(url_for("painel"))
        else:
            falha(ip); flash("Email ou palavra-passe incorretos.")
    return render_template("auth.html", modo="entrar")

@app.route("/sair", methods=["POST"])
def sair():
    session.clear(); return redirect(url_for("landing"))

# ---------- ponto do funcionário (código do negócio + PIN) ----------
@app.route("/ponto", methods=["GET", "POST"])
def ponto():
    ctx = {}
    if request.method == "POST":
        code, pin = request.form.get("code", "").strip().upper(), request.form.get("pin", "").strip()
        ip = request.headers.get("X-Forwarded-For", request.remote_addr or "").split(",")[0].strip()
        u = [] if bloqueado(ip) else q("SELECT u.id, u.name, u.business_id FROM users u JOIN businesses b ON b.id=u.business_id WHERE b.code=? AND u.pin=? AND u.papel='funcionario' AND u.ativo=1", (code, pin))
        if bloqueado(ip): flash("Demasiadas tentativas. Espera 10 minutos.")
        elif not u: falha(ip); flash("Código ou PIN incorreto.")
        elif plano(u[0]["business_id"])["vencido_dias"] > 7: flash("O plano deste negócio expirou. Fala com o teu gestor.")
        else:
            u = u[0]; acao = request.form.get("acao"); est, _ = estado(u["id"]); msg = None
            if acao in ACOES[est]:
                agora = iso(now())
                q("INSERT INTO punches (business_id, user_id, tipo, quando, origem, ip) VALUES (?,?,?,?, 'pin', ?)", (u["business_id"], u["id"], acao, agora, ip))
                msg = f"{NOMES[acao]} registada às {tolocal(agora).strftime('%H:%M')}."
                if acao == "in":
                    a = atraso(u["id"], agora)
                    if a is None: msg += " Atenção: hoje não tens turno marcado."
                    elif a > TOL: msg += f" Chegaste com {a} min de atraso."
                est, _ = estado(u["id"])
            elif acao: msg = "Essa ação não é possível agora."
            hoje = q("SELECT inicio, fim FROM shifts WHERE user_id=? AND dia=? ORDER BY inicio", (u["id"], today().isoformat()))
            ctx = dict(u=u, est=est, acoes=ACOES[est], msg=msg, code=code, pin=pin, hoje=hoje)
    return render_template("ponto.html", **ctx)

# ---------- área do gestor ----------
@app.route("/painel")
@need
def painel():
    b, hoje = g.me["business_id"], today()
    ini_hoje = iso(toutc(datetime.combine(hoje, datetime.min.time())))
    agora_l, equipa, alertas = tolocal(iso(now())), [], []
    for u in q("SELECT id, name FROM users WHERE business_id=? AND papel='funcionario' AND ativo=1 ORDER BY name", (b,)):
        est, desde = estado(u["id"])
        turnos = q("SELECT inicio, fim FROM shifts WHERE user_id=? AND dia=? ORDER BY inicio", (u["id"], hoje.isoformat()))
        entrou = q("SELECT 1 FROM punches WHERE user_id=? AND tipo='in' AND quando>=?", (u["id"], ini_hoje))
        if turnos and not entrou:
            ini = datetime.combine(hoje, datetime.strptime(turnos[0]["inicio"], "%H:%M").time())
            if agora_l > ini + timedelta(minutes=TOL):
                alertas.append(f"{u['name']} ainda não entrou (turno das {turnos[0]['inicio']}).")
        if est != "fora" and desde and now() - parse(desde) > timedelta(hours=12):
            alertas.append(f"{u['name']} tem o turno aberto há mais de 12 horas.")
        equipa.append(dict(u, est=est, desde=desde, turnos=turnos))
    ok = g.plano["ativo"] and g.plano["cfg"]["alertas"]
    return render_template("painel.html", equipa=equipa, alertas=alertas if ok else [], sem_alertas=not ok, hoje=hoje)

@app.route("/equipa", methods=["GET", "POST"])
@need
def equipa():
    b = g.me["business_id"]
    if request.method == "POST":
        a = request.form.get("acao")
        if a == "novo":
            nome, pin = request.form.get("name", "").strip(), request.form.get("pin", "").strip()
            ativos = q("SELECT COUNT(*) AS n FROM users WHERE business_id=? AND papel='funcionario' AND ativo=1", (b,))[0]["n"]
            if not nome or not (pin.isdigit() and 4 <= len(pin) <= 6): flash("Indica o nome e um PIN de 4 a 6 números.")
            elif not g.plano["ativo"]: flash("O teu plano expirou. Escolhe um pacote em Pacotes para continuar.")
            elif ativos >= g.plano["cfg"]["func"]: flash(f"O pacote {g.plano['nome']} permite {g.plano['cfg']['func']} funcionários. Muda de pacote para adicionar mais.")
            elif q("SELECT 1 FROM users WHERE business_id=? AND pin=? AND ativo=1", (b, pin)): flash("Esse PIN já está a ser usado. Escolhe outro.")
            else: q("INSERT INTO users (business_id, name, pin, papel) VALUES (?,?,?, 'funcionario')", (b, nome, pin))
        elif a == "estado":
            novo = 1 if request.form.get("ativo") == "1" else 0
            n = q("SELECT COUNT(*) AS n FROM users WHERE business_id=? AND papel='funcionario' AND ativo=1", (b,))[0]["n"]
            uid = request.form.get("id")
            alvo = q("SELECT pin FROM users WHERE id=? AND business_id=? AND papel='funcionario'", (uid, b))
            if novo and (not g.plano["ativo"] or n >= g.plano["cfg"]["func"]): flash("Limite do teu pacote atingido. Muda de pacote para reativar.")
            elif novo and alvo and q("SELECT 1 FROM users WHERE business_id=? AND pin=? AND ativo=1 AND id<>?", (b, alvo[0]["pin"], uid)):
                flash("Outro funcionário ativo já usa esse PIN. Muda o PIN deste funcionário antes de o reativar.")
            else: q("UPDATE users SET ativo=? WHERE id=? AND business_id=? AND papel='funcionario'", (novo, uid, b))
        elif a == "pin":
            pin, uid = request.form.get("pin", "").strip(), request.form.get("id")
            if not (pin.isdigit() and 4 <= len(pin) <= 6): flash("O PIN tem de ter 4 a 6 números.")
            elif q("SELECT 1 FROM users WHERE business_id=? AND pin=? AND ativo=1 AND id<>?", (b, pin, uid)): flash("Esse PIN já está a ser usado. Escolhe outro.")
            else:
                q("UPDATE users SET pin=? WHERE id=? AND business_id=? AND papel='funcionario'", (pin, uid, b)); flash("PIN atualizado.")
        return redirect(url_for("equipa"))
    lista = q("SELECT id, name, pin, ativo FROM users WHERE business_id=? AND papel='funcionario' ORDER BY ativo DESC, name", (b,))
    return render_template("equipa.html", lista=lista)

@app.route("/escala", methods=["GET", "POST"])
@need
def escala():
    b = g.me["business_id"]
    if request.method == "POST":
        f, a = request.form, request.form.get("acao")
        if a == "novo" and not g.plano["ativo"]:
            flash("O teu plano expirou. Escolhe um pacote em Pacotes para marcar turnos.")
        elif a == "novo":
            d, i, e = vdate(f.get("dia")), vhm(f.get("inicio")), vhm(f.get("fim"))
            ok = q("SELECT 1 FROM users WHERE id=? AND business_id=? AND papel='funcionario'", (f.get("user_id"), b))
            if d and i and e and i != e and ok:
                q("INSERT INTO shifts (business_id, user_id, dia, inicio, fim, nota) VALUES (?,?,?,?,?,?)", (b, f.get("user_id"), d.isoformat(), i, e, f.get("nota", "").strip()[:80]))
            else: flash("Escolhe o funcionário, o dia e as horas (início e fim têm de ser diferentes).")
        elif a == "apagar":
            q("DELETE FROM shifts WHERE id=? AND business_id=?", (f.get("id"), b))
        return redirect(url_for("escala", s=f.get("s", "")))
    d = vdate(request.args.get("s")) or today()
    seg = d - timedelta(days=d.weekday())
    dias = [seg + timedelta(days=i) for i in range(7)]
    func = q("SELECT id, name FROM users WHERE business_id=? AND papel='funcionario' AND ativo=1 ORDER BY name", (b,))
    grade = {}
    for s in q("SELECT id, user_id, dia, inicio, fim, nota FROM shifts WHERE business_id=? AND dia>=? AND dia<=? ORDER BY inicio", (b, dias[0].isoformat(), dias[-1].isoformat())):
        grade.setdefault((s["user_id"], s["dia"]), []).append(s)
    return render_template("escala.html", dias=dias, func=func, grade=grade, seg=seg, ant=seg - timedelta(days=7), seg_next=seg + timedelta(days=7), hoje=today())

@app.route("/registos", methods=["GET", "POST"])
@need
def registos():
    b = g.me["business_id"]
    if request.method == "POST":
        f, a = request.form, request.form.get("acao")
        if a == "novo" and not g.plano["ativo"]:
            flash("O teu plano expirou. Escolhe um pacote em Pacotes para adicionar registos.")
        elif a == "novo":
            d, h = vdate(f.get("dia")), vhm(f.get("hora"))
            ok = q("SELECT 1 FROM users WHERE id=? AND business_id=? AND papel='funcionario'", (f.get("user_id"), b))
            if d and h and ok and f.get("tipo") in NOMES:
                q("INSERT INTO punches (business_id, user_id, tipo, quando, origem) VALUES (?,?,?,?, 'gestor')", (b, f.get("user_id"), f.get("tipo"), iso(toutc(datetime.combine(d, datetime.strptime(h, "%H:%M").time())))))
            else: flash("Preenche funcionário, tipo, dia e hora.")
        elif a == "apagar":
            q("DELETE FROM punches WHERE id=? AND business_id=?", (f.get("id"), b))
        return redirect(url_for("registos"))
    desde = iso(toutc(datetime.combine(today() - timedelta(days=7), datetime.min.time())))
    lista = q("SELECT p.id, p.user_id, p.tipo, p.quando, p.origem, u.name FROM punches p JOIN users u ON u.id=p.user_id WHERE p.business_id=? AND p.quando>=? ORDER BY p.quando DESC LIMIT 300", (b, desde))
    for p in lista:
        p["atraso"] = atraso(p["user_id"], p["quando"]) if p["tipo"] == "in" else None
    func = q("SELECT id, name FROM users WHERE business_id=? AND papel='funcionario' AND ativo=1 ORDER BY name", (b,))
    return render_template("registos.html", lista=lista, func=func, hoje=today(), tol=TOL)

@app.route("/relatorio")
@need
def relatorio():
    b = g.me["business_id"]
    try: y, m = map(int, (request.args.get("m") or today().strftime("%Y-%m")).split("-")); primeiro = date(y, m, 1)
    except ValueError: primeiro = today().replace(day=1)
    prox = (primeiro.replace(day=28) + timedelta(days=4)).replace(day=1)
    pl = g.plano; atras = (today().year - primeiro.year) * 12 + today().month - primeiro.month
    if not pl["ativo"]:
        flash("O teu plano expirou. Escolhe um pacote para ver os relatórios."); return redirect(url_for("planos"))
    if pl["cfg"]["hist"] and atras >= pl["cfg"]["hist"]:
        flash(f"O pacote {pl['nome']} mostra os últimos {pl['cfg']['hist']} meses."); return redirect(url_for("relatorio"))
    if request.args.get("csv") and not pl["cfg"]["csv"]:
        flash("Exportar CSV está disponível a partir do pacote Max."); return redirect(url_for("planos"))
    a, z = iso(toutc(datetime.combine(primeiro, datetime.min.time()))), iso(toutc(datetime.combine(prox, datetime.min.time())))
    turnos = {}
    for s in q("SELECT user_id, dia, inicio FROM shifts WHERE business_id=? AND dia>=? AND dia<? ORDER BY inicio", (b, primeiro.isoformat(), prox.isoformat())):
        turnos.setdefault((s["user_id"], s["dia"]), s["inicio"])
    linhas = []
    for u in q("SELECT id, name FROM users WHERE business_id=? AND papel='funcionario' ORDER BY name", (b,)):
        ps = q("SELECT tipo, quando FROM punches WHERE user_id=? AND quando>=? AND quando<? ORDER BY quando, id", (u["id"], a, z))
        if not ps: continue
        dias, aberto, entradas = calc(ps)
        atrasos = 0
        for dia, t in entradas.items():
            ini = turnos.get((u["id"], dia.isoformat()))
            if ini and (t - datetime.combine(dia, datetime.strptime(ini, "%H:%M").time())).total_seconds() > TOL * 60: atrasos += 1
        linhas.append(dict(name=u["name"], dias=len(dias), seg=sum(dias.values()), atrasos=atrasos, aberto=aberto))
    if request.args.get("csv"):
        out = io.StringIO(); w = csv.writer(out, delimiter=";")
        w.writerow(["Funcionário", "Dias trabalhados", "Horas", "Atrasos"])
        for l in linhas: w.writerow([l["name"], l["dias"], f_hm(l["seg"]), l["atrasos"]])
        return Response("\ufeff" + out.getvalue(), mimetype="text/csv", headers={"Content-Disposition": f"attachment; filename=turnovivo-{primeiro:%Y-%m}.csv"})
    return render_template("relatorio.html", linhas=linhas, mes=primeiro, ant=(primeiro - timedelta(days=1)).replace(day=1), prox=prox, tol=TOL)

@app.route("/planos")
def planos(): return render_template("planos.html")

@app.route("/conta", methods=["GET", "POST"])
@need
def conta():
    if request.method == "POST":
        f = request.form
        r = q("SELECT pw FROM users WHERE id=?", (g.me["id"],))[0]
        if not check_password_hash(r["pw"], f.get("atual", "")): flash("A palavra-passe atual está incorreta.")
        elif len(f.get("nova", "")) < 8: flash("A nova palavra-passe precisa de 8 ou mais caracteres.")
        elif f.get("nova") != f.get("nova2"): flash("As duas palavras-passe novas não são iguais.")
        else:
            q("UPDATE users SET pw=? WHERE id=?", (generate_password_hash(f.get("nova")), g.me["id"])); flash("Palavra-passe alterada.")
        return redirect(url_for("conta"))
    return render_template("conta.html")

def estender(b, k, meses):
    """Dá ao negócio o pacote k por meses*30 dias a partir do fim atual (ou de agora). Devolve (plano_antes, validade_antes)."""
    r = q("SELECT plano, plano_ate FROM businesses WHERE id=?", (b,))[0]
    base = max(now(), parse(r["plano_ate"])) if r["plano_ate"] else now()
    q("UPDATE businesses SET plano=?, plano_ate=? WHERE id=?", (k, iso(base + timedelta(days=30 * meses)), b))
    return r["plano"], r["plano_ate"]

@app.route("/pagar", methods=["GET", "POST"])
@need
def pagar():
    b = g.me["business_id"]
    if request.method == "POST":
        a, f = request.form, request.form
        a = f.get("acao")
        if a == "novo" and f.get("plano") in PLANOS and f.get("meses") in ("1", "3"):
            q("DELETE FROM pagamentos WHERE business_id=? AND estado='pendente'", (b,))
            k, m = f.get("plano"), int(f.get("meses"))
            q("INSERT INTO pagamentos (business_id, plano, meses, valor, estado, criado) VALUES (?,?,?,?, 'pendente', ?)", (b, k, m, valor(k, m), iso(now())))
        elif a == "paguei":
            p = q("SELECT id, plano, meses FROM pagamentos WHERE business_id=? AND estado='pendente' ORDER BY id DESC LIMIT 1", (b,))
            if p:
                p = p[0]; ref = f.get("ref", "").strip()[:60]
                if q("SELECT 1 FROM pagamentos WHERE business_id=? AND estado='recusado'", (b,)):
                    q("UPDATE pagamentos SET estado='aguarda', ref=? WHERE id=?", (ref, p["id"]))
                    flash("Recebemos o teu aviso. Como houve um pagamento não confirmado antes, o pacote só será ativado depois de verificarmos.")
                elif q("SELECT COUNT(*) AS n FROM pagamentos WHERE business_id=? AND estado='verificar'", (b,))[0]["n"] >= MAX_POR_VERIFICAR:
                    q("UPDATE pagamentos SET estado='aguarda', ref=? WHERE id=?", (ref, p["id"]))
                    flash("Recebemos o teu aviso. Ainda estamos a verificar o pagamento anterior; este pacote será ativado assim que o confirmarmos.")
                else:
                    antes = estender(b, p["plano"], p["meses"])
                    q("UPDATE pagamentos SET estado='verificar', ref=?, prev_plano=?, prev_ate=? WHERE id=?", (ref, antes[0], antes[1], p["id"]))
                    flash("O pagamento ainda não foi verificado, mas já liberámos o teu pacote. Se não for confirmado, o acesso será bloqueado.")
        elif a == "cancelar":
            q("DELETE FROM pagamentos WHERE business_id=? AND estado='pendente'", (b,))
        return redirect(url_for("pagar"))
    p = q("SELECT plano, meses, valor, ref FROM pagamentos WHERE business_id=? AND estado='pendente' ORDER BY id DESC LIMIT 1", (b,))
    p = p[0] if p else None
    wa = None
    if p and CTX["whatsapp"]:
        txt = f"Olá! Paguei o pacote {PLANOS[p['plano']]['nome']} ({p['meses']} mês) do Turno Vivo. Código do negócio: {g.me['code']}. Valor: {p['valor']} Kz."
        wa = f"https://wa.me/{CTX['whatsapp']}?text={quote(txt)}"
    hist = q("SELECT plano, meses, valor, estado, criado FROM pagamentos WHERE business_id=? AND estado<>'pendente' ORDER BY id DESC LIMIT 10", (b,))
    return render_template("pagar.html", p=p, wa=wa, hist=hist)

@app.route("/dono", methods=["GET", "POST"])
@need
def dono_painel():
    if not is_dono(): abort(404)
    if request.method == "POST" and request.form.get("acao") == "repor":
        # o gestor esqueceu a palavra-passe: gera uma temporária para lhe enviares (por WhatsApp, por exemplo)
        email = request.form.get("email", "").strip().lower()
        u = q("SELECT id FROM users WHERE email=? AND papel='gestor'", (email,))
        if u:
            tmp = "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(10))
            q("UPDATE users SET pw=? WHERE id=?", (generate_password_hash(tmp), u[0]["id"]))
            flash(f"Palavra-passe temporária de {email}: {tmp}  (envia-a ao cliente; ele deve mudá-la em Conta)")
        else: flash("Não existe nenhum gestor com esse email.")
        return redirect(url_for("dono_painel"))
    if request.method == "POST" and request.form.get("acao") == "empresa":
        n = request.form.get("n", "").strip()
        meses = request.form.get("meses", "")
        bz = q("SELECT id, plano_ate FROM businesses WHERE code=?", (request.form.get("code", "").strip().upper(),))
        if bz and n.isdigit() and int(n) > 0 and meses in ("1", "3", "6", "12"):
            base = max(now(), parse(bz[0]["plano_ate"])) if bz[0]["plano_ate"] else now()
            q("UPDATE businesses SET plano='empresa', limite_func=?, plano_ate=? WHERE id=?", (int(n), iso(base + timedelta(days=30 * int(meses))), bz[0]["id"]))
            flash(f"Pacote Empresarial ativado: até {int(n)} funcionários.")
        else: flash("Confere o código do negócio, o número de funcionários e a duração.")
        return redirect(url_for("dono_painel"))
    if request.method == "POST":
        p = q("SELECT id, business_id, plano, meses, estado, prev_plano, prev_ate FROM pagamentos WHERE id=? AND estado IN ('pendente','aguarda','verificar')", (request.form.get("id"),))
        acao = request.form.get("acao")
        if p:
            p = p[0]
            if acao == "confirmar":
                if p["estado"] != "verificar": estender(p["business_id"], p["plano"], p["meses"])
                q("UPDATE pagamentos SET estado='ativo' WHERE id=?", (p["id"],)); flash("Pagamento confirmado.")
            elif acao == "recusar":
                if p["estado"] == "verificar":  # tira o que foi liberado e volta ao estado anterior
                    q("UPDATE businesses SET plano=?, plano_ate=? WHERE id=?", (p["prev_plano"], p["prev_ate"], p["business_id"]))
                q("UPDATE pagamentos SET estado='recusado' WHERE id=?", (p["id"],)); flash("Marcado como não pago. O acesso foi bloqueado.")
        return redirect(url_for("dono_painel"))
    pend = q("SELECT p.id, p.plano, p.meses, p.valor, p.ref, p.estado, b.name, b.code FROM pagamentos p JOIN businesses b ON b.id=p.business_id WHERE p.estado IN ('pendente','aguarda','verificar') ORDER BY CASE p.estado WHEN 'verificar' THEN 0 WHEN 'aguarda' THEN 1 ELSE 2 END, p.id")
    negs = q("SELECT b.name, b.code, b.plano, b.plano_ate, (SELECT COUNT(*) FROM users u WHERE u.business_id=b.id AND u.papel='funcionario' AND u.ativo=1) AS func FROM businesses b ORDER BY b.id DESC LIMIT 100")
    return render_template("dono.html", pend=pend, negs=negs, agora=iso(now()))

@app.errorhandler(404)
def e404(e): return render_template("erro.html", titulo="Página não encontrada", msg="O endereço não existe."), 404
@app.errorhandler(400)
def e400(e): return render_template("erro.html", titulo="Pedido inválido", msg="Volta atrás, atualiza a página e tenta de novo."), 400
@app.errorhandler(500)
def e500(e): return render_template("erro.html", titulo="Erro no servidor", msg="Tenta de novo daqui a pouco."), 500

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG", "0") == "1")
