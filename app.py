from flask import Flask, render_template, request, redirect, session, send_file
import sqlite3
from datetime import datetime, date
from werkzeug.security import generate_password_hash, check_password_hash
from openpyxl import Workbook
from io import BytesIO

app = Flask(__name__)
app.secret_key = "troque_essa_chave_em_producao"

CARGA_DIARIA_MIN = 420  # 7 horas

# ------------------------
# BANCO
# ------------------------

def conectar():
    return sqlite3.connect("banco.db")

def criar_banco():
    conn = conectar()
    c = conn.cursor()

    c.execute("""
    CREATE TABLE IF NOT EXISTS funcionarios (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome TEXT UNIQUE NOT NULL,
        senha_hash TEXT NOT NULL,
        carga_diaria_min INTEGER NOT NULL DEFAULT 420
    )
    """)

    c.execute("""
    CREATE TABLE IF NOT EXISTS registros (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        funcionario_id INTEGER NOT NULL,
        data TEXT NOT NULL,
        hora TEXT NOT NULL,
        tipo INTEGER NOT NULL,
        FOREIGN KEY(funcionario_id) REFERENCES funcionarios(id)
    )
    """)

    conn.commit()
    conn.close()

# ------------------------
# UTILIDADES
# ------------------------

def minutos_para_hhmm(minutos):
    sinal = "-" if minutos < 0 else ""
    minutos = abs(minutos)
    horas = minutos // 60
    mins = minutos % 60
    return f"{sinal}{horas:02d}:{mins:02d}"

def mes_atual():
    hoje = date.today()
    return f"{hoje.year:04d}-{hoje.month:02d}"

def get_carga(funcionario_id):
    conn = conectar()
    c = conn.cursor()
    c.execute("SELECT carga_diaria_min FROM funcionarios WHERE id=?", (funcionario_id,))
    carga = c.fetchone()[0]
    conn.close()
    return carga

# ------------------------
# CÁLCULO
# ------------------------

def registros_do_dia(funcionario_id, data):
    conn = conectar()
    c = conn.cursor()
    c.execute("""
        SELECT hora FROM registros
        WHERE funcionario_id=? AND data=?
        ORDER BY hora
    """, (funcionario_id, data))
    dados = [r[0] for r in c.fetchall()]
    conn.close()
    return dados

def calcular_minutos(horas):
    if len(horas) < 2:
        return 0

    tempos = [datetime.strptime(h, "%H:%M:%S") for h in horas]

    if len(horas) == 2:
        return int((tempos[1] - tempos[0]).seconds / 60)

    if len(horas) >= 4:
        total = int((tempos[1] - tempos[0]).seconds / 60)
        total += int((tempos[3] - tempos[2]).seconds / 60)
        return total

    return int((tempos[1] - tempos[0]).seconds / 60)

def saldo_dia(funcionario_id, data):
    horas = registros_do_dia(funcionario_id, data)
    trabalhado = calcular_minutos(horas)
    return trabalhado - get_carga(funcionario_id)

# ------------------------
# LOGIN
# ------------------------

@app.route("/", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        nome = request.form["nome"]
        senha = request.form["senha"]

        conn = conectar()
        c = conn.cursor()
        c.execute("SELECT id, senha_hash FROM funcionarios WHERE nome=?", (nome,))
        user = c.fetchone()
        conn.close()

        if user and check_password_hash(user[1], senha):
            session["user_id"] = user[0]
            session["nome"] = nome
            return redirect("/dashboard")

    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear()
    return redirect("/")

# ------------------------
# DASHBOARD
# ------------------------

@app.route("/dashboard")
def dashboard():
    if "user_id" not in session:
        return redirect("/")

    hoje = datetime.now().strftime("%Y-%m-%d")
    horas = registros_do_dia(session["user_id"], hoje)
    minutos = calcular_minutos(horas)
    saldo = saldo_dia(session["user_id"], hoje)

    return render_template(
        "dashboard.html",
        nome=session["nome"],   # <- ESSA LINHA É IMPORTANTE
        hoje=hoje,
        registros=horas,
        trabalhado=minutos_para_hhmm(minutos),
        saldo=minutos_para_hhmm(saldo)
    )

@app.route("/bater_ponto")
def bater_ponto():
    if "user_id" not in session:
        return redirect("/")

    agora = datetime.now()
    data = agora.strftime("%Y-%m-%d")
    hora = agora.strftime("%H:%M:%S")

    conn = conectar()
    c = conn.cursor()

    # Verificar último registro do dia
    c.execute("""
        SELECT hora FROM registros
        WHERE funcionario_id=? AND data=?
        ORDER BY hora DESC
        LIMIT 1
    """, (session["user_id"], data))

    ultimo = c.fetchone()

    if ultimo:
        ultimo_horario = datetime.strptime(ultimo[0], "%H:%M:%S")
        diferenca = (agora - ultimo_horario).seconds

        if diferenca < 30:
            conn.close()
            return "Espere pelo menos 30 segundos para registrar novamente."

    # Verificar limite diário
    c.execute("""
        SELECT COUNT(*) FROM registros
        WHERE funcionario_id=? AND data=?
    """, (session["user_id"], data))

    qtd = c.fetchone()[0]

    if qtd >= 4:
        conn.close()
        return "Limite diário de 4 registros atingido."

    tipo = qtd + 1

    c.execute("""
        INSERT INTO registros (funcionario_id, data, hora, tipo)
        VALUES (?, ?, ?, ?)
    """, (session["user_id"], data, hora, tipo))

    conn.commit()
    conn.close()

    return redirect("/dashboard")

# ------------------------
# RELATÓRIO
# ------------------------

@app.route("/relatorio")
def relatorio():
    if "user_id" not in session:
        return redirect("/")

    mes = request.args.get("mes") or mes_atual()

    conn = conectar()
    c = conn.cursor()
    c.execute("""
        SELECT DISTINCT data FROM registros
        WHERE funcionario_id=? AND substr(data,1,7)=?
        ORDER BY data
    """, (session["user_id"], mes))

    datas = [r[0] for r in c.fetchall()]
    conn.close()

    rel = []
    banco_total = 0

    for d in datas:
        horas = registros_do_dia(session["user_id"], d)
        minutos = calcular_minutos(horas)
        saldo = minutos - get_carga(session["user_id"])
        banco_total += saldo

        rel.append({
            "data": d,
            "horas": horas,
            "trabalhado": minutos_para_hhmm(minutos),
            "saldo": minutos_para_hhmm(saldo)
        })

    return render_template("relatorio.html",
                           mes=mes,
                           relatorio=rel,
                           banco=minutos_para_hhmm(banco_total))

# ------------------------
# SEED (USUÁRIOS TESTE)
# ------------------------

@app.route("/seed")
def seed():
    conn = conectar()
    c = conn.cursor()

    def criar(nome, senha):
        senha_hash = generate_password_hash(senha)
        try:
            c.execute("INSERT INTO funcionarios (nome, senha_hash) VALUES (?,?)",
                      (nome, senha_hash))
        except:
            pass

    criar("Admin", "admin123")
    criar("Funcionario", "123")

    conn.commit()
    conn.close()

    return "Usuários criados!"

# ------------------------

if __name__ == "__main__":
    criar_banco()
    app.run(debug=True)    